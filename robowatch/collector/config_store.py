"""SQLite-backed relational store: areas / cells / robots / backups + a
live-status snapshot table the web app reads.

This module is imported by BOTH the collector and the web app, so it keeps no
process-global state beyond a thread-safe connection.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DB_PATH = os.environ.get("ROBOWATCH_DB", os.path.join(os.path.dirname(__file__), "robowatch.db"))

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL;")
            _conn.execute("PRAGMA foreign_keys=ON;")
        return _conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS areas (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cells (
  id INTEGER PRIMARY KEY, area_id INTEGER NOT NULL REFERENCES areas(id) ON DELETE CASCADE,
  name TEXT NOT NULL, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS robots (
  id INTEGER PRIMARY KEY,
  tag TEXT NOT NULL UNIQUE,
  cell_id INTEGER NOT NULL REFERENCES cells(id) ON DELETE CASCADE,
  ip TEXT NOT NULL,
  scheme TEXT NOT NULL DEFAULT 'http',
  user_id TEXT NOT NULL,
  cred_ref TEXT NOT NULL,
  poll_interval_s INTEGER DEFAULT 5,
  data_points TEXT NOT NULL,
  backup_schedule TEXT,
  backup_path TEXT,
  model TEXT,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS backups (
  id INTEGER PRIMARY KEY, robot_id INTEGER REFERENCES robots(id) ON DELETE CASCADE,
  ts TEXT NOT NULL, size_bytes INTEGER, path TEXT, status TEXT
);
-- latest live snapshot per robot (the §3.2 object), written by the collector,
-- read by the web app so the two services need not talk directly.
CREATE TABLE IF NOT EXISTS live_status (
  robot_id INTEGER PRIMARY KEY REFERENCES robots(id) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
"""


def init_db() -> None:
    with _lock:
        conn = get_conn()
        conn.executescript(SCHEMA)
        conn.commit()


def seed_if_empty() -> None:
    """Seed a small example hierarchy so the dashboard is not empty on first run."""
    with _lock:
        conn = get_conn()
        if conn.execute("SELECT COUNT(*) c FROM robots").fetchone()["c"] > 0:
            return
        if conn.execute("SELECT COUNT(*) c FROM areas").fetchone()["c"] > 0:
            return
        framing = add_area(Area_name("Framing"))
        bodyside = add_area(Area_name("Bodyside"))
        geo = add_cell(framing, "Geo Station")
        respot = add_cell(framing, "Respot")
        bs_left = add_cell(bodyside, "Left Inner")
        # Example robots reference the keyring entry the configurator would create.
        from credentials import set_password  # local import to avoid cycle
        for tag, cell, ip, model in [
            ("280IR1", geo, "10.131.143.116", "IRB 6700-205/2.80"),
            ("280IR2", geo, "10.131.143.117", "IRB 6700-205/2.80"),
            ("281IR1", respot, "10.131.143.120", "IRB 6700-150/3.20"),
            ("310IR1", bs_left, "10.131.143.130", "IRB 6640-235/2.55"),
        ]:
            cred_ref = f"robot:{tag}"
            try:
                set_password(cred_ref, "robotics")  # demo password; replace in real use
            except Exception:
                pass
            add_robot({
                "tag": tag, "cell_id": cell, "ip": ip, "scheme": "http",
                "user_id": "Default User", "cred_ref": cred_ref,
                "poll_interval_s": 5,
                "data_points": ["status", "events", "cycle_time", "backup", "axis_torque", "ratios"],
                "backup_schedule": "daily@02:00",
                "backup_path": f"/data/backups/{tag}",
                "model": model,
            })


def Area_name(name: str) -> str:  # tiny helper kept for readability in seed
    return name


# ─── Areas ──────────────────────────────────────────────────────────────────
def add_area(name: str, sort: int = 0) -> int:
    with _lock:
        conn = get_conn()
        cur = conn.execute("INSERT INTO areas(name, sort) VALUES (?,?)", (name, sort))
        conn.commit()
        return cur.lastrowid


def list_areas() -> List[Dict[str, Any]]:
    conn = get_conn()
    return [dict(r) for r in conn.execute("SELECT * FROM areas ORDER BY sort, name")]


def update_area(area_id: int, name: str, sort: int = 0) -> None:
    with _lock:
        conn = get_conn()
        conn.execute("UPDATE areas SET name=?, sort=? WHERE id=?", (name, sort, area_id))
        conn.commit()


def delete_area(area_id: int) -> None:
    with _lock:
        conn = get_conn()
        conn.execute("DELETE FROM areas WHERE id=?", (area_id,))
        conn.commit()


# ─── Cells ──────────────────────────────────────────────────────────────────
def add_cell(area_id: int, name: str, sort: int = 0) -> int:
    with _lock:
        conn = get_conn()
        cur = conn.execute("INSERT INTO cells(area_id, name, sort) VALUES (?,?,?)", (area_id, name, sort))
        conn.commit()
        return cur.lastrowid


def list_cells(area_id: Optional[int] = None) -> List[Dict[str, Any]]:
    conn = get_conn()
    if area_id is None:
        rows = conn.execute("SELECT * FROM cells ORDER BY sort, name")
    else:
        rows = conn.execute("SELECT * FROM cells WHERE area_id=? ORDER BY sort, name", (area_id,))
    return [dict(r) for r in rows]


