"""Hausaufgaben per Sprache (Skill 155_chores, Erika Plus)."""
from __future__ import annotations

import importlib
from datetime import datetime, timezone

import pytest

from app.database.db import get_connection

chore_service = pytest.importorskip("app.modules.chores.service")
skill = importlib.import_module("app.skills.155_chores")


def _person(name):
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        return conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)",
                            (name, now, now)).lastrowid


@pytest.fixture
def setup(temp_db):
    svc = chore_service.ChoreService()
    tasks = {n: svc.create_task(n, points=p)["id"] for n, p in
             [("Müll rausbringen", 2), ("Spülmaschine ausräumen", 1), ("Bad putzen", 3), ("Staubsaugen", 2)]}
    return svc, tasks, _person("Max"), _person("Lena")


def _count(task_id=None):
    with get_connection() as conn:
        q = "SELECT COUNT(*) FROM chore_completions" + (" WHERE task_id=?" if task_id else "")
        return conn.execute(q, (task_id,) if task_id else ()).fetchone()[0]


@pytest.mark.parametrize("text,task", [
    ("Ich habe den Müll rausgebracht", "Müll rausbringen"),
    ("ich hab die Spülmaschine ausgeräumt", "Spülmaschine ausräumen"),
    ("Bad putzen erledigt", "Bad putzen"),
    ("ich habe staubgesaugt", "Staubsaugen"),
])
def test_speaker_logs_completion(setup, text, task):
    _, tasks, max_id, _ = setup
    reply = skill.handle_text(text, "Max")
    assert reply.startswith(f"Eingetragen: {task} für Max")
    assert _count(tasks[task]) == 1


def test_named_person_wins_over_speaker(setup):
    _, tasks, _, lena = setup
    reply = skill.handle_text("Lena hat das Bad geputzt", "Max")
    assert "für Lena" in reply and "3 Punkte" in reply
    with get_connection() as conn:
        assert conn.execute("SELECT person_id FROM chore_completions").fetchone()[0] == lena


@pytest.mark.parametrize("text", [
    "Hat Max den Müll rausgebracht?",
    "Wer hat den Müll rausgebracht",
    "Ich muss noch den Müll rausbringen",
    "Ich habe den Müll nicht rausgebracht",
    "Ich habe meine Hausaufgaben für Mathe gemacht",
    "Ich habe heute eingekauft",
])
def test_no_false_logging(setup, text):
    assert skill.handle_text(text, "Max") is None or "Eingetragen" not in skill.handle_text(text, "Max")
    assert _count() == 0


def test_unknown_speaker_asks_who(setup):
    reply = skill.handle_text("Müll rausbringen erledigt", None)
    assert "Für wen" in reply and _count() == 0


def test_duplicate_within_minutes_is_not_logged_twice(setup):
    skill.handle_text("Ich habe den Müll rausgebracht", "Max")
    reply = skill.handle_text("Müll rausgebracht, erledigt", "Max")
    assert "schon eingetragen" in reply and _count() == 1


def test_ranking_and_points(setup):
    skill.handle_text("Ich habe das Bad geputzt", "Lena")
    skill.handle_text("Ich habe den Müll rausgebracht", "Max")
    assert skill.handle_text("Wer führt bei den Hausaufgaben?", None).startswith("Diese Woche führt Lena mit 3 Punkten")
    assert skill.handle_text("Wie viele Punkte hat Max diese Woche?", None) == "Max hat diese Woche 2 Punkte."
    assert skill.handle_text("wie viele punkte habe ich", "Lena") == "Lena hat diese Woche 3 Punkte."
    assert skill.handle_text("Wie viele Punkte hat Bayern?", None) is None  # Fußball bleibt beim LLM


def test_list_tasks(setup):
    reply = skill.handle_text("Welche Hausaufgaben gibt es?", None)
    assert reply.startswith("Hausaufgaben:") and "Bad putzen (3 Punkte)" in reply


def test_ambiguous_task_is_not_logged(temp_db):
    svc = chore_service.ChoreService()
    svc.create_task("Bad putzen")
    svc.create_task("Bad lüften")
    _person("Max")
    assert skill.match_task("ich habe das bad gemacht", svc.list_tasks()) is None
    assert skill.handle_text("Ich habe das Bad gemacht", "Max").startswith("Das passt zu mehreren Hausaufgaben")


def test_skill_inactive_when_module_disabled(temp_db):
    from app.skills.base import SkillContext
    ctx = SkillContext(message="Ich habe den Müll rausgebracht", captured="", person_name="Max", core=None)
    assert skill.SKILL.can_handle(ctx) is False  # chores.enabled ist standardmäßig aus


def test_real_world_task_names(temp_db):
    names = ["Treppe saugen", "Saugen unter Küchenzeile", "Müll raustragen", "Einkaufen", "Einkaufen klein",
             "Katzenklo saubermachen", "Pflanzen gießen", "Spülmaschine ausräumen", "Wäsche um-/einladen",
             "Wäsche sortieren", "Zimmer aufräumen (15min)", "30 Minuten Gartenarbeit"]
    tasks = [{"id": i, "name": n} for i, n in enumerate(names)]
    m = lambda text: (skill.match_task(text, tasks) or {}).get("name")
    assert m("ich habe die treppe gesaugt") == "Treppe saugen"
    assert m("ich habe unter der küchenzeile gesaugt") == "Saugen unter Küchenzeile"
    assert m("ich habe den müll rausgebracht") == "Müll raustragen"
    assert m("ich habe eingekauft") == "Einkaufen"
    assert m("ich habe klein eingekauft") == "Einkaufen klein"
    assert m("ich habe das katzenklo sauber gemacht") == "Katzenklo saubermachen"
    assert m("ich habe die pflanzen gegossen") == "Pflanzen gießen"
    assert m("ich habe die wäsche eingeladen") == "Wäsche um-/einladen"
    assert m("ich habe die wäsche sortiert") == "Wäsche sortieren"
    assert m("ich habe mein zimmer aufgeräumt") == "Zimmer aufräumen (15min)"
    assert m("ich habe gartenarbeit gemacht") == "30 Minuten Gartenarbeit"
    assert m("ich habe die wäsche gemacht") is None  # mehrdeutig
    assert m("ich habe gesaugt") is None


@pytest.mark.parametrize("text", ["Ich habe eine Katze.", "Ich habe ein Problem mit dem Gartenschlauch.",
                                  "Ich habe gerade keine Zeit"])
def test_statements_are_not_completions(temp_db, text):
    svc = chore_service.ChoreService()
    for n in ("Katzenklo saubermachen", "30 Minuten Gartenarbeit"):
        svc.create_task(n, points=2)
    _person("Max")
    assert skill.handle_text(text, "Max") is None
    assert _count() == 0
