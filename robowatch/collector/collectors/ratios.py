"""Tier 2 (high-effort): per-axis torque sampling + derived utilization ratios.

CAVEAT (spec §3.3/§9): these numbers require knowing each axis's rated max
(model-specific) and are RobotWare-version sensitive. Validate signal access and
per-axis max on a real RW6.10 robot before relying on the numbers. Tier 1 ships
first; this module is built last and is OFF unless 'axis_torque'/'ratios' are
enabled per robot in the configurator.

Real-data approach (to be validated on hardware):
  * Read per-axis motor torque and speed, e.g. via configured analog/feedback
    I/O signals (/rw/iosystem/signals) or a RAPID symbol exposing
    GetMotorTorque/joint speed.
  * Normalise each axis by its rated max (RATED_MAX_NM per model) -> ratio.
  * Accumulate over a window to produce: utilization, joint_usage,
    loaded_motion, speed_gt80, torque_gt60.

This module keeps a rolling buffer of the last N torque samples per axis (the
UI shows ~30 samples per axis).
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any, Dict, Deque, List

WINDOW = 30
NUM_AXES = 6

# Per-model rated peak motor torque (Nm) per axis — PLACEHOLDER values.
# MUST be replaced with values validated against the real robot/model before
# the ratios are trustworthy.
RATED_MAX_NM = {
    "default": [3000, 3000, 1500, 600, 600, 300],
}

# rolling buffers keyed by robot tag
_torque_buf: Dict[str, List[Deque[float]]] = {}
_speed_buf: Dict[str, List[Deque[float]]] = {}


def _buf(store: Dict[str, List[Deque[float]]], tag: str) -> List[Deque[float]]:
    if tag not in store:
        store[tag] = [deque(maxlen=WINDOW) for _ in range(NUM_AXES)]
    return store[tag]


def _rated(model: str) -> List[float]:
    return RATED_MAX_NM.get(model, RATED_MAX_NM["default"])


def push_sample(tag: str, model: str, torque_nm: List[float], speed_pct: List[float]) -> Dict[str, Any]:
    """Add one sample set (6 axes) and recompute ratios from the window."""
    tb = _buf(_torque_buf, tag)
    sb = _buf(_speed_buf, tag)
    rated = _rated(model)
    for i in range(NUM_AXES):
        if i < len(torque_nm):
            tb[i].append(torque_nm[i])
        if i < len(speed_pct):
            sb[i].append(speed_pct[i])

    # torque as % of rated, per axis, per sample
    torque_pct_axes: List[List[float]] = []
    for i in range(NUM_AXES):
        rmax = rated[i] if i < len(rated) else rated[-1]
        torque_pct_axes.append([min(100.0, abs(v) / rmax * 100.0) for v in tb[i]])

    flat_t = [v for axis in torque_pct_axes for v in axis]
    flat_s = [v for axis in sb for v in axis]
    n_t = len(flat_t) or 1
    n_s = len(flat_s) or 1

    utilization = sum(flat_t) / n_t                       # avg torque load
    joint_usage = sum(sum(a) / (len(a) or 1) for a in torque_pct_axes) / NUM_AXES
    loaded_motion = sum(1 for t, s in zip(flat_t, flat_s) if t > 40 and s > 30) / max(1, min(n_t, n_s)) * 100
    speed_gt80 = sum(1 for s in flat_s if s > 80) / n_s * 100
    torque_gt60 = sum(1 for t in flat_t if t > 60) / n_t * 100

    return {
        "axis_torque": torque_pct_axes,  # 6 axes × up to WINDOW samples (% of rated)
        "ratios": {
            "utilization": round(utilization),
            "joint_usage": round(joint_usage),
            "loaded_motion": round(loaded_motion),
            "speed_gt80": round(speed_gt80),
            "torque_gt60": round(torque_gt60),
        },
    }


def collect_real(client, tag: str, model: str) -> Dict[str, Any]:
    """Read one torque/speed sample from the controller, then accumulate.

    The signal names below are placeholders — wire to the actual configured
    feedback signals once validated on hardware.
    """
    torque_nm = [0.0] * NUM_AXES
    speed_pct = [0.0] * NUM_AXES
    try:
        for i in range(1, NUM_AXES + 1):
            t_soup = client.get(client.ep["io_signals"], params={"name": f"AXIS{i}_TORQUE"})
            s_soup = client.get(client.ep["io_signals"], params={"name": f"AXIS{i}_SPEED"})
            tv = client.first_value(t_soup, "lvalue") or client.first_value(t_soup, "value")
            sv = client.first_value(s_soup, "lvalue") or client.first_value(s_soup, "value")
            torque_nm[i - 1] = float(tv) if tv else 0.0
            speed_pct[i - 1] = float(sv) if sv else 0.0
    except Exception:
        # signal not present / not validated yet -> no ratios this cycle
        return {}
    return push_sample(tag, model, torque_nm, speed_pct)


def collect_sim(client, tag: str, model: str) -> Dict[str, Any]:
    rng = client._rng
    base_load = 0.7 if client._profile == "auto" else 0.3
    torque_nm = []
    speed_pct = []
    rated = _rated(model)
    for i in range(NUM_AXES):
        rmax = rated[i] if i < len(rated) else rated[-1]
        torque_nm.append(rmax * base_load * rng.uniform(0.3, 1.05))
        speed_pct.append(min(100.0, rng.uniform(20, 100) * (1.0 if client._profile == "auto" else 0.4)))
    return push_sample(tag, model, torque_nm, speed_pct)
