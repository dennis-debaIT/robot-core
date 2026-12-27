"""Zweiter Probelauf vom 28.12.2026: falsches Gerät, falsche Liste, „Alles klar“ ohne Wirkung."""
from __future__ import annotations

import importlib

import pytest

from app.brain import no_llm
from app.integrations.robot_core import RobotCore
from app.search.providers.weather import WeatherProvider
from app.services.rephrase import smooth


@pytest.mark.parametrize("said,meant", [
    ("Schick alle Roboter los", "Saug alle Räume"),
    ("Saug das ganze Haus", "Saug alle Räume"),
    ("Was machen die Roboter gerade?", "Wo sind die Roboter?"),
    ("Wo hat Willi heute gesaugt?", "Welche Räume hat Willi heute gesaugt?"),
    ("Wie viel Strom kaufen wir gerade ein?", "Wie viel Strom verbrauchen wir gerade?"),
    ("Kommt der Strom gerade von der Sonne?", "Wie viel Strom verbrauchen wir gerade?"),
    ("Hat Berta das Bad schon fertig?", "Wann hat Berta zuletzt das Bad gesaugt?"),
    ("Ist Willi in der Küche fertig?", "Ist Willi in der Küche fertig?"),
    ("Was ist im Juli?", "Welche Termine haben wir im Juli?"),
    ("Alles eingekauft", "Leere die Einkaufsliste"),
    ("Schreib auf die Liste: Senf", "Setz Senf auf die Einkaufsliste"),
    ("Setz Tomaten, aber keine Gurken auf die Liste", "Setz Tomaten auf die Einkaufsliste"),
    ("Setz noch eine Milch drauf", "Setz noch eine Milch auf die Einkaufsliste"),
    ("Im Bad ist es zu hell", "Mach das Licht im Bad dunkler"),
    ("Verschiebe die Chorprobe um eine Stunde", "Verschiebe die Chorprobe um eine Stunde später"),
])
def test_same_meaning(said, meant):
    assert smooth(said) == meant


@pytest.mark.parametrize("text", [
    "Verschieb den Wecker um 10 Minuten", "Verschieb die Erinnerung an den Kuchen um 10 Minuten", "Verschieb Friseur um 15 Uhr",
    "Verschieb die Chorprobe um eine Stunde nach vorne", "Saug alles außer dem Bad", "Setz das drauf", "Was ist im Kühlschrank?", "Ist alles eingekauft?",
])
def test_left_alone(text):
    assert smooth(text) == text


@pytest.mark.parametrize("text", ["Halt den Rasenmäher an", "Halte Max an", "Willi, komm zurück"])
def test_stop_words_reach_the_robots(text):
    assert RobotCore.ROBOT_COMMAND_PATTERN.search(text)


@pytest.mark.parametrize("text,order", [
    ("Saug unter dem Esstisch", True), ("Halt den Rasenmäher an", True), ("Tausch Senf gegen Ketchup", True), ("Pausiere das mal bitte", True),
    ("Saugroboter sind eine tolle Erfindung", False), ("Haltestellen gibt es hier genug", False), ("Putzmittel ist noch genug da", False),
])
def test_an_order_is_never_just_nodded_at(text, order):
    assert bool(no_llm._ORDER.search(text)) is order


def test_nothing_lands_on_the_list_twice(monkeypatch):
    import app.services.sync_service as sync
    made = []
    monkeypatch.setattr(sync, "list_items", lambda: [{"id": 1, "text": "Tomaten", "checked": False}])
    monkeypatch.setattr(sync, "create_item", made.append)
    monkeypatch.setattr(RobotCore, "_set_shopping_display_intent", lambda self: None)
    core = object.__new__(RobotCore)
    assert core._try_shopping_command("Setz Tomaten auf die Einkaufsliste") == "Stand schon drauf: Tomaten." and not made
    assert core._try_shopping_command("Setz Tomaten und Senf auf die Einkaufsliste") == "Auf die Einkaufsliste gesetzt: Senf. Stand schon drauf: Tomaten."
    core._try_shopping_command("Setz noch Tomaten auf die Einkaufsliste")
    assert made == ["Senf", "Tomaten"]


def test_no_ends_the_robot_question():
    import time
    core = object.__new__(RobotCore)
    core._robot_choice = {"lina": {"at": time.monotonic(), "query": "saug alle räume", "robots": []}}
    assert core._try_robot_command("Nein", "Lina") == "Okay, dann fährt keiner los."
    assert not core._robot_choice


