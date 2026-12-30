"""„Wenn Willi fertig ist, soll er danach den Flur saugen.“ Es fährt hier nie ein echter Roboter."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest

MODES = [{"key": k, "cleaning_mode_option": k, "suction_level": 1, "water_volume": 1} for k in ("sweeping", "mopping", "sweeping_and_mopping")]
CFG = {"robots": {"vacuum_configs": {
    "vacuum.willi_wisch": {"modes": MODES, "rooms": [{"id": 6, "name": "Wohnzimmer"}, {"id": 7, "name": "Küche"}, {"id": 8, "name": "HWR"}, {"id": 4, "name": "Flur"}]},
    "vacuum.berta": {"modes": MODES, "rooms": [{"id": 1, "name": "Bad"}, {"id": 2, "name": "Schlafzimmer"}, {"id": 5, "name": "Flur"}]}}}}
ROBOTS = [{"entity_id": "vacuum.willi_wisch", "name": "Willi Wisch", "domain": "vacuum"}, {"entity_id": "vacuum.berta", "name": "Berta", "domain": "vacuum"}]


class House:
    def __init__(self):
        self.ha = {"vacuum.willi_wisch": "cleaning", "vacuum.berta": "docked"}
        self.attrs, self.sent, self.told, self.starts = {}, [], [], True
        self.now = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)

    def tick(self, minutes=1):
        from app.modules.watches import service
        self.now += timedelta(minutes=minutes)
        return service.check_all(CFG)


@pytest.fixture
def house(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.modules.watches import robot_after, service
    from app.services.homeassistant_service import HomeAssistantService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.notification_service import NotificationService
    from app.services.robot_service import RobotService
    h = House()
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg: ROBOTS)

    def clean(self, body):
        h.sent.append((body["entity_id"], body["segments"], body["cleaning_mode_option"]))
        if h.starts:
            h.ha[body["entity_id"]] = "cleaning"
        return {"ok": True}

    monkeypatch.setattr(RobotService, "clean_segments", clean)
    monkeypatch.setattr(RobotService, "_robot_started", lambda self, e: h.starts)
    monkeypatch.setattr(HomeAssistantService, "get_state", lambda self, e: {"state": h.ha[e], "attributes": h.attrs.get(e, {})} if e in h.ha else None)
    monkeypatch.setattr(HomeAssistantService, "get_states", lambda self: [{"entity_id": "sensor.willi_wisch_task_status"}, {"entity_id": "sensor.berta_state"}])
    monkeypatch.setattr(robot_after, "_slugs", {})
    monkeypatch.setattr(HomeAssistantService, "call_service", lambda self, *a: True)
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, text, **k: h.told.append(text))
    monkeypatch.setattr(robot_after, "_utc", lambda: h.now)
    monkeypatch.setattr("time.sleep", lambda s: None)
    h.core, h.active = RobotCore(), service.active
    h.say = lambda text: h.core._try_robot_command(text, "Alex")
    return h


WILLI, BERTA = "vacuum.willi_wisch", "vacuum.berta"


@pytest.mark.parametrize("text,robot,segments,mode", [
    ("kannst du wenn williwisch fertig ist ihn danach losschicken in den HWR zum Putzen", WILLI, [8], "sweeping_and_mopping"),
    ("Wenn Willi fertig ist, soll er danach den Flur saugen", WILLI, [4], "sweeping"),
    ("Sobald Willi Wisch fertig ist, saug bitte noch die Küche", WILLI, [7], "sweeping"),
    ("wisch den HWR, wenn Willi fertig ist", WILLI, [8], "mopping"),
    ("Schick Willi in die Küche, sobald er fertig ist", WILLI, [7], "sweeping_and_mopping"),
    ("Wenn er fertig ist, soll er noch die Küche wischen", WILLI, [7], "mopping"),
    ("Wenn der Saugroboter fertig ist, saug die Küche", WILLI, [7], "sweeping"),
    ("Wenn Willi mit dem Wohnzimmer fertig ist, soll er die Küche saugen", WILLI, [7], "sweeping"),
    ("Wenn das Wohnzimmer fertig ist, saug den Flur", WILLI, [4], "sweeping"),
    ("Nachdem Willi das Wohnzimmer gesaugt hat, soll er in den Flur fahren", WILLI, [4], "sweeping_and_mopping"),
    ("Wenn Willi fertig ist, soll Berta das Bad saugen", BERTA, [1], "sweeping"),
    ("Willi soll danach noch die Küche saugen", WILLI, [7], "sweeping"),
    ("Saug anschließend noch die Küche", WILLI, [7], "sweeping"),
    ("Schick ihn als nächstes in den HWR", WILLI, [8], "sweeping_and_mopping"),
])
def test_waits_and_then_drives(house, text, robot, segments, mode):
    said = house.say(text)
    assert said and said.startswith("Okay, sobald Willi Wisch fertig ist, fährt ") and said.endswith("Du findest das unter Aufträge.")
    assert house.sent == [] and house.tick() == 0
    house.ha[WILLI] = "docked"
    house.tick()
    assert house.sent == []                    # erst eine Minute sicher fertig
    house.tick()
    assert house.sent == [(robot, segments, mode)]
    assert len(house.told) == 1 and "losgefahren" in house.told[0] and not house.active()


def test_sentences(house):
    assert house.say("Wenn Willi fertig ist, soll er danach den Flur saugen") == \
        "Okay, sobald Willi Wisch fertig ist, fährt er gleich wieder los und wird den Flur saugen. Du findest das unter Aufträge."
    assert "fährt Berta los und wird das Bad saugen" in house.say("Wenn Willi fertig ist, soll Berta das Bad saugen")
    from app.modules.watches import service
    assert [i["condition"] for i in service.list_for_app()] == ["Willi Wisch fertig ist"] * 2


@pytest.mark.parametrize("extra", [
    {"attrs": {"cleaning_paused": 1}}, {"attrs": {"washing": True}},          # Ladepause, Wischpads
    {"sensor.willi_wisch_task_status": "room_cleaning"}, {"sensor.willi_wisch_state": "auto_emptying"}])
def test_a_break_is_not_the_end(house, extra):
    house.say("Wenn Willi fertig ist, soll er danach den Flur saugen")
    house.ha[WILLI] = "docked"
    house.attrs[WILLI] = extra.pop("attrs", {})
    house.ha.update(extra)
    for _ in range(4):
        house.tick()
    assert house.sent == []
    house.attrs, house.ha = {}, {WILLI: "docked", BERTA: "docked", "sensor.willi_wisch_task_status": "completed", "sensor.willi_wisch_state": "drying"}
    house.tick(), house.tick()
    assert house.sent == [(WILLI, [4], "sweeping")]


def test_says_when_he_is_only_cleaning_himself(house):
    """30.12.: Die Räume waren fertig, die Wischpads noch nicht. Es sah aus, als wäre der Auftrag vergessen."""
    house.ha.update({WILLI: "returning", "sensor.willi_wisch_task_status": "completed", "sensor.willi_wisch_state": "returning"})
    assert "Vorher macht er sich an der Station noch sauber, das dauert ein paar Minuten." in house.say("Wenn er fertig ist, soll er einmal den Flur saugen")
    house.ha.update({WILLI: "cleaning", "sensor.willi_wisch_state": "washing"})
    house.tick()
    assert house.active()[0]["last_value"] == "Willi Wisch macht sich an der Station noch sauber" and not house.sent
    house.ha.update({WILLI: "docked", "sensor.willi_wisch_state": "drying"})
    house.tick(), house.tick()
    assert house.sent == [(WILLI, [4], "sweeping")]


def test_two_orders_run_one_after_the_other(house):
    house.say("Wenn Willi fertig ist, soll er danach den Flur saugen")
    house.say("Wenn Willi fertig ist, soll er danach die Küche saugen")
    for _ in range(3):
        house.ha[WILLI] = "docked"
        house.tick(), house.tick(), house.tick()
    assert [s for _, s, _ in house.sent] == [[4], [7]]


def test_not_running_offers_to_start(house):
    house.ha[WILLI] = "docked"
    assert house.say("Wenn Willi fertig ist, soll er danach den Flur saugen") == "Willi Wisch fährt gerade nicht. Soll er jetzt gleich den Flur saugen?"
    assert not house.sent and not house.active()
    assert house.say("Ja bitte").startswith("Willi Wisch fährt jetzt los")
    assert house.sent == [(WILLI, [4], "sweeping")]


def test_not_reachable(house):
    house.ha[WILLI] = "unavailable"
    assert "nicht erreichbar" in house.say("Wenn Willi fertig ist, soll er danach den Flur saugen") and not house.active()


def test_stop_drops_the_order(house):
    house.say("Wenn Willi fertig ist, soll er danach den Flur saugen")
    assert house.say("Willi nach Hause") == "Willi Wisch fährt zurück zur Station. Den Auftrag für danach habe ich auch gestrichen."
    assert not house.active()


def test_changed_my_mind(house):
    said = house.say("Wenn Willi fertig ist, soll er danach den Flur saugen")
    skill = import_module("app.skills.004_never_mind")
    house.now = datetime.now(timezone.utc)
    assert skill.undo(said, "Alex") == "Okay, der Auftrag für danach ist gestrichen." and not house.active()


def test_gives_up_and_says_so(house):
    house.say("Wenn Willi fertig ist, soll er danach den Flur saugen")
    house.tick(60 * 13)
    assert not house.sent and "nicht losgeschickt" in house.told[0]


def test_does_not_start(house):
    house.say("Wenn Willi fertig ist, soll er danach den Flur saugen")
    house.ha[WILLI], house.starts = "docked", False
    for _ in range(8):
        house.tick()
    assert len(house.sent) == 3 and len(house.told) == 1 and "Bitte schau nach" in house.told[0]


@pytest.mark.parametrize("text", [
    "Wenn die Waschmaschine fertig ist, saug die Küche", "Wenn Willi fertig ist, sag mir Bescheid", "Wenn der Timer fertig ist, saug die Küche",
    "Wenn Martina zurück ist, saug die Küche", "Was macht Willi danach?", "Saug und wisch danach die Küche"])
def test_other_sentences_are_left_alone(house, text):
    from app.skills.base import SkillContext
    ctx = SkillContext(text, text, "Alex", house.core)
    assert import_module("app.skills.002_robot_after").SKILL.handle(ctx) == (None, None)
    assert not house.active()


def test_question_between_two_robots(house):
    house.ha[BERTA] = "cleaning"
    said = house.say("Wenn der Saugroboter fertig ist, saug die Küche")
    assert said.startswith("Auf wen soll ich warten, Willi Wisch oder Berta?") and not house.active()
    house.say("Wenn Willi fertig ist, saug den Flur")          # den Flur kennen beide: gemeint ist, wer fertig wird
    assert [w["params"]["action"]["entity_id"] for w in house.active()] == [WILLI]
