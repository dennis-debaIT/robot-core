"""Was Plus im eigenen Haus bringt: passend zur Ausstattung, ohne Werte, ohne Lizenz nur Beispiele."""
from __future__ import annotations

from importlib import import_module

import pytest

from app.modules.plus import discover as d

FULL = {"lights": {"enabled": True, "selected_entities": ["light.a"]}, "pv": {"enabled": True, "sensors": {"power": "sensor.p", "daily": "sensor.d", "grid": "sensor.g"}},
        "vehicles": {"enabled": True, "items": [{"id": "z", "label": "Zoe", "battery_entity": "sensor.z"}]}, "cameras": {"enabled": True, "selected_entities": ["camera.a"]},
        "waste": {"enabled": True, "calendar_entity": "calendar.a"}, "liga": {"enabled": False}, "fuel_prices": {"enabled": True, "selected_station_id": "x"}}


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "plugs_watch", {"known": ["sensor.truhe_leistung"]})        # eine messende Steckdose gab es schon
    from app.services import equipment
    box = {"cfg": FULL}
    monkeypatch.setattr(equipment, "config", lambda: box["cfg"])
    return box


def test_only_what_the_house_has(house):
    assert {r["key"] for r in d.for_house()} == {t.key for t in d.THINGS}
    assert next(r["example"] for r in d.for_house() if r["key"] == "vehicle_history") == "Wann hat die Zoe zuletzt geladen?"
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "plugs_watch", {})
    assert {r["key"] for r in d.for_house({})} == {"day", "week", "month", "moderation", "stories", "character", "receipts", "documents", "meal_plan"}


def test_every_example_really_leads_to_that_feature(house):
    """Ein Beispiel, das Erika nicht versteht, wäre schlimmer als keins."""
    from app.modules.plus import character, day_review, habits, moderation, stories, week_review, wishes
    from app.services import premium
    ex = {r["key"]: r["example"] for r in d.for_house()}
    for key in ("pv_stats", "vehicle_history", "waste"):
        assert premium.topic(ex[key]) == key, ex[key]
    assert import_module("app.skills.161_door_and_cameras")._RING.search(ex["camera_events"])
    assert wishes.mood_of(ex["wishes"]) and stories.wanted(ex["stories"]) and moderation.wanted(ex["moderation"]) and week_review.wanted(ex["week"])
    assert character._SET.search(ex["character"])
    assert habits._LIST.search(ex["habits"])
    from app.modules.plus import holiday
    assert holiday._MODE.search(ex["holiday"]) and holiday.span(ex["holiday"], __import__("datetime").date(2027, 5, 19))[1]
    assert "strom" in ex["energy_costs"].lower() and day_review


def test_counting_and_value_line(house):
    for key in ("wishes", "wishes", "stories", "pv_stats", "quatsch"):
        d.note(key)
    said = d.value()
    assert "2 Stimmungen gezaubert" in said and "eine Geschichte erzählt" in said and "eine Frage zu vergangenen Solartagen" in said
    assert "Noch nicht ausprobiert" in said and "gemütlich" not in said
    assert set(next(iter(d._state()["months"].values()))) == {"wishes", "stories", "pv_stats"}


def test_weekly_tip_comes_once_each_and_ends(house):
    seen = [d.tip(remember=True) for _ in d.THINGS]
    assert len(set(seen)) == len(d.THINGS) and None not in seen
    assert d.tip(remember=True) is None and d.tip() is not None


def test_free_house_hears_examples_but_no_counts(house, free_tier):
    d.note("wishes")
    said = d.value()
    assert "Rückblick der Solaranlage" in said and "gezaubert" not in said and d.tip() is None and "Erika Plus" not in d.handle("Was kann ich noch ausprobieren?")
    from app.modules.plus.router import plus_info, plus_overview
    assert all(r["used"] == 0 for r in plus_overview()["items"]) and "used" not in plus_info()["for_you"][0]


@pytest.mark.parametrize("text,yes", [("Was kann ich noch ausprobieren?", True), ("Hast du einen Tipp?", True), ("Zeig mir was Neues", True),
                                      ("Hast du einen Tipp für das Abendessen?", False), ("Was gibt es Neues?", False), ("Was soll ich anziehen?", False)])
def test_new_question(house, text, yes):
    assert bool(d.handle(text)) is yes


def test_questions_about_plus(house, monkeypatch):
    about = import_module("app.skills.007_upgrade").about
    d.note("day")
    assert "auf den Tag zurückgeblickt" in about("Was hat mir Erika Plus gebracht?")
    assert "Morgensendung" in about("Was ist Erika Plus?")


def test_topic_counts_only_with_licence(house, monkeypatch):
    from types import SimpleNamespace
    from app.services import premium
    skill = import_module("app.skills.007_upgrade")
    ask = lambda t: skill._handle(SimpleNamespace(message=t))[0]  # noqa: E731
    assert ask("Was hat die Solaranlage letzte Woche gebracht?") is None
    assert next(iter(d._state()["months"].values())) == {"pv_stats": 1}
    monkeypatch.setattr(premium, "has", lambda f: False)
    assert "Erika Plus" in ask("Was hat die Solaranlage letzte Woche gebracht?")
    assert next(iter(d._state()["months"].values())) == {"pv_stats": 1}
