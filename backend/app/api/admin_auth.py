"""Admin-Authentifizierung der HTTP-API.

Bisher schützte die Admin-PIN nur die Oberfläche — jedes Gerät im LAN konnte
Konfiguration (inkl. HA-Token, MQTT-Passwort) lesen, Backups herunterladen,
neu starten usw. Jetzt:

* ``POST /admin/pin/verify`` gibt bei richtiger PIN ein Sitzungs-Token aus
  (zufällig, nur im Speicher, 12 h gleitend gültig).
* Geschützte Routen hängen ``Depends(require_admin)`` an. Das Token kommt als
  Header ``X-Admin-Token``; nur für Download-Links (``require_admin_download``)
  zusätzlich als ``?admin_token=``.
* Ohne Token erlaubt: Aufrufe von Loopback (Host-Skripte, Container selbst,
  Kiosk-Browser auf dem Gerät) und Geräte ohne gesetzte PIN (Ersteinrichtung).
* Geheimnisse in Konfig-Antworten werden immer maskiert (``mask_secrets``);
  kommt der Platzhalter bei PATCH/POST zurück, bleibt der gespeicherte Wert
  (``strip_masked``).
"""
from __future__ import annotations

import ipaddress
import re
import secrets
import threading
import time
from typing import Any

from fastapi import HTTPException, Request

TOKEN_HEADER = "X-Admin-Token"
TOKEN_QUERY = "admin_token"
TOKEN_TTL_S = 12 * 3600          # gleitend: jede Nutzung verlängert
_MAX_TOKENS = 64                 # älteste fliegen raus, falls jemand Tokens sammelt

_tokens: dict[str, float] = {}   # token → Ablaufzeitpunkt (time.time())
_lock = threading.Lock()


# ── Token-Verwaltung ──────────────────────────────────────────────────────────

def issue_token() -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        _purge(now)
        if len(_tokens) >= _MAX_TOKENS:
            oldest = min(_tokens, key=_tokens.get)
            _tokens.pop(oldest, None)
        _tokens[token] = now + TOKEN_TTL_S
    return token


def validate_token(token: str | None) -> bool:
    if not token:
        return False
    now = time.time()
    with _lock:
        # Vergleich über alle Tokens in konstanter Zeit je Eintrag
        match = None
        for known in _tokens:
            if secrets.compare_digest(known, token):
                match = known
        if match is None:
            return False
        if _tokens[match] <= now:
            _tokens.pop(match, None)
            return False
        _tokens[match] = now + TOKEN_TTL_S
        return True


def revoke_token(token: str | None) -> None:
    if not token:
        return
    with _lock:
        _tokens.pop(token, None)


def revoke_all() -> None:
    with _lock:
        _tokens.clear()


def _purge(now: float) -> None:
    for t in [t for t, exp in _tokens.items() if exp <= now]:
        _tokens.pop(t, None)


# ── Regeln ────────────────────────────────────────────────────────────────────

def is_loopback(request: Request) -> bool:
    client = request.client
    host = (client.host if client else "") or ""
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


REMOTE_HEADER = "X-Erika-Remote"


def is_remote_maintenance(request: Request) -> bool:
    """Anfrage kommt über den Fernwartungs-Tunnel (Support-Seite).

    Tunnel und Kiosk-Bildschirm kommen beide von 127.0.0.1. Unterschieden wird
    über den Nachweis des Servers (Hash des Gerätegeheimnisses), den der
    Bildschirm nicht kennt. Nur dann entfällt die PIN-Abfrage der Oberfläche;
    am Bildschirm bleibt sie Pflicht.
    """
    given = request.headers.get(REMOTE_HEADER, "")
    if not given or not is_loopback(request):
        return False
    try:
        import hmac
        from app.modules.remote import agent
        if not agent._enabled():
            return False
        proof = agent.remote_proof()
    except Exception:
        return False
    return bool(proof) and hmac.compare_digest(given, proof)


def pin_configured() -> bool:
    try:
        from app.database import db as _db
        with _db.get_connection() as conn:
            return bool(_db.read_state(conn, "admin_pin_hash", None))
    except Exception:
        # DB nicht lesbar → lieber schützen als offen lassen
        return True


def setup_completed() -> bool:
    try:
        from app.database import db as _db
        with _db.get_connection() as conn:
            state = _db.read_state(conn, "setup_state", {}) or {}
        return bool(state.get("completed"))
    except Exception:
        return True


