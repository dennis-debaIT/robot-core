from datetime import datetime, timezone

from app.database.db import get_connection
from app.services import person_memory_view as pmv

NOW = datetime.now(timezone.utc).isoformat()


def _setup():
    with get_connection() as conn:
        for name in ("Dennis", "Nela"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)", (name, NOW, NOW))
        d = conn.execute("SELECT id FROM persons WHERE name='Dennis'").fetchone()["id"]
        n = conn.execute("SELECT id FROM persons WHERE name='Nela'").fetchone()["id"]
        for pid, trait, val in ((d, "age", "41"), (d, "interest", "Fußball"), (d, "write_calendar_entity", "calendar.x"),
                                (n, "age", "12")):
            conn.execute("INSERT INTO person_profile_facts(person_id, trait_type, value, created_at, updated_at) "
                         "VALUES (?,?,?,?,?)", (pid, trait, val, NOW, NOW))
        for subj, cat, content, status in (("Dennis", "preference", "trinkt Kaffee schwarz", "approved"),
                                           ("Dennis", "interest_signal", "darmstadt", "approved"),
                                           ("Dennis", "general", "mag Gin", "pending"),
                                           ("Nela", "general", "spielt Handball", "approved")):
            conn.execute("INSERT INTO memory_entries(subject, category, content, source, status, created_at) "
                         "VALUES (?,?,?,?,?,?)", (subj, cat, content, "chat", status, NOW))
    return d, n


def _ids(table, where, *args):
    with get_connection() as conn:
        return [r["id"] for r in conn.execute(f"SELECT id FROM {table} WHERE {where}", args).fetchall()]


def test_view_shows_own_data_without_internal_entries(temp_db):
    _setup()
    v = pmv.view("Dennis Baum")   # App-Kontoname → Person
    assert v["person"] == "Dennis"
    assert [(p["label"], p["value"]) for p in v["profile"]] == [("Alter", "41"), ("Interesse", "Fußball")]
    assert [m["text"] for m in v["remembered"]] == ["trinkt Kaffee schwarz"]
    assert [m["text"] for m in v["proposals"]] == ["mag Gin"]
    assert pmv.view("Unbekannt") is None


def test_actions_only_on_own_entries(temp_db):
    d, n = _setup()
    nela_fact = _ids("person_profile_facts", "person_id=?", n)[0]
    nela_mem = _ids("memory_entries", "subject='Nela'")[0]
    assert pmv.act("Dennis", "fact_delete", nela_fact) is False
    assert pmv.act("Dennis", "memory_delete", nela_mem) is False
    assert pmv.act("Dennis", "drop", 1) is False
    own_fact = _ids("person_profile_facts", "person_id=? AND trait_type='age'", d)[0]
    assert pmv.act("Dennis", "fact_delete", own_fact) is True
    pending = _ids("memory_entries", "subject='Dennis' AND status='pending'")[0]
    assert pmv.act("Dennis", "memory_reject", pending) is True
    assert pmv.act("Dennis", "memory_approve", pending) is False   # nicht mehr offen
    v = pmv.view("Dennis")
    assert [p["value"] for p in v["profile"]] == ["Fußball"] and v["proposals"] == []
    assert len(_ids("person_profile_facts", "person_id=?", n)) == 1


def test_relay_uses_account_person_only(temp_db, monkeypatch):
    from app.modules.sync import erika_relay
    from app.services import person_resolve
    _setup()
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda uid: "Dennis" if uid == "u1" else None)
    cfg = {"sync": {"enabled": True, "modules": {"chat": True}}}
    res = erika_relay.execute_command({"type": "memory_view", "user_id": "u1", "payload": {"person_name": "Nela"}},
                                      cfg, {"chat"})
    assert res["ok"] and res["person"] == "Dennis"
    assert erika_relay.execute_command({"type": "memory_view", "user_id": "x", "payload": {}}, cfg, {"chat"})["ok"] is False
    assert erika_relay.execute_command({"type": "memory_view", "user_id": "u1", "payload": {}}, cfg, set())["ok"] is False