def update_cell(cell_id: int, name: str, area_id: int, sort: int = 0) -> None:
    with _lock:
        conn = get_conn()
        conn.execute("UPDATE cells SET name=?, area_id=?, sort=? WHERE id=?", (name, area_id, sort, cell_id))
        conn.commit()


def delete_cell(cell_id: int) -> None:
    with _lock:
        conn = get_conn()
        conn.execute("DELETE FROM cells WHERE id=?", (cell_id,))
        conn.commit()


# ─── Robots ─────────────────────────────────────────────────────────────────
def _robot_row_to_dict(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    d["data_points"] = json.loads(d["data_points"]) if d.get("data_points") else []
    return d


def add_robot(cfg: Dict[str, Any]) -> int:
    with _lock:
        conn = get_conn()
        now = _now()
        cur = conn.execute(
            """INSERT INTO robots(tag, cell_id, ip, scheme, user_id, cred_ref,
                 poll_interval_s, data_points, backup_schedule, backup_path, model,
                 created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cfg["tag"], cfg["cell_id"], cfg["ip"], cfg.get("scheme", "http"),
             cfg["user_id"], cfg["cred_ref"], cfg.get("poll_interval_s", 5),
             json.dumps(cfg.get("data_points", [])), cfg.get("backup_schedule"),
             cfg.get("backup_path"), cfg.get("model"), now, now),
        )
        conn.commit()
        return cur.lastrowid


def update_robot(robot_id: int, cfg: Dict[str, Any]) -> None:
    with _lock:
        conn = get_conn()
        conn.execute(
            """UPDATE robots SET tag=?, cell_id=?, ip=?, scheme=?, user_id=?, cred_ref=?,
                 poll_interval_s=?, data_points=?, backup_schedule=?, backup_path=?,
                 model=?, updated_at=? WHERE id=?""",
            (cfg["tag"], cfg["cell_id"], cfg["ip"], cfg.get("scheme", "http"),
             cfg["user_id"], cfg["cred_ref"], cfg.get("poll_interval_s", 5),
             json.dumps(cfg.get("data_points", [])), cfg.get("backup_schedule"),
             cfg.get("backup_path"), cfg.get("model"), _now(), robot_id),
        )
        conn.commit()


def delete_robot(robot_id: int) -> None:
    with _lock:
        conn = get_conn()
        conn.execute("DELETE FROM robots WHERE id=?", (robot_id,))
        conn.commit()


def list_robots() -> List[Dict[str, Any]]:
    conn = get_conn()
    return [_robot_row_to_dict(r) for r in conn.execute("SELECT * FROM robots ORDER BY tag")]


def get_robot(robot_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    r = conn.execute("SELECT * FROM robots WHERE id=?", (robot_id,)).fetchone()
    return _robot_row_to_dict(r) if r else None


def get_robot_by_tag(tag: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    r = conn.execute("SELECT * FROM robots WHERE tag=?", (tag,)).fetchone()
    return _robot_row_to_dict(r) if r else None


# ─── Backups index ──────────────────────────────────────────────────────────
def add_backup(robot_id: int, ts: str, size_bytes: int, path: str, status: str) -> int:
    with _lock:
        conn = get_conn()
        cur = conn.execute(
            "INSERT INTO backups(robot_id, ts, size_bytes, path, status) VALUES (?,?,?,?,?)",
            (robot_id, ts, size_bytes, path, status),
        )
        conn.commit()
        return cur.lastrowid


def list_backups(robot_id: int, limit: int = 20) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM backups WHERE robot_id=? ORDER BY ts DESC LIMIT ?", (robot_id, limit)
    )
    return [dict(r) for r in rows]


def prune_backups(robot_id: int, keep_last: int) -> List[str]:
    """Delete index rows beyond keep_last; return file paths to remove."""
    with _lock:
        conn = get_conn()
        rows = conn.execute(
            "SELECT id, path FROM backups WHERE robot_id=? ORDER BY ts DESC", (robot_id,)
        ).fetchall()
        to_remove = rows[keep_last:]
        for row in to_remove:
            conn.execute("DELETE FROM backups WHERE id=?", (row["id"],))
        conn.commit()
        return [r["path"] for r in to_remove if r["path"]]


# ─── Live status snapshot ───────────────────────────────────────────────────
def set_live_status(robot_id: int, tag: str, status_json: Dict[str, Any]) -> None:
    with _lock:
        conn = get_conn()
        conn.execute(
            """INSERT INTO live_status(robot_id, tag, json, updated_at)
               VALUES (?,?,?,?)
               ON CONFLICT(robot_id) DO UPDATE SET tag=excluded.tag,
                 json=excluded.json, updated_at=excluded.updated_at""",
            (robot_id, tag, json.dumps(status_json), _now()),
        )
        conn.commit()


def get_live_status(robot_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    r = conn.execute("SELECT json FROM live_status WHERE robot_id=?", (robot_id,)).fetchone()
    return json.loads(r["json"]) if r else None


def get_all_live_status() -> Dict[int, Dict[str, Any]]:
    conn = get_conn()
    out: Dict[int, Dict[str, Any]] = {}
    for r in conn.execute("SELECT robot_id, json FROM live_status"):
        out[r["robot_id"]] = json.loads(r["json"])
    return out