def test_when_from_a_note():
    N = importlib.import_module("app.skills.120_note")
    assert N._WHEN.match("Wann kommt der Klempner?")["x"] == "Klempner"


def test_weather_place():
    w = WeatherProvider()
    assert w.place_in("Wie wird das Wetter in Lübeck am Wochenende?") == "Lübeck"
    assert w.place_in("Wie wird das Wetter in Lübeck am Samstag?") == "Lübeck"
    assert w.place_in("Wie wird das Wetter in Frankfurt am Main?") == "Frankfurt am Main"
    assert not w._extract_location("Kommt heute noch Regen?")


def test_single_devices_are_not_measured():
    d = importlib.import_module("app.skills.054_everyday").device_use
    assert d("Wie viel Strom hat gestern der Trockner gebraucht?").startswith("Der Trockner wird")
    assert d("Wie viel kostet uns die Waschmaschine im Monat?").startswith("Die Waschmaschine wird")
    assert d("Wie viel Strom haben wir gestern gebraucht?") is None
    assert d("Was kostet ein neuer Trockner?") is None


def test_planned_lights(monkeypatch):
    L = importlib.import_module("app.skills.030_light_schedule")
    from app.services import reminder_words
    monkeypatch.setattr(reminder_words, "open_rows", lambda p, lights=False: [])
    assert L.planned("Welche Lichter schalten sich heute noch?", None) == "Es ist keine Lichtschaltung geplant."
    assert L.planned("Welche Lichter sind an?", None) is None
    assert L.planned("Welche Lichter sind noch an?", None) is None


def test_reason_is_added_to_the_open_reminder(monkeypatch):
    R = importlib.import_module("app.skills.106_reminders")
    N = importlib.import_module("app.skills.004_never_mind")
    monkeypatch.setattr(N, "last_reply", lambda p: "Welches Licht meinst du?")
    assert R._name_it("An den Kuchen", "Lina") is None
    assert R._SHIFT.match("um 10 Minuten") and not R._SHIFT.match("um 10 Uhr")


def test_swap_an_item(monkeypatch):
    from types import SimpleNamespace
    import app.services.sync_service as sync
    L = importlib.import_module("app.skills.145_shopping_list")
    N = importlib.import_module("app.skills.004_never_mind")
    rows = [{"id": 1, "text": "Senf"}, {"id": 2, "text": "Milch"}]
    monkeypatch.setattr(N, "last_reply", lambda p: "")
    monkeypatch.setattr(sync, "list_items", lambda: list(rows))
    monkeypatch.setattr(sync, "create_item", lambda t: rows.append({"id": len(rows) + 9, "text": t}))
    monkeypatch.setattr(sync, "delete_item", lambda i: rows.remove(next(r for r in rows if r["id"] == i)))

    def ask(text):
        return L._more(SimpleNamespace(message=text, person_name="Lina", core=SimpleNamespace(_set_shopping_display_intent=lambda: None)), text)
    assert ask("Tausch Senf gegen Ketchup") == "Okay, auf der Einkaufsliste steht jetzt Ketchup statt Senf."
    assert ask("Nimm Hafermilch statt Milch") == "Okay, auf der Einkaufsliste steht jetzt Hafermilch statt Milch."
    assert [r["text"] for r in rows] == ["Ketchup", "Hafermilch"]
    assert ask("Tausch die Reifen gegen Winterreifen") is None
    assert ask("Tausch Brot gegen Brötchen auf der Einkaufsliste") == "Brot steht nicht auf der Einkaufsliste."


def test_brightest_lamp(monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    H = importlib.import_module("app.skills.160_home_status")
    monkeypatch.setattr(HomeAssistantProvider, "get_lights", lambda self: [
        {"name": "Wohnzimmer", "state": "on", "brightness_pct": 100, "is_group": True}, {"name": "Stehlampe", "state": "on", "brightness_pct": 80},
        {"name": "Leselicht", "state": "on", "brightness_pct": 20}, {"name": "Flur", "state": "off", "brightness_pct": None}])
    assert H.lights_answer("Welche Lampe ist am hellsten?") == "Am hellsten ist gerade Stehlampe mit 80 Prozent."
    assert H.lights_answer("Welches Licht ist am dunkelsten?") == "Am dunkelsten ist gerade Leselicht mit 20 Prozent."
