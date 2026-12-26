"""Hausaufgaben: Abgleich mit dem Server, Punktestand, mehrere Aufgaben in einem Satz, zurücknehmen."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta, timezone

import pytest

from app.database.db import get_connection, read_state
from app.services import sync_service as s

service = pytest.importorskip("app.modules.chores.service")
from app.modules.chores import reminders  # noqa: E402

skill = importlib.import_module("app.skills.155_chores")
never_mind = importlib.import_module("app.skills.004_never_mind")


def _iso(hours: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


@pytest.fixture
def home(temp_db, monkeypatch):
    """Zwei Personen, drei Aufgaben und ein nachgebauter Server."""
    server = {"rows": {}, "calls": [], "up": True}

    def call(method, path, body=None, **k):
        server["calls"].append((method, path, body))
        if not server["up"]:
            return None, None
        if method == "POST" and path == "/chores/completions":
            server["rows"][body["id"]] = {**body, "deleted": False}
        if method == "DELETE" and path.startswith("/chores/completions/") and path.rsplit("/", 1)[1] in server["rows"]:
            server["rows"][path.rsplit("/", 1)[1]]["deleted"] = True
        return 200, {"ok": True}

    def request(method, path, body=None, **k):
        if not server["up"]:
            return None
        if method == "GET" and path.startswith("/chores/completions"):
            server["calls"].append((method, path, None))
            return {"completions": [dict(r) for r in server["rows"].values()], "server_time": _iso()}
        return call(method, path, body)[1]
    monkeypatch.setattr(s, "_sync_call", call)
    monkeypatch.setattr(s, "_sync_request", request)
    s.reset_push_cache()
    svc = service.ChoreService()
    now = _iso()
    with get_connection() as conn:
        people = {n: conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)", (n, now, now)).lastrowid for n in ("Max", "Lena")}
    tasks = {n: svc.create_task(n, points=p)["id"] for n, p in (("Müll rausbringen", 2), ("Bad putzen", 3), ("Staubsaugen", 2))}
    server.update(svc=svc, people=people, tasks=tasks)
    return server


def _rows():
    with get_connection() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM chore_completions ORDER BY id")]


def test_entry_keeps_its_identity(home):
    done = home["svc"].log_completion(home["tasks"]["Bad putzen"], home["people"]["Max"])
    assert s.push_chore_completions() == 1 and s.pull_chore_completions() == 0 and len(_rows()) == 1
    key = _rows()[0]["sync_id"]
    assert list(home["rows"]) == [key] and len(key) == 36
    home["rows"][key]["deleted"] = True                          # in der App gelöscht
    assert s.pull_chore_completions() == 1 and _rows() == [] and done["id"]


def test_deleting_an_old_number_spares_another_entry(home):
    """Nach einer Wiederherstellung trägt ein App-Eintrag die Nummer 1, die auf dem Server für einen gelöschten steht."""
    t, p = str(home["tasks"]["Bad putzen"]), str(home["people"]["Max"])
    home["rows"]["app-1"] = {"id": "app-1", "task_id": t, "person_id": p, "completed_at": _iso(-1), "deleted": False}
    s.pull_chore_completions()
    assert _rows()[0]["id"] == 1
    home["rows"]["1"] = {"id": "1", "task_id": t, "person_id": p, "completed_at": _iso(-9), "deleted": True}
    s.pull_chore_completions()
    assert [r["sync_id"] for r in _rows()] == ["app-1"]
    home["rows"]["1"]["deleted"] = False                         # und umgekehrt geht der andere nicht verloren
    s.pull_chore_completions()
    assert {r["sync_id"] for r in _rows()} == {"app-1", "1"}


def test_same_entry_under_two_ids_counts_once(home):
    t, p, at = str(home["tasks"]["Bad putzen"]), str(home["people"]["Max"]), _iso(-1)
    for key in ("app-1", "7"):
        home["rows"][key] = {"id": key, "task_id": t, "person_id": p, "completed_at": at, "deleted": False}
    s.pull_chore_completions()
    assert len(_rows()) == 1


def test_lost_entry_is_sent_again_once_a_day(home):
    home["svc"].log_completion(home["tasks"]["Bad putzen"], home["people"]["Max"])
    s.push_chore_completions()
    s.pull_chore_completions()
    home["rows"].clear()                                         # Server hat ihn verloren
    s.pull_chore_completions()
    assert s.push_chore_completions() == 0 and "since=" in home["calls"][-1][1]
    with get_connection() as conn:
        conn.execute("UPDATE system_state SET value='1' WHERE key=?", (s.CHORE_FULL_KEY,))
    s.pull_chore_completions()
    assert "since=" not in home["calls"][-1][1] and s.push_chore_completions() == 1 and len(home["rows"]) == 1


def test_hidden_without_plus_and_back(home, monkeypatch):
    from app.services import equipment
    on = {"v": True}
    monkeypatch.setattr(equipment, "chores", lambda cfg: on["v"])
    sent = lambda: [b["active"] for m, p, b in home["calls"] if p == "/chores/tasks"]  # noqa: E731
    s.sync_chores({})
    assert sent() == [True] * 3 and all("interval_days" in b for m, p, b in home["calls"] if p == "/chores/tasks")
    on["v"] = False
    home["calls"].clear()
    s.sync_chores({})
    assert sent() == [False] * 3 and all(p == "/chores/tasks" for _, p, _ in home["calls"])
    on["v"] = True
    home["calls"].clear()
    s.sync_chores({})
    assert sent() == [True] * 3


def test_deleted_person_leaves_the_app(home):
    s.push_persons()
    with get_connection() as conn:
        conn.execute("DELETE FROM persons WHERE id=?", (home["people"]["Lena"],))
    home["up"] = False
    s.push_persons()
    home["up"] = True
    s.push_persons()
    s.push_persons()
    assert [p for m, p, _ in home["calls"] if m == "DELETE"].count(f"/persons/{home['people']['Lena']}") == 2
    with get_connection() as conn:
        assert read_state(conn, "__persons_pushed__", []) == [str(home["people"]["Max"])]


def test_double_tap_and_unknown_entry(home, monkeypatch):
    svc, t, p = home["svc"], home["tasks"]["Bad putzen"], home["people"]["Max"]
    assert svc.log_completion(t, p)["id"] == svc.log_completion(t, p)["id"] and len(_rows()) == 1
    monkeypatch.setattr(service, "DOUBLE_TAP", timedelta(0))
    svc.log_completion(t, p)
    assert len(_rows()) == 2                                     # bewusst zweimal gemacht zählt zweimal
    with pytest.raises(service.UnknownEntry):
        svc.log_completion(t, 999)


def test_tie_has_two_winners(home):
    svc, tasks, people = home["svc"], home["tasks"], home["people"]
    svc.log_completion(tasks["Müll rausbringen"], people["Max"])
    svc.log_completion(tasks["Staubsaugen"], people["Lena"])
    assert {x["name"] for x in svc.overall_weekly_stats()["leaders"]} == {"Max", "Lena"}
    assert "Lena und Max gleichauf mit je 2 Punkten" in skill.handle_text("Wer führt bei den Hausaufgaben?", None)
    with get_connection() as conn:
        conn.execute("UPDATE chore_completions SET completed_at=?", (_iso(-24 * 8),))
    fame = svc.weekly_hall_of_fame()
    assert {(x["name"], x["wins"], x["won_weeks"][0]["shared"]) for x in fame["hall_of_fame"]} == {("Max", 1, True), ("Lena", 1, True)}


def test_deleted_task_keeps_its_points(home):
    home["svc"].log_completion(home["tasks"]["Bad putzen"], home["people"]["Max"])
    home["svc"].delete_task(home["tasks"]["Bad putzen"])
    assert home["svc"].overall_weekly_stats()["leader"]["total_points"] == 3


@pytest.mark.parametrize("text,reply,rows", [
    ("Ich habe den Müll rausgebracht und das Bad geputzt", "Eingetragen: Müll rausbringen für Max und Bad putzen für Max, 5 Punkte.", {("Müll rausbringen", "Max"), ("Bad putzen", "Max")}),
    ("Max und Lena haben das Bad geputzt", "Eingetragen: Bad putzen für Max und Lena, je 3 Punkte.", {("Bad putzen", "Max"), ("Bad putzen", "Lena")}),
    ("Lena hat das Bad geputzt und ich habe den Müll rausgebracht", "Eingetragen: Bad putzen für Lena und Müll rausbringen für Max, 5 Punkte.", {("Bad putzen", "Lena"), ("Müll rausbringen", "Max")}),
    ("Ich habe das Bad geputzt und war einkaufen", "Eingetragen: Bad putzen für Max, 3 Punkte.", {("Bad putzen", "Max")}),
])
def test_several_in_one_sentence_and_back(home, monkeypatch, text, reply, rows):
    assert skill.handle_text(text, "Max") == reply
    names = lambda: {(next(n for n, i in home["tasks"].items() if i == r["task_id"]), next(n for n, i in home["people"].items() if i == r["person_id"])) for r in _rows()}  # noqa: E731
    assert names() == rows
    s.push_chore_completions()
    assert never_mind.undo(reply, "Max").endswith("ist wieder ausgetragen." if len({t for t, _ in rows}) == 1 else "sind wieder ausgetragen.") and _rows() == []
    assert all(r["deleted"] for r in home["rows"].values())


def test_take_back_leaves_older_entries(home):
    home["svc"].log_completion(home["tasks"]["Bad putzen"], home["people"]["Max"])
    with get_connection() as conn:
        conn.execute("UPDATE chore_completions SET completed_at=?", (_iso(-3),))
    assert skill.handle_text("Ich habe das Bad geputzt", "Max").startswith("Eingetragen: Bad putzen für Max, 3 Punkte. Diese Woche sind das 6")        or datetime.now().weekday() == 0
    assert never_mind.undo("Eingetragen: Bad putzen für Max, 3 Punkte. Diese Woche sind das 6 Punkte.", "Max") == "Okay, Bad putzen ist wieder ausgetragen."
    assert len(_rows()) == 1


@pytest.mark.parametrize("start,at,hit", [("17:30", "17:30", True), ("17:30", "22:00", False), ("22:15", "22:15", True), ("22:15", "23:20", False), ("23:30", "23:45", True)])
def test_late_reminder_time_works(start, at, hit):
    assert reminders._in_window(datetime(2026, 12, 27, *map(int, at.split(":"))), start) is hit
