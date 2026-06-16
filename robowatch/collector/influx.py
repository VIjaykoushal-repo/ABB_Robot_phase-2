"""InfluxDB 2.x write helpers. Time-series goes here; relational config stays in
SQLite. The web app reads its live snapshot from SQLite, so Influx is used for
history/trends (and optional Grafana). Writes degrade to no-ops if Influx is
unreachable so the collector never crashes.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional

_url = os.environ.get("INFLUXDB_URL", "http://localhost:8086")
_org = os.environ.get("INFLUXDB_ORG", "robowatch")
_bucket = os.environ.get("INFLUXDB_BUCKET", "fleet")
_token = os.environ.get("INFLUXDB_TOKEN", "")

_client = None
_write_api = None
_enabled = True


def _ensure_client():
    global _client, _write_api, _enabled
    if _write_api is not None or not _enabled:
        return _write_api
    try:
        from influxdb_client import InfluxDBClient
        from influxdb_client.client.write_api import SYNCHRONOUS

        _client = InfluxDBClient(url=_url, token=_token, org=_org)
        _write_api = _client.write_api(write_options=SYNCHRONOUS)
    except Exception as exc:  # pragma: no cover
        print(f"[influx] disabled (init failed): {exc}")
        _enabled = False
        _write_api = None
    return _write_api


def write_status(tag: str, fields: Dict[str, float], tags: Optional[Dict[str, str]] = None) -> None:
    api = _ensure_client()
    if api is None:
        return
    try:
        from influxdb_client import Point

        p = Point("robot_status").tag("tag", tag)
        for k, v in (tags or {}).items():
            p = p.tag(k, str(v))
        for k, v in fields.items():
            if v is None:
                continue
            p = p.field(k, float(v))
        api.write(bucket=_bucket, org=_org, record=p)
    except Exception as exc:  # pragma: no cover
        print(f"[influx] write_status failed: {exc}")


def write_torque(tag: str, axis_values: List[float]) -> None:
    api = _ensure_client()
    if api is None:
        return
    try:
        from influxdb_client import Point

        for i, val in enumerate(axis_values, start=1):
            if val is None:
                continue
            p = Point("axis_torque").tag("tag", tag).tag("axis", str(i)).field("value", float(val))
            api.write(bucket=_bucket, org=_org, record=p)
    except Exception as exc:  # pragma: no cover
        print(f"[influx] write_torque failed: {exc}")


def write_event_count(tag: str, severity: str, count: int) -> None:
    api = _ensure_client()
    if api is None:
        return
    try:
        from influxdb_client import Point

        p = Point("elog").tag("tag", tag).tag("sev", severity).field("count", int(count))
        api.write(bucket=_bucket, org=_org, record=p)
    except Exception as exc:  # pragma: no cover
        print(f"[influx] write_event_count failed: {exc}")
