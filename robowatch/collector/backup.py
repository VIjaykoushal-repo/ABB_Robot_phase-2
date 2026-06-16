"""Backup module (spec §5).

Flow:
  1. Trigger: ask the controller (via RWS) to write a full backup to its own
     disk. The exact RW6 backup endpoint is version-specific — confirm with one
     curl against a real controller and adjust ENDPOINTS["rw6"]["backup"]. This
     is the ONLY state-changing call and is always user/schedule initiated.
  2. Fetch: pull the backup folder off the controller via SFTP (paramiko, 614-1
     option) into ROBOWATCH_BACKUP_ROOT/<tag>/<timestamp>.
  3. Index + retention: record in the `backups` table; prune old ones.

In simulation mode it writes a small placeholder archive so the UI history and
retention are demonstrable end to end.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import config_store
import credentials

SIMULATE = os.environ.get("ROBOWATCH_SIMULATE", "false").lower() in ("1", "true", "yes")
BACKUP_ROOT = os.environ.get("ROBOWATCH_BACKUP_ROOT", "/data/backups")
KEEP_LAST = int(os.environ.get("ROBOWATCH_BACKUP_KEEP_LAST", "14"))
KEEP_DAYS = int(os.environ.get("ROBOWATCH_BACKUP_KEEP_DAYS", "0"))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _dest_dir(robot: Dict[str, Any]) -> str:
    base = robot.get("backup_path") or os.path.join(BACKUP_ROOT, robot["tag"])
    return base


def run_backup(robot: Dict[str, Any]) -> Dict[str, Any]:
    """Trigger + fetch + index one backup. Returns a status dict."""
    tag = robot["tag"]
    stamp = _stamp()
    dest = os.path.join(_dest_dir(robot), stamp)
    status = "failed"
    size_bytes = 0
    try:
        if SIMULATE:
            size_bytes = _simulate_backup(dest, tag)
        else:
            _trigger_controller_backup(robot)
            size_bytes = _sftp_fetch(robot, dest)
        status = "ok"
    except Exception as exc:
        print(f"[backup] {tag} failed: {exc}")
        status = "failed"

    config_store.add_backup(robot["id"], _now_iso(), size_bytes, dest, status)
    _apply_retention(robot)
    return {"tag": tag, "ts": _now_iso(), "path": dest,
            "size_bytes": size_bytes, "status": status}


def _trigger_controller_backup(robot: Dict[str, Any]) -> None:
    """RWS backup trigger. Path is version-specific — validate on hardware."""
    from rws_client import RWSClient

    pw = credentials.get_password(robot["cred_ref"]) or ""
    client = RWSClient(robot["ip"], robot["user_id"], pw, scheme=robot.get("scheme", "http"))
    try:
        # Many RW6 builds accept a POST to /rw/cfg/backup with a 'path' arg that
        # names a folder on the controller. Adjust to the confirmed endpoint.
        ctrl_path = f"$HOME/Backups/{robot['tag']}_{_stamp()}"
        client.post(client.ep["backup"], data={"path": ctrl_path})
        # give the controller a moment to finish writing
        time.sleep(2)
        robot["_ctrl_backup_path"] = ctrl_path
    finally:
        client.close()


def _sftp_fetch(robot: Dict[str, Any], dest: str) -> int:
    """Pull the backup folder off the controller via SFTP (614-1 option)."""
    import paramiko

    os.makedirs(dest, exist_ok=True)
    pw = credentials.get_password(robot["cred_ref"]) or ""
    transport = paramiko.Transport((robot["ip"], 22))
    total = 0
    try:
        transport.connect(username=robot["user_id"], password=pw)
        sftp = paramiko.SFTPClient.from_transport(transport)
        remote_dir = robot.get("_ctrl_backup_path", f"/Backups/{robot['tag']}")
        total = _sftp_download_dir(sftp, remote_dir, dest)
        sftp.close()
    finally:
        transport.close()
    return total


def _sftp_download_dir(sftp, remote_dir: str, local_dir: str) -> int:
    import stat as _stat

    total = 0
    os.makedirs(local_dir, exist_ok=True)
    for entry in sftp.listdir_attr(remote_dir):
        rpath = f"{remote_dir}/{entry.filename}"
        lpath = os.path.join(local_dir, entry.filename)
        if _stat.S_ISDIR(entry.st_mode):
            total += _sftp_download_dir(sftp, rpath, lpath)
        else:
            sftp.get(rpath, lpath)
            total += entry.st_size or os.path.getsize(lpath)
    return total


def _simulate_backup(dest: str, tag: str) -> int:
    """Write a small placeholder backup so history/retention are demonstrable."""
    os.makedirs(dest, exist_ok=True)
    contents = (
        f"ROBOWATCH simulated backup\nrobot={tag}\ncreated={_now_iso()}\n"
        + ("RAPID + SYSPAR + EIO snapshot placeholder\n" * 2000)
    )
    path = os.path.join(dest, f"{tag}_BACKUP.txt")
    with open(path, "w") as f:
        f.write(contents)
    return os.path.getsize(path)


def _apply_retention(robot: Dict[str, Any]) -> None:
    """Keep last N (or last N days). Removes index rows + files on disk."""
    keep = KEEP_LAST
    if KEEP_DAYS > 0:
        # keep_last large; rely on day filter below
        rows = config_store.list_backups(robot["id"], limit=10000)
        cutoff = time.time() - KEEP_DAYS * 86400
        kept = 0
        for r in rows:
            try:
                ts = datetime.fromisoformat(r["ts"]).timestamp()
            except Exception:
                ts = time.time()
            if ts >= cutoff:
                kept += 1
        keep = max(kept, 1)
    removed_paths = config_store.prune_backups(robot["id"], keep_last=keep)
    for p in removed_paths:
        try:
            if p and os.path.isdir(p):
                import shutil
                shutil.rmtree(p, ignore_errors=True)
            elif p and os.path.isfile(p):
                os.remove(p)
        except Exception:
            pass


def backup_info(robot: Dict[str, Any]) -> Dict[str, Any]:
    """Assemble the §3.2 'backup' object for a robot from the index."""
    rows = config_store.list_backups(robot["id"], limit=10)
    history = []
    for r in rows:
        history.append({
            "ts": r["ts"],
            "size_mb": round((r["size_bytes"] or 0) / 1_000_000, 2),
            "ok": r["status"] == "ok",
        })
    last = rows[0] if rows else None
    return {
        "last_ts": last["ts"] if last else None,
        "ago": _ago(last["ts"]) if last else None,
        "path": last["path"] if last else (robot.get("backup_path")),
        "schedule": _schedule_label(robot.get("backup_schedule")),
        "history": history,
    }


def _schedule_label(sched: Optional[str]) -> Optional[str]:
    if not sched:
        return None
    if sched.startswith("daily@"):
        return f"Daily {sched.split('@', 1)[1]}"
    return sched


def _ago(ts: str) -> str:
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt
        secs = delta.total_seconds()
        if secs < 3600:
            return f"{int(secs // 60)}m ago"
        if secs < 86400 and dt.date() == datetime.now(timezone.utc).date():
            return "today"
        days = int(secs // 86400)
        return "yesterday" if days == 1 else f"{days}d ago"
    except Exception:
        return ""
