from __future__ import annotations

import hashlib
import hmac
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.api import admin_auth
from app.database.db import get_connection, read_state, write_state

router = APIRouter(prefix="/admin/pin", tags=["admin-pin"])

_STATE_KEY = "admin_pin_hash"


def _hash(pin: str) -> str:
    return hashlib.sha256(pin.strip().encode()).hexdigest()


def _get_stored_hash(conn) -> str | None:
    return read_state(conn, _STATE_KEY, None)


class PinBody(BaseModel):
    pin: str
    current_pin: str | None = None


@router.get("/status")
def pin_status(request: Request) -> dict[str, Any]:
    with get_connection() as conn:
        is_set = bool(_get_stored_hash(conn))
    # "session": mitgeschicktes X-Admin-Token ist (noch) gültig. Bewusst nicht
    # admin_auth.is_admin(): am Kiosk (Loopback) soll die Oberfläche trotzdem
    # nach der PIN fragen.
    session = admin_auth.validate_token(admin_auth.request_token(request))
    # Fernwartung (Support-Seite, über den Tunnel): keine Kunden-PIN nötig.
    remote = admin_auth.is_remote_maintenance(request)
    return {"set": is_set, "session": session or remote, "remote": remote}


def _audit(action: str, summary: str, level: str = "info") -> None:
    try:
        from app.audit.service import AuditService
        AuditService().log(action=action, target_type="admin", target_id="pin",
                           actor_type="local_admin", summary=summary, level=level)
    except Exception:
        pass


# Bremse gegen Durchprobieren: 10.000 vierstellige PINs waren ohne Limit in
# Sekunden durch. Nach 5 Fehlversuchen steigt die Sperre (30 s, 60 s, … max 15 min).
_FAIL_FREE = 5
_LOCK_BASE_S = 30
_LOCK_MAX_S = 900
_fail_count = 0
_locked_until = 0.0
_fail_lock = threading.Lock()


def _lock_remaining(now: float) -> int:
    return max(0, int(_locked_until - now + 0.999))


def _check_pin(pin: str | None, stored: str) -> dict[str, Any]:
    """PIN gegen den gespeicherten Hash prüfen — mit Fehlversuchs-Sperre.
    Gilt für /verify und für die PIN-Prüfung in /set und DELETE, damit sich
    die Sperre nicht über diese Wege umgehen lässt."""
    global _fail_count, _locked_until
    now = time.time()
    with _fail_lock:
        wait = _lock_remaining(now)
    if wait:
        return {"ok": False, "locked": True, "retry_after": wait}
    ok = hmac.compare_digest(_hash(pin or ""), stored)
    with _fail_lock:
        if ok:
            _fail_count = 0
            _locked_until = 0.0
        else:
            _fail_count += 1
            over = _fail_count - _FAIL_FREE
            if over >= 0:
                _locked_until = now + min(_LOCK_MAX_S, _LOCK_BASE_S * (2 ** over))
    if not ok:
        _audit("admin.pin.verify.fail", "Falsche PIN-Eingabe im Admin-Bereich", level="warning")
    return {"ok": ok}


@router.post("/verify")
def verify_pin(body: PinBody) -> dict[str, Any]:
    """Prüft die PIN und gibt bei Erfolg ein Sitzungs-Token aus, das die
    Oberfläche als Header X-Admin-Token mitschickt (12 h gleitend gültig)."""
    with get_connection() as conn:
        stored = _get_stored_hash(conn)
    if not stored:
        # kein PIN gesetzt → immer OK; Token trotzdem ausgeben, damit die
        # Oberfläche weiterarbeiten kann, falls gleich eine PIN gesetzt wird.
        return {"ok": True, "token": admin_auth.issue_token(), "expires_in": admin_auth.TOKEN_TTL_S}
    result = _check_pin(body.pin, stored)
    if result.get("ok"):
        result["token"] = admin_auth.issue_token()
        result["expires_in"] = admin_auth.TOKEN_TTL_S
    return result


@router.post("/logout")
def logout(request: Request) -> dict[str, Any]:
    admin_auth.revoke_token(admin_auth.request_token(request))
    return {"ok": True}


@router.post("/set")
def set_pin(body: PinBody, request: Request) -> dict[str, Any]:
    if not body.pin or len(body.pin.strip()) < 4:
        raise HTTPException(status_code=400, detail="PIN muss mindestens 4 Stellen haben")
    if not body.pin.strip().isdigit():
        raise HTTPException(status_code=400, detail="PIN darf nur Ziffern enthalten")

    with get_connection() as conn:
        stored = _get_stored_hash(conn)
    # PIN vergessen: Der Support setzt über die Fernwartung eine neue, ohne die alte zu kennen
    remote = bool(stored) and admin_auth.is_remote_maintenance(request)
    if stored and not remote:
        check = _check_pin(body.current_pin, stored)
        if check.get("locked"):
            raise HTTPException(status_code=429, detail=f"Zu viele Fehlversuche – bitte {check['retry_after']} s warten")
        if not check.get("ok"):
            raise HTTPException(status_code=403, detail="Aktuelle PIN falsch")
    with get_connection() as conn:
        write_state(conn, _STATE_KEY, _hash(body.pin))
    # Alte Sitzungen verfallen (auch solche, die ohne PIN ausgegeben wurden);
    # wer die PIN gerade gesetzt hat, bekommt direkt ein neues Token.
    admin_auth.revoke_all()
    _audit("admin.pin.set", "Admin-PIN wurde gesetzt" if not stored else "Admin-PIN wurde über die Fernwartung neu gesetzt" if remote else "Admin-PIN wurde geändert")
    return {"ok": True, "token": admin_auth.issue_token(), "expires_in": admin_auth.TOKEN_TTL_S}


@router.delete("")
def remove_pin(body: PinBody) -> dict[str, Any]:
    with get_connection() as conn:
        stored = _get_stored_hash(conn)
    if stored:
        check = _check_pin(body.pin, stored)
        if check.get("locked"):
            raise HTTPException(status_code=429, detail=f"Zu viele Fehlversuche – bitte {check['retry_after']} s warten")
        if not check.get("ok"):
            raise HTTPException(status_code=403, detail="PIN falsch")
    # Seit dem 30.12.2026 Pflicht: Ohne PIN könnte jeder im WLAN die Einstellungen ändern
    raise HTTPException(status_code=409, detail="Die Admin-PIN lässt sich ändern, aber nicht entfernen.")
