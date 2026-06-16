"""Pydantic data models for ROBOWATCH.

Includes the §3.2 live status object that is the contract between the collector
and the dashboard UI.
"""
from __future__ import annotations

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


# ─── Hierarchy / config ─────────────────────────────────────────────────────
class Area(BaseModel):
    id: Optional[int] = None
    name: str
    sort: int = 0


class Cell(BaseModel):
    id: Optional[int] = None
    area_id: int
    name: str
    sort: int = 0


class RobotConfig(BaseModel):
    id: Optional[int] = None
    tag: str                       # e.g. "280IR1"
    cell_id: int
    ip: str
    scheme: str = "http"
    user_id: str
    cred_ref: Optional[str] = None  # keyring reference, NOT the password
    poll_interval_s: int = 5
    data_points: List[str] = Field(default_factory=lambda: ["status", "events", "cycle_time", "backup"])
    backup_schedule: Optional[str] = None   # e.g. "daily@02:00"
    backup_path: Optional[str] = None
    model: Optional[str] = None             # e.g. "IRB 6700-205/2.80"
    # transient field used only by the configurator on create/update:
    password: Optional[str] = None


# ─── Live status (collector → UI) ───────────────────────────────────────────
class Event(BaseModel):
    sev: str            # 'i' | 'w' | 'e'
    msg: str
    code: str
    domain: str
    ts: str


class Ratios(BaseModel):
    utilization: int = 0
    joint_usage: int = 0
    loaded_motion: int = 0
    speed_gt80: int = 0
    torque_gt60: int = 0


class BackupHistoryItem(BaseModel):
    ts: str
    size_mb: float
    ok: bool


class BackupInfo(BaseModel):
    last_ts: Optional[str] = None
    ago: Optional[str] = None
    path: Optional[str] = None
    schedule: Optional[str] = None
    history: List[BackupHistoryItem] = Field(default_factory=list)


class LiveStatus(BaseModel):
    tag: str
    area: str = ""
    cell: str = ""
    model: str = ""
    ip: str = ""
    state: str = "offline"          # auto | manual | fault | offline
    mode: str = ""                  # AUTO | MANUAL
    ctrlstate: str = ""
    firmware: str = ""
    sysname: str = ""
    sysid: str = ""
    cycle_s: Optional[float] = None
    uptime: str = ""
    axis_torque: List[List[float]] = Field(default_factory=list)   # Tier 2, 6 axes
    ratios: Ratios = Field(default_factory=Ratios)                 # Tier 2
    events: List[Event] = Field(default_factory=list)
    backup: BackupInfo = Field(default_factory=BackupInfo)
    data_points: List[str] = Field(default_factory=list)
    updated_at: str = ""
