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
import re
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
_loaded = False
_STATE_KEY = "fdorg_forbidden"


def _key_id(api_key: str) -> str:
    """Schlüssel nie im Klartext ablegen — nur ein kurzer Hash als Kennung."""
    import hashlib
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


def _load_forbidden() -> None:
    """403-Sperren überleben Neustarts: sonst fragte Erika nach jedem Update
    alle gesperrten Pfade neu ab und lief direkt danach ins 429-Limit."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            saved = read_state(conn, _STATE_KEY, {}) or {}
        now = time.time()
        for k, until in saved.items():
            kid, _, path = k.partition("|")
            if float(until) > now:
                _forbidden_ids[(kid, path)] = float(until)
    except Exception:  # noqa: BLE001 — ohne DB eben nur im Speicher
        pass


def _save_forbidden() -> None:
    try:
        from app.database.db import get_connection, write_state
        now = time.time()
        with _lock:
            data = {f"{kid}|{path}": until for (kid, path), until in _forbidden_ids.items() if until > now}
        with get_connection() as conn:
            write_state(conn, _STATE_KEY, data)
    except Exception:  # noqa: BLE001
        pass


_forbidden_ids: dict[tuple[str, str], float] = {}  # (key-hash, path) → gesperrt bis (persistiert)


def _is_forbidden(api_key: str, path: str, now: float) -> bool:
    return (_forbidden.get((api_key, path), 0.0) > now
            or _forbidden_ids.get((_key_id(api_key), path), 0.0) > now)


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


_told: dict[tuple[str, str], float] = {}  # (Schlüssel, Grund) → zuletzt gemeldet


def _reason(exc: HTTPError) -> str:
    """Was der Dienst selbst als Grund nennt. Nicht jede Absage liegt am Tarif."""
    try:
        said = json.loads(exc.read().decode("utf-8", "replace")).get("message")
    except Exception:  # noqa: BLE001
        said = ""
    return " ".join(str(said or "").split())[:120]


def fetch(path: str, api_key: str, source: str, timeout: float = 8,
          background: bool = False) -> dict[str, Any] | None:
    """GET ``BASE_URL + path``; ``None`` bei Fehler, Sperre oder Pause.
    ``background=True`` drosselt (siehe Moduldoku) statt sofort zu fragen."""
    _load_forbidden()
    with _lock:
        if _is_forbidden(api_key, path, time.time()):
            return None
    if background:
        _wait_for_background_slot(api_key)
    now = time.time()
    with _lock:
        if _paused_until.get(api_key, 0.0) > now:
            return None
        if _is_forbidden(api_key, path, now):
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
                _forbidden_ids[(_key_id(api_key), path)] = now + FORBIDDEN_TTL
            _save_forbidden()
            said = _reason(exc)
            # Einmal am Tag je Grund, nicht für jede Mannschaft einzeln
            if now - _told.get((_key_id(api_key), said), 0.0) >= FORBIDDEN_TTL:
                _told[(_key_id(api_key), said)] = now
                what = (f"football-data.org sagt „{said}“" if said and not re.search(r"restricted|permission|subscription", said, re.IGNORECASE)
                        else "football-data.org gibt das im gebuchten Tarif nicht heraus")
                AuditService().log_warn(source=source, message=f"{what} (403, {path}). Ich frage gesperrte Seiten erst in 24 Stunden wieder und nehme solange OpenLigaDB.")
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


def _reset_for_tests(load_from_db: bool = False) -> None:
    global _loaded
    _loaded = not load_from_db
    with _lock:
        _forbidden.clear()
        _forbidden_ids.clear()
        _told.clear()
        _paused_until.clear()
        _recent.clear()