def request_token(request: Request, allow_query: bool = False) -> str | None:
    token = request.headers.get(TOKEN_HEADER)
    if not token and allow_query:
        token = request.query_params.get(TOKEN_QUERY)
    return token or None


def is_admin(request: Request, allow_query: bool = False) -> bool:
    """True, wenn die Anfrage Admin-Rechte hat (ohne Exception)."""
    if is_loopback(request):
        return True
    if not pin_configured():
        return True
    return validate_token(request_token(request, allow_query))


PIN_HEADER = "X-Admin-Pin"         # nur daran erkennt die Oberfläche, dass wirklich die PIN fehlt


def _deny() -> None:
    raise HTTPException(status_code=401, detail="Admin-PIN erforderlich", headers={PIN_HEADER: "required"})


def require_admin(request: Request) -> None:
    """FastAPI-Dependency: Admin-Token (Header) oder Loopback oder keine PIN."""
    if not is_admin(request):
        _deny()


def require_admin_download(request: Request) -> None:
    """Wie require_admin, akzeptiert das Token zusätzlich als ?admin_token=
    (für <a href>-Downloads, die keinen Header setzen können)."""
    if not is_admin(request, allow_query=True):
        _deny()


def require_admin_or_setup_pending(request: Request) -> None:
    """Einrichtungs-Assistent: solange die Ersteinrichtung nicht abgeschlossen
    ist, offen (nach einem Backup-Restore im Assistenten ist evtl. schon eine
    PIN gesetzt), danach wie require_admin."""
    if not setup_completed():
        return
    require_admin(request)


# ── Geheimnisse maskieren ─────────────────────────────────────────────────────

MASK_PREFIX = "••••"
_SECRET_KEY_RE = re.compile(
    r"(^|_)(token|password|passwd|pass|secret|api_?key|apikey)$", re.IGNORECASE
)


def is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY_RE.search(str(key)))


def mask_value(value: str) -> str:
    value = str(value)
    if not value:
        return ""
    # Nur bei langen Werten (Tokens/Keys) die letzten 4 Zeichen zeigen —
    # bei kurzen Passwörtern würde das zu viel verraten.
    if len(value) >= 16:
        return MASK_PREFIX + value[-4:]
    return MASK_PREFIX + "••••"


def is_masked(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(MASK_PREFIX)


def mask_secrets(data: Any) -> Any:
    """Kopie von data, in der alle String-Werte unter Geheimnis-Schlüsseln
    maskiert sind (rekursiv durch dicts und Listen)."""
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for k, v in data.items():
            if isinstance(v, str) and is_secret_key(k):
                out[k] = mask_value(v)
            else:
                out[k] = mask_secrets(v)
        return out
    if isinstance(data, list):
        return [mask_secrets(v) for v in data]
    return data


def strip_masked(patch: Any) -> Any:
    """Kopie von patch ohne Einträge, deren Wert ein Masken-Platzhalter ist —
    beim anschließenden Merge bleibt so der gespeicherte Wert erhalten."""
    if isinstance(patch, dict):
        return {k: strip_masked(v) for k, v in patch.items() if not is_masked(v)}
    if isinstance(patch, list):
        return [strip_masked(v) for v in patch]
    return patch


def restore_masked(incoming: Any, stored: Any) -> Any:
    """Wie strip_masked, ersetzt Platzhalter aber durch den gespeicherten Wert
    an derselben Stelle (für Aufrufe, die ein vollständiges Objekt brauchen,
    z.B. den HA-Verbindungstest)."""
    if isinstance(incoming, dict):
        base = stored if isinstance(stored, dict) else {}
        return {k: (base.get(k, "") if is_masked(v) else restore_masked(v, base.get(k)))
                for k, v in incoming.items()}
    if isinstance(incoming, list):
        base_list = stored if isinstance(stored, list) else []
        return [restore_masked(v, base_list[i] if i < len(base_list) else None)
                for i, v in enumerate(incoming)]
    return incoming


def resolve_masked(incoming: Any, *candidates: Any) -> Any:
    """Für einzelne Geheimnis-Felder: ist incoming ein Platzhalter, den
    gespeicherten Kandidaten zurückgeben, dessen Maske passt (z.B. teilen sich
    Liga und Turnier einen API-Key). None = Feld nicht ändern."""
    if not is_masked(incoming):
        return incoming
    for cand in candidates:
        if isinstance(cand, str) and cand and mask_value(cand) == incoming:
            return cand
    return None
