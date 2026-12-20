"""Saugroboter per Sprache: Raum → passender Roboter, Reinigungsart, Durchgänge,
Uhrzeit als Auftrag. Es fährt hier nie ein echter Roboter (clean_segments ist gefälscht)."""
from __future__ import annotations

import pytest

MODES = [{"key": "sweeping", "cleaning_mode_option": "sweeping", "suction_level": 1, "water_volume": 0},
         {"key": "mopping", "cleaning_mode_option": "mopping", "suction_level": 3, "water_volume": 3},
         {"key": "sweeping_and_mopping", "cleaning_mode_option": "sweeping_and_mopping", "suction_level": 1, "water_volume": 3}]
CFG = {"robots": {"vacuum_configs": {
    "vacuum.krumel_knecht": {"modes": MODES + [{"key": "mopping_after_sweeping", "cleaning_mode_option": "mopping_after_sweeping"}],
                             "rooms": [{"id": 5, "name": "Esszimmer"}, {"id": 6, "name": "Wohnzimmer"},
                                       {"id": 7, "name": "Küche"}, {"id": 4, "name": "Flur"}]},
    "vacuum.carsten_carsten": {"modes": MODES, "rooms": [{"id": 1, "name": "Bad"}, {"id": 2, "name": "Schlafzimmer"},
                                                         {"id": 5, "name": "Flur"}]},
}}}
ROBOTS = [{"entity_id": "vacuum.krumel_knecht", "name": "Krümel Knecht", "domain": "vacuum"},
          {"entity_id": "vacuum.carsten_carsten", "name": "Carsten", "domain": "vacuum"}]


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    calls = []
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg: ROBOTS)
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: calls.append(body) or {"ok": True})
    c = RobotCore()
    c._calls = calls
    return c


def _one(core):
    [body] = core._calls
    return body["entity_id"], body["segments"], body["cleaning_mode_option"], body["cleaning_times"]


def test_clean_kitchen_twice_picks_robot_by_room_and_mops(core):
    reply = core._try_robot_command("reinige die Küche doppelt")
    assert _one(core) == ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)
    assert reply == "Krümel Knecht fährt jetzt los und wird Küche in zwei Durchgängen saugen und wischen."
    assert core._calls[0]["water_volume"] == 3


def test_vacuum_living_room_only_sucks(core):
    core._try_robot_command("sauge das Wohnzimmer")
    assert _one(core) == ("vacuum.krumel_knecht", [6], "sweeping", 1)


def test_bedroom_infinitive_goes_to_carsten(core):
    reply = core._try_robot_command("das Schlafzimmer reinigen")
    assert _one(core) == ("vacuum.carsten_carsten", [2], "sweeping_and_mopping", 1)
    assert reply.startswith("Carsten fährt jetzt los")


@pytest.mark.parametrize("text,expect", [
    ("wisch die Küche", ("vacuum.krumel_knecht", [7], "mopping", 1)),
    ("putz das Badezimmer dreimal", ("vacuum.carsten_carsten", [1], "sweeping_and_mopping", 3)),
    ("saug und wisch danach das Esszimmer", ("vacuum.krumel_knecht", [5], "mopping_after_sweeping", 1)),
    ("Carsten soll den Flur saugen", ("vacuum.carsten_carsten", [5], "sweeping", 1)),
    ("reinige die Küche in 2 Durchgängen", ("vacuum.krumel_knecht", [7], "sweeping_and_mopping", 2)),
])
def test_variants(core, text, expect):
    core._try_robot_command(text)
    assert _one(core) == expect


def test_rooms_of_two_robots_send_both(core):
    reply = core._try_robot_command("sauge Küche und Schlafzimmer")
    assert sorted(b["entity_id"] for b in core._calls) == ["vacuum.carsten_carsten", "vacuum.krumel_knecht"]
    assert "Krümel Knecht" in reply and "Carsten" in reply


def test_same_room_name_on_two_robots_asks(core):
    reply = core._try_robot_command("sauge den Flur")
    assert core._calls == [] and "welcher soll fahren" in reply


@pytest.mark.parametrize("text", ["wurde die Küche gesaugt?", "wann hat Carsten das Bad gereinigt",
                                  "ist die Küche gewischt"])
def test_questions_do_not_start(core, text):
    core._try_robot_command(text)
    assert core._calls == []


def test_time_becomes_task_and_runs_later(core):
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    from app.modules.watches import service as ws
    reply = core._try_robot_command("sauge das Wohnzimmer um 14 Uhr", "Dennis")
    assert core._calls == [] and "um 14:00 Uhr fährt Krümel Knecht los" in reply
    [w] = ws.active()
    assert w["kind"] == "time" and w["params"]["action"]["type"] == "robot_clean"
    with get_connection() as conn:
        conn.execute("UPDATE watches SET params=json_set(params, '$.at', ?)",
                     ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    assert ws.check_all(CFG) == 1
    assert _one(core) == ("vacuum.krumel_knecht", [6], "sweeping", 1)


def test_unknown_condition_does_not_start(core):
    reply = core._try_robot_command("sauge das Wohnzimmer wenn wir weg sind")
    assert core._calls == [] and "kein Roboter losgefahren" in reply


@pytest.mark.parametrize("text,entity", [
    ("Reinige die Küche doppelt", "vacuum.krumel_knecht"),
    ("Sauge das Wohnzimmer.", "vacuum.krumel_knecht"),
    ("Das Schlafzimmer reinigen", "vacuum.carsten_carsten"),
])
def test_chat_reaches_robot_skill(core, monkeypatch, text, entity):
    monkeypatch.setattr(core, "get_status", lambda: {})
    monkeypatch.setattr(core, "preview_chat_prompt", lambda *a, **k: "")
    result = core.chat(text)
    assert "fährt jetzt los" in result["reply"]
    assert [b["entity_id"] for b in core._calls] == [entity]
