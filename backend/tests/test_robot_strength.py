"""Saugstufe und Wassermenge per Sprache. Es fährt nie ein echter Roboter (clean_segments ist gefälscht)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.services import robot_strength as rs

MODES = [{"key": "sweeping", "cleaning_mode_option": "sweeping", "suction_level": 1, "water_volume": 0},
         {"key": "mopping", "cleaning_mode_option": "mopping", "suction_level": 3, "water_volume": 3},
         {"key": "sweeping_and_mopping", "cleaning_mode_option": "sweeping_and_mopping", "suction_level": 1, "water_volume": 2}]
CFG = {"robots": {"vacuum_configs": {
    "vacuum.berta": {"modes": MODES, "rooms": [{"id": 4, "name": "Flur"}, {"id": 7, "name": "Küche"}]},
    "vacuum.willi": {"modes": MODES, "rooms": [{"id": 5, "name": "Flur"}, {"id": 1, "name": "Bad"}]}}}}


@pytest.fixture
def core(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.modules.watches import online, robot_after
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    robots = [{"entity_id": "vacuum.berta", "name": "Berta", "domain": "vacuum", "state": "docked", "base_state": "docked"},
              {"entity_id": "vacuum.willi", "name": "Willi", "domain": "vacuum", "state": "docked", "base_state": "docked"}]
    c = RobotCore()
    c._robot_choice.clear()
    c._calls, c._robots, c._can = [], robots, [True, True]
    c._gone = {}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: CFG)
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": robots if d == "vacuum" else [{"entity_id": "lawn_mower.max", "name": "Rasenmax", "domain": "lawn_mower"}])
    monkeypatch.setattr(RobotService, "list_robots_with_config", lambda self, cfg: robots)
    monkeypatch.setattr(RobotService, "clean_segments", lambda self, body: c._calls.append(body) or {"ok": True})
    monkeypatch.setattr(RobotService, "strengths", lambda self, e: tuple(c._can))
    monkeypatch.setattr(HomeAssistantService, "get_state", lambda self, e: {"state": "docked"})
    monkeypatch.setattr(robot_after, "busy", lambda e, ha=None: True)
    monkeypatch.setattr(robot_after, "at_station", lambda e, ha=None: False)
    monkeypatch.setattr(online, "_gone_state", lambda e: c._gone.get(e, (False, None)))
    monkeypatch.setattr("time.sleep", lambda s: None)
    return c


@pytest.mark.parametrize("text,suction", [
    ("Berta soll den Flur im Turbo Modus saugen", 3), ("Sauge die Küche im Turbomodus", 3), ("Saug die Küche mit Turbo", 3),
    ("Saug die Küche mit voller Kraft", 3), ("Saug die Küche auf höchster Stufe", 3), ("Kannst du die Küche auf Turbo saugen?", 3),
    ("Saug die Küche auf voller Pulle", 3), ("Die Küche bitte mit maximaler Saugkraft saugen", 3), ("Saug die Küche auf Stufe 4", 3),
    ("Saug die Küche stark", 2), ("Saug die Küche mit starker Saugkraft", 2), ("Saug die Küche bitte kräftig", 2),
    ("Saug die Küche auf normaler Stufe", 1), ("Saug die Küche im Standardmodus", 1),
    ("Saug die Küche leise", 0), ("Saug die Küche, aber nicht so laut", 0), ("Saug die Küche im Flüstermodus", 0), ("Saug die Küche so leise wie möglich", 0),
    ("Saug die Küche", 1), ("Saug die Küche ganz normal", 1),
])
def test_suction(core, text, suction):
    core._try_robot_command(text)
    [body] = core._calls
    assert (body["entity_id"], body["cleaning_mode_option"], body["suction_level"]) == ("vacuum.berta", "sweeping", suction)


@pytest.mark.parametrize("text,mode,water", [
    ("Wische die Küche nass", "mopping", 3), ("Wisch die Küche feucht", "mopping", 2), ("Wisch die Küche nur leicht feucht", "mopping", 1),
    ("Küche nasswischen", "mopping", 3), ("Wisch die Küche mit wenig Wasser", "mopping", 1), ("Wisch die Küche, aber nicht so nass", "mopping", 1),
    ("Wisch die Küche", "mopping", 3), ("Sauge und wische die Küche nass", "sweeping_and_mopping", 3)])
def test_water(core, text, mode, water):
    core._try_robot_command(text)
    [body] = core._calls
    assert (body["cleaning_mode_option"], body["water_volume"]) == (mode, water)


def test_she_says_what_she_set(core):
    say = core._try_robot_command
    assert say("Berta soll den Flur im Turbo Modus saugen") == "Berta fährt jetzt los und wird den Flur im Turbo-Modus saugen."
    assert say("Saug und wisch die Küche leise und nass") == "Berta fährt jetzt los und wird die Küche leise saugen und nass wischen."
    assert say("Saug die Küche zweimal stark") == "Berta fährt jetzt los und wird die Küche in zwei Durchgängen mit starker Saugkraft saugen."
    assert say("Saug die Küche") == "Berta fährt jetzt los und wird die Küche saugen."


def test_what_does_not_fit_is_said(core):
    assert core._try_robot_command("Wisch die Küche im Turbo Modus").endswith("die Küche wischen. Eine Saugstufe gibt es beim reinen Wischen nicht.")
    core._can[0] = False
    out = core._try_robot_command("Saug die Küche im Turbo Modus")
    assert out.endswith("die Küche saugen. Die Saugstufe kann ich bei Berta nicht einstellen, es gilt seine eigene.") and core._calls[-1]["suction_level"] == 1


@pytest.mark.parametrize("answer", ["Berta", "Berta bitte"])
def test_strength_survives_the_question(core, answer):
    assert "welcher soll fahren" in core._try_robot_command("Sauge den Flur im Turbo Modus").lower() and core._calls == []
    assert "im Turbo-Modus" in core._try_robot_command(answer) and core._calls[0]["suction_level"] == 3


def test_strength_in_the_answer(core):
    core._try_robot_command("Sauge den Flur")
    core._try_robot_command("Berta im Turbo Modus")
    assert core._calls[0]["suction_level"] == 3


@pytest.mark.parametrize("text", ["Wenn Berta fertig ist soll er den Flur im Turbo Modus saugen", "wenn berta fertig ist, soll er den Flur im Turbomodus saugen",
                                  "Sobald Berta fertig ist, sauge mit Berta den Flur auf Turbo"])
def test_after_the_current_job(core, text):
    from app.modules.watches import service as ws
    out = core._try_robot_command(text, "Tobias")
    [w] = ws.active()
    a = w["params"]["action"]
    assert core._calls == [] and w["kind"] == "robot_after" and (a["entity_id"], a["segments"], a["cleaning_mode_option"], a["suction_level"]) == ("vacuum.berta", [4], "sweeping", 3)
    assert "fährt er gleich wieder los und wird den Flur im Turbo-Modus saugen." in out and w["text"] == "Berta: den Flur im Turbo-Modus saugen"


def test_at_a_time_and_when_away(core):
    from app.modules.watches import service as ws
    core._try_robot_command("Saug die Küche morgen um 10 Uhr leise")
    assert ws.active()[0]["params"]["action"]["suction_level"] == 0
    ws.cancel_id(ws.active()[0]["id"])
    core._robots[0].update(state="unavailable", base_state="unavailable")
    out = core._try_robot_command("Saug die Küche im Turbo Modus")
    assert "schicke ihn los, sobald er wieder da ist" in out and ws.active()[0]["params"]["action"]["suction_level"] == 3 and core._calls == []


def test_names_are_no_levels():
    assert rs.read("saug bei stark", ["Stark"]) == (None, None, "saug bei stark")
    for t in ("im bad ist es nass, wisch mal", "die küche ist stark verschmutzt", "du kannst ruhig saugen", "maximal zwei durchgänge"):
        assert rs.read(t)[:2] == (None, None)
    for s in range(4):
        for w in (None, 1, 2, 3):
            assert rs.read(rs.words(s, w))[:2] == (s, w)


# ── Einstellungen kommen beim Roboter an ─────────────────────────────────

class HA:
    def __init__(self, *states):
        self.states, self.calls = {e: {"entity_id": e, "state": s, "attributes": a} for e, s, a in states}, []

    def get_states(self):
        return list(self.states.values())

    def get_state(self, e):
        return self.states.get(e)

    def call_service(self, domain, service, data):
        self.calls.append((service, data["entity_id"], data.get("option", data.get("value"))))
        if data["entity_id"].endswith("customized_cleaning"):
            self.states["select.berta_cleaning_mode"]["state"] = "sweeping"
        return True


def test_settings_per_room_are_switched_off_first(monkeypatch):
    from app.services.robot_service import RobotService
    monkeypatch.setattr("app.services.robot_service.time.sleep", lambda *_: None)
    ha = HA(("vacuum.berta", "docked", {}), ("sensor.berta_battery_level", "90", {}), ("switch.berta_customized_cleaning", "on", {}), ("select.berta_cleaning_mode", "unavailable", {}),
            ("select.berta_suction_level", "unavailable", {}), ("number.berta_wetness_level", "20", {"min": 1, "max": 32}), ("select.berta_mop_pad_humidity", "unavailable", {}))
    svc = RobotService(ha=ha)
    assert svc.strengths("vacuum.berta") == (True, True)
    svc.clean_segments({"entity_id": "vacuum.berta", "segments": [4], "cleaning_mode_option": "sweeping_and_mopping", "suction_level": 3, "water_volume": 3})
    assert ha.calls[:4] == [("turn_off", "switch.berta_customized_cleaning", None), ("select_option", "select.berta_cleaning_mode", "sweeping_and_mopping"),
                            ("select_option", "select.berta_suction_level", "turbo"), ("set_value", "number.berta_wetness_level", 27)]
    ha.states["switch.berta_customized_cleaning"]["state"] = "off"
    ha.calls.clear()
    svc.clean_segments({"entity_id": "vacuum.berta", "segments": [4], "cleaning_mode_option": "sweeping", "suction_level": 0, "water_volume": 3})
    assert not [c for c in ha.calls if c[0] in ("turn_off", "set_value")]


# ── Ist er erreichbar? ───────────────────────────────────────────────────

def ask(core, text, person="Tobias"):
    from app.skills.base import SkillContext
    return import_module("app.skills.016_reachable").SKILL.handle(SkillContext(text, text, person, core))[0]


@pytest.mark.parametrize("text,start", [
    ("Ist Berta gerade erreichbar?", "Nein, "), ("es Berta gerade erreichbar", "Nein, "), ("Ist Berta wieder online", "Nein, "), ("Kannst du Berta erreichen?", "Nein, "),
    ("Erreichst du Berta?", "Nein, "), ("Hat Berta wieder Verbindung?", "Nein, "), ("Berta online?", "Nein, "), ("Sag mal, ist Berta schon wieder da?", "Nein, "),
    ("Ist Berta noch offline?", "Ja, "), ("Ist Berta immer noch nicht erreichbar?", "Ja, "), ("Hat Berta keine Verbindung?", "Ja, "),
    ("Seit wann ist Berta offline?", "Berta"), ("Wie lange ist Berta schon weg?", "Berta"), ("Warum ist Berta nicht erreichbar?", "Berta")])
def test_reachable_when_gone(core, text, start):
    at = datetime.now(timezone.utc) - timedelta(days=3)
    core._gone["vacuum.berta"] = (True, at.isoformat())
    out = ask(core, text)
    assert out.startswith(start) and "Berta ist gerade nicht erreichbar, seit dem " in out
    assert ".." not in out and ("Den Grund" in out) == text.startswith("Warum")


def test_reachable_when_there(core):
    assert ask(core, "Ist Berta erreichbar?").startswith("Ja, erreichbar. Berta ")
    assert ask(core, "Ist Berta noch offline?") == "Nein, Berta ist gerade erreichbar."
    assert ask(core, "Ist Berta wieder da?") is None                # meint die Station
    assert ask(core, "Sind alle Roboter erreichbar?") == "Berta, Willi und Rasenmax sind alle erreichbar."
    core._gone["vacuum.willi"] = (None, None)
    assert "Home Assistant antwortet" in ask(core, "Ist Willi online?")
    core._gone["lawn_mower.max"] = (True, (datetime.now(timezone.utc) - timedelta(days=9)).isoformat())
    assert ask(core, "Ist der Mäher online?").startswith("Nein, Rasenmax")
    assert ask(core, "Sind alle Roboter erreichbar?").startswith("Nicht erreichbar ist gerade Rasenmax (seit dem")


def test_person_with_a_device_of_the_same_name(core, monkeypatch):
    from app.modules.watches import online
    monkeypatch.setattr(online, "find_device", lambda n, ha=None: {"entity_id": "light.x", "name": n})
    monkeypatch.setattr(type(core), "_person_names", staticmethod(lambda: ["Lina"]))
    assert ask(core, "Ist Lina online?") is None
    assert ask(core, "Ist der Fernseher online?") == "Ja, Fernseher ist erreichbar."


def test_he_means_the_last_one(core):
    from app.database.db import get_connection
    core._gone["vacuum.berta"] = (True, (datetime.now(timezone.utc) - timedelta(days=3)).isoformat())
    assert ask(core, "Ist er erreichbar?") is None
    with get_connection() as conn:
        conn.execute("INSERT INTO conversation_messages (role, message, person_name, created_at) VALUES ('assistant','Berta saugt gerade.','Tobias',?)", (datetime.now(timezone.utc).isoformat(),))
    assert ask(core, "Ist er noch erreichbar?").startswith("Nein, Berta")


@pytest.mark.parametrize("text", ["Sag Bescheid, wenn Berta wieder online ist", "Bist du online?", "Ist das Internet weg?", "Ist die Kamera Garten erreichbar?", "Ist Lina weg?",
                                  "Ist Home Assistant erreichbar?", "Ist die Milch weg?", "Bin ich online?", "Ist Berta fertig?"])
def test_other_questions_pass(core, text, monkeypatch):
    from app.modules.watches import online
    monkeypatch.setattr(online, "find_device", lambda n, ha=None: {"entity_id": "light.lina", "name": "Lina Lampe"})
    assert ask(core, text) is None


# ── Nur für diesen Auftrag ───────────────────────────────────────────────

def test_only_the_wish_changes_water_stays_as_set_up(core):
    core._try_robot_command("Saug und wisch die Küche im Turbo Modus")
    core._try_robot_command("Saug und wisch die Küche")
    assert [(b["suction_level"], b["water_volume"]) for b in core._calls] == [(3, 2), (1, 2)]


@pytest.fixture
def berta(temp_db, monkeypatch):
    from app.modules.watches import robot_after, robot_restore
    from app.services.robot_service import RobotService
    monkeypatch.setattr("app.services.robot_service.time.sleep", lambda *_: None)
    ha = HA(("vacuum.berta", "docked", {}), ("sensor.berta_battery_level", "90", {}), ("switch.berta_customized_cleaning", "off", {}), ("select.berta_cleaning_mode", "sweeping", {}), ("select.berta_suction_level", "standard", {}))
    ha.busy = True
    monkeypatch.setattr(robot_after, "busy", lambda e, h=None: ha.busy)

    def run(level):
        RobotService(ha=ha).clean_segments({"entity_id": "vacuum.berta", "segments": [4], "cleaning_mode_option": "sweeping", "suction_level": level})
        ha.states["select.berta_suction_level"]["state"] = RobotService._SUCTION_OPTIONS[level]
        ha.calls.clear()
    ha.run = run
    ha.later = lambda m: robot_restore.check(ha, datetime.now(timezone.utc) + timedelta(minutes=m))
    return ha


def test_level_goes_back_after_the_run(berta):
    berta.run(3)
    assert berta.later(1) == 0 and berta.later(30) == 0 and berta.calls == []      # er fährt noch
    berta.busy = None
    assert berta.later(40) == 0                                                     # gerade nicht erreichbar
    berta.busy = False
    assert berta.later(60) == 1 and berta.calls == [("select_option", "select.berta_suction_level", "standard")] and berta.later(61) == 0


def test_first_state_counts_and_own_changes_stay(berta):
    berta.run(3)
    berta.run(0)
    berta.busy = False
    assert berta.later(60) == 1 and berta.calls[0][2] == "standard"
    berta.states["select.berta_suction_level"]["state"] = "standard"
    berta.run(3)
    berta.states["select.berta_suction_level"]["state"] = "strong"                  # jemand hat selbst umgestellt
    assert berta.later(60) == 0 and berta.calls == [] and berta.later(90) == 0


def test_settings_per_room_come_back(berta):
    berta.states["switch.berta_customized_cleaning"]["state"] = "on"
    berta.run(3)
    berta.states["switch.berta_customized_cleaning"]["state"] = "off"
    berta.busy = False
    assert berta.later(60) == 2 and berta.calls[-1][:2] == ("turn_on", "switch.berta_customized_cleaning")


@pytest.fixture
def set_up(berta, monkeypatch):
    from app.services.integration_config_service import IntegrationConfigService
    cfg = {"robots": {"vacuum_configs": {"vacuum.berta": {"modes": [{"key": "sweeping", "cleaning_mode_option": "sweeping", "suction_level": 1}]}}}}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: cfg)
    berta.states["select.berta_suction_level"]["state"] = "turbo"                   # Rest einer früheren Fahrt
    return berta


def test_normal_run_does_not_bring_turbo_back(set_up):
    set_up.run(1)
    set_up.busy = False
    assert set_up.later(60) == 0 and set_up.calls == []


def test_back_to_what_is_set_up(set_up):
    set_up.run(3)
    set_up.busy = False
    assert set_up.later(60) == 1 and set_up.calls[0][2] == "standard"


def test_normal_run_after_a_turbo_run(set_up):
    set_up.run(3)
    set_up.run(1)
    set_up.busy = False
    assert set_up.later(60) == 0 and set_up.calls == []


@pytest.fixture
def two_step(core, monkeypatch):
    """Berta kann erst saugen und dann wischen, Willi nur beides in einem Zug."""
    from app.services.integration_config_service import IntegrationConfigService
    both = MODES + [{"key": "mopping_after_sweeping", "cleaning_mode_option": "mopping_after_sweeping", "suction_level": 1, "water_volume": 2}]
    vc = CFG["robots"]["vacuum_configs"]
    cfg = {"robots": {"vacuum_configs": {**vc, "vacuum.berta": {**vc["vacuum.berta"], "modes": both}}}}
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: cfg)
    return core


@pytest.mark.parametrize("text", [
    "Berta soll die Küche erst saugen und dann wischen", "Die Küche erst saugen und dann wischen", "Küche saugen, danach wischen",
    "Sauge erst die Küche und wische sie danach", "Wische die Küche nach dem Saugen", "Putze die Küche, aber erst saugen und dann wischen"])
def test_first_vacuum_then_mop(two_step, text):
    said = two_step._try_robot_command(text)
    assert two_step._calls[0]["cleaning_mode_option"] == "mopping_after_sweeping" and "erst saugen und dann wischen" in said


def test_both_at_once_stays(two_step):
    assert "erst" not in two_step._try_robot_command("Putze die Küche") and two_step._calls[0]["cleaning_mode_option"] == "sweeping_and_mopping"


def test_robot_without_that_mode_says_so(two_step):
    said = two_step._try_robot_command("Willi soll das Bad erst saugen und dann wischen")
    assert two_step._calls[0]["cleaning_mode_option"] == "sweeping_and_mopping" and "in einem Zug" in said


def test_he_shall_asks_for_the_room(two_step):
    assert "Welche Räume" in two_step._try_robot_command("Er soll erst saugen und dann wischen") and two_step._calls == []
    two_step._try_robot_command("Küche")
    assert two_step._calls[0]["cleaning_mode_option"] == "mopping_after_sweeping"
    assert "Welche Räume" not in (two_step._try_robot_command("Er soll den Hof saugen") or "")
