from datetime import datetime, timezone

from app.database.db import get_connection
from app.services import person_memory_view as pmv

NOW = datetime.now(timezone.utc).isoformat()


def _setup():
    with get_connection() as conn:
        for name in ("Tobias", "Lina"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)", (name, NOW, NOW))
        d = conn.execute("SELECT id FROM persons WHERE name='Tobias'").fetchone()["id"]
        n = conn.execute("SELECT id FROM persons WHERE name='Lina'").fetchone()["id"]
        for pid, trait, val in ((d, "age", "41"), (d, "interest", "Fußball"), (d, "write_calendar_entity", "calendar.x"),
                                (n, "age", "12")):
            conn.execute("INSERT INTO person_profile_facts(person_id, trait_type, value, created_at, updated_at) "
                         "VALUES (?,?,?,?,?)", (pid, trait, val, NOW, NOW))
        for subj, cat, content, status in (("Tobias", "preference", "trinkt Kaffee schwarz", "approved"),
                                           ("Tobias", "interest_signal", "darmstadt", "approved"),
                                           ("Tobias", "general", "mag Gin", "pending"),
                                           ("Lina", "general", "spielt Handball", "approved")):
            conn.execute("INSERT INTO memory_entries(subject, category, content, source, status, created_at) "
                         "VALUES (?,?,?,?,?,?)", (subj, cat, content, "chat", status, NOW))
    return d, n


def _ids(table, where, *args):
    with get_connection() as conn:
        return [r["id"] for r in conn.execute(f"SELECT id FROM {table} WHERE {where}", args).fetchall()]


def test_view_shows_own_data_without_internal_entries(temp_db):
    _setup()
    v = pmv.view("Tobias Baum")   # App-Kontoname → Person
    assert v["person"] == "Tobias"
    assert [(p["label"], p["value"]) for p in v["profile"]] == [("Alter", "41"), ("Interesse", "Fußball")]
    assert [m["text"] for m in v["remembered"]] == ["trinkt Kaffee schwarz"]
    assert [m["text"] for m in v["proposals"]] == ["mag Gin"]
    assert pmv.view("Unbekannt") is None


def test_actions_only_on_own_entries(temp_db):
    d, n = _setup()
    lina_fact = _ids("person_profile_facts", "person_id=?", n)[0]
    lina_mem = _ids("memory_entries", "subject='Lina'")[0]
    assert pmv.act("Tobias", "fact_delete", lina_fact) is False
    assert pmv.act("Tobias", "memory_delete", lina_mem) is False
    assert pmv.act("Tobias", "drop", 1) is False
    own_fact = _ids("person_profile_facts", "person_id=? AND trait_type='age'", d)[0]
    assert pmv.act("Tobias", "fact_delete", own_fact) is True
    pending = _ids("memory_entries", "subject='Tobias' AND status='pending'")[0]
    assert pmv.act("Tobias", "memory_reject", pending) is True
    assert pmv.act("Tobias", "memory_approve", pending) is False   # nicht mehr offen
    v = pmv.view("Tobias")
    assert [p["value"] for p in v["profile"]] == ["Fußball"] and v["proposals"] == []
    assert len(_ids("person_profile_facts", "person_id=?", n)) == 1


def test_relay_uses_account_person_only(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import person_resolve
    _setup()
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: "Tobias" if uid == "u1" else None)
    cfg = {"sync": {"enabled": True, "modules": {"chat": True}}}
    res = erika_relay.execute_command({"type": "memory_view", "user_id": "u1", "payload": {"person_name": "Lina"}},
                                      cfg, {"chat"})
    assert res["ok"] and res["person"] == "Tobias"
    assert erika_relay.execute_command({"type": "memory_view", "user_id": "x", "payload": {}}, cfg, {"chat"})["ok"] is False
    assert erika_relay.execute_command({"type": "memory_view", "user_id": "u1", "payload": {}}, cfg, set())["ok"] is False
