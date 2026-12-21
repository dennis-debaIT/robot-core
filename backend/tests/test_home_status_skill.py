"""Kurze Hausfragen ohne Sprachmodell (Skill 160_home_status, Probelauf 21.12.)."""
import importlib

import pytest

hs = importlib.import_module("app.skills.160_home_status")


@pytest.mark.parametrize("text,expected", [
    ("was ist 12*12?", "Das ergibt 144."),
    ("Was ist 12 × 12", "Das ergibt 144."),
    ("Was ist 21 geteilt durch drei", "Das ergibt 7."),
    ("was ist denn die Quadratwurzel aus 9", "Das ergibt 3."),
    ("wie viel ist 7 plus 5 mal 2", "Das ergibt 17."),
    ("was ist 10 durch 4", "Das ergibt 2,5."),
    ("was ist 3 durch 0", "Durch null kann man nicht teilen."),
])
def test_math(text, expected):
    assert hs.math_answer(text) == expected


@pytest.mark.parametrize("text", ["Was ist am 11.09.2001 passiert?", "was ist die 2. Bundesliga",
                                  "was ist 1860 München", "Was ist mit Fabian Holland?", "was ist 2**99999"])
def test_math_ignores_other_questions(text):
    assert hs.math_answer(text) is None


def test_time_and_date(temp_db):
    assert hs.answer("Wie spät ist es?", None).startswith("Es ist ")
    assert hs.answer("Welches Datum ist heute?", None).startswith("Heute ist ")
    assert hs.answer("Welcher Tag ist heute", None).startswith("Heute ist ")


def test_lights_on(monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    monkeypatch.setattr(HomeAssistantProvider, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(HomeAssistantProvider, "get_lights", lambda self: [
        {"name": "Flur", "is_group": True, "state": "on"}, {"name": "Küche", "is_group": True, "state": "off"},
        {"name": "Esszimmer", "is_group": True, "state": "on"}])
    assert hs.lights_answer("welche Lichter sind aktuell eingeschaltet?") == "Eingeschaltet: Flur, Esszimmer."
    assert hs.lights_answer("schalte das Licht an") is None


def test_robot_by_name(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.robot_service import RobotService
    monkeypatch.setattr(RobotService, "list_robots_with_config",
                        lambda self, cfg: [{"entity_id": "lawn_mower.robert", "name": "Robert", "domain": "lawn_mower"}])
    core = RobotCore()
    seen = []
    monkeypatch.setattr(core, "_try_robot_query", lambda q: seen.append(q) or "Robert mäht.")
    assert hs.robot_answer("was macht robert", core) == "Robert mäht."
    assert seen == ["was macht der roboter Robert"]
    assert hs.robot_answer("was macht Bielefeld", core) is None


def test_waste_filters_by_bin(temp_db, monkeypatch):
    from datetime import timedelta
    from app.modules.waste.service import WasteService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.situation_service import now_local
    d = (now_local().date() + timedelta(days=3)).isoformat()
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: {"waste": {"enabled": True}})
    monkeypatch.setattr(WasteService, "get_display_data", lambda self, cfg: {"bins": [
        {"label": "Gelbe Tonne", "date": d}, {"label": "Grüne Tonne", "date": d}, {"label": "Restmüll", "date": d}]})
    reply = hs.waste_answer("Wann wird die grüne Mülltonne abgeholt?")
    assert reply.startswith("Müllabfuhr: Grüne Tonne") and "Gelbe" not in reply
    assert "Gelbe Tonne" in hs.waste_answer("Wann kommt der Müll?")
