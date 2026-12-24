"""Funde aus der zweiten Runde vom 24.12.2026."""
from __future__ import annotations

from datetime import datetime, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.brain import command_tool
from app.brain.reply_guard import WEB, Gate, web_question

world = import_module("app.skills.055_world_time")
change = import_module("app.skills.059_calendar_change")
radio = import_module("app.skills.035_radio")
shopping = import_module("app.skills.145_shopping_list")
NOON = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def test_world_time(monkeypatch):
    monkeypatch.setitem(world._zones, "new york", ("America/New_York", "New York"))
    monkeypatch.setitem(world._zones, "auckland", ("Pacific/Auckland", "Auckland"))
    assert world.answer("Wie spät ist es in New York?", NOON) == "In New York ist es 07:00 Uhr."
    assert world.answer("wie viel Uhr ist es in Auckland", NOON) == "In Auckland ist es 01:00 Uhr am nächsten Tag."
    assert world.answer("wie spät ist es gerade in Japan?", NOON).startswith("In Tokio ist es 21:00")
    for t in ("Wie spät ist es?", "In wie viel Minuten ist es 18 Uhr?", "wie spät ist es in 20 Minuten", "wie spät ist es in einer Stunde"):
        assert world.answer(t, NOON) is None


@pytest.mark.parametrize("text,hit", [
    ("Verschieb den Friseur auf Dienstag", True), ("Lösch den Termin morgen", True), ("sag den Zahnarzttermin ab", False), ("sag den Termin morgen ab", True),
    ("kannst du den Termin verschieben?", True), ("verschieb den Wecker auf sieben", False), ("Sag mir den nächsten Termin", False),
    ("trag einen Termin ein", False), ("lösch alle Erinnerungen", False), ("verschieb das Sofa nach links", False),
])
def test_calendar_change_is_honest(text, hit):
    assert bool(change._handle(SimpleNamespace(message=text))[0]) == hit


def test_web_question():
    for t in ("Wann spielt Bayern?", "was gibt es heute im Fernsehen?", "Wer hat das Dschungelcamp gewonnen?"):
        assert web_question(t)
    for t in ("Wer hat an der Tür geklingelt?", "Wo ist mein Handy?", "Hast du verstanden was ich gesagt habe?", "Erzähl mir einen Witz", "Warum?",
              "Ist noch Wäsche in der Maschine?", "wie geht es dir"):
        assert not web_question(t)


def test_gate_searches_instead_of_giving_up():
    for said in ("Ich kann das leider nicht sagen, da mir die Spieltermine nicht vorliegen. Möchtest du, dass ich suche?", "Das weiß ich leider nicht. Soll ich nachsehen?"):
        g = Gate(web=True)
        assert g.push(said) + g.finish() == "" and g.tool == WEB
    g = Gate(web=True)
    text = "Bayern spielt am Samstag. Das weiß ich genau."
    assert g.push(text) + g.finish() == text and g.tool is None
    g = Gate()
    assert "nicht" in g.push("Das weiß ich leider nicht. ") + g.finish()


def test_condition_is_not_dropped():
    assert not command_tool.relevant("Fahr den Saugroboter erst los, wenn wir weg sind", robots=[])
    assert command_tool.relevant("Fahr den Saugroboter bitte los", robots=[])


def test_heating_is_not_the_car(monkeypatch):
    monkeypatch.setattr(command_tool, "_house", lambda: ([], [], ["Dacia"]))
    assert not command_tool.fits("heize das Auto vor", "Mach die Heizung wärmer")
    assert command_tool.fits("heize das Auto vor", "Mach den Dacia mal schön warm") and command_tool.fits("heize das Auto vor", "heiz schon vor")


def test_car_place_and_preheat():
    from app.integrations.robot_core import RobotCore as R
    assert R._VEHICLE_CLIMATE_PATTERN.search("Heiz mal das Auto vor") and R._VEHICLE_CLIMATE_PATTERN.search("heize das Auto vor")
    for t in ("Wo steht das Auto?", "Ist das Auto abgeschlossen?", "Wieviel hat das Laden vom Auto gekostet?"):
        assert R._VEHICLE_TROUBLE.search(t)
    assert not R._VEHICLE_TROUBLE.search("Wie voll ist das Auto geladen?")


def test_radio_answers(temp_db):
    say = lambda t: radio._handle(SimpleNamespace(message=t, client_id=None))[0]
    assert "nur Radiosender" in say("Spiel was von Queen") and "keine Musik" in say("Mach die Musik aus")


def test_shopping_read():
    assert shopping._READ.search("Was hab ich noch auf der Einkaufsliste?") and shopping._READ.search("was brauchen wir laut Einkaufsliste")


def test_which_day(temp_db):
    status = import_module("app.skills.160_home_status")
    assert status.answer("Was ist heute für ein Tag?", None).startswith("Heute ist ")


