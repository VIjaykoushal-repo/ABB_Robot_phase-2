"""Tier 1 event-log collector. Reads /rw/elog (domains, then messages).

RWS elog severity is exposed as a numeric/string type; we normalise to
i/w/e for the UI.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

_SEV_MAP = {
    "1": "i", "information": "i", "info": "i",
    "2": "w", "warning": "w", "warn": "w",
    "3": "e", "error": "e",
    "4": "e", "internal": "e",
}


def _norm_sev(raw: str) -> str:
    return _SEV_MAP.get((raw or "").strip().lower(), "i")


def collect_real(client, limit: int = 20) -> List[Dict[str, Any]]:
    """Read recent messages across domains. Best-effort; returns [] on parse miss."""
    events: List[Dict[str, Any]] = []
    try:
        domains_soup = client.get(client.ep["elog"])
        domain_recs = client.li_fields(domains_soup)
        domain_numbers: List[str] = []
        for rec in domain_recs:
            # domain links carry the domain number in title/href; fall back to text
            num = rec.get("_title") or rec.get("domain-number") or rec.get("domain")
            if num and num.isdigit():
                domain_numbers.append(num)
        if not domain_numbers:
            domain_numbers = ["0"]  # 0 = all domains on many RW builds
        for dn in domain_numbers[:6]:
            path = client.ep["elog_domain"].format(domain=dn)
            try:
                msg_soup = client.get(path, params={"lang": "en"})
            except Exception:
                continue
            for rec in client.li_fields(msg_soup):
                events.append({
                    "sev": _norm_sev(rec.get("type") or rec.get("sev") or ""),
                    "msg": rec.get("msgtype") or rec.get("title") or rec.get("desc") or rec.get("_title") or "",
                    "code": rec.get("code") or rec.get("number") or "",
                    "domain": rec.get("domain") or dn,
                    "ts": rec.get("tstamp") or rec.get("timestamp") or "",
                })
    except Exception:
        return events
    events.sort(key=lambda e: e.get("ts", ""), reverse=True)
    return events[:limit]


_SAMPLE = [
    ("e", "Emergency stop state", "20002", "Controller"),
    ("w", "SMB memory data difference", "39467", "Hardware"),
    ("w", "Axis not commutated", "50296", "Motion"),
    ("i", "Program loaded", "10013", "RAPID"),
    ("i", "Operating mode changed", "10010", "Controller"),
    ("w", "Battery low", "39521", "Hardware"),
    ("i", "Motors ON state", "10011", "Controller"),
    ("e", "Joint collision detected", "50056", "Motion"),
]


def collect_sim(client, limit: int = 20) -> List[Dict[str, Any]]:
    rng = client._rng
    n = rng.randint(4, 8)
    now = time.time()
    out = []
    pool = list(_SAMPLE)
    if client._profile == "fault":
        pool = [_SAMPLE[0]] + pool  # ensure an error shows
    for i in range(n):
        sev, msg, code, domain = pool[i % len(pool)]
        ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - i * rng.randint(300, 7200)))
        out.append({"sev": sev, "msg": msg, "code": code, "domain": domain, "ts": ts})
    return out[:limit]
