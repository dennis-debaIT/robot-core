"""Gemeinsamer HTTP-Zugriff auf football-data.org für Liga und Turnier.

Die freie Stufe sperrt manche Wettbewerbe dauerhaft (403, z. B. BL2/BL3) und
erlaubt nur 10 Anfragen pro Minute (429). Früher wurde nach jedem Cache-Ablauf
erneut gefragt: gesperrte Pfade verbrauchten das Kontingent, BL1 bekam dann 429
und das Protokoll lief mit hunderten Warnungen am Tag voll.

Hier gilt deshalb:
- 403 → dieser Pfad wird für 24 h nicht mehr gefragt (einmal protokolliert).
- 429 → alle Anfragen pausieren bis ``Retry-After`` (sonst 60 s).
Beides gilt pro API-Schlüssel, damit ein neuer Schlüssel sofort wieder fragt.
- Hintergrundarbeit (Kader-Vorladen nach jedem Neustart) darf höchstens
  ``BACKGROUND_PER_MIN`` Anfragen pro Minute stellen und wartet sonst. Vorher
  feuerte sie Dutzende Anfragen am Stück, löste 429 aus und sperrte damit
  auch die Live-Spielstände (Dez. 2026: über 100 Sperren am Tag).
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
BACKGROUND_PER_MIN = 5

_lock = threading.Lock()
_forbidden: dict[tuple[str, str], float] = {}   # (key, path) → gesperrt bis
_paused_until: dict[str, float] = {}            # key → Pause bis
_recent: dict[str, list[float]] = {}            # key → Zeitpunkte der letzten Anfragen


def _retry_after(exc: HTTPError) -> float:
    try:
        raw = exc.headers.get("Retry-After") if exc.headers else None
        secs = float(raw) if raw else RATE_LIMIT_DEFAULT_S
    except (TypeError, ValueError):
        secs = RATE_LIMIT_DEFAULT_S
    return max(1.0, min(secs, RATE_LIMIT_MAX_S))


def _wait_for_background_slot(api_key: str) -> None:
    """Blockiert, bis in der letzten Minute weniger als BACKGROUND_PER_MIN
    Anfragen (egal welcher Art) mit diesem Schlüssel liefen."""
    while True:
        with _lock:
            now = time.time()
            recent = [t for t in _recent.get(api_key, []) if now - t < 60]
            _recent[api_key] = recent
            if len(recent) < BACKGROUND_PER_MIN:
                return
            wait = 60 - (now - recent[0]) + 0.5
        time.sleep(max(0.5, wait))


def fetch(path: str, api_key: str, source: str, timeout: float = 8,
          background: bool = False) -> dict[str, Any] | None:
    """GET ``BASE_URL + path``; ``None`` bei Fehler, Sperre oder Pause.
    ``background=True`` drosselt (siehe Moduldoku) statt sofort zu fragen."""
    with _lock:
        if _forbidden.get((api_key, path), 0.0) > time.time():
            return None
    if background:
        _wait_for_background_slot(api_key)
    now = time.time()
    with _lock:
        if _paused_until.get(api_key, 0.0) > now:
            return None
        if _forbidden.get((api_key, path), 0.0) > now:
            return None
        _recent.setdefault(api_key, []).append(now)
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
        _recent.clear()
