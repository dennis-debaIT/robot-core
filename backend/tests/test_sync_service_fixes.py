"""Behobene Fehler in Sync und Hintergrunddiensten (B3–B17, Dez. 2026).
Der Sync-Server wird durch Attrappen ersetzt — es geht nichts ins Netz."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest


def _iso(delta_min: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=delta_min)).isoformat()


@pytest.fixture()
def fake_sync(temp_db, monkeypatch):
    """Ersetzt _sync_request und _sync_call; Antworten über ``responses``,
    Fehlschläge über ``fail`` (Menge von "METHODE pfad")."""
    from app.services import sync_service as s
    calls: list[tuple[str, str, Any]] = []
    responses: dict[str, Any] = {}
    fail: set[str] = set()

    def req(method: str, path: str, body: Any = None) -> Any:
        calls.append((method, path, body))
        key = f"{method} {path}"
        if key in fail or any(key.startswith(f) for f in fail if f.endswith("*")):
            return None
        return responses.get(key, {"ok": True})

    def call(method: str, path: str, body: Any = None) -> tuple[int | None, Any]:
        res = req(method, path, body)
        return (200, res) if res is not None else (None, None)

    monkeypatch.setattr(s, "_sync_request", req)
    monkeypatch.setattr(s, "_sync_call", call)
    return s, calls, responses, fail


# ── B3: Notizen ──────────────────────────────────────────────────────────────

def test_b3_pulled_notes_not_pushed_again_and_deletions_reported(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.database.db import get_connection
    from app.services.note_service import NoteService
    responses["GET /notes"] = {"notes": [{
        "id": "app-uuid-1", "title": "Aus der App", "content": "x", "person_id": None,
        "created_at": _iso(-5), "updated_at": _iso(-5), "deleted": False,
    }], "server_time": _iso()}
    s.pull_notes()
    local = NoteService().create("Lokal", "y")
    for _ in range(2):
        s.push_notes()
        s.pull_notes()
    posted = [b["id"] for m, p, b in calls if m == "POST" and p == "/notes"]
    assert posted == [str(local["id"])]          # nur die lokale, einmal
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM person_notes").fetchone()[0] == 2
        pulled_id = conn.execute("SELECT id FROM person_notes WHERE sync_server_id='app-uuid-1'").fetchone()[0]

    # Löschung wird gemeldet (auch für vom Server gezogene Notizen)
    assert NoteService().delete(pulled_id)
    assert NoteService().delete(local["id"])
    s.push_notes()
    deletes = [p for m, p, b in calls if m == "DELETE"]
    assert sorted(deletes) == sorted(["/notes/app-uuid-1", f"/notes/{local['id']}"])
    calls.clear()
    s.push_notes()
    assert not [p for m, p, b in calls if m == "DELETE"]   # Warteschlange geleert


def test_b3_failed_note_deletion_stays_queued(fake_sync):
    s, calls, _, fail = fake_sync
    from app.services.note_service import NoteService
    note = NoteService().create("Lokal", "y")
    s.push_notes()
    fail.add(f"DELETE /notes/{note['id']}")
    NoteService().delete(note["id"])
    s.push_notes()
    fail.clear()
    calls.clear()
    s.push_notes()
    assert ("DELETE", f"/notes/{note['id']}", None) in calls


# ── B4: Hausaufgaben-Erledigungen ────────────────────────────────────────────

def test_b4_pulled_completions_not_pushed_again(fake_sync):
    s, calls, responses, _ = fake_sync
    from app.database.db import get_connection
    now = _iso()
    with get_connection() as conn:
        conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES ('Anna', ?, ?)", (now, now))
        conn.execute("INSERT INTO chore_tasks(name, created_at, updated_at) VALUES ('Spülen', ?, ?)", (now, now))
        conn.execute("INSERT INTO chore_completions(task_id, person_id, completed_at) VALUES (1, 1, ?)", (_iso(-2),))
    responses["GET /chores/completions"] = {"completions": [
        {"id": "app-uuid-9", "task_id": "1", "person_id": "1", "completed_at": _iso(-1)},
    ], "server_time": _iso()}
    s.pull_chore_completions()
    s.push_chore_completions()
    posted = [b["id"] for m, p, b in calls if m == "POST" and p == "/chores/completions"]
    assert posted == ["1"]


# ── B6/B17: Einkaufsliste ────────────────────────────────────────────────────

def test_b6_item_marked_synced_only_on_success(fake_sync):
    s, calls, _, fail = fake_sync
    item = s.create_item("Milch")
    fail.add("POST /items")
    assert s.push_item(item) is False
    from app.database.db import get_connection
    with get_connection() as conn:
        assert conn.execute("SELECT synced_at FROM sync_items").fetchone()[0] is None
    fail.clear()
    assert s.push_unsynced() == 1
    with get_connection() as conn:
        row = conn.execute("SELECT synced_at, updated_at FROM sync_items").fetchone()
    assert row["synced_at"] == row["updated_at"]
    calls.clear()
    s.push_unsynced()
    assert calls == []


def test_b6_delete_404_counts_as_synced(temp_db, monkeypatch):
    from app.services import sync_service as s
    item = s.create_item("Brot")
    s.delete_item(item["id"])
    monkeypatch.setattr(s, "get_credentials", lambda: ("https://sync.test", "tok"))

    def http(method, url, body=None, headers=None, timeout=8):
        raise s.SyncHTTPError(404, "Not Found")

    monkeypatch.setattr(s, "_http_request", http)
    from app.database.db import get_connection
    with get_connection() as conn:
        row = s._row(conn.execute("SELECT * FROM sync_items").fetchone())
    assert row["deleted"] is True
    assert s.push_item(row) is True          # schon weg auf dem Server → erledigt
    assert s.push_unsynced() == 0


def test_b17_merged_item_synced_at_equals_remote_updated_at(fake_sync):
    s, calls, responses, _ = fake_sync
    remote_ts = _iso(+30)   # Server-Uhr läuft vor
    responses["GET /items"] = {"items": [{
        "id": "it-1", "text": "Eier", "checked": False, "sort_order": 0,
        "created_at": remote_ts, "updated_at": remote_ts, "deleted": False,
    }], "server_time": remote_ts}
    s.pull_and_merge(None)
    from app.database.db import get_connection
    with get_connection() as conn:
        row = conn.execute("SELECT synced_at, updated_at FROM sync_items WHERE id='it-1'").fetchone()
    assert row["synced_at"] == row["updated_at"] == remote_ts
    calls.clear()
    assert s.push_unsynced() == 0
    assert calls == []


# ── B7: Relay-Befehle nicht doppelt ausführen ────────────────────────────────

def test_b7_commands_not_reexecuted_when_done_failed(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import sync_service
    erika_relay._executed.clear()
    erika_relay._executed_lights.clear()
    done_ok = {"v": False}
    done_bodies: list[dict] = []

    def req(method, path, body=None):
        if path.startswith("/erika/pending"):
            return {"commands": [{"id": "cmd-1", "type": "button_press",
                                  "payload": {"entity_id": "button.dacia_klima"}}],
                    "light_commands": [{"id": "l-1", "type": "control", "payload": {}}], "chats": []}
        if path == "/erika/done":
            done_bodies.append(body)
            return {"ok": True} if done_ok["v"] else None
        return {"ok": True}

    pressed: list[str] = []
    lights: list[str] = []
    monkeypatch.setattr(sync_service, "_sync_request", req)
    monkeypatch.setattr(sync_service, "execute_light_commands",
                        lambda cmds: [lights.append(c["id"]) or c["id"] for c in cmds])
    from app.modules.lights import service as light_service
    monkeypatch.setattr(light_service.LightService, "press_button",
                        lambda self, e: pressed.append(e) or {"ok": True})
    cfg = {"sync": {"enabled": True, "modules": {"vehicles": True, "lights": True}},
           "vehicles": {"items": [{"id": "d", "climate_button_entity": "button.dacia_klima"}]}}
    erika_relay.poll(cfg)          # /erika/done scheitert
    done_ok["v"] = True
    erika_relay.poll(cfg)          # Server liefert dieselben Befehle erneut
    assert pressed == ["button.dacia_klima"]
    assert lights == ["l-1"]
    assert done_bodies[-1]["ids"] == ["cmd-1"] and done_bodies[-1]["results"]["cmd-1"] == {"ok": True}
    assert done_bodies[-1]["light_ids"] == ["l-1"]
    erika_relay._executed.clear()
    erika_relay._executed_lights.clear()


# ── Klein: _last_enabled übersteht Neustart ──────────────────────────────────

def test_relay_last_enabled_persisted(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import sync_service
    from app.services import integration_config_service as ics
    calls: list[tuple] = []
    monkeypatch.setattr(sync_service, "_sync_request", lambda m, p, b=None: calls.append((m, p)) or {"ok": True})
    sync_service.reset_push_cache()
    monkeypatch.setattr(erika_relay, "_notifications_snapshot", lambda: {"notifications": [], "unread": 0})
    monkeypatch.setattr(erika_relay, "_push_weather", lambda: None)
    state = {"cfg": {"sync": {"enabled": True, "modules": {"notifications": True}}}}
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: state["cfg"])
    erika_relay._last_enabled.clear()
    erika_relay.push_snapshots()
    erika_relay._last_enabled.clear()          # "Neustart"
    state["cfg"] = {"sync": {"enabled": True, "modules": {}}}
    erika_relay.push_snapshots()
    assert ("DELETE", "/erika/snapshot/notifications") in calls
    erika_relay._last_enabled.clear()


# ── B8: Push/LLM erst nach dem Commit, HA vor dem Schreiben ──────────────────

def _db_free(db_path) -> bool:
    """True, wenn gerade niemand eine Schreibtransaktion hält."""
    c = sqlite3.connect(str(db_path), timeout=0)
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        c.close()


def test_b8_push_llm_and_ha_outside_write_transaction(temp_db, monkeypatch):
    from app.services.notification_service import NotificationService
    seen: dict[str, list[bool]] = {"ha": [], "llm": [], "push": []}

    class HA:
        def get_state(self, entity_id):
            seen["ha"].append(_db_free(temp_db))
            return {"state": "trapped"}

        def get_states(self):
            return []

    def llm(*a, **kw):
        seen["llm"].append(_db_free(temp_db))
        return "Robert hängt fest."

    def push(title, body, channel="reminders", data=None):
        seen["push"].append(_db_free(temp_db))
        # Meldung muss beim Push schon gespeichert (committet) sein
        c = sqlite3.connect(str(temp_db))
        n = c.execute("SELECT COUNT(*) FROM notifications").fetchone()[0]
        c.close()
        seen["push"].append(n == 1)
        return 1

    monkeypatch.setattr(NotificationService, "_llm_message", staticmethod(llm))
    monkeypatch.setattr("app.services.push_service.send_notification", push)
    svc = NotificationService(ha=HA())
    svc.create_rule({"label": "Robert", "entity_id": "lawn_mower.robert", "condition_type": "changed_to",
                     "condition_value": "trapped", "use_llm": True, "enabled": True})
    fired = svc.check_rules()
    assert len(fired) == 1 and fired[0]["message"] == "Robert hängt fest."
    assert seen["ha"] == [True]
    assert seen["llm"] == [True]
    assert seen["push"] == [True, True]


# ── B9/B10/B11: Erinnerungen ─────────────────────────────────────────────────

def test_b9_dismissal_sent_only_once(fake_sync):
    s, calls, _, _ = fake_sync
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text, fire_at, notified, dismissed, created_at, sync_server_id) "
                     "VALUES ('Alt', ?, 1, 1, ?, 'srv-1')", (_iso(-60), _iso(-120)))
    for _ in range(3):
        s.push_reminders()
    assert [(m, p, b) for m, p, b in calls] == [("PATCH", "/reminders/srv-1", {"dismissed": True})]


def test_b10_pulled_reminder_keeps_notified(fake_sync):
    s, _, responses, _ = fake_sync
    responses["GET /reminders"] = {"reminders": [
        {"id": "past", "text": "Vorbei", "fire_at": _iso(-60), "notified": False, "dismissed": False},
        {"id": "future", "text": "Später", "fire_at": _iso(+60), "notified": False, "dismissed": False},
        {"id": "told", "text": "Gemeldet", "fire_at": _iso(+60), "notified": True, "dismissed": False},
        {"id": "done", "text": "Erledigt", "fire_at": _iso(+60), "notified": True, "dismissed": True},
    ], "server_time": _iso()}
    s.pull_reminders()
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = {r["sync_server_id"]: (r["notified"], r["dismissed"]) for r in conn.execute(
            "SELECT sync_server_id, notified, dismissed FROM reminders").fetchall()}
    assert rows == {"past": (1, 0), "future": (0, 0), "told": (1, 0), "done": (1, 1)}


def test_b11_pull_cursor_uses_server_time(fake_sync):
    s, _, responses, _ = fake_sync
    server_time = "2030-01-01T00:00:00+00:00"
    responses["GET /reminders"] = {"reminders": [], "server_time": server_time}
    responses["GET /notes"] = {"notes": [], "server_time": server_time}
    responses["GET /chores/completions"] = {"completions": [], "server_time": server_time}
    s.pull_reminders()
    s.pull_notes()
    s.pull_chore_completions()
    assert s._get_reminders_pull_sync() == server_time
    assert s._get_notes_pull_sync() == server_time
    assert s._get_chores_last_pull() == server_time


def test_b11_push_stops_at_failure_and_retries_dirty_rows(fake_sync):
    """Dirty-Flag statt Wasserzeichen: bestätigte Zeilen sind sauber, die
    fehlgeschlagene und alle danach bleiben dirty und kommen im nächsten Lauf."""
    s, calls, _, fail = fake_sync
    from app.database.db import get_connection
    with get_connection() as conn:
        for i, text in enumerate(("Eins", "Zwei", "Drei")):
            conn.execute("INSERT INTO reminders(text, fire_at, notified, dismissed, created_at) "
                         "VALUES (?, ?, 0, 0, ?)", (text, _iso(60), f"2026-12-17T10:0{i}:00+00:00"))
    orig = s._sync_call
    broken = {"on": True}

    def flaky(method, path, body=None):
        if method == "POST" and path == "/reminders" and body["text"] == "Zwei" and broken["on"]:
            calls.append((method, path, body))
            return None, None
        return orig(method, path, body)

    mp = pytest.MonkeyPatch()
    mp.setattr(s, "_sync_call", flaky)
    try:
        assert s.push_reminders() == 1
        with get_connection() as conn:
            dirty = {r["text"]: r["sync_dirty"] for r in conn.execute("SELECT text, sync_dirty FROM reminders")}
        assert dirty == {"Eins": 0, "Zwei": 1, "Drei": 1}
        broken["on"] = False
        calls.clear()
        s.push_reminders()
        assert sorted(b["text"] for m, p, b in calls if m == "POST") == ["Drei", "Zwei"]
        calls.clear()
        s.push_reminders()
        assert calls == []
    finally:
        mp.undo()


def test_b11_notes_stay_dirty_on_failure(fake_sync):
    s, calls, _, fail = fake_sync
    from app.services.note_service import NoteService
    NoteService().create("A", "1")
    fail.add("POST /notes")
    assert s.push_notes() == 0
    fail.clear()
    calls.clear()
    assert s.push_notes() == 1
    assert s.push_notes() == 0


# ── B12: Wochen-Zusammenfassung zusammenführen ───────────────────────────────

def test_b12_weekly_summary_merged_not_overwritten(temp_db):
    from app.database.db import get_connection
    from app.services.memory_service import MemoryService
    # Montag + Dienstag derselben, lange vergangenen Woche
    with get_connection() as conn:
        conn.execute("INSERT INTO daily_summaries(person_name, date, topics, created_at) "
                     "VALUES ('Anna', '2026-01-05', 'Urlaub, Garten', 'x')")
    MemoryService().compress_dailies_to_weekly("Anna")
    with get_connection() as conn:
        conn.execute("INSERT INTO daily_summaries(person_name, date, topics, created_at) "
                     "VALUES ('Anna', '2026-01-06', 'Schule', 'x')")
    MemoryService().compress_dailies_to_weekly("Anna")
    with get_connection() as conn:
        rows = conn.execute("SELECT summary FROM weekly_summaries WHERE person_name='Anna'").fetchall()
    assert len(rows) == 1
    assert set(rows[0]["summary"].split(", ")) == {"Urlaub", "Garten", "Schule"}


# ── B13/B14/B15: main.py ─────────────────────────────────────────────────────

def test_b13_pending_notifications_no_longer_written():
    import inspect
    import app.main as main
    assert "pending_notifications" not in inspect.getsource(main)


def test_b14_error_history_bootstrap_runs_in_thread_and_logbook_filtered(temp_db):
    import inspect
    import threading
    import app.main as main
    src = inspect.getsource(main.lifespan)
    assert "robot_service.bootstrap_error_history()" not in src

    main_thread = threading.get_ident()
    ran_in: list[int] = []

    class Svc:
        def bootstrap_error_history(self):
            ran_in.append(threading.get_ident())

    asyncio.run(main._bootstrap_error_history(Svc()))
    assert ran_in and ran_in[0] != main_thread

    from app.services.robot_service import RobotService
    paths: list[str] = []

    class HA:
        def get_history(self, path):
            paths.append(path)
            return []

    svc = RobotService.__new__(RobotService)
    svc.ha = HA()
    svc._sync_error_history_from_ha("lawn_mower.robert")
    logbook = [p for p in paths if p.startswith("/logbook/")]
    assert logbook and logbook[0].endswith("?entity=sensor.robert_fehler")


def test_b15_auto_update_loop_survives_early_exception(monkeypatch):
    import app.main as main
    from app.api.routers import system

    class Stop(Exception):
        pass

    sleeps: list[float] = []

    async def fake_sleep(sec):
        sleeps.append(sec)
        if len(sleeps) >= 2:
            raise Stop()

    def broken_conn():
        raise RuntimeError("DB weg")

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(system, "get_connection", broken_conn)
    with pytest.raises(Stop):
        asyncio.run(main._auto_update_loop())
    assert sleeps == [60, 900]


def test_update_loop_only_looks_and_never_installs(monkeypatch):
    import app.main as main
    from app.api.routers import system

    class Stop(Exception):
        pass

    sleeps, seen = [], []

    async def fake_sleep(sec):
        sleeps.append(sec)
        if len(sleeps) >= 4:
            raise Stop()

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(system, "publish_auto_install", lambda: None)
    monkeypatch.setattr(system, "update_settings", lambda: {"interval": "daily", "auto_install": True})
    monkeypatch.setattr(system, "check_for_update", lambda: seen.append("sucht") or {"update_available": True})
    monkeypatch.setattr(system, "trigger_install", lambda: seen.append("installiert"))
    with pytest.raises(Stop):
        asyncio.run(main._auto_update_loop())
    assert seen == ["sucht"]                 # einmal am Tag, nicht bei jedem Durchgang


# ── B16: Login-Sperrzeit ─────────────────────────────────────────────────────

def test_b16_login_backoff(temp_db, monkeypatch):
    from app.services import sync_service as s
    s.reset_token_cache()
    attempts: list[int] = []
    monkeypatch.setattr(s, "_do_login", lambda url, e, p: attempts.append(1) and None)
    assert s._get_token_via_email("https://sync.test", "a@b", "pw") == ""
    assert s._get_token_via_email("https://sync.test", "a@b", "pw") == ""
    assert len(attempts) == 1
    assert s._login_backoff["delay"] == 30
    s._login_backoff["until"] = 0.0            # Sperrzeit abgelaufen
    s._get_token_via_email("https://sync.test", "a@b", "pw")
    assert len(attempts) == 2 and s._login_backoff["delay"] == 60
    for _ in range(10):
        s._login_backoff["until"] = 0.0
        s._get_token_via_email("https://sync.test", "a@b", "pw")
    assert s._login_backoff["delay"] == 600
    monkeypatch.setattr(s, "_do_login", lambda url, e, p: ("acc", "ref"))
    s._login_backoff["until"] = 0.0
    assert s._get_token_via_email("https://sync.test", "a@b", "pw") == "acc"
    assert s._login_backoff["delay"] == 0
    s.reset_token_cache()


# ── B5: Preview nur für die Anzeige ──────────────────────────────────────────

def test_b5_preview_does_not_unlock_has_feature(temp_db, monkeypatch):
    from app.services.feature_service import FeatureService
    svc = FeatureService()
    monkeypatch.setattr(FeatureService, "get_edition", lambda self: "community")
    svc.set_preview_edition("family")
    shown = svc.enabled_features()
    assert shown["preview"] is True and shown["features"]["sync"] is True
    assert svc.has_feature("sync") is False
    assert svc.has_feature("admin_members") is False
    monkeypatch.setattr(FeatureService, "get_edition", lambda self: "plus")
    assert svc.has_feature("sync") is True
    svc.set_preview_edition(None)
