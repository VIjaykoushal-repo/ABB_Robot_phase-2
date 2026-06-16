"""FastAPI backend (spec §6).

Serves the Area->Cell->Robot dashboard and the REST API the UI calls. Reads the
live status snapshot the collector writes to SQLite; writes config back to
SQLite and credentials to the keyring/encrypted store.

The collector and web app share the `collector/` package (config_store,
credentials, backup, rws_client). We add it to sys.path so both Docker images
and a from-source run resolve the same modules.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional

# make the shared collector package importable
_HERE = os.path.dirname(os.path.abspath(__file__))
_COLLECTOR = os.path.join(os.path.dirname(_HERE), "collector")
if _COLLECTOR not in sys.path:
    sys.path.insert(0, _COLLECTOR)

from fastapi import FastAPI, HTTPException, Body
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config_store
import credentials
import backup as backup_mod

app = FastAPI(title="ROBOWATCH", version="2.0")

STATIC_DIR = os.path.join(_HERE, "static")

# state severity for rollups: fault > offline > manual > auto
_SEVERITY = {"fault": 3, "offline": 2, "manual": 1, "auto": 0}


@app.on_event("startup")
def _startup():
    config_store.init_db()
    config_store.seed_if_empty()


# ─── helpers ────────────────────────────────────────────────────────────────
def _rollup(states: List[str]) -> str:
    if not states:
        return "offline"
    return max(states, key=lambda s: _SEVERITY.get(s, 2))


def _robot_state(robot: Dict[str, Any]) -> str:
    live = config_store.get_live_status(robot["id"])
    return (live or {}).get("state", "offline")


def _counts(states: List[str]) -> Dict[str, int]:
    c = {"auto": 0, "manual": 0, "fault": 0, "offline": 0}
    for s in states:
        c[s] = c.get(s, 0) + 1
    return c


# ─── viewer API ─────────────────────────────────────────────────────────────
@app.get("/api/tree")
def get_tree():
    """Areas -> cells -> robots with rolled-up states (drives the viewer)."""
    areas = config_store.list_areas()
    cells = config_store.list_cells()
    robots = config_store.list_robots()
    cells_by_area: Dict[int, List[Dict]] = {}
    robots_by_cell: Dict[int, List[Dict]] = {}
    for c in cells:
        cells_by_area.setdefault(c["area_id"], []).append(c)
    for r in robots:
        robots_by_cell.setdefault(r["cell_id"], []).append(r)

    out_areas = []
    for a in areas:
        a_states: List[str] = []
        out_cells = []
        for c in cells_by_area.get(a["id"], []):
            c_states: List[str] = []
            out_robots = []
            for r in robots_by_cell.get(c["id"], []):
                st = _robot_state(r)
                c_states.append(st)
                out_robots.append({
                    "tag": r["tag"], "model": r.get("model") or "", "ip": r["ip"],
                    "state": st,
                })
            a_states.extend(c_states)
            out_cells.append({
                "id": c["id"], "name": c["name"], "state": _rollup(c_states),
                "counts": _counts(c_states), "robots": out_robots,
            })
        out_areas.append({
            "id": a["id"], "name": a["name"], "state": _rollup(a_states),
            "counts": _counts(a_states), "cells": out_cells,
        })
    return {"areas": out_areas}


@app.get("/api/robot/{tag}")
def get_robot(tag: str):
    robot = config_store.get_robot_by_tag(tag)
    if not robot:
        raise HTTPException(404, f"robot {tag} not found")
    live = config_store.get_live_status(robot["id"])
    if live is None:
        # collector hasn't polled yet — return a minimal offline object
        names = _names(robot)
        live = {
            "tag": tag, "area": names["area"], "cell": names["cell"],
            "model": robot.get("model") or "", "ip": robot["ip"], "state": "offline",
            "mode": "", "ctrlstate": "", "firmware": "", "sysname": "", "sysid": "",
            "cycle_s": None, "uptime": "", "axis_torque": [], "ratios": {},
            "events": [], "backup": backup_mod.backup_info(robot),
            "data_points": robot.get("data_points", []),
        }
    return live


@app.get("/api/robot/{tag}/events")
def get_events(tag: str, page: int = 1, size: int = 20):
    robot = config_store.get_robot_by_tag(tag)
    if not robot:
        raise HTTPException(404, f"robot {tag} not found")
    live = config_store.get_live_status(robot["id"]) or {}
    events = live.get("events", [])
    start = (page - 1) * size
    return {"total": len(events), "page": page, "size": size,
            "events": events[start:start + size]}


@app.post("/api/robot/{tag}/backup")
def trigger_backup(tag: str):
    robot = config_store.get_robot_by_tag(tag)
    if not robot:
        raise HTTPException(404, f"robot {tag} not found")
    result = backup_mod.run_backup(robot)
    return {"job": "backup", **result}


# ─── configurator API ───────────────────────────────────────────────────────
class AreaIn(BaseModel):
    name: str
    sort: int = 0


class CellIn(BaseModel):
    area_id: int
    name: str
    sort: int = 0


class RobotIn(BaseModel):
    tag: str
    cell_id: int
    ip: str
    scheme: str = "http"
    user_id: str
    password: Optional[str] = None
    poll_interval_s: int = 5
    data_points: List[str] = []
    backup_schedule: Optional[str] = None
    backup_path: Optional[str] = None
    model: Optional[str] = None


def _names(robot: Dict[str, Any]) -> Dict[str, str]:
    cells = {c["id"]: c for c in config_store.list_cells()}
    areas = {a["id"]: a for a in config_store.list_areas()}
    cell = cells.get(robot["cell_id"], {})
    area = areas.get(cell.get("area_id"), {})
    return {"cell": cell.get("name", ""), "area": area.get("name", "")}


@app.get("/api/areas")
def api_list_areas():
    return config_store.list_areas()


@app.post("/api/areas")
def api_add_area(a: AreaIn):
    return {"id": config_store.add_area(a.name, a.sort)}


@app.put("/api/areas/{area_id}")
def api_update_area(area_id: int, a: AreaIn):
    config_store.update_area(area_id, a.name, a.sort)
    return {"ok": True}


@app.delete("/api/areas/{area_id}")
def api_delete_area(area_id: int):
    config_store.delete_area(area_id)
    return {"ok": True}


@app.get("/api/cells")
def api_list_cells(area_id: Optional[int] = None):
    return config_store.list_cells(area_id)


@app.post("/api/cells")
def api_add_cell(c: CellIn):
    return {"id": config_store.add_cell(c.area_id, c.name, c.sort)}


@app.put("/api/cells/{cell_id}")
def api_update_cell(cell_id: int, c: CellIn):
    config_store.update_cell(cell_id, c.name, c.area_id, c.sort)
    return {"ok": True}


@app.delete("/api/cells/{cell_id}")
def api_delete_cell(cell_id: int):
    config_store.delete_cell(cell_id)
    return {"ok": True}


@app.get("/api/robots")
def api_list_robots():
    robots = config_store.list_robots()
    for r in robots:
        r.pop("cred_ref", None)  # don't leak the reference name unnecessarily
        names = _names(r)
        r["area"] = names["area"]
        r["cell"] = names["cell"]
    return robots


def _persist_credentials(tag: str, password: Optional[str]) -> str:
    cred_ref = f"robot:{tag}"
    if password:
        credentials.set_password(cred_ref, password)  # keyring/encrypted — never SQLite
    return cred_ref


@app.post("/api/robots")
def api_add_robot(r: RobotIn):
    if config_store.get_robot_by_tag(r.tag):
        raise HTTPException(409, f"robot {r.tag} already exists")
    cred_ref = _persist_credentials(r.tag, r.password)
    cfg = r.model_dump()
    cfg.pop("password", None)
    cfg["cred_ref"] = cred_ref
    rid = config_store.add_robot(cfg)
    return {"id": rid}


@app.put("/api/robots/{robot_id}")
def api_update_robot(robot_id: int, r: RobotIn):
    existing = config_store.get_robot(robot_id)
    if not existing:
        raise HTTPException(404, "robot not found")
    cred_ref = existing.get("cred_ref") or f"robot:{r.tag}"
    if r.password:
        credentials.set_password(cred_ref, r.password)
    cfg = r.model_dump()
    cfg.pop("password", None)
    cfg["cred_ref"] = cred_ref
    config_store.update_robot(robot_id, cfg)
    return {"ok": True}


@app.delete("/api/robots/{robot_id}")
def api_delete_robot(robot_id: int):
    existing = config_store.get_robot(robot_id)
    if existing and existing.get("cred_ref"):
        try:
            credentials.delete_password(existing["cred_ref"])
        except Exception:
            pass
    config_store.delete_robot(robot_id)
    return {"ok": True}


class TestConnIn(BaseModel):
    ip: str
    scheme: str = "http"
    user_id: str
    password: str


@app.post("/api/robots/test")
def api_test_connection(t: TestConnIn):
    """One-shot /rw/system connection test (powers the 'Test connection' button)."""
    simulate = os.environ.get("ROBOWATCH_SIMULATE", "false").lower() in ("1", "true", "yes")
    if simulate:
        reachable = not t.ip.endswith(".117")
        if reachable:
            return {"ok": True, "firmware": "6.10.0069",
                    "sysname": f"L0UST_{t.ip.split('.')[-1]}110IR1",
                    "model": "IRB 6700-205/2.80", "note": "simulated"}
        return JSONResponse(status_code=502, content={"ok": False, "error": "host unreachable (simulated)"})
    try:
        from rws_client import RWSClient
        from collectors import status as c_status
        client = RWSClient(t.ip, t.user_id, t.password, scheme=t.scheme)
        try:
            st = c_status.collect_real(client)
        finally:
            client.close()
        return {"ok": True, "firmware": st.get("firmware"), "sysname": st.get("sysname"),
                "model": st.get("model"), "ctrlstate": st.get("ctrlstate")}
    except Exception as exc:
        return JSONResponse(status_code=502, content={"ok": False, "error": str(exc)})


@app.get("/api/health")
def health():
    return {"ok": True, "cred_backend": credentials.backend_name(),
            "simulate": os.environ.get("ROBOWATCH_SIMULATE", "false")}


# ─── static dashboard (mounted last so /api/* wins) ─────────────────────────
@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "robot_fleet_dashboard.html"))


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
