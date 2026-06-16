"""Tier 1 cycle-time collector.

On a real controller this is typically derived from a RAPID variable the cell
exposes (e.g. a 'CycleTime' num) or measured between program-pointer cycle
boundaries. The exact symbol is cell-specific, so this reads a configurable
RAPID variable and falls back gracefully.
"""
from __future__ import annotations

from typing import Optional


def collect_real(client, symbol: str = "T_ROB1/CycleTime") -> Optional[float]:
    try:
        path = f"/rw/rapid/symbol/data/RAPID/{symbol}"
        soup = client.get(path)
        val = client.first_value(soup, "value")
        if val is None:
            return None
        return float(val)
    except Exception:
        return None


def collect_sim(client) -> Optional[float]:
    return round(client._rng.uniform(35.0, 48.0), 1)
