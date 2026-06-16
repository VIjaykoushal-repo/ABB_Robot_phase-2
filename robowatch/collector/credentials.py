"""Credential storage. NEVER store plaintext passwords in SQLite.

Strategy:
  1. Try the OS keyring (Windows Credential Manager / macOS Keychain / Secret
     Service). This is the preferred store called out in the spec.
  2. If no usable keyring backend exists (common inside Linux containers),
     fall back to an encrypted file using Fernet (AES-128) with a key supplied
     via ROBOWATCH_SECRET_KEY. Still never plaintext at rest.

The SQLite `robots.cred_ref` column holds only a reference (e.g. "robot:280IR1"),
never the secret.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Optional

SERVICE = "ROBOWATCH"

_lock = threading.RLock()


def _default_cred_dir() -> str:
    # Keep the encrypted store next to the SQLite DB so the collector and the
    # web app (separate containers) share the same file via the /data volume.
    db = os.environ.get("ROBOWATCH_DB")
    if db:
        return os.path.dirname(os.path.abspath(db))
    return os.path.dirname(__file__)


_fallback_path = os.environ.get(
    "ROBOWATCH_CRED_FILE",
    os.path.join(_default_cred_dir(), ".credentials.enc"),
)

# ─── keyring detection ──────────────────────────────────────────────────────
_keyring = None
_keyring_ok = False
try:  # pragma: no cover - environment dependent
    import keyring
    from keyring.errors import NoKeyringError

    try:
        backend = keyring.get_keyring()
        # The "fail" backend raises on use; treat chainer with no real backend as unusable.
        if backend and "fail" not in backend.__class__.__module__.lower():
            _keyring = keyring
            _keyring_ok = True
    except Exception:
        _keyring_ok = False
except Exception:
    _keyring_ok = False


# ─── Fernet fallback ────────────────────────────────────────────────────────
def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get("ROBOWATCH_SECRET_KEY")
    if not key:
        # Derive a stable dev key file so the system still works out of the box.
        keyfile = os.path.join(os.path.dirname(_fallback_path), ".secret.key")
        if os.path.exists(keyfile):
            key = open(keyfile).read().strip()
        else:
            key = Fernet.generate_key().decode()
            os.makedirs(os.path.dirname(os.path.abspath(keyfile)), exist_ok=True)
            with open(keyfile, "w") as f:
                f.write(key)
            try:
                os.chmod(keyfile, 0o600)
            except Exception:
                pass
    return Fernet(key.encode() if isinstance(key, str) else key)


def _load_fallback() -> dict:
    if not os.path.exists(_fallback_path):
        return {}
    try:
        token = open(_fallback_path, "rb").read()
        if not token:
            return {}
        return json.loads(_fernet().decrypt(token).decode())
    except Exception:
        return {}


def _save_fallback(data: dict) -> None:
    token = _fernet().encrypt(json.dumps(data).encode())
    os.makedirs(os.path.dirname(os.path.abspath(_fallback_path)), exist_ok=True)
    with open(_fallback_path, "wb") as f:
        f.write(token)
    try:
        os.chmod(_fallback_path, 0o600)
    except Exception:
        pass


# ─── public API ─────────────────────────────────────────────────────────────
def set_password(cred_ref: str, password: str) -> None:
    with _lock:
        if _keyring_ok:
            try:
                _keyring.set_password(SERVICE, cred_ref, password)
                return
            except Exception:
                pass
        data = _load_fallback()
        data[cred_ref] = password
        _save_fallback(data)


def get_password(cred_ref: str) -> Optional[str]:
    with _lock:
        if _keyring_ok:
            try:
                pw = _keyring.get_password(SERVICE, cred_ref)
                if pw is not None:
                    return pw
            except Exception:
                pass
        return _load_fallback().get(cred_ref)


def delete_password(cred_ref: str) -> None:
    with _lock:
        if _keyring_ok:
            try:
                _keyring.delete_password(SERVICE, cred_ref)
            except Exception:
                pass
        data = _load_fallback()
        if cred_ref in data:
            del data[cred_ref]
            _save_fallback(data)


def backend_name() -> str:
    return "os-keyring" if _keyring_ok else "encrypted-file (Fernet)"