def test_football_waits_only_once(temp_db, monkeypatch):
    import urllib.request
    from app.search.providers.football import FootballProvider as F
    calls = []

    def fail(*a, **k):
        calls.append(1)
        raise TimeoutError
    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(F, "_down_until", 0.0)
    for _ in range(4):
        assert F()._get_list("getbltable/bl2/2026", timeout=6) is None
    assert len(calls) == 1


def test_month_uses_the_sum(monkeypatch):
    from app.brain import compact_prompt as C
    from app.brain import tools as T
    monkeypatch.setattr(T, "execute", lambda call, ctx, tools=None: "DATEN:\n01.12.2026: keine Daten\nMi 02.12.2026: Verbrauch 9 kWh\nSumme: Verbrauch 9 kWh")
    line = C._power_history("Wie viel Strom haben wir diesen Monat verbraucht?")
    assert len(line) == 1 and "nur für 1 von 2 Tagen" in line[0] and "Summe" in line[0]


def test_gate_after_lookup_also_searches():
    g = Gate(claims=False, drop_claims=True, web=True)
    assert g.push("Das kann ich gerade nicht sagen, da die Termine fehlen. ") + g.finish() == "" and g.tool == WEB
    g = Gate(claims=False)
    assert g.push("Das kann ich gerade nicht sagen. ") and g.tool is None


def test_short_remove_after_the_list(temp_db, monkeypatch):
    from app.services import sync_service
    items = [{"id": 1, "text": "Milch"}, {"id": 2, "text": "Brot"}]
    monkeypatch.setattr(sync_service, "list_items", lambda: list(items))
    monkeypatch.setattr(sync_service, "delete_item", lambda i: items.pop(next(n for n, x in enumerate(items) if x["id"] == i)))
    never = import_module("app.skills.004_never_mind")
    core = SimpleNamespace(_set_shopping_display_intent=lambda: None)
    say = lambda t: shopping._handle(SimpleNamespace(message=t, person_name="Dennis", core=core))[0]
    monkeypatch.setattr(never, "last_reply", lambda p: "Alles klar.")
    assert say("streich die Milch") is None and len(items) == 2
    monkeypatch.setattr(never, "last_reply", lambda p: "Auf der Einkaufsliste stehen: Milch und Brot.")
    assert "gestrichen: Milch" in say("streich die Milch") and len(items) == 1
    assert "gar nicht" in say("nimm die Eier runter") and say("lösch den Timer") is None


def test_robot_condition(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    cond = import_module("app.skills.138_robot_condition")
    monkeypatch.setattr(cond, "_names", lambda: ["Carsten"])
    core = RobotCore()
    say = lambda t: cond._handle(SimpleNamespace(message=t, core=core))[0]
    for t in ("Fahr den Saugroboter erst los, wenn wir weg sind", "Schick Carsten los, sobald wir aus dem Haus sind", "Wenn wir weg sind, saug bitte die Küche"):
        assert "noch nicht" in say(t)
    for t in ("Sag Bescheid, wenn Carsten fertig ist", "Licht aus, wenn Carsten fertig ist", "saug die Küche", "was macht der Saugroboter, wenn er voll ist?",
              "ich freue mich, wenn du saugst"):
        assert say(t) is None


def test_day_without_month():
    from datetime import date
    from app.services.household_plans import period
    assert period("Was steht am 27. an?", date(2026, 12, 24))[:2] == (date(2026, 12, 27),) * 2
    assert period("was steht am 3. an", date(2026, 12, 24))[0] == date(2027, 1, 3)
    assert period("Was machen wir am 27.12.?", date(2026, 12, 24))[0] == date(2026, 12, 27)


def test_what_is_on_it(temp_db, monkeypatch):
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "list_items", lambda: [{"id": 1, "text": "Mehl"}])
    never = import_module("app.skills.004_never_mind")
    ctx = SimpleNamespace(message="was steht alles drauf?", person_name="Dennis", core=SimpleNamespace(_set_shopping_display_intent=lambda: None))
    monkeypatch.setattr(never, "last_reply", lambda p: "Auf die Einkaufsliste gesetzt: Mehl.")
    assert shopping._handle(ctx)[0] == "Auf der Einkaufsliste steht: Mehl."
    monkeypatch.setattr(never, "last_reply", lambda p: "Gern geschehen.")
    assert shopping._handle(ctx)[0] is None


def test_match_date_is_looked_up():
    from app.search.service import SearchService
    s = SearchService()
    assert s.needs_search("Wann spielt Bayern?") and s.needs_search("gegen wen spielt Hamburg") and not s.needs_search("wann spielen wir Karten")


def test_unknown_team_is_still_looked_up(monkeypatch):
    from app.search.providers.football import FootballProvider as F
    monkeypatch.setattr(F, "detect_team_in_query", lambda self, q: None)
    assert F().can_handle("Wann spielt Bayern?") and not F().can_handle("wann spielen wir Karten?")
