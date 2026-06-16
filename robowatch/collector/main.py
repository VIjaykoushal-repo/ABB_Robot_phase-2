"""Collector service entry point (spec §1, §7).

Runs 24/7 independent of the dashboard:
  * one RWS session per robot (reused),
  * per-robot poll loop (status / mode / ctrlstate / cycle / events / Tier-2),
  * scheduled backups via APScheduler,
  * writes time-series to InfluxDB and the latest §3.2 snapshot to SQLite.

Any robot connection error/timeout -> that robot is marked `offline` and a clean
status object is still written; the service never crashes on a single robot.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict

import config_store
import credentials
import influx
import backup as backup_mod
from collectors import status as c_status, elog as c_elog, cycle as c_cycle, ratios as c_ratios
from rws_client import RWSClient, SimulatedRWS

SIMULATE = os.environ.get("ROBOWATCH_SIMULATE", "false").lower() in ("1", "true", "yes")

_clients: Dict[int, Any] = {}
_clients_lock = threading.Lock()
_stop = threading.Event()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_client(robot: Dict[str, Any]):
    pw = credentials.get_password(robot["cred_ref"]) or ""
    if SIMULATE:
        return SimulatedRWS(robot["ip"], robot["user_id"], pw, scheme=robot.get("scheme", "http"))
    return RWSClient(robot["ip"], robot["user_id"], pw, scheme=robot.get("scheme", "http"))


def _client_for(robot: Dict[str, Any]):
    with _clients_lock:
        cli = _clients.get(robot["id"])
        if cli is None:
            cli = _make_client(robot)
            _clients[robot["id"]] = cli
        return cli


def _drop_client(robot_id: int) -> None:
    with _clients_lock:
        cli = _clients.pop(robot_id, None)
    if cli:
        try:
            cli.close()
        except Exception:
            pass


def _cell_area_names(robot: Dict[str, Any]) -> Dict[str, str]:
    cells = {c["id"]: c for c in config_store.list_cells()}
    areas = {a["id"]: a for a in config_store.list_areas()}
    cell = cells.get(robot["cell_id"], {})
    area = areas.get(cell.get("area_id"), {})
    return {"cell": cell.get("name", ""), "area": area.get("name", "")}


def poll_robot(robot: Dict[str, Any]) -> Dict[str, Any]:
    """Collect one full snapshot for a robot and persist it."""
    names = _cell_area_names(robot)
    dp = robot.get("data_points") or []
    snap: Dict[str, Any] = {
        "tag": robot["tag"],
        "area": names["area"],
        "cell": names["cell"],
        "model": robot.get("model") or "",
        "ip": robot["ip"],
        "state": "offline",
        "mode": "", "ctrlstate": "", "firmware": "", "sysname": "", "sysid": "",
        "cycle_s": None, "uptime": "",
        "axis_torque": [], "ratios": {}, "events": [],
        "backup": {}, "data_points": dp, "updated_at": _now_iso(),
    }

    client = _client_for(robot)
    reachable = True
    try:
        if "status" in dp or True:  # status is always collected
            st = c_status.collect_sim(client) if SIMULATE else c_status.collect_real(client)
            snap.update({k: v for k, v in st.items() if v != "" or k == "ctrlstate"})
            if not snap.get("model"):
                snap["model"] = robot.get("model") or ""
    except Exception:
        reachable = False
        snap["state"] = "offline"
        _drop_client(robot["id"])  # force re-auth/reconnect next cycle

    if reachable:
        try:
            if "cycle_time" in dp:
                snap["cycle_s"] = c_cycle.collect_sim(client) if SIMULATE else c_cycle.collect_real(client)
        except Exception:
            pass
        try:
            if "events" in dp:
                snap["events"] = c_elog.collect_sim(client) if SIMULATE else c_elog.collect_real(client)
        except Exception:
            snap["events"] = []
        try:
            if "axis_torque" in dp or "ratios" in dp:
                t = c_ratios.collect_sim(client, robot["tag"], snap.get("model", "")) if SIMULATE \
                    else c_ratios.collect_real(client, robot["tag"], snap.get("model", ""))
                if t:
                    snap["axis_torque"] = t.get("axis_torque", [])
                    snap["ratios"] = t.get("ratios", {})
        except Exception:
            pass
        # if an error-severity event is present, escalate to fault for the UI
        if snap["state"] == "auto" and any(e.get("sev") == "e" for e in snap.get("events", [])[:1]):
            pass  # keep auto unless ctrlstate says otherwise; events alone don't fault

    # backup card (from index, always available)
    try:
        if "backup" in dp:
            snap["backup"] = backup_mod.backup_info(robot)
    except Exception:
        snap["backup"] = {}

    config_store.set_live_status(robot["id"], robot["tag"], snap)
    _write_influx(snap)
    return snap


def _write_influx(snap: Dict[str, Any]) -> None:
    tag = snap["tag"]
    state_num = {"auto": 1, "manual": 0, "fault": -1, "offline": -2}.get(snap["state"], -2)
    fields = {"state": state_num}
    if snap.get("cycle_s") is not None:
        fields["cycle_s"] = snap["cycle_s"]
    r = snap.get("ratios") or {}
    for k in ("utilization", "joint_usage", "loaded_motion", "speed_gt80", "torque_gt60"):
        if k in r:
            fields[k] = r[k]
    influx.write_status(tag, fields, tags={"state": snap["state"], "area": snap.get("area", "")})
    if snap.get("axis_torque"):
        latest = [axis[-1] if axis else 0.0 for axis in snap["axis_torque"]]
        influx.write_torque(tag, latest)


# ─── per-robot loop threads ─────────────────────────────────────────────────
def robot_loop(robot_id: int) -> None:
    while not _stop.is_set():
        robot = config_store.get_robot(robot_id)
        if robot is None:
            _drop_client(robot_id)
            return
        try:
            poll_robot(robot)
        except Exception as exc:
            print(f"[collector] poll error {robot_id}: {exc}")
        interval = max(2, int(robot.get("poll_interval_s", 5)))
        _stop.wait(interval)


def supervisor() -> None:
    """Start/stop per-robot loops as the configuration changes."""
    threads: Dict[int, threading.Thread] = {}
    while not _stop.is_set():
        robots = {r["id"]: r for r in config_store.list_robots()}
        # start new
        for rid in robots:
            if rid not in threads or not threads[rid].is_alive():
                t = threading.Thread(target=robot_loop, args=(rid,), daemon=True, name=f"robot-{rid}")
                t.start()
                threads[rid] = t
        # loops for removed robots exit on their own (get_robot -> None)
        _stop.wait(10)


# ─── scheduled backups ──────────────────────────────────────────────────────
def setup_scheduler():
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    sched = BackgroundScheduler(timezone="UTC")
    for robot in config_store.list_robots():
        spec = robot.get("backup_schedule")
        if not spec or not spec.startswith("daily@"):
            continue
        try:
            hh, mm = spec.split("@", 1)[1].split(":")
            sched.add_job(
                lambda rid=robot["id"]: _scheduled_backup(rid),
                CronTrigger(hour=int(hh), minute=int(mm)),
                id=f"backup-{robot['id']}", replace_existing=True,
            )
            print(f"[collector] scheduled backup for {robot['tag']} at {hh}:{mm} UTC")
        except Exception as exc:
            print(f"[collector] bad backup_schedule for {robot['tag']}: {exc}")
    sched.start()
    return sched


def _scheduled_backup(robot_id: int) -> None:
    robot = config_store.get_robot(robot_id)
    if robot:
        print(f"[collector] running scheduled backup for {robot['tag']}")
        backup_mod.run_backup(robot)


def main() -> None:
    print("[collector] starting ROBOWATCH collector")
    print(f"[collector] simulate={SIMULATE} cred-backend={credentials.backend_name()}")
    config_store.init_db()
    config_store.seed_if_empty()
    setup_scheduler()
    sup = threading.Thread(target=supervisor, daemon=True, name="supervisor")
    sup.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("[collector] shutting down")
        _stop.set()


if __name__ == "__main__":
    main()
