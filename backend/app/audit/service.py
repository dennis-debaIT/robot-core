from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.database.db import get_connection


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Drosselung gleichartiger Warnungen/Fehler ─────────────────────────────
# Bei einem Internet-Ausfall schrieben die Sekundentakt-Loops jede einzelne
# Fehlermeldung ins Protokoll (erika: >10 Mio. Einträge, 2,5 GB). Gleiche
# Meldungen werden jetzt nur einmal pro Zeitfenster geschrieben; die nächste
# Meldung danach nennt die Zahl der unterdrückten Wiederholungen.
REPEAT_WINDOW_SECONDS = 600
_MAX_TRACKED = 2000
_repeat_lock = threading.Lock()
_repeats: dict[tuple[str, str, str], list[float | int]] = {}  # key -> [erstes_mal, unterdrückt]
_NOISE = re.compile(r"\?[^\s]*|\d+")


def _repeat_key(level: str, source: str, message: str) -> tuple[str, str, str]:
    """Meldungen, die sich nur in Zahlen/Query-Strings unterscheiden, gelten als gleich."""
    return (level, source, _NOISE.sub("#", message)[:200])


def _throttle(level: str, source: str, message: str) -> tuple[bool, int, float]:
    """(schreiben?, unterdrückte Wiederholungen seit, Beginn des Fensters)."""
    key = _repeat_key(level, source, message)
    now = time.monotonic()
    with _repeat_lock:
        entry = _repeats.get(key)
        if entry is not None and now - entry[0] < REPEAT_WINDOW_SECONDS:
            entry[1] += 1
            return False, 0, entry[0]
        suppressed = int(entry[1]) if entry else 0
        if len(_repeats) >= _MAX_TRACKED:
            for k in [k for k, v in _repeats.items() if now - v[0] >= REPEAT_WINDOW_SECONDS]:
                del _repeats[k]
            if len(_repeats) >= _MAX_TRACKED:
                _repeats.clear()
        _repeats[key] = [now, 0]
        return True, suppressed, now


def reset_throttle() -> None:
    with _repeat_lock:
        _repeats.clear()


_console = logging.getLogger("erika.audit")


def _to_console(level: int, source: str, message: str) -> None:
    """Warnungen/Fehler zusätzlich an das Python-Logging (→ stdout, siehe
    main._configure_logging), damit sie in ``docker logs`` stehen. Nach der
    Drosselung aufgerufen — Wiederholungen fluten die Konsole also nicht."""
    try:
        _console.log(level, "%s: %s", source, message)
    except Exception:  # noqa: BLE001
        pass


def _with_repeat_note(message: str, suppressed: int) -> str:
    if suppressed <= 0:
        return message

    note = f" (+{suppressed}× gleiche Meldung seit dem letzten Eintrag nicht einzeln protokolliert)"
    return message[: 300 - len(note)] + note  # summary ist auf 300 Zeichen begrenzt


class AuditService:
    def log(
        self,
        *,
        action: str,
        target_type: str,
        target_id: str | None = None,
        actor_type: str = "local_admin",
        actor_id: str | None = "local_console",
        summary: str,
        details: dict[str, Any] | None = None,
        level: str = "info",
    ) -> dict[str, Any]:
        payload = json.dumps(details or {}, ensure_ascii=False)
        with get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO audit_log(
                    action, level, target_type, target_id, actor_type, actor_id, summary, details, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (action, level, target_type, target_id, actor_type, actor_id, summary, payload, now_iso()),
            )
            row = conn.execute("SELECT * FROM audit_log WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return self._row_to_dict(row) if row else {}

    def log_info(self, *, source: str, message: str, details: dict[str, Any] | None = None) -> None:
        try:
            self.log(
                action=source,
                target_type="system",
                target_id=source,
                actor_type="system",
                actor_id="background",
                summary=message[:300],
                details=details,
                level="info",
            )
        except Exception:
            pass

    def log_warn(self, *, source: str, message: str, details: dict[str, Any] | None = None) -> None:
        write, suppressed, _ = _throttle("warning", source, message)
        if not write:
            return
        message = _with_repeat_note(message, suppressed)
        _to_console(logging.WARNING, source, message)
        try:
            self.log(
                action=source,
                target_type="system",
                target_id=source,
                actor_type="system",
                actor_id="background",
                summary=message[:300],
                details=details,
                level="warning",
            )
        except Exception:
            pass

    def log_error(self, *, source: str, message: str, details: dict[str, Any] | None = None) -> None:
        write, suppressed, _ = _throttle("error", source, message)
        if not write:
            return
        message = _with_repeat_note(message, suppressed)
        _to_console(logging.ERROR, source, message)
        try:
            self.log(
                action="system.error",
                target_type="system",
                target_id=source,
                actor_type="system",
                actor_id="background",
                summary=message[:300],
                details=details,
                level="error",
            )
        except Exception:
            pass

    def list_entries(
        self,
        limit: int = 100,
        level: str | None = None,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        effective_limit = max(1, min(limit, 500))
        conditions = []
        params: list[Any] = []
        if level:
            conditions.append("level = ?")
            params.append(level)
        if action:
            conditions.append("action LIKE ?")
            params.append(f"%{action}%")
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(effective_limit)
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        item = dict(row)
        item["details"] = json.loads(item["details"]) if item.get("details") else {}
        if "level" not in item:
            item["level"] = "info"
        return item
