"""Letzter gültiger Wert für Display-Daten aus dem Internet.

Fällt die Internetverbindung aus, zeigt das Display statt „nicht verfügbar“
den zuletzt erfolgreich geladenen Stand mit Zeitstempel. Der Wert liegt in
``system_state`` und übersteht damit auch einen Neustart während des Ausfalls.

    remember("weather", data)            # nach jedem erfolgreichen Abruf
    recall("weather", max_age_s=86400)   # im Fehlerfall → data + stale/as_of
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

_PREFIX = "last_good:"
# Unveränderte Daten höchstens alle 10 Min neu schreiben (Kraftstoff wird
# minütlich abgefragt — keine unnötigen SQLite-Schreibzugriffe).
_REWRITE_SECONDS = 600

_lock = threading.Lock()
_written: dict[str, tuple[str, float]] = {}  # key -> (hash, zeitpunkt)


def remember(key: str, data: Any) -> None:
    """Speichert ``data`` als letzten gültigen Stand. Fehler werden ignoriert."""
    try:
        blob = json.dumps(data, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return
    digest = hashlib.sha256(blob.encode()).hexdigest()
    now = time.time()
    with _lock:
        prev = _written.get(key)
        if prev and prev[0] == digest and now - prev[1] < _REWRITE_SECONDS:
            return
        _written[key] = (digest, now)
    try:
        with get_connection() as conn:
            write_state(conn, _PREFIX + key, {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "data": json.loads(blob),
            })
    except Exception:
        with _lock:
            _written.pop(key, None)


def recall(key: str, max_age_s: float) -> Any | None:
    """Letzter Stand, höchstens ``max_age_s`` alt — als Dict ergänzt um
    ``stale: True`` und ``as_of`` (ISO-UTC). Sonst ``None``."""
    try:
        with get_connection() as conn:
            entry = read_state(conn, _PREFIX + key)
    except Exception:
        return None
    if not isinstance(entry, dict) or "data" not in entry:
        return None
    try:
        at = datetime.fromisoformat(entry["at"])
    except (KeyError, TypeError, ValueError):
        return None
    if (datetime.now(timezone.utc) - at).total_seconds() > max_age_s:
        return None
    data = entry["data"]
    if isinstance(data, dict):
        data = {**data, "stale": True, "as_of": entry["at"]}
    return data
