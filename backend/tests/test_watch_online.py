"""„Sag Bescheid, wenn Berta wieder online ist“: melden, ohne etwas loszuschicken."""
from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace

import pytest

from app.brain.tools import ToolContext
from app.database.db import get_connection
from app.modules.watches import service as ws
from app.modules.watches import tools as wt

skill = import_module("app.skills.107_tell_me_when")


@pytest.fixture(autouse=True)
def home(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    from app.search.providers import homeassistant
    from app.services import equipment, homeassistant_service
    box = SimpleNamespace(sent=[], calls=[], states={"vacuum.berta": "unavailable", "vacuum.putzi": "docked", "lawn_mower.willi": "unavailable",
                                                     "vacuum.r1": "idle", "media_player.tv": "unavailable", "sensor.tv_info": "1", "light.flur": "on"})
    names = {"vacuum.berta": "Berta", "vacuum.putzi": "Putzi", "lawn_mower.willi": "Willi", "vacuum.r1": "Berta",
             "media_player.tv": "Fernseher Wohnzimmer", "sensor.tv_info": "Fernseher Info", "light.flur": "Licht Flur"}
    monkeypatch.setattr("app.services.push_service.send_notification", lambda *a, **k: box.sent.append(a) or 1)
    monkeypatch.setattr(equipment, "config", lambda: {})
    monkeypatch.setattr(equipment, "robots", lambda cfg, d="vacuum": [
        {"entity_id": e, "name": names[e], "domain": d, "base_state": box.states[e]}
        for e in ("vacuum.berta", "vacuum.putzi", "lawn_mower.willi") if e in box.states and e.startswith(d + ".")])
    full = lambda: [{"entity_id": e, "state": s, "attributes": {"friendly_name": names[e]}} for e, s in box.states.items()]  # noqa: E731
    monkeypatch.setattr(homeassistant.HomeAssistantProvider, "_get", lambda self, path, *a, **k: full())
    monkeypatch.setattr(homeassistant_service.HomeAssistantService, "get_state", lambda self, e: {"state": box.states.get(e, "")})
    monkeypatch.setattr(ws, "run_robot_clean", lambda *a, **k: box.calls.append(a) or ("", True))
    box.core = SimpleNamespace(_ROBOT_DONE_STATES=RobotCore._ROBOT_DONE_STATES, _robots_named=lambda q, r: RobotCore._robots_named(q, r))
    yield box


def ask(box, text, person="Tobias"):
    return skill._handle(SimpleNamespace(message=text, captured=text, person_name=person, core=box.core))[0]


def reminders():
    with get_connection() as conn:
        return [r["text"] for r in conn.execute("SELECT text FROM reminders ORDER BY id")]


@pytest.mark.parametrize("text", [
    "Sag mir Bescheid, wenn Berta wieder online ist", "Sag Bescheid sobald Berta online ist", "Gib mir bitte Bescheid, wenn Berta wieder erreichbar ist",
    "Gib Bescheid, wenn Berta wieder da ist", "Melde dich, wenn Berta wieder verfügbar ist", "Melde dich bitte, sobald Berta wieder verbunden ist",
    "Kannst du mir Bescheid geben, wenn Berta wieder online ist?", "Könntest du mir bitte Bescheid sagen, sobald Berta wieder geht?",
    "Kannst du dich melden, wenn Berta wieder funktioniert?", "Schreib mir, wenn Berta wieder online ist", "Schreibe mir bitte eine Nachricht, sobald Berta wieder läuft",
    "Kannst du mir schreiben, wenn Berta wieder online ist?", "Schick mir eine Nachricht, wenn Berta wieder im WLAN ist", "Schick mir eine Push, sobald Berta wieder am Netz ist",
    "Benachrichtige mich, wenn Berta nicht mehr offline ist", "Kannst du mich benachrichtigen, wenn Berta wieder reagiert?", "Informiere mich, sobald Berta wieder erreichbar ist",
    "Erinnere mich, wenn Berta wieder online ist", "Lass mich wissen, wenn Berta wieder online ist", "Ich möchte wissen, wann Berta wieder online ist",
    "Ich will eine Nachricht, wenn Berta wieder online ist", "Sag mir, wenn Berta wieder online ist", "Sag mir, sobald Berta wieder Verbindung hat",
    "Wenn Berta wieder online ist, sag mir Bescheid", "Sobald Berta wieder erreichbar ist, melde dich bitte", "Wenn Berta wieder online ist, dann schreib mir",
    "Wenn die Störung bei Berta vorbei ist, sag Bescheid", "Sag mir Bescheid, wenn der Saugroboter wieder online ist", "Melde dich, wenn der Staubsaugerroboter wieder da ist",
    "Sag Bescheid, wenn die Störung bei Dreame vorbei ist", "Sag mir Bescheid, wenn er wieder online ist", "Gib mir Bescheid, wenn sie wieder erreichbar ist",
    "Warte, bis Berta wieder online ist, und sag mir dann Bescheid", "sag bescheid wenn berta wieder online ist", "Erika, gib mir ein Zeichen, wenn Berta wieder online ist",
    "Sag mir Bescheid, wenn der Roboter wieder startklar ist", "Sag Bescheid, wenn Berta sich wieder meldet", "Ich hätte gern eine Meldung, sobald Berta wieder online ist"])
def test_many_ways_to_ask(home, text):
    assert ask(home, text) == "Okay, ich melde mich, sobald Berta wieder erreichbar ist."
    [w] = ws.active()
    assert w["kind"] == "device_online" and w["params"] == {"entity_id": "vacuum.berta", "name": "Berta"} and w["person_name"] == "Tobias"


@pytest.mark.parametrize("text", [
    "Sag Bescheid, wenn Berta offline geht", "Sag Bescheid, wenn Berta nicht mehr erreichbar ist", "Ist Berta wieder online?", "Wann ist Berta wieder online?",
    "Wenn Berta wieder online ist, soll sie den Flur saugen", "Sag Bescheid, wenn Berta wieder online ist, und schick sie dann in den Flur",
    "Sag Bescheid, wenn Martina wieder da ist", "Sag Bescheid, wenn das Internet wieder geht", "Erinnere mich, wenn der Arzt wieder erreichbar ist, an das Rezept",
    "Sag Bescheid, wenn die Waschmaschine fertig ist", "Sag mir, wann das Spiel beginnt"])
def test_other_sentences_make_no_online_task(home, text):
    ask(home, text)
    assert not [w for w in ws.active() if w["kind"] == "device_online"]


def test_reports_after_two_sightings_and_starts_nothing(home):
    ask(home, "Sag Bescheid, wenn Berta wieder online ist")
    assert "schon auf dem Zettel" in ask(home, "Sag Bescheid, wenn Berta wieder online ist") and len(ws.active()) == 1
    assert ws.check_all({}) == 0
    home.states["vacuum.berta"] = "docked"
    assert ws.check_all({}) == 0
    home.states["vacuum.berta"] = "unavailable"             # kurz aufgeflackert
    assert ws.check_all({}) == 0
    home.states["vacuum.berta"] = "docked"
    assert ws.check_all({}) == 0 and ws.check_all({}) == 1 and ws.check_all({}) == 0
    assert reminders() == ["Berta ist wieder erreichbar"] and home.calls == [] and len(home.sent) == 1


def test_every_time(home):
    assert "jedes Mal, wenn Putzi" in ask(home, "Sag mir immer Bescheid, wenn Putzi wieder online ist")
    assert ws.check_all({}) == ws.check_all({}) == ws.check_all({}) == 0       # war nie weg
    for _ in range(2):
        home.states["vacuum.putzi"] = "unavailable"
        ws.check_all({})
        home.states["vacuum.putzi"] = "docked"
        assert [ws.check_all({}) for _ in range(4)] == [0, 1, 0, 0]


def test_reachable_mower_and_other_devices(home):
    assert ask(home, "Sag Bescheid, wenn Putzi wieder online ist") == "Putzi ist gerade erreichbar."
    assert "Willi wieder erreichbar" in ask(home, "Sag Bescheid, wenn der Mähroboter wieder online ist")
    assert "Fernseher Wohnzimmer wieder erreichbar" in ask(home, "Sag Bescheid, wenn der Fernseher wieder erreichbar ist")
    assert ask(home, "Sag Bescheid, wenn der Toaster wieder online ist") == "Ein Gerät mit dem Namen Toaster finde ich in Home Assistant nicht."
    home.states["vacuum.putzi"] = "unavailable"
    assert "Berta und Putzi" in ask(home, "Sag Bescheid, wenn die Roboter wieder online sind")


def test_back_at_the_station_keeps_its_meaning(home):
    home.states["vacuum.berta"] = "cleaning"
    assert ask(home, "Sag Bescheid, wenn Berta wieder zurück ist") == "Okay, ich melde mich, sobald Berta fertig ist."


def test_household_without_robots(home):
    for e in ("vacuum.berta", "vacuum.putzi", "lawn_mower.willi"):
        home.states.pop(e)
    assert "nicht eingerichtet" in ask(home, "Sag Bescheid, wenn der Saugroboter wieder online ist")
    assert ws.active() == []


def test_model_tool_uses_the_same_task(home):
    run = next(t for t in wt.tools({}) if t.name == "erinnern_wenn").run
    ctx = ToolContext(core=None, person_name="Tobias")
    args = {"text": "Flur saugen", "bedingung": "zustand", "vergleich": "ist"}
    assert run({**args, "geraet": "Putzi", "wert": "online"}, ctx).startswith("HINWEIS")
    assert run({**args, "geraet": "Berta", "wert": "offline"}, ctx).startswith("FEHLER")
    assert run({**args, "geraet": "Berta", "wert": "wieder online"}, ctx).startswith("OK")
    [w] = ws.active()
    assert w["kind"] == "device_online" and w["params"]["entity_id"] == "vacuum.berta"
    home.states["vacuum.berta"] = "docked"
    ws.check_all({})
    assert ws.check_all({}) == 1 and reminders() == ["Flur saugen — Berta ist wieder erreichbar"]
