"""Winterschlaf für Mähroboter. Es fährt nie ein echter Roboter."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.modules.robots import winter
from app.services import robot_status

JAN = datetime(2027, 1, 10, 12, tzinfo=timezone.utc)
APR = datetime(2027, 4, 3, 12, tzinfo=timezone.utc)


def mower(state="unavailable", eid="lawn_mower.willi", name="Willi"):
    return {"entity_id": eid, "domain": "lawn_mower", "name": name, "state": state, "base_state": state, "last_changed": "2026-12-17T09:00:00+00:00"}


def seen(state, now):
    r = mower(state)
    winter.apply([r], now)
    return r


def test_sleeping_replaces_unreachable(temp_db):
    assert "winter" not in seen("unavailable", JAN)
    winter.put(mower(), True)
    r = seen("unavailable", JAN)
    assert r["state"] == "winter_sleep" and r["winter"]["since"].startswith("2026-12-17")
    assert robot_status.short(None, r) == {"status_text": "Macht Winterschlaf", "status_kind": "ok", "status_detail": "seit dem 17.12."}
    assert robot_status.line(None, r) == "Willi macht Winterschlaf, seit dem 17.12"


def test_charging_in_winter_does_not_wake_him(temp_db):
    winter.put(mower(), True)
    seen("unavailable", JAN)
    assert seen("docked", JAN + timedelta(days=9))["winter"]
    assert "winter" not in seen("mowing", JAN + timedelta(days=9)) and winter.asleep("lawn_mower.willi") is None


def test_wakes_in_spring(temp_db):
    winter.put(mower("docked"), True)
    assert seen("docked", APR)["winter"]                                # noch gar nicht ausgeschaltet
    seen("unavailable", APR)
    assert seen("docked", APR + timedelta(hours=1))["winter"]           # Neustart von Home Assistant
    seen("unavailable", APR)
    assert "winter" not in seen("docked", APR + timedelta(days=2))


def test_unknown_is_no_waking(temp_db):
    winter.put(mower(), True)
    winter._save({"lawn_mower.willi": {**winter.asleep("lawn_mower.willi"), "off": "2026-12-17T09:00:00+00:00"}})
    assert seen("unknown", APR)["winter"]


@pytest.fixture
def ask(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.services import equipment
    from app.skills.base import SkillContext
    bots = [mower()]

    def robots(cfg, domain="vacuum"):
        out = [dict(r) for r in bots] if domain == "lawn_mower" else []
        winter.apply(out, JAN)
        return out
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(equipment, "robots", robots)
    monkeypatch.setattr(RobotCore, "_person_names", staticmethod(lambda *a, **k: ["Tobias"]))
    core = RobotCore()
    say = lambda t: import_module("app.skills.016_winter_sleep").SKILL.handle(SkillContext(t, t, "Tobias", core))[0]  # noqa: E731
    say.bots = bots
    return say


@pytest.mark.parametrize("text", ["Willi macht Winterschlaf", "Willi macht gerade Winterschlaf", "Der Mähroboter ist im Winterschlaf", "Schick den Mäher in den Winterschlaf",
                                  "Schick Willi in die Winterpause", "Kannst du Willi in den Winterschlaf schicken?", "Winterschlaf für den Rasenmäher einschalten", "Der Mäher ist eingewintert"])
def test_put_to_sleep(ask, text):
    assert "Winterschlaf" in ask(text) and winter.asleep("lawn_mower.willi")


@pytest.mark.parametrize("text", ["Weck Willi auf", "Weck den Mäher auf", "Hol Willi aus dem Winterschlaf", "Beende den Winterschlaf von Willi", "Der Winterschlaf vom Mäher ist vorbei",
                                  "Willi macht keinen Winterschlaf mehr", "Der Mäher ist wieder wach", "Willi ist nicht mehr im Winterschlaf"])
def test_wake_up(ask, text):
    winter.put(mower(), True)
    assert "beendet" in ask(text) and winter.asleep("lawn_mower.willi") is None


@pytest.mark.parametrize("text", ["Macht Willi Winterschlaf?", "Ist der Mäher noch im Winterschlaf?", "Seit wann macht Willi Winterschlaf?"])
def test_question_changes_nothing(ask, text):
    assert ask(text).startswith("Nein") and winter.asleep("lawn_mower.willi") is None
    winter.put(mower(), True)
    assert "17.12" in ask(text) and winter.asleep("lawn_mower.willi")


@pytest.mark.parametrize("text", ["Der Igel macht Winterschlaf", "Er macht Winterschlaf", "Wann machen Igel Winterschlaf?", "Weck Tobias auf", "Weck mich um 7 Uhr", "Ich bin wieder wach"])
def test_others_are_not_meant(ask, text):
    assert ask(text) is None and winter.asleep("lawn_mower.willi") is None


def test_person_with_the_same_name_is_not_woken(ask):
    ask.bots[0]["name"] = "Tobias"
    winter.put(mower(), True)
    assert ask("Weck Tobias auf") is None and winter.asleep("lawn_mower.willi")


def test_no_outage_message_while_asleep(temp_db, monkeypatch):
    from app.modules.outage_alerts import devices
    from app.services import equipment
    monkeypatch.setattr(equipment, "camera_entities", lambda cfg: [])
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [{**mower(), "winter": {"since": "x"}}] if d == "lawn_mower" else [])
    assert devices.monitored({})[0]["winter"] == "1"
