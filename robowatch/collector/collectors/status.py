"""Tier 1 status collector: state / mode / ctrlstate / firmware / system identity.

Reads /rw/system, /rw/panel/opmode, /rw/panel/ctrlstate.
"""
from __future__ import annotations

import time
from typing import Any, Dict


def derive_state(mode: str, ctrlstate: str, reachable: bool) -> str:
    """Map raw RWS values to the UI state vocabulary: auto|manual|fault|offline."""
    if not reachable:
        return "offline"
    cs = (ctrlstate or "").lower()
    if cs in ("guardstop", "emergencystop", "sysfail", "syshalt"):
        return "fault"
    if cs == "motoroff" and (mode or "").upper() == "AUTO":
        # motors off in AUTO usually means a stop condition is latched
        return "fault"
    if (mode or "").upper().startswith("MAN"):
        return "manual"
    return "auto"


def collect_real(client) -> Dict[str, Any]:
    """Query a real controller. Raises on connection error (caller -> offline)."""
    sys_soup = client.get(client.ep["system"])
    opmode_soup = client.get(client.ep["opmode"])
    ctrl_soup = client.get(client.ep["ctrlstate"])

    # /rw/system fields (span classes vary slightly by RW build; read defensively)
    def f(soup, cls):
        return client.first_value(soup, cls) or ""

    firmware = f(sys_soup, "rwversion") or f(sys_soup, "rwversionname")
    sysname = f(sys_soup, "name") or f(sys_soup, "sysname")
    sysid = f(sys_soup, "sysid") or f(sys_soup, "guid")
    model = f(sys_soup, "robottype") or f(sys_soup, "type")

    mode = (client.first_value(opmode_soup, "opmode") or "").upper()
    ctrlstate = (client.first_value(ctrl_soup, "ctrlstate") or "").lower()

    state = derive_state(mode, ctrlstate, reachable=True)
    return {
        "firmware": firmware,
        "sysname": sysname,
        "sysid": sysid,
        "model": model,
        "mode": "MANUAL" if mode.startswith("MAN") else ("AUTO" if mode else ""),
        "ctrlstate": ctrlstate,
        "state": state,
    }


def collect_sim(client) -> Dict[str, Any]:
    if not client._reachable:
        raise ConnectionError("simulated robot offline")
    profile = client._profile
    if profile == "fault":
        mode, ctrlstate = "AUTO", "guardstop"
    elif profile == "manual":
        mode, ctrlstate = "MANUAL", "motoron"
    else:
        mode, ctrlstate = "AUTO", "motoron"
    state = derive_state(mode, ctrlstate, reachable=True)
    days = int((time.time() - client._t0) / 86400) + client._rng.randint(30, 180)
    return {
        "firmware": "6.10.0069",
        "sysname": f"L0UST_{client.ip.split('.')[-1]}110IR1",
        "sysid": "{325ff6de-%04x-4c1a-9f2b-%08x}" % (client._rng.randint(0, 0xFFFF), client._rng.randint(0, 0xFFFFFFFF)),
        "model": "",  # filled from config
        "mode": mode,
        "ctrlstate": ctrlstate,
        "state": state,
        "uptime": f"{days}d",
    }
