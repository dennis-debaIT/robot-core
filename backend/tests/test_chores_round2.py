"""Hausaufgaben per Sprache, zweite Runde: nichts falsch gutschreiben, Vergangenes am richtigen Tag, Fragen beantworten."""
import importlib
from datetime import datetime, timedelta, timezone

import pytest

from app.database.db import get_connection
from app.modules.chores.service import ChoreService

skill = importlib.import_module("app.skills.155_chores")
never_mind = importlib.import_module("app.skills.004_never_mind")
TASKS = (("Treppe saugen", 1, 1), ("Müll raustragen", 1, None), ("Spülmaschine ausräumen", 2, None), ("Einkaufen", 5, None),
         ("Wäsche um-/einladen", 1, None), ("Wäsche sortieren", 2, None), ("30 Minuten Gartenarbeit", 3, None), ("Bad putzen", 3, 7))


@pytest.fixture
def svc(temp_db):
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        for n in ("Max", "Lena"):
            conn.execute("INSERT INTO persons(name, created_at, updated_at) VALUES (?,?,?)", (n, now, now))
    s = ChoreService()
    for n, p, i in TASKS:
        s.create_task(n, points=p, interval_days=i)
    return s


def _rows():
    with get_connection() as conn:
        return [(r["t"], r["p"], r["completed_at"]) for r in conn.execute(
            "SELECT t.name t, p.name p, c.completed_at FROM chore_completions c JOIN chore_tasks t ON t.id=c.task_id JOIN persons p ON p.id=c.person_id ORDER BY c.id")]


@pytest.mark.parametrize("text", [
    "Die Spülmaschine ist fertig", "Der Saugroboter hat die Treppe gesaugt", "Ich habe die Spülmaschine eingeräumt", "Ich habe die Spülmaschine repariert",
    "Ich habe die Wäsche gewaschen", "Oma hat die Treppe gesaugt", "Oma hat das Bad geputzt und die Treppe gesaugt", "Gestern habe ich das Bad geputzt und heute die Treppe gesaugt",
    "Ist die Treppe schon gesaugt?", "Hat Lena das Bad geputzt?", "Muss das Bad geputzt werden?", "Neue Hausaufgabe: Fenster putzen, 3 Punkte"])
def test_nothing_is_credited_by_mistake(svc, text):
    skill.handle_text(text, "Max")
    assert _rows() == []


@pytest.mark.parametrize("text,task,who", [
    ("Ich habe die Spülmaschine ausgeräumt", "Spülmaschine ausräumen", "Max"), ("Lena war einkaufen", "Einkaufen", "Lena"), ("Ich war gestern einkaufen", "Einkaufen", "Max"),
    ("Ich habe die Wäsche umgeladen", "Wäsche um-/einladen", "Max"), ("Ich habe die Wäsche eingeladen", "Wäsche um-/einladen", "Max"),
    ("Ich habe im Garten gearbeitet", "30 Minuten Gartenarbeit", "Max"), ("Trag Bad putzen für Lena ein", "Bad putzen", "Lena")])
def test_credited(svc, text, task, who):
    assert skill.handle_text(text, "Max").startswith("Eingetragen") and [r[:2] for r in _rows()] == [(task, who)]


def test_yesterday_lands_on_yesterday(svc):
    reply = skill.handle_text("Ich habe gestern das Bad geputzt", "Max")
    assert reply == "Eingetragen für gestern: Bad putzen für Max, 3 Punkte."
    age = datetime.now(timezone.utc) - datetime.fromisoformat(_rows()[0][2])
    assert timedelta(hours=23, minutes=59) < age < timedelta(hours=24, minutes=1)
    assert skill.handle_text("Ich habe gestern das Bad geputzt", "Max") == "„Bad putzen“ ist für Max gestern schon eingetragen."
    assert skill.handle_text("Ich habe das Bad geputzt", "Max").startswith("Eingetragen: Bad putzen für Max")      # heute ist ein neuer Eintrag
    assert never_mind.undo(reply, "Max") == "Okay, Bad putzen ist wieder ausgetragen."
    assert len(_rows()) == 1 and datetime.now(timezone.utc) - datetime.fromisoformat(_rows()[0][2]) < timedelta(minutes=1)


def test_weekday_is_the_last_one(svc, monkeypatch):
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2026, 12, 26, 12, tzinfo=timezone.utc))      # Samstag
    assert [skill._days_ago(t) for t in ("am montag", "am samstag", "letzten sonntag", "vorgestern", "heute")] == [(5, "Montag"), (0, "Samstag"), (6, "Sonntag"), (2, "vorgestern"), (0, "")]


def test_spans(monkeypatch):
    from app.services import situation_service
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2026, 1, 1, 12, tzinfo=timezone.utc))
    assert [tuple(x[:10] for x in skill._span(u, b)) for u, b in (("monat", -1), ("monat", 0), ("jahr", -1), ("woche", -1), ("tag", -1))] == [
        ("2025-12-01", "2026-01-01"), ("2026-01-01", "2026-02-01"), ("2025-01-01", "2026-01-01"), ("2025-12-22", "2025-12-29"), ("2025-12-31", "2026-01-01")]


def test_questions(svc):
    ask = lambda t: skill.handle_text(t, "Max")  # noqa: E731
    ask("Lena hat das Bad geputzt")
    assert ask("Wer hat die meisten Punkte diesen Monat?") == "Diesen Monat liegt Lena vorn mit 3 Punkten."
    assert ask("Wie viele Punkte gibt es für Einkaufen?") == "„Einkaufen“ bringt 5 Punkte."
    assert ask("Wie oft hat Lena diesen Monat das Bad geputzt?") == "Diesen Monat ist „Bad putzen“ einmal eingetragen für Lena."
    assert ask("Wie oft habe ich das Bad geputzt?") == "Insgesamt ist „Bad putzen“ noch nie eingetragen für Max."
    assert ask("Ist das Bad schon geputzt?") == "„Bad putzen“ hat zuletzt Lena erledigt, heute."
    assert ask("Was hat Lena heute gemacht?") == "Heute hat Lena erledigt: Bad putzen."
    assert ask("Welche Aufgaben sind fällig?") == "Fällig: Treppe saugen."
    assert ask("Wer war am öftesten Wochensieger?").startswith("Es gibt noch keine")
    assert ask("Lösch den letzten Eintrag bei den Hausaufgaben").startswith("Für Max ist seit gestern keine") and len(_rows()) == 1
    assert skill.handle_text("Lösch den letzten Eintrag bei den Hausaufgaben", "Lena") == "Okay, Bad putzen für Lena ist wieder ausgetragen." and _rows() == []
