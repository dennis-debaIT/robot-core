"""Wer oder was hat geschaltet? Merkt sich 14 Tage lang jeden Schaltbefehl, den Erika an Home Assistant schickt.

Nur Zeitpunkt, Gerät und Anlass (Gewohnheit, Auftrag, Display, App, Gespräch), nie den Wortlaut eines Gesprächs."""
from __future__ import annotations

import sys
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

KEEP_DAYS = 14
DOMAINS = {"light", "switch", "vacuum", "lawn_mower", "cover", "climate", "scene", "dreame_vacuum"}
SPEAKER_S = 120
_cause: ContextVar[tuple[str, str, str] | None] = ContextVar("switch_cause", default=None)
_speaker: dict[str, Any] = {"at": -1e9, "name": ""}
_lock = threading.Lock()
_state = {"cleaned": 0.0}

# Dateien im Aufrufweg, von innen nach außen gelesen: die erste bekannte zählt
_FILES = (("/plus/habits.py", "habit"), ("/plus/holiday.py", "holiday"), ("/modules/watches/", "watch"), ("/modules/lights/router.py", "display"), ("/modules/robots/router.py", "display"),
          ("/services/sync_service.py", "app"), ("/services/app_info.py", "app"), ("/modules/sync/", "app"), ("/app/skills/", "chat"), ("/plus/wishes.py", "chat"), ("/integrations/robot_core.py", "chat"),
          ("/app/main.py", "plan"))


@contextmanager
def because(kind: str, detail: str = "", who: str = "") -> Iterator[None]:
    """Alles, was in diesem Block geschaltet wird, hat diesen Anlass."""
    token = _cause.set((kind, who, detail))
    try:
        yield
    finally:
        _cause.reset(token)


def speaking(person: str | None) -> None:
    """Wer gerade mit Erika spricht. Was daraufhin geschaltet wird, geht auf dessen Wunsch zurück."""
    _speaker.update(at=time.monotonic(), name=str(person or ""))


def _who() -> str:
    from app.services.app_keys import verified_person
    try:
        return str(verified_person() or "")
    except Exception:  # noqa: BLE001
        return ""


def _origin() -> tuple[str, str, str]:
    given = _cause.get()
    if given:
        return given
    frame = sys._getframe(2)
    while frame is not None:
        path = frame.f_code.co_filename.replace("\\", "/")
        kind = next((k for part, k in _FILES if part in path), "")
        if kind == "chat":
            fresh = time.monotonic() - _speaker["at"] <= SPEAKER_S
            return kind, _speaker["name"] if fresh else "", ""
        if kind == "display":
            who = _who()
            return ("app", who, "") if who else (kind, "", "")
        if kind:
            return kind, _who() if kind == "app" else "", ""
        frame = frame.f_back
    return "erika", "", ""


def _table(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS switch_log (id INTEGER PRIMARY KEY, at TEXT NOT NULL, entity TEXT NOT NULL, service TEXT NOT NULL, kind TEXT NOT NULL, who TEXT NOT NULL, detail TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS switch_log_at ON switch_log (at)")


def record(domain: str, service: str, data: dict[str, Any]) -> None:
    """Vor dem Absenden aufrufen. Schlägt das Merken fehl, wird trotzdem geschaltet."""
    if domain not in DOMAINS:
        return
    try:
        target = (data or {}).get("entity_id")
        ids = [str(x) for x in (target if isinstance(target, (list, tuple)) else [target]) if x]
        if not ids:
            return
        kind, who, detail = _origin()
        now = datetime.now(timezone.utc)
        from app.database.db import get_connection
        with _lock, get_connection() as conn:
            _table(conn)
            conn.executemany("INSERT INTO switch_log(at, entity, service, kind, who, detail) VALUES (?,?,?,?,?,?)",
                             [(now.isoformat(), e, service, kind, who[:60], detail[:200]) for e in ids])
            if time.monotonic() - _state["cleaned"] > 6 * 3600 or not _state["cleaned"]:
                conn.execute("DELETE FROM switch_log WHERE at < ?", ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
                _state["cleaned"] = time.monotonic()
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="switch_log", message=f"Schaltvorgang nicht gemerkt: {type(exc).__name__}: {exc}")


def rows(entities: set[str], start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Eigene Befehle an diese Geräte, ältester zuerst."""
    if not entities:
        return []
    from app.database.db import get_connection
    with get_connection() as conn:
        _table(conn)
        found = conn.execute(f"SELECT at, entity, service, kind, who, detail FROM switch_log WHERE at >= ? AND at <= ? AND entity IN ({','.join('?' * len(entities))}) ORDER BY at, id",
                             (start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat(), *sorted(entities))).fetchall()
    return [{**dict(r), "at": datetime.fromisoformat(r["at"])} for r in found]
