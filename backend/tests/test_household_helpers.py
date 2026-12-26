"""Müll-Erinnerung, Haus-Gedächtnis und Abfahrts-Erinnerung."""
import importlib
from datetime import datetime

import pytest

from app.modules.calendar import departure as D
from app.modules.waste import push as W

places = importlib.import_module("app.skills.015_places")
waste_done = importlib.import_module("app.skills.154_waste_done")


# ── Müll ──────────────────────────────────────────────────────────────

def _at(hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return datetime(2026, 12, 16, h, m)


def test_waste_first_reminder_also_after_missed_minute():
    kind, state = W.reminder_step(_at("17:59"), {}, ["Biotonne"], "18:00", "20:30")
    assert kind is None
    kind, state = W.reminder_step(_at("18:07"), state, ["Biotonne"], "18:00", "20:30")   # Neustart um 18:00
    assert kind == "first"
    assert W.reminder_step(_at("18:08"), state, ["Biotonne"], "18:00", "20:30")[0] is None


def test_waste_second_reminder_unless_done():
    _, state = W.reminder_step(_at("18:00"), {}, ["Biotonne"], "18:00", "20:30")
    kind, state2 = W.reminder_step(_at("20:30"), state, ["Biotonne"], "18:00", "20:30")
    assert kind == "second"
    assert W.reminder_step(_at("21:00"), state2, ["Biotonne"], "18:00", "20:30")[0] is None
    done = {**state, "done": "19:12"}
    assert W.reminder_step(_at("20:30"), done, ["Biotonne"], "18:00", "20:30")[0] is None


def test_waste_nothing_without_pickup_or_late_or_new_day():
    assert W.reminder_step(_at("18:00"), {}, [], "18:00", "20:30")[0] is None
    assert W.reminder_step(_at("23:10"), {}, ["Biotonne"], "18:00", "20:30")[0] is None
    old = {"date": "2026-12-15", "first": "18:00", "done": "19:00"}
    assert W.reminder_step(_at("18:00"), old, ["Biotonne"], "18:00", "20:30")[0] == "first"


def test_waste_texts():
    title, text = W.reminder_text("first", ["Biotonne"], "Do, 17.12.")
    assert text == "Morgen (Do, 17.12.) wird abgeholt: Biotonne. Bitte heute Abend rausstellen."
    _, text = W.reminder_text("second", ["Restmüll", "Gelbe Tonne", "Biotonne"], "x")
    assert "Restmüll, Gelbe Tonne und Biotonne" in text and "Müll ist draußen" in text


@pytest.mark.parametrize("text,done", [
    ("Müll ist draußen", True),
    ("Ich habe die Biotonne rausgestellt", True),
    ("Die Mülltonnen stehen draußen", True),
    ("Ist der Müll schon draußen?", False),
    ("Die Tonne ist noch nicht draußen", False),
    ("Wann wird der Müll abgeholt", False),
    ("Das Fahrrad steht draußen", False),
])
def test_waste_done_phrases(text, done):
    assert waste_done.is_waste_done(text) is done


def test_waste_done_stops_second_reminder(temp_db):
    W.mark_done(_at("19:00"))
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        state = read_state(conn, W.STATE_KEY, {})
    assert W.reminder_step(_at("20:30"), state, ["Biotonne"], "18:00", "20:30")[0] is None


# ── Haus-Gedächtnis ───────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("Merk dir, der Reisepass liegt in der Schublade im Arbeitszimmer",
     ("der Reisepass", "liegt", "in der Schublade im Arbeitszimmer")),
    ("merk dir dass die Weihnachtsdeko auf dem Dachboden steht",
     ("die Weihnachtsdeko", "steht", "auf dem Dachboden")),
    ("Ich habe den Ersatzschlüssel in die Dose im Flur gelegt",
     ("den Ersatzschlüssel", "liegt", "in der Dose im Flur")),
    ("Merk dir, die Batterien sind jetzt im Küchenschrank oben links",
     ("die Batterien", "sind", "im Küchenschrank oben links")),
])
def test_places_parse_save(text, expected):
    assert places.parse_save(text) == expected


@pytest.mark.parametrize("text", [
    "Merk dir, der Termin beim Zahnarzt ist am Montag",
    "Merk dir, ich mag Lasagne",
    "Wie spät ist es?",
])
def test_places_ignores_other_sentences(text):
    assert places.parse_save(text) is None


def test_places_remember_and_find(temp_db):
    assert places.remember("der Reisepass", "liegt", "in der Schublade im Arbeitszimmer") == \
        "Gemerkt: Der Reisepass liegt in der Schublade im Arbeitszimmer."
    answer = places.find(places.parse_query("Wo ist der Reisepass?"))
    assert answer.startswith("Der Reisepass liegt in der Schublade im Arbeitszimmer (gemerkt am ")
    # umgezogen → alter Ort ersetzt, kein Duplikat
    places.remember("den Reisepass", "liegt", "im Tresor")
    assert places.find("reisepass").startswith("Der Reisepass liegt im Tresor")
    from app.services.note_service import NoteService
    assert len([n for n in NoteService().list_global() if n["title"].startswith(places.PREFIX)]) == 1
    # Akkusativ beim Ablegen → Nominativ in der Antwort
    places.remember("den Ersatzschlüssel", "liegt", "in der Dose im Flur")
    assert places.find(places.parse_query("Wo habe ich den Ersatzschlüssel hingelegt?")).startswith(
        "Der Ersatzschlüssel liegt in der Dose im Flur")


def test_places_unknown_falls_through(temp_db):
    assert places.parse_query("Wo ist der Dacia?") == "dacia"
    assert places.find("dacia") is None          # Fahrzeug-Skill antwortet weiter
    assert places.parse_query("Wo ist der Termin morgen?") is None


# ── Abfahrt ───────────────────────────────────────────────────────────

def test_departure_travel_and_lead():
    neustadt, musterdorf = (54.4858, 9.0524), (54.4692, 9.2350)
    km = D.distance_km(neustadt, musterdorf)
    assert 11 < km < 13
    travel = D.travel_minutes(km)                 # ~15,6 km Straße mit 50 km/h
    assert 17 <= travel <= 20
    assert D.lead_minutes(travel, frost=False, default_before=30) == 30     # Standard reicht
    assert D.lead_minutes(45, frost=True, default_before=30) == 60          # 45 + 10 Puffer + 5 Frost
    assert D.lead_minutes(3, frost=True, default_before=30) == 30           # zu Fuß


def test_departure_message():
    start = datetime(2026, 12, 17, 14, 30)
    text = D.message("Zahnarzt", start, "Praxis Dr. Müller, Hauptstraße 3, 12345 Neustadt",
                     {"travel_min": 25, "frost": True})
    assert text == ("Zahnarzt um 14:30 Uhr (Praxis Dr. Müller): ca. 25 Min Fahrt, also spätestens um 13:50 Uhr los. "
                    "Draußen friert es, plant ein paar Minuten zum Scheibenkratzen ein.")


def test_places_ignores_negated_statement():
    import importlib
    places = importlib.import_module("app.skills.015_places")
    assert places.parse_save("ich habe noch nie Pizza auf den Grill drauf gepackt") is None
    assert places.parse_save("ich habe den Ersatzschlüssel in die Dose im Flur gelegt") is not None
