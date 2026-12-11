"""Protokoll: Drosselung gleicher Warnungen, Aufbewahrung, Bereinigung."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.audit import service as audit  # noqa: E402
from app.database.db import get_connection, init_db  # noqa: E402
from app.modules.log_maintenance import _seconds_until_next_run, service as lm  # noqa: E402


def _insert(n: int, age_days: float = 0.0, level: str = "warning") -> None:
    ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat()
    with get_connection() as conn:
        conn.executemany(
            "INSERT INTO audit_log(action, level, target_type, actor_type, summary, details, created_at)"
            " VALUES ('t', ?, 'system', 'system', 'x', '{}', ?)",
            [(level, ts)] * n,
        )


def _count() -> int:
    with get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def _clear() -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM audit_log")
    audit.reset_throttle()


def test_repeated_warnings_are_throttled(temp_db):
    _clear()
    svc = audit.AuditService()
    for i in range(50):
        svc.log_warn(source="sync", message=f"Sync-Request GET /lights?since={i} fehlgeschlagen: Errno 113")
    svc.log_warn(source="sync", message="etwas ganz anderes")
    assert _count() == 2


def test_repeat_count_is_reported_after_window(temp_db, monkeypatch=None):
    _clear()
    svc = audit.AuditService()
    svc.log_warn(source="x", message="kaputt 1")
    for i in range(7):
        svc.log_warn(source="x", message=f"kaputt {i}")
    # Fenster künstlich ablaufen lassen
    with audit._repeat_lock:
        for v in audit._repeats.values():
            v[0] -= audit.REPEAT_WINDOW_SECONDS + 1
    svc.log_warn(source="x", message="kaputt 9")
    with get_connection() as conn:
        rows = [r[0] for r in conn.execute("SELECT summary FROM audit_log ORDER BY id")]
    assert len(rows) == 2
    assert "+7×" in rows[1] and len(rows[1]) <= 300


def test_info_entries_are_not_throttled(temp_db):
    _clear()
    svc = audit.AuditService()
    for _ in range(5):
        svc.log_info(source="x", message="gleich")
    assert _count() == 5


def test_settings_are_clamped(temp_db):
    s = lm.set_settings({"days": 0, "max_entries": 10})
    assert s == {"days": 1, "max_entries": 1000}
    s = lm.set_settings({"days": 30})
    assert s["days"] == 30 and s["max_entries"] == 1000


def test_cleanup_by_age_batch(temp_db):
    _clear()
    _insert(30, age_days=40)
    _insert(20, age_days=1)
    res = lm.cleanup(days=30, max_entries=None, vacuum=False)
    assert res["method"] == "batch" and res["deleted"] == 30
    assert _count() == 20 + 1  # + Info-Eintrag über die Bereinigung


def test_cleanup_by_max_entries(temp_db):
    _clear()
    _insert(5000, age_days=1)
    res = lm.cleanup(days=None, max_entries=1000, vacuum=False)
    assert res["deleted"] == 4000
    assert _count() == 1000 + 1


def test_cleanup_bulk_path_keeps_newest(temp_db):
    _clear()
    old_threshold = lm._BULK_THRESHOLD
    lm._BULK_THRESHOLD = 100
    try:
        _insert(900, age_days=60)
        _insert(50, age_days=0)
        with get_connection() as conn:
            newest_ids = [r[0] for r in conn.execute("SELECT id FROM audit_log ORDER BY id DESC LIMIT 50")]
        res = lm.cleanup(days=30, max_entries=None, vacuum=True)
        assert res["method"] == "bulk" and res["deleted"] == 900 and res["vacuumed"]
        with get_connection() as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM audit_log WHERE action = 't' ORDER BY id DESC")]
        assert ids == newest_ids
        # AUTOINCREMENT läuft weiter, IDs werden nicht wiederverwendet
        _insert(1)
        with get_connection() as conn:
            assert conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0] > max(newest_ids)
    finally:
        lm._BULK_THRESHOLD = old_threshold


def test_delete_all(temp_db):
    _clear()
    _insert(10)
    res = lm.cleanup(delete_all=True, vacuum=False)
    assert res["deleted"] == 10
    assert _count() == 1  # nur der Bereinigungs-Hinweis


def test_nothing_to_delete(temp_db):
    _clear()
    _insert(3)
    res = lm.cleanup(days=30, max_entries=100_000, vacuum=False)
    assert res["deleted"] == 0 and res["method"] == "none"


def test_stats(temp_db):
    _clear()
    _insert(4)
    st = lm.stats()
    assert st["entries"] == 4 and st["oldest"] and st["settings"]["days"] >= 1


def test_nightly_schedule():
    assert _seconds_until_next_run(datetime(2026, 1, 1, 3, 0)) == 30 * 60
    assert _seconds_until_next_run(datetime(2026, 1, 1, 4, 0)) == 23.5 * 3600


def test_module_is_registered(temp_db):
    from app import modules
    assert any(m.id == "log_maintenance" for m in modules.all_modules())
    from app.main import app
    paths = {getattr(r, "path", "") for r in app.routes}
    assert {"/audit-log/stats", "/audit-log/retention", "/audit-log/cleanup"} <= paths


if __name__ == "__main__":
    # Immer eine frische Wegwerf-DB — NIE setdefault: im Container zeigt
    # ROBOT_CORE_DB_PATH auf die echte Datenbank (/data/robot_core.db).
    os.environ["ROBOT_CORE_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db()
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(None) if fn.__code__.co_argcount else fn()
                print("PASS", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FAIL", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)
