"""Gespräch vom 21.12.: Kilometerstand und Antwort auf Erikas Nachfrage."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.integrations.robot_core import RobotCore


@pytest.fixture()
def core(temp_db, monkeypatch):
    from app.modules.vehicles.service import VehicleService
    dacia = {"id": "dacia", "label": "Dacia", "battery": {"state": "82"}, "range": {"state": "114", "unit": "km"},
             "odometer": {"state": "19030", "unit": "km"}}
    monkeypatch.setattr(VehicleService, "list_vehicles", lambda self, cfg: {"vehicles": [dacia]})
    c = RobotCore()
    c._test_vehicle = dacia
    return c


@pytest.mark.parametrize("q", ["wie ist der Kilometerstand beim Dacia", "wie viel Kilometer ist der Dacia gefahren",
                               "Wie viele km hat das Auto schon runter?"])
def test_odometer(core, q):
    assert core._try_vehicle_query(q) == "Der Dacia hat 19030 Kilometer auf dem Tacho."


def test_range_and_battery_stay(core):
    for q in ("wie viele Kilometer kann ich noch fahren", "wie viel Kilometer schafft der Dacia",
              "wie ist der Akku vom Dacia"):
        assert "82 Prozent Akku" in core._try_vehicle_query(q), q
    assert "weiß ich nicht" in core._try_vehicle_query("wie viel Kilometer ist der Dacia heute gefahren")
    core._test_vehicle["odometer"] = {"state": "unavailable"}
    assert "kenne ich gerade nicht" in core._try_vehicle_query("Kilometerstand Dacia")


def _asked(person="Dennis", minutes_ago=1):
    from app.database.db import get_connection
    from app.modules.threads import service as ts
    ts.create(person, "NJOY - Mashup", kind="termin", days=0)
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    q = "Wie ist es gelaufen: NJOY - Mashup?"
    with get_connection() as conn:
        conn.execute("UPDATE threads SET last_asked_at=?, asked_count=1", (at,))
        conn.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES (?,?,?,?)",
                     ("assistant", person, q, at))


def test_answer_to_followup_is_no_football_search(core, monkeypatch):
    from app.search.providers.football import FootballProvider
    monkeypatch.setattr(FootballProvider, "search", lambda self, q: {"snippet": "Tabelle der 2. Bundesliga"})
    text = "unentschieden ausgegangen, leider"
    assert core._try_template_search(text, "Dennis")[0] == "Tabelle der 2. Bundesliga"   # ohne Nachfrage wie bisher
    _asked()
    assert core._try_template_search(text, "Dennis") == (None, None)
    assert core._try_template_search(text, "Christin")[0]                    # andere Person
    assert not core._answers_followup("Wer hat gestern gewonnen?", "Dennis")  # eigene Frage
    assert not core._answers_followup(text, None)


def test_followup_expires(core):
    _asked(minutes_ago=45)
    assert not core._answers_followup("ganz gut, wir haben gewonnen!", "Dennis")
