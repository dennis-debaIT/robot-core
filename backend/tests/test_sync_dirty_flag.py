"""Sync: Dirty-Flag je Zeile statt Zeitstempel-Wasserzeichen (Notizen,
Erinnerungen, Hausaufgaben-Erledigungen) inkl. Migration bestehender Daten."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

WM = "2026-12-01T00:00:00+00:00"
OLD = "2026-11-01T00:00:00+00:00"
NEW = "2026-12-10T00:00:00+00:00"


def _iso(delta_min: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=delta_min)).isoformat()


@pytest.fixture()
def fake_sync(temp_db, monkeypatch):
    from app.services import sync_service as s
    calls: list[tuple[str, str, Any]] = []
    responses: dict[str, Any] = {}
    status: dict[str, int | None] = {}

    def req(method: str, path: str, body: Any = None) -> Any:
        calls.append((method, path, body))
        key = f"{method} {path}"
        if key in status and status[key] is None:
            return None
        return responses.get(key, responses.get(key.split("?")[0], {"ok": True}))

    def call(method: str, path: str, body: Any = None):
        key = f"{method} {path}"
        res = req(method, path, body)
        code = status.get(key, 200)
        return (code, res if code is not None and code < 300 else None)

    monkeypatch.setattr(s, "_sync_request", req)
    monkeypatch.setattr(s, "_sync_call", call)
    return s, calls, responses, status


def _state(conn, key: str, value: Any) -> None:
    conn.execute("INSERT OR REPLACE INTO system_state(key, value) VALUES (?, ?)", (key, json.dumps(value)))


def _dirty(table: str, where: str = "1=1") -> dict:
    from app.database.db import get_connection
    with get_connection() as conn:
        return {r[0]: r[1] for r in conn.execute(f"SELECT id, sync_dirty FROM {table} WHERE {where}")}


# ── Migration / Anfangszustand ───────────────────────────────────────────────

def test_migration_derives_initial_state_from_old_watermarks(temp_db):
    from app.database.db import get_connection
    from app.services import sync_service as s
    with get_connection() as conn:
        _state(conn, "__notes_push_sync__", {"t": WM})
        _state(conn, "__reminders_push_sync__", {"t": WM})
        _state(conn, "__chores_last_sync__", {"t": WM})
        _state(conn, "__reminders_dismiss_sent__", ["srv-sent"])
        # Notizen: 1 gesendet, 2 danach geändert, 3 gezogen, 4 nie gesendet
        conn.execute("INSERT INTO person_notes(id,title,content,created_at,updated_at,sync_server_id) VALUES (1,'a','',?,?,'1')", (OLD, OLD))
        conn.execute("INSERT INTO person_notes(id,title,content,created_at,updated_at,sync_server_id) VALUES (2,'b','',?,?,'2')", (OLD, NEW))
        conn.execute("INSERT INTO person_notes(id,title,content,created_at,updated_at,sync_server_id) VALUES (3,'c','',?,?,'app-uuid')", (NEW, NEW))
        conn.execute("INSERT INTO person_notes(id,title,content,created_at,updated_at) VALUES (4,'d','',?,?)", (NEW, NEW))
        # Erinnerungen
        ins = "INSERT INTO reminders(id,text,fire_at,notified,dismissed,created_at,sync_server_id) VALUES (?,?,?,?,?,?,?)"
        conn.execute(ins, (1, "gesendet", NEW, 0, 0, OLD, "1"))
        conn.execute(ins, (2, "neu", NEW, 0, 0, NEW, None))
        conn.execute(ins, (3, "alt-unverknüpft", NEW, 1, 0, OLD, None))
        conn.execute(ins, (4, "erledigt-offen", NEW, 1, 1, OLD, "srv-open"))
        conn.execute(ins, (5, "erledigt-gemeldet", NEW, 1, 1, OLD, "srv-sent"))
        conn.execute(ins, (6, "gezogen", NEW, 0, 0, NEW, "app-r"))
        # Erledigungen (auch rückdatiert)
        conn.execute("INSERT INTO persons(id,name,created_at,updated_at) VALUES (1,'A',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO chore_tasks(id,name,created_at,updated_at) VALUES (1,'T',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO chore_completions(id,task_id,person_id,completed_at) VALUES (1,1,1,?)", (OLD,))
        conn.execute("INSERT INTO chore_completions(id,task_id,person_id,completed_at) VALUES (2,1,1,?)", (NEW,))
        conn.execute("INSERT INTO chore_completions(id,task_id,person_id,completed_at,sync_id) VALUES (3,1,1,?,'app-c')", (NEW,))
    s.ensure_sync_schema()
    assert _dirty("person_notes") == {1: 0, 2: 1, 3: 0, 4: 1}
    assert _dirty("reminders") == {1: 0, 2: 1, 3: 0, 4: 1, 5: 0, 6: 0}
    assert _dirty("chore_completions") == {1: 0, 2: 1, 3: 0}
    # idempotent: zweiter Aufruf ändert nichts
    s.ensure_sync_schema()
    assert _dirty("person_notes") == {1: 0, 2: 1, 3: 0, 4: 1}


def test_migration_without_watermark_marks_own_rows_dirty(temp_db):
    """Nie synchronisiert → wie bisher alles Eigene senden, Gezogenes nicht."""
    from app.database.db import get_connection
    from app.services import sync_service as s
    with get_connection() as conn:
        conn.execute("INSERT INTO person_notes(id,title,content,created_at,updated_at) VALUES (1,'a','',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO person_notes(id,title,content,created_at,updated_at) VALUES (2,'  ','',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO reminders(id,text,fire_at,created_at) VALUES (1,'r',?,?)", (NEW, OLD))
    s.ensure_sync_schema()
    assert _dirty("person_notes") == {1: 1, 2: 0}
    assert _dirty("reminders") == {1: 1}


def test_new_local_rows_are_dirty_via_column_default(temp_db):
    from app.services import sync_service as s
    from app.services.note_service import NoteService
    s.ensure_sync_schema()
    note = NoteService().create("Neu", "x")
    assert _dirty("person_notes") == {note["id"]: 1}


# ── Push / Pull ──────────────────────────────────────────────────────────────

def test_backdated_completion_is_pushed(fake_sync):
    """Mit dem alten completed_at-Wasserzeichen ging eine rückdatierte
    Erledigung verloren."""
    s, calls, _, _ = fake_sync
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(id,name,created_at,updated_at) VALUES (1,'A',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO chore_tasks(id,name,created_at,updated_at) VALUES (1,'T',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO chore_completions(task_id,person_id,completed_at) VALUES (1,1,?)", (NEW,))
    assert s.push_chore_completions() == 1
    with get_connection() as conn:
        conn.execute("INSERT INTO chore_completions(task_id,person_id,completed_at) VALUES (1,1,?)", (OLD,))
    calls.clear()
    assert s.push_chore_completions() == 1
    assert [b["completed_at"] for m, p, b in calls if m == "POST"] == [OLD]
    assert s.push_chore_completions() == 0


def test_edited_note_is_pushed_again_under_same_id(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.services.note_service import NoteService
    note = NoteService().create("Titel", "eins")
    assert s.push_notes() == 1
    assert s.push_notes() == 0
    NoteService().update(note["id"], content="zwei")
    calls.clear()
    assert s.push_notes() == 1
    assert [(p, b["id"], b["content"]) for m, p, b in calls if m == "POST"] == [("/notes", str(note["id"]), "zwei")]


def test_pulled_note_edited_locally_is_upserted_under_server_id(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.database.db import get_connection
    from app.services.note_service import NoteService
    responses["GET /notes"] = {"notes": [{
        "id": "app-uuid-1", "title": "Aus der App", "content": "x", "person_id": None,
        "created_at": _iso(-5), "updated_at": _iso(-5), "deleted": False,
    }], "server_time": _iso()}
    s.pull_notes()
    calls.clear()
    assert s.push_notes() == 0          # gezogen → nicht dirty
    with get_connection() as conn:
        local_id = conn.execute("SELECT id FROM person_notes WHERE sync_server_id='app-uuid-1'").fetchone()[0]
    NoteService().update(local_id, content="auf Erika geändert")
    assert s.push_notes() == 1
    posted = [b for m, p, b in calls if m == "POST"]
    assert [b["id"] for b in posted] == ["app-uuid-1"]
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM person_notes").fetchone()[0] == 1


def test_pull_update_does_not_make_row_dirty(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.database.db import get_connection
    from app.services.note_service import NoteService
    note = NoteService().create("Titel", "eins")
    s.push_notes()
    responses["GET /notes"] = {"notes": [{
        "id": str(note["id"]), "title": "Titel", "content": "in der App geändert", "person_id": None,
        "created_at": note["created_at"], "updated_at": _iso(+5), "deleted": False,
    }], "server_time": _iso()}
    s.pull_notes()
    with get_connection() as conn:
        row = conn.execute("SELECT content, sync_dirty FROM person_notes").fetchone()
    assert row["content"] == "in der App geändert" and row["sync_dirty"] == 0
    calls.clear()
    assert s.push_notes() == 0 and calls == []


def test_change_during_push_stays_dirty(fake_sync, monkeypatch):
    s, calls, _, _ = fake_sync
    from app.services.note_service import NoteService
    note = NoteService().create("Titel", "eins")
    orig = s._sync_call
    edited = {"done": False}

    def racing(method, path, body=None):
        res = orig(method, path, body)
        if method == "POST" and not edited["done"]:
            edited["done"] = True
            NoteService().update(note["id"], content="während des Sendens")
        return res

    monkeypatch.setattr(s, "_sync_call", racing)
    s.push_notes()
    assert _dirty("person_notes")[note["id"]] > 0
    calls.clear()
    s.push_notes()
    assert [b["content"] for m, p, b in calls if m == "POST"] == ["während des Sendens"]
    assert _dirty("person_notes")[note["id"]] == 0


def test_server_down_aborts_run_and_keeps_rows_dirty(fake_sync):
    s, calls, _, status = fake_sync
    from app.services.note_service import NoteService
    for i in range(5):
        NoteService().create(f"N{i}", "x")
    status["POST /notes"] = None
    assert s.push_notes() == 0
    assert len([c for c in calls if c[0] == "POST"]) == 1     # kein Hämmern
    assert all(v == 1 for v in _dirty("person_notes").values())
    del status["POST /notes"]
    assert s.push_notes() == 5


def test_rejected_row_does_not_block_others(fake_sync):
    s, calls, _, status = fake_sync
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text,fire_at,created_at) VALUES ('kaputt','',?)", (OLD,))
        conn.execute("INSERT INTO reminders(text,fire_at,created_at) VALUES ('gut',?,?)", (NEW, NEW))
    orig = s._sync_call

    def reject_empty(method, path, body=None):
        if method == "POST" and body and not body.get("fire_at"):
            calls.append((method, path, body))
            return 400, None
        return orig(method, path, body)

    import app.services.sync_service as mod
    mp = pytest.MonkeyPatch()
    mp.setattr(mod, "_sync_call", reject_empty)
    try:
        assert s.push_reminders() == 1
        assert set(_dirty("reminders").values()) == {0}
    finally:
        mp.undo()


def test_dismissal_of_pulled_reminder_sent_once_and_pull_does_not_echo(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.database.db import get_connection
    responses["GET /reminders"] = {"reminders": [
        {"id": "app-1", "text": "Aus App", "fire_at": _iso(60), "notified": False, "dismissed": False},
        {"id": "app-2", "text": "In App erledigt", "fire_at": _iso(60), "notified": False, "dismissed": False},
    ], "server_time": _iso()}
    s.pull_reminders()
    assert set(_dirty("reminders").values()) == {0}
    # app-2 wird in der App erledigt → Pull setzt dismissed, aber nicht dirty
    responses["GET /reminders"] = {"reminders": [
        {"id": "app-2", "text": "In App erledigt", "fire_at": _iso(60), "notified": False, "dismissed": True},
    ], "server_time": _iso()}
    s.pull_reminders()
    # app-1 wird auf Erika erledigt
    with get_connection() as conn:
        conn.execute("UPDATE reminders SET dismissed=1 WHERE sync_server_id='app-1'")
    calls.clear()
    for _ in range(3):
        s.push_reminders()
    assert [(m, p, b) for m, p, b in calls] == [("PATCH", "/reminders/app-1", {"dismissed": True})]


def test_reminder_404_detaches_and_is_not_resurrected(fake_sync):
    s, calls, _, status = fake_sync
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text,fire_at,created_at,sync_server_id) VALUES ('x',?,?,'gone')", (NEW, NEW))
    s.ensure_sync_schema()
    with get_connection() as conn:
        conn.execute("UPDATE reminders SET sync_dirty=0")
        conn.execute("UPDATE reminders SET dismissed=1")
    status["PATCH /reminders/gone"] = 404
    s.push_reminders()
    with get_connection() as conn:
        assert conn.execute("SELECT sync_server_id FROM reminders").fetchone()[0] == ""
        conn.execute("UPDATE reminders SET dismissed=0")
        conn.execute("UPDATE reminders SET dismissed=1")
    calls.clear()
    s.push_reminders()
    assert calls == []
    assert set(_dirty("reminders").values()) == {0}


def test_failed_completion_deletion_is_queued_and_retried(fake_sync):
    s, calls, _, status = fake_sync
    status["DELETE /chores/completions/7"] = None
    s.push_chore_completion_deletion(7)
    del status["DELETE /chores/completions/7"]
    calls.clear()
    s.push_chore_completions()
    assert ("DELETE", "/chores/completions/7", None) in calls
    calls.clear()
    s.push_chore_completions()
    assert not [c for c in calls if c[0] == "DELETE"]


def test_pulled_completion_and_reminder_inserted_clean(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(id,name,created_at,updated_at) VALUES (1,'A',?,?)", (OLD, OLD))
        conn.execute("INSERT INTO chore_tasks(id,name,created_at,updated_at) VALUES (1,'T',?,?)", (OLD, OLD))
    responses["GET /chores/completions"] = {"completions": [
        {"id": "55", "task_id": "1", "person_id": "1", "completed_at": NEW},
        {"id": "app-uuid", "task_id": "1", "person_id": "1", "completed_at": NEW},
    ], "server_time": _iso()}
    s.pull_chore_completions()
    assert set(_dirty("chore_completions").values()) == {0}
    calls.clear()
    assert s.push_chore_completions() == 0
    assert not [c for c in calls if c[0] == "POST"]
