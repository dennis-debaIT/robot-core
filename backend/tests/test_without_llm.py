"""Haushalte ohne Sprachmodell (25.12.2026): ehrliche Antworten, keine Zustimmung, abwechselnde Meldungen auf dem Display."""
from __future__ import annotations

import json

import pytest

from app.brain import no_llm
from app.services import fixed_lines, narration
from tests.test_households import S, _ctx, home  # noqa: F401


@pytest.fixture
def bare(home, monkeypatch):
    """Haushalt ganz ohne Sprachmodell"""
    for v in ("LLM_API_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(v, raising=False)
    from app.brain import local_llm
    from app.services import fixed_lines as f  # noqa: F401
    monkeypatch.setattr(local_llm, "installed_models", lambda: [])
    no_llm._cache["until"] = 0.0
    no_llm._hinted.clear()
    monkeypatch.setattr(no_llm, "_wiki", lambda t: None)
    monkeypatch.setattr(no_llm, "weather", lambda t: None)
    yield home
    no_llm._cache["until"] = 0.0


def _say(core, text):
    out = ""
    for ev in core.stream_chat(text, "Alex"):
        if "event: done" in ev:
            out = json.loads(ev.split("data: ", 1)[1])["reply"]
    return out


def test_active_only_without_any_model(bare):
    from app.brain import home_llm
    from app.database.db import get_connection, write_state
    assert no_llm.active()
    for cfg, none in (({"api_url": "https://api.groq.com/openai/v1", "api_key": ""}, True), ({"api_url": "https://api.groq.com/openai/v1", "api_key": "k"}, False), ({"api_url": "http://192.168.1.9:1234/v1"}, False)):
        with get_connection() as c:
            write_state(c, "llm_config", cfg)
        no_llm._cache["until"] = 0.0
        assert no_llm.active() is none, cfg
    with get_connection() as c:
        write_state(c, "llm_config", {})
        write_state(c, home_llm.STATE_KEY, {"enabled": True, "url": "http://192.168.1.9:1234", "model": "x"})
    no_llm._cache["until"] = 0.0
    assert not no_llm.active()


@pytest.mark.parametrize("text", ["Ruf meine Mutter an", "Schalte die Alarmanlage scharf", "Bestell mir eine Pizza", "Mach die Haustür auf", "Stell die Heizung auf 21 Grad", "Verschieb den Schrank", "dann mach das auch"])
def test_orders_are_never_agreed_to(bare, text):
    for _ in range(6):
        out = _say(bare.core, text)
        assert out and not out.lower().startswith(("klar", "gern", "okay", "alles klar", "verstanden")) and ("nicht" in out or "keine" in out), out
        assert text not in out


def test_the_sentence_is_not_repeated_back(bare):
    for text in ("Ist der Ofen aus?", "Wer hat das Telefon erfunden?", "Ist ein Paket gekommen?"):
        assert text not in _say(bare.core, text)


def test_both_ways_answer_the_same_kind(bare):
    out = bare.core.chat("Ruf meine Mutter an", "Alex")
    assert "nicht" in out["reply"] or "keine" in out["reply"]


@pytest.mark.parametrize("text,word", [("Ich habe Kopfschmerzen", "116117"), ("Mein Opa ist gestorben", "leid"), ("Ich habe den Job bekommen!", "(?i)glückwunsch|freut"), ("Danke dir", "(?i)gern|freut|bin ich da"), ("Gute Nacht", "(?i)nacht|schlaf"),
                                       ("Wer wohnt hier alles?", "Alex"), ("Kennst du mich?", "Alex"), ("Wen soll ich wählen?", "raus")])
def test_small_talk_and_people(bare, monkeypatch, text, word):
    import re
    monkeypatch.setattr(type(bare.core), "_person_names", staticmethod(lambda: ["Alex", "Mia"]))
    assert re.search(word, _say(bare.core, text))


def test_questions_are_not_taken_for_small_talk():
    assert no_llm.smalltalk("Wie sage ich danke auf Spanisch?") is None and no_llm.smalltalk("Übersetze guten Appetit auf Italienisch") is None and no_llm.smalltalk("Wir bekommen heute Besuch") is None


def test_hints_come_once(bare):
    first, second = _say(bare.core, "Ruf meine Mutter an"), _say(bare.core, "Bestell mir eine Pizza")
    assert "Zum Beispiel geht" in first and "Zum Beispiel geht" not in second


def test_weather_from_the_forecast(home, monkeypatch):
    from datetime import date, timedelta
    from app.search.providers import weather as w
    monkeypatch.setattr(w, "_get_device_location", lambda: "Testdorf")
    day = lambda n, **k: {"iso_date": (date.today() + timedelta(days=n)).isoformat(), "description": "bewölkt", "temp_min": 4, "temp_max": 9, "precipitation": 0, **k}  # noqa: E731
    asked = []
    monkeypatch.setattr(w.WeatherProvider, "get_display_data", lambda self, location=None: asked.append(location) or {"today": day(0, precipitation=2.4), "tomorrow": day(1), "forecast_days": [day(2), day(3)]})
    assert no_llm.weather("Regnet es heute noch?").startswith("Ja, es soll regnen. Heute: bewölkt, 4 bis 9 Grad, 2,4 Millimeter")
    assert no_llm.weather("Regnet es morgen?").startswith("Nein") and no_llm.weather("Was soll ich morgen anziehen?").startswith("Eine warme Jacke")
    no_llm.weather("Gibt es heute Sturm?")
    assert asked[-1] == "Testdorf"
    no_llm.weather("Regnet es in Hamburg?")
    assert asked[-1] == "Hamburg" and no_llm.weather("Wie warm ist mein Kühlschrank?") is None


def test_reminder_with_a_date_needs_no_model(bare):
    every = __import__("importlib").import_module("app.skills.109_every")
    from datetime import date, timedelta
    day = date.today() + timedelta(days=40)                # in den nächsten sieben Tagen nennt sie den Wochentag
    month = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()[day.month - 1]
    out = every._handle(_ctx(f"Erinnere mich am {day.day}. {month} an die Versicherung", bare))[0]
    assert f"{day:%d.%m.} um 09:00 Uhr an: Versicherung" in out
    assert "um 10:00 Uhr an: Anruf" in every._handle(_ctx("Erinnere mich nächste Woche Mittwoch um 10 an den Anruf", bare))[0]


def test_cleaners_are_never_mixed():
    emergency = __import__("importlib").import_module("app.skills.001_emergency")
    assert emergency.answer("Darf ich Chlorreiniger mit Essigreiniger mischen?") == emergency.MIX and emergency.answer("Kann ich Mehl und Essig mischen?") is None


# ── Meldungen auf dem Display ──
VALUES = {"label": "Diesel", "price": "1,789", "at": " bei Test", "cents": 8, "watt": "2100", "what": "Regen", "low": 1, "high": 6, "tip": " Schirm nicht vergessen.", "why": "Filter reinigen", "pct": "80", "name": "Trockner", "dur": " (Laufzeit 1 Std.)",
          "title": "Zahnarzt", "time": "10:00"}


@pytest.mark.parametrize("kind", list(fixed_lines.LINES))
def test_every_announcement_varies_and_keeps_the_facts(temp_db, kind):
    said = [fixed_lines.say(kind, "x", **VALUES) for _ in range(12)]
    assert all(a != b for a, b in zip(said, said[1:])) and len(set(said)) == len(fixed_lines.LINES[kind])
    must = {"fuel_low": "1,789", "fuel_near_low": "1,789", "fuel_high": "1,789", "pv_surplus": "2100", "weather": "Regen", "robot_note": "Filter reinigen", "robot_problem": "Filter reinigen", "vehicle_charged": "80", "vehicle_low": "80", "appliance": "Trockner", "appointment": "10:00"}[kind]
    assert all(must in s and "{" not in s for s in said)
    assert not any(narration.invented_numbers(s, json.dumps(VALUES)) for s in said)


def test_announcements_do_not_ask_a_missing_model(bare, monkeypatch):
    from app.brain.llm_client import LLMRouter
    monkeypatch.setattr(LLMRouter, "generate", lambda *a, **k: pytest.fail("kein Modell da"))
    assert narration.generate("system", "Termin: Zahnarzt um 10:00 Uhr") is None


def test_weather_tips():
    assert "glatt" in fixed_lines.weather_tip(-2, 1, 3) and "Schirm" in fixed_lines.weather_tip(5, 9, 4) and fixed_lines.weather_tip(8, 15, 0) == "" and fixed_lines.weather_tip(None, 1, 1) == ""
