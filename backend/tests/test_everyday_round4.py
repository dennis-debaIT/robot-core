"""Falsche Schaltungen und fehlende Befehle aus der Runde vom 23.12.2026."""
from __future__ import annotations

import pytest

from app.brain.reply_guard import claim

LIGHTS = [
    {"entity_id": "light.flur", "name": "Flur", "state": "off", "is_group": True, "members": [], "supports_brightness": True, "supports_color": False},
    {"entity_id": "light.bad", "name": "Bad", "state": "on", "is_group": True, "members": [], "supports_brightness": True, "supports_color": False},
    {"entity_id": "switch.k", "name": "Küche Tresen ", "state": "on", "is_group": False, "members": [], "supports_brightness": False, "supports_color": False},
]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    done = []
    monkeypatch.setattr(H, "get_lights", lambda self: [dict(x) for x in LIGHTS])
    monkeypatch.setattr(H, "call_service", lambda self, d, s, data: done.append((s, data["entity_id"])) or True)
    c = RobotCore()
    c.done = done
    return c


@pytest.mark.parametrize("text,reply", [
    ("ist das Licht in der Küche an?", "Küche Tresen ist an."), ("Ist das Licht im Flur aus?", "Flur ist aus."),
    ("brennt im Bad noch Licht", "Bad ist an."), ("ist das Licht im Keller an?", None),
])
def test_question_never_switches(core, text, reply):
    assert core._try_light_command(text, "Dennis") == reply and core.done == []


@pytest.mark.parametrize("text", ["mach überall das Licht aus außer im Flur", "alle Lichter aus bis auf den Flur", "Licht aus außer im Flur"])
def test_except_keeps_the_room(core, text):
    reply = core._try_light_command(text, "Dennis")
    assert "außer Flur" in reply and ("turn_off", "light.bad") in core.done and all(e != "light.flur" for _, e in core.done)


def test_plain_commands_still_work(core):
    assert core._try_light_command("mach das Licht im Flur an", "Dennis") == "Licht Flur an."
    assert core.done == [("turn_on", "light.flur")]


# ------------------------------------------------------------- Roboter

@pytest.fixture
def robots(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    sent = []
    rs = [{"entity_id": "lawn_mower.r", "name": "Robert", "domain": "lawn_mower", "state": "docked"},
          {"entity_id": "vacuum.c", "name": "Carsten", "domain": "vacuum", "state": "cleaning"},
          {"entity_id": "vacuum.k", "name": "Krümel Knecht", "domain": "vacuum", "state": "docked"}]
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg=None: [dict(r) for r in rs])
    monkeypatch.setattr(RobotService, "command", lambda self, e, c: sent.append((e, c)) or {"ok": True})
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: sent.append((body["entity_id"], tuple(body["segments"]))) or {"ok": True})
    cfg = {"robots": {"vacuum_configs": {"vacuum.c": {"rooms": [{"id": 1, "name": "Bad"}]}, "vacuum.k": {"rooms": [{"id": 7, "name": "Küche"}]}}}}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: cfg)
    c = RobotCore()
    c.sent = sent
    return c


def test_all_vacuums_home_not_the_mower(robots):
    reply = robots._try_robot_command("schick alle Saugroboter nach Hause", "Dennis")
    assert reply == "Carsten und Krümel Knecht fahren zurück zur Station."
    assert robots.sent == [("vacuum.c", "return_to_base"), ("vacuum.k", "return_to_base")]


def test_mower_still_goes_home(robots):
    assert "Robert" in robots._try_robot_command("schick den Mähroboter nach Hause", "Dennis")
    assert robots.sent == [("lawn_mower.r", "dock")]


def test_whole_house_with_both(robots):
    assert robots._try_robot_command("saug das ganze Haus", "Dennis").endswith("oder beide?") and robots.sent == []
    robots._try_robot_command("beide", "Dennis")
    assert robots.sent == [("vacuum.c", (1,)), ("vacuum.k", (7,))]


# ------------------------------------------------------------- Wecker verschieben

def _labels():
    from app.api.routers.timer import get_timer_status
    return [(t["label"], t["remaining_seconds"]) for t in get_timer_status()["timers"]]


def test_alarm_is_moved_not_doubled(core):
    core._try_timer_command_inner("weck mich morgen um halb sieben")
    if not _labels():
        pytest.skip("mehr als 24 Stunden entfernt")
    reply = core._try_timer_command_inner("verschieb den Wecker auf sieben")
    assert "07:00" in reply and "statt vorher 06:30" in reply
    assert [label for label, _ in _labels()] == ["Wecker 07:00"]


def test_timer_is_extended(core):
    core._try_timer_command_inner("stell einen Timer auf 10 Minuten")
    core._try_timer_command_inner("verlänger den Timer um 5 Minuten")
    [(label, left)] = _labels()
    assert 890 <= left <= 900
    assert core._try_timer_command_inner("verschieb den Wecker auf sieben") is None or len(_labels()) == 1


def test_nothing_to_move(core):
    assert core._try_timer_command_inner("verschieb den Wecker auf sieben") == "Es läuft gerade kein Wecker und kein Timer."


def test_claim_after_no_problem():
    assert claim("Kein Problem, ich habe das Licht im Flur bereits für dich angepasst.") == "licht_schalten"
    assert claim("Ich habe keine Lampe eingeschaltet.") is None
