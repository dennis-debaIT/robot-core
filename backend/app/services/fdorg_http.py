"""Gemeinsamer HTTP-Zugriff auf football-data.org für Liga und Turnier.

Die freie Stufe sperrt manche Wettbewerbe dauerhaft (403, z. B. BL2/BL3) und
erlaubt nur 10 Anfragen pro Minute (429). Früher wurde nach jedem Cache-Ablauf
erneut gefragt: gesperrte Pfade verbrauchten das Kontingent, BL1 bekam dann 429
und das Protokoll lief mit hunderten Warnungen am Tag voll.

Hier gilt deshalb:
- 403 → dieser Pfad wird für 24 h nicht mehr gefragt (einmal protokolliert).
- 429 → alle Anfragen pausieren bis ``Retry-After`` (sonst 60 s).
Beides gilt pro API-Schlüssel, damit ein neuer Schlüssel sofort wieder fragt.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE_URL = "https://api.football-data.org/v4"

FORBIDDEN_TTL = 24 * 3600
RATE_LIMIT_DEFAULT_S = 60
RATE_LIMIT_MAX_S = 600

_lock = threading.Lock()
_forbidden: dict[tuple[str, str], float] = {}   # (key, path) → gesperrt bis
_paused_until: dict[str, float] = {}            # key → Pause bis


def _retry_after(exc: HTTPError) -> float:
    try:
        raw = exc.headers.get("Retry-After") if exc.headers else None
        secs = float(raw) if raw else RATE_LIMIT_DEFAULT_S
    except (TypeError, ValueError):
        secs = RATE_LIMIT_DEFAULT_S
    return max(1.0, min(secs, RATE_LIMIT_MAX_S))


def fetch(path: str, api_key: str, source: str, timeout: float = 8) -> dict[str, Any] | None:
    """GET ``BASE_URL + path``; ``None`` bei Fehler, Sperre oder Pause."""
    now = time.time()
    with _lock:
        if _paused_until.get(api_key, 0.0) > now:
            return None
        if _forbidden.get((api_key, path), 0.0) > now:
            return None
    try:
        req = Request(f"{BASE_URL}{path}", headers={"X-Auth-Token": api_key})
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as exc:
        from app.audit.service import AuditService
        if exc.code == 403:
            with _lock:
                _forbidden[(api_key, path)] = now + FORBIDDEN_TTL
            AuditService().log_warn(
                source=source,
                message=f"football-data.org verweigert {path} (403, nicht im Tarif) – 24 h keine weitere Anfrage",
            )
        elif exc.code == 429:
            wait = _retry_after(exc)
            with _lock:
                first = _paused_until.get(api_key, 0.0) <= now
                _paused_until[api_key] = now + wait
            if first:
                AuditService().log_warn(
                    source=source,
                    message=f"football-data.org Anfragelimit erreicht (429) – Pause {int(wait)} s",
                )
        else:
            AuditService().log_warn(
                source=source,
                message=f"football-data.org nicht erreichbar ({path}): HTTP {exc.code}",
            )
        return None
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(
            source=source,
            message=f"football-data.org nicht erreichbar ({path}): {type(exc).__name__}: {exc}",
        )
        return None


def _reset_for_tests() -> None:
    with _lock:
        _forbidden.clear()
        _paused_until.clear()
