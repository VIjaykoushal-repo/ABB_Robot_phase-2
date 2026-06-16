"""ABB Robot Web Services (RWS) client for IRC5 / RobotWare 6.x.

Design rules (spec §4):
  * One requests.Session per robot, HTTP Digest auth, reused (keeps the RWS
    session cookie — do not re-auth every call).
  * Short timeout (~3s). Any connection error / timeout -> caller marks robot
    offline; never crash.
  * Version-sensitive endpoint spellings are isolated in ENDPOINTS so a future
    RW7/OmniCore controller is a config change, not a code change.
  * Read-only for all telemetry. The ONLY state-changing call is the explicit,
    user-initiated backup trigger (handled in backup.py).

Parsing: RWS returns XHTML; we parse the DOM with BeautifulSoup (lxml), never
regex.

Simulation: when ROBOWATCH_SIMULATE=true the client returns synthetic but
realistic data so the whole stack is demonstrable without hardware.
"""
from __future__ import annotations

import os
import random
import time
from typing import Any, Dict, List, Optional

import requests
from requests.auth import HTTPDigestAuth

try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None

SIMULATE = os.environ.get("ROBOWATCH_SIMULATE", "false").lower() in ("1", "true", "yes")

# ─── Version-isolated endpoint spellings ────────────────────────────────────
# RW6 (IRC5): unhyphenated (e.g. "ctrlstate").  RW7/OmniCore differs
# (e.g. "ctrl-state") — swap this table per controller family.
ENDPOINTS = {
    "rw6": {
        "system": "/rw/system",
        "opmode": "/rw/panel/opmode",
        "ctrlstate": "/rw/panel/ctrlstate",
        "elog": "/rw/elog",
        "elog_domain": "/rw/elog/{domain}",
        "io_signals": "/rw/iosystem/signals",
        # backup trigger endpoint is version-specific — confirm with curl on a
        # real controller before relying on it (spec §5).
        "backup": "/rw/cfg/backup",
    },
    "rw7": {
        "system": "/rw/system",
        "opmode": "/rw/panel/opmode",
        "ctrlstate": "/rw/panel/ctrl-state",
        "elog": "/rw/elog",
        "elog_domain": "/rw/elog/{domain}",
        "io_signals": "/rw/iosystem/signals",
        "backup": "/rw/cfg/backup",
    },
}


class RWSError(Exception):
    pass


class RWSClient:
    def __init__(self, ip: str, user_id: str, password: str, scheme: str = "http",
                 timeout: float = 3.0, version: str = "rw6"):
        self.ip = ip
        self.user_id = user_id
        self.scheme = scheme
        self.timeout = timeout
        self.version = version
        self.ep = ENDPOINTS.get(version, ENDPOINTS["rw6"])
        self.base = f"{scheme}://{ip}"
        self.session = requests.Session()
        self.session.auth = HTTPDigestAuth(user_id, password)
        self.session.headers.update({"Accept": "application/xhtml+xml"})

    # ── low level ──────────────────────────────────────────────────────────
    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> "BeautifulSoup":
        url = self.base + path
        r = self.session.get(url, params=params, timeout=self.timeout)
        r.raise_for_status()
        return self._soup(r.text)

    def post(self, path: str, data: Optional[Dict[str, Any]] = None) -> requests.Response:
        url = self.base + path
        r = self.session.post(url, data=data, timeout=self.timeout)
        r.raise_for_status()
        return r

    @staticmethod
    def _soup(text: str) -> "BeautifulSoup":
        if BeautifulSoup is None:
            raise RWSError("beautifulsoup4/lxml not installed")
        return BeautifulSoup(text, "lxml")

    # ── parse helpers: RWS uses <li class="..."><span class="field">value ──
    @staticmethod
    def li_fields(soup: "BeautifulSoup", li_class: Optional[str] = None) -> List[Dict[str, str]]:
        """Return a list of dicts, one per <li>, mapping span class -> text."""
        out: List[Dict[str, str]] = []
        lis = soup.find_all("li", class_=li_class) if li_class else soup.find_all("li")
        for li in lis:
            rec: Dict[str, str] = {}
            title = li.get("title")
            if title:
                rec["_title"] = title
            for span in li.find_all("span"):
                cls = " ".join(span.get("class", []))
                if cls:
                    rec[cls] = span.get_text(strip=True)
            if rec:
                out.append(rec)
        return out

    @staticmethod
    def first_value(soup: "BeautifulSoup", span_class: str) -> Optional[str]:
        span = soup.find("span", class_=span_class)
        return span.get_text(strip=True) if span else None

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass


# ─── Simulation client (no hardware) ────────────────────────────────────────
class SimulatedRWS:
    """Stand-in producing realistic data; deterministic-ish per tag/ip."""

    def __init__(self, ip: str, user_id: str, password: str, scheme: str = "http", **_):
        self.ip = ip
        self.user_id = user_id
        self.scheme = scheme
        self.version = "rw6"
        self.ep = ENDPOINTS["rw6"]
        seed = sum(ord(c) for c in ip)
        self._rng = random.Random(seed)
        self._t0 = time.time()
        # most robots auto; one occasionally faults / goes manual
        roll = self._rng.random()
        self._profile = "auto" if roll < 0.7 else ("manual" if roll < 0.85 else "fault")
        # one IP is "unreachable" to demonstrate offline handling
        self._reachable = not ip.endswith(".117")

    def get(self, *_a, **_k):
        raise NotImplementedError  # sim uses high-level methods only

    def close(self):
        pass
