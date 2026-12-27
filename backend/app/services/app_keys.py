"""Geräteschlüssel für die Companion-App im Heimnetz.

Unterwegs prüft der Sync-Server die Anmeldung. Im WLAN spricht die App direkt
mit Erika — bisher ohne Nachweis. Jetzt holt sich die App einmal über den
(angemeldeten) Cloud-Weg einen Schlüssel: Sie erzeugt ihn selbst und schickt
nur dessen SHA-256 an Erika (``register``), der Sync-Server sieht das Geheimnis
also nie. Erika bindet den Schlüssel an die Person des App-Kontos.

Im WLAN schickt die App ihn als ``X-Erika-Key`` mit. Die Middleware
(``AppKeyMiddleware``):
* gültiger Schlüssel → Person aus dem Schlüssel (``bound_person``)
* unbekannter/gesperrter Schlüssel → 401
* kein Schlüssel auf ``/app/…`` → Modus ``log``: durchlassen und merken;
  Modus ``enforce``: 401. Von der Erika selbst (Loopback) immer erlaubt.

Das Display (eigenes Gerät im WLAN) nutzt ``/app/…`` nicht; gemeinsame
Adressen (Benachrichtigungen, Fahrzeuge …) bleiben wie sie sind.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

STATE_KEY = "app_device_keys"
MODE_KEY = "app_lan_auth"
MODES = ("log", "enforce")
HEADER = b"x-erika-key"
GUARDED_PREFIX = "/app/"
KEY_PATHS = ("/chat/stream", "/chat")      # Person aus dem Schlüssel, aber ohne Pflicht (Display)
SEEN_EVERY_S = 600
UNKEYED_KEEP_S = 7 * 86400
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")

_person: ContextVar[str | None] = ContextVar("app_key_person", default=None)
_keyed: ContextVar[bool] = ContextVar("app_key_present", default=False)
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "data": None}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> dict[str, Any]:
    if _cache["data"] is not None and time.monotonic() - _cache["at"] < 30:
        return _cache["data"]
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        data = read_state(conn, STATE_KEY, {}) or {}
    data.setdefault("items", [])
    data.setdefault("next_id", 1)
    data.setdefault("unkeyed", {})
    _cache.update(at=time.monotonic(), data=data)
    return data


def _save(data: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, STATE_KEY, data)
    _cache.update(at=time.monotonic(), data=data)


def hash_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def register(key_hash: str, person: str | None, label: str = "") -> dict[str, Any]:
    key_hash = str(key_hash or "").strip().lower()
    if not _HASH_RE.match(key_hash):
        raise ValueError("Schlüssel ungültig")
    label = " ".join(str(label or "").split())[:60] or "Handy"
    with _lock:
        data = _load()
        for it in data["items"]:
            if it["hash"] == key_hash:
                if it.get("revoked_at"):
                    raise ValueError("Dieses Gerät ist gesperrt")
                return {"id": it["id"], "person": it.get("person")}
        item = {"id": data["next_id"], "hash": key_hash, "person": person, "label": label,
                "created_at": _now(), "last_seen": None, "revoked_at": None}
        data["next_id"] += 1
        # Dasselbe Handy (Person + Gerätename) koppelt neu → alten Schlüssel ersetzen,
        # statt das Gerät mehrfach aufzulisten. Gesperrte Einträge bleiben stehen.
        data["items"] = [i for i in data["items"]
                         if i.get("revoked_at") or not (i.get("person") == person and i.get("label") == label)]
        data["items"].append(item)
        _save(data)
    _audit("info", f"App-Gerät gekoppelt: {label} ({person or 'ohne Person'})")
    return {"id": item["id"], "person": person}


def lan_info() -> dict[str, Any] | None:
    """Adresse und Zertifikats-Fingerabdruck dieser Erika — damit sich die App, über
    den angemeldeten Cloud-Weg bestätigt, im WLAN selbst verbinden kann."""
    import ssl
    from pathlib import Path
    try:
        ip = Path("/host-ip.txt").read_text().strip().split()[0]
        der = ssl.PEM_cert_to_DER_cert(Path("/ssl/cert.pem").read_text())
    except (OSError, IndexError, ValueError):
        return None
    fp = ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())
    return {"address": f"{ip}:8000", "cert_sha256": fp}


def verify(token: str) -> dict[str, Any] | None:
    h = hash_key(token)
    data = _load()
    it = next((i for i in data["items"] if i["hash"] == h), None)
    if not it or it.get("revoked_at"):
        return None
    last = it.get("last_seen")
    try:
        stale = not last or (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() > SEEN_EVERY_S
    except ValueError:
        stale = True
    if stale:
        with _lock:
            it["last_seen"] = _now()
            _save(data)
    return it


def list_devices() -> list[dict[str, Any]]:
    return [{k: v for k, v in i.items() if k != "hash"} for i in _load()["items"]]


def revoke(device_id: int) -> bool:
    with _lock:
        data = _load()
        for it in data["items"]:
            if it["id"] == device_id and not it.get("revoked_at"):
                it["revoked_at"] = _now()
                _save(data)
                _audit("info", f"App-Gerät gesperrt: {it.get('label')} ({it.get('person') or '-'})")
                return True
    return False


def unkeyed_clients() -> dict[str, str]:
    cutoff = time.time() - UNKEYED_KEEP_S
    return {ip: at for ip, at in (_load().get("unkeyed") or {}).items()
            if datetime.fromisoformat(at).timestamp() > cutoff}


def _note_unkeyed(ip: str, path: str) -> None:
    data = _load()
    seen = data.setdefault("unkeyed", {})
    last = seen.get(ip)
    try:
        fresh = last and time.time() - datetime.fromisoformat(last).timestamp() < 3600
    except ValueError:
        fresh = False
    if fresh:
        return
    with _lock:
        seen[ip] = _now()
        cutoff = time.time() - UNKEYED_KEEP_S
        data["unkeyed"] = {k: v for k, v in seen.items() if datetime.fromisoformat(v).timestamp() > cutoff}
        _save(data)
    _audit("warn", f"App ohne Geräteschlüssel aus {ip}: {path} (ältere App-Version?)")


def mode() -> str:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        m = (read_state(conn, MODE_KEY, {}) or {}).get("mode")
    return m if m in MODES else "log"


def set_mode(value: str) -> str:
    if value not in MODES:
        raise ValueError("Modus ungültig")
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, MODE_KEY, {"mode": value, "changed_at": _now()})
    _audit("info", f"Heimnetz-Anmeldung der App: Modus {value}")
    return value


def bound_person(fallback: str | None) -> str | None:
    """Person aus dem Geräteschlüssel — sonst (alte App, Display) die übergebene."""
    if _keyed.get():
        return _person.get() or fallback
    return fallback


def verified_person() -> str | None:
    """Nur die Person aus dem Geräteschlüssel, nie ein mitgeschickter Name (für Einstellungen)."""
    return _person.get() if _keyed.get() else None


def _seen(rec: dict[str, Any], client: str) -> None:
    try:
        from app.modules.presence import service as presence
        presence.contact(rec, client)
    except Exception:  # noqa: BLE001 — die Anwesenheit darf die App nie aufhalten
        pass


@contextmanager
def signed_in(person: str | None):
    """Gespräch über den Sync-Server: Dort hat das Konto die Person schon nachgewiesen."""
    t1, t2 = _keyed.set(bool(person)), _person.set(person)
    try:
        yield
    finally:
        _keyed.reset(t1)
        _person.reset(t2)


def _audit(level: str, msg: str) -> None:
    try:
        from app.audit.service import AuditService
        a = AuditService()
        (a.log_warn if level == "warn" else a.log_info)(source="app_keys", message=msg)
    except Exception:  # noqa: BLE001
        pass


class AppKeyMiddleware:
    """Reines ASGI (kein BaseHTTPMiddleware), damit Streams unverändert durchlaufen."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        path = scope.get("path") or ""
        guarded = path.startswith(GUARDED_PREFIX)
        if scope.get("type") != "http" or not (guarded or path in KEY_PATHS):
            await self.app(scope, receive, send)
            return
        token = next((v.decode("latin-1") for k, v in scope.get("headers") or [] if k == HEADER), "")
        client = (scope.get("client") or ("", 0))[0] or ""
        local = client in ("127.0.0.1", "::1", "localhost")
        if token:
            import asyncio
            rec = await asyncio.to_thread(verify, token)
            if rec is None:
                await _reject(send, "Dieses Handy ist an Erika nicht (mehr) freigegeben.")
                return
            await asyncio.to_thread(_seen, rec, client)
            t1, t2 = _keyed.set(True), _person.set(rec.get("person"))
            try:
                await self.app(scope, receive, send)
            finally:
                _keyed.reset(t1)
                _person.reset(t2)
            return
        if guarded and not local:
            import asyncio
            if await asyncio.to_thread(mode) == "enforce":
                await _reject(send, "Bitte die Erika-App aktualisieren — im Heimnetz ist jetzt eine Anmeldung nötig.")
                return
            await asyncio.to_thread(_note_unkeyed, client, path)
        await self.app(scope, receive, send)


async def _reject(send: Any, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send({"type": "http.response.start", "status": 401,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
