"""Aufbewahrung und Bereinigung des Protokolls (``audit_log``).

* Einstellungen in ``system_state['audit_retention']``:
  ``days`` (Einträge älter als N Tage löschen) und ``max_entries``
  (höchstens N neueste Einträge behalten) — es gilt die strengere Grenze.
* ``cleanup()`` löscht nach diesen Regeln. Sehr große Löschmengen (erstes
  Aufräumen) werden per "behalten + Tabelle leeren" erledigt statt Zeile für
  Zeile — Sekunden statt Minuten, die DB bleibt dabei kaum gesperrt.
* Danach wird die Datei per ``VACUUM`` verkleinert, wenn viel Platz frei ist
  (gelöschte Zeilen geben den Speicher sonst nicht an das System zurück).
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import create_connection, get_connection, get_db_path, read_state, write_state

STATE_KEY = "audit_retention"
DEFAULTS = {"days": 30, "max_entries": 100_000}
DAYS_RANGE = (1, 3650)
MAX_ENTRIES_RANGE = (1_000, 5_000_000)

_BATCH = 20_000
_BULK_THRESHOLD = 200_000          # ab so vielen zu löschenden Zeilen: Bulk-Verfahren
_VACUUM_MIN_FREE_BYTES = 50 * 1024 * 1024
_VACUUM_MIN_FREE_RATIO = 0.25


def _clamp(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def get_settings() -> dict[str, int]:
    with get_connection() as conn:
        raw = read_state(conn, STATE_KEY, {}) or {}
    return {
        "days": _clamp(raw.get("days"), *DAYS_RANGE, DEFAULTS["days"]),
        "max_entries": _clamp(raw.get("max_entries"), *MAX_ENTRIES_RANGE, DEFAULTS["max_entries"]),
    }


def set_settings(patch: dict[str, Any]) -> dict[str, int]:
    current = get_settings()
    if "days" in patch:
        current["days"] = _clamp(patch["days"], *DAYS_RANGE, current["days"])
    if "max_entries" in patch:
        current["max_entries"] = _clamp(patch["max_entries"], *MAX_ENTRIES_RANGE, current["max_entries"])
    with get_connection() as conn:
        write_state(conn, STATE_KEY, current)
    return current


def _db_size_bytes() -> int:
    path = get_db_path()
    total = 0
    for suffix in ("", "-wal"):
        try:
            total += os.path.getsize(path + suffix)
        except OSError:
            pass
    return total


def stats() -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM audit_log").fetchone()
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        free_pages = conn.execute("PRAGMA freelist_count").fetchone()[0]
    return {
        "entries": int(row["n"] or 0),
        "oldest": row["oldest"],
        "db_size_mb": round(_db_size_bytes() / 1e6, 1),
        "free_mb": round(page_size * free_pages / 1e6, 1),
        "settings": get_settings(),
    }


def _keep_from_id(conn, days: int | None, max_entries: int | None) -> int | None:
    """Kleinste ID, die erhalten bleibt (alles darunter wird gelöscht).
    ``None`` = nichts zu löschen."""
    max_id = conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0]
    if max_id is None:
        return None
    keep_from = 0
    if days is not None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        row = conn.execute(
            "SELECT id FROM audit_log WHERE created_at >= ? ORDER BY created_at LIMIT 1", (cutoff,)
        ).fetchone()
        keep_from = max(keep_from, row[0] if row else max_id + 1)
    if max_entries is not None:
        keep_from = max(keep_from, max_id - max_entries + 1)
    return keep_from if keep_from > 0 else None


def cleanup(
    days: int | None = None,
    max_entries: int | None = None,
    *,
    delete_all: bool = False,
    vacuum: bool | None = None,
) -> dict[str, Any]:
    """Löscht alte Protokolleinträge. Ohne Argumente gelten die gespeicherten
    Einstellungen. ``vacuum=None``: nur verkleinern, wenn es sich lohnt."""
    started = time.monotonic()
    size_before = _db_size_bytes()
    if not delete_all and days is None and max_entries is None:
        cfg = get_settings()
        days, max_entries = cfg["days"], cfg["max_entries"]

    conn = create_connection()
    deleted = 0
    method = "none"
    try:
        conn.isolation_level = None  # Transaktionen selbst steuern
        if delete_all:
            keep_from = (conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0] or 0) + 1
        else:
            keep_from = _keep_from_id(conn, days, max_entries)
        min_id = conn.execute("SELECT MIN(id) FROM audit_log").fetchone()[0]
        if keep_from is not None and min_id is not None and min_id < keep_from:
            to_delete = conn.execute("SELECT COUNT(*) FROM audit_log WHERE id < ?", (keep_from,)).fetchone()[0]
            total = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
            if to_delete >= _BULK_THRESHOLD and to_delete * 2 >= total:
                method = "bulk"
                # Behalten-Menge ist klein: kopieren, Tabelle leeren (SQLite
                # "truncate optimization" — kein zeilenweises Löschen), zurück.
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute("CREATE TEMP TABLE _audit_keep AS SELECT * FROM audit_log WHERE id >= ?", (keep_from,))
                    conn.execute("DELETE FROM audit_log")
                    conn.execute("INSERT INTO audit_log SELECT * FROM _audit_keep")
                    conn.execute("DROP TABLE _audit_keep")
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                deleted = to_delete
            else:
                method = "batch"
                lo = min_id
                while lo < keep_from:
                    hi = min(lo + _BATCH, keep_from)
                    cur = conn.execute("DELETE FROM audit_log WHERE id >= ? AND id < ?", (lo, hi))
                    deleted += cur.rowcount
                    lo = hi
                    time.sleep(0.02)  # andere Schreiber nicht aushungern

        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        free_pages = conn.execute("PRAGMA freelist_count").fetchone()[0]
        free_bytes = page_size * free_pages
        worth_it = free_bytes >= _VACUUM_MIN_FREE_BYTES and free_pages >= page_count * _VACUUM_MIN_FREE_RATIO
        vacuumed = False
        vacuum_error = None
        if vacuum or (vacuum is None and worth_it):
            try:
                conn.execute("VACUUM")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                vacuumed = True
            except Exception as exc:  # noqa: BLE001 — z.B. kurz gesperrt; nächste Nacht erneut
                vacuum_error = str(exc)
    finally:
        conn.close()

    result = {
        "deleted": deleted,
        "method": method,
        "vacuumed": vacuumed,
        "vacuum_error": vacuum_error,
        "db_size_mb_before": round(size_before / 1e6, 1),
        "db_size_mb_after": round(_db_size_bytes() / 1e6, 1),
        "seconds": round(time.monotonic() - started, 1),
    }
    if deleted or vacuumed:
        from app.audit.service import AuditService
        AuditService().log_info(
            source="log_maintenance",
            message=(
                f"Protokoll bereinigt: {deleted} Einträge gelöscht"
                + (f", Datenbank {result['db_size_mb_before']} → {result['db_size_mb_after']} MB" if vacuumed else "")
            ),
        )
    return result
