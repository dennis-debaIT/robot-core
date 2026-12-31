"""Wetterfragen aus den Stundenwerten beantworten und hängende Verbindungen überspringen (27.12.2026)."""
from __future__ import annotations

import json
import urllib.error
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services import web_json
from app.services.weather_answers import RAIN, SNOW, Ask

NOW = datetime(2026, 12, 27, 14, 30, tzinfo=ZoneInfo("Europe/Berlin"))       # Sonntag


def data(rain=(), snow=(), temp=6.0, wind=12.0, now_rain=0.0):
    """``rain``/``snow``: (Tage ab heute, Stunde)."""
    by_day, days = {}, []
    for n in range(7):
        d = (NOW + timedelta(days=n)).date().isoformat()
        rows = [{"time": f"{h:02d}:00", "temp": temp, "code": 61 if (n, h) in rain else 73 if (n, h) in snow else 3, "precip_prob": 90 if (n, h) in rain or (n, h) in snow else 5,
                 "precipitation": 1.0 if (n, h) in rain or (n, h) in snow else 0.0, "windspeed": wind} for h in range(24)]
        by_day[d] = rows
        days.append({"iso_date": d, "temp_min": temp - 1, "temp_max": temp + 1, "weathercode": 3, "description": "bewölkt", "precipitation": sum(r["precipitation"] for r in rows)})
    return {"current": {"temperature": temp, "precipitation": now_rain, "description": "bewölkt"}, "today": days[0], "tomorrow": days[1], "forecast_days": days[2:], "hourly_by_day": by_day}


def test_rain_yes_no_and_when():
    d = data(rain={(1, 8), (1, 9)})
    yes = Ask("Regnet es morgen?", d, NOW).fall(RAIN, "Regen", "regnet")
    assert yes.startswith("Ja") and "8" in yes and "morgen" in yes
    assert Ask("Regnet es heute?", d, NOW).fall(RAIN, "Regen", "regnet").startswith("Nein")


def test_snow_is_not_rain():
    d = data(snow={(2, 10), (2, 11)})
    assert Ask("Schneit es am Dienstag?", d, NOW).fall(SNOW, "Schnee", "schneit").startswith("Ja")
    assert Ask("Schneit es morgen?", d, NOW).fall(SNOW, "Schnee", "schneit").startswith("Nein")


def test_outside_knows_that_it_rains_now():
    said = Ask("Wann kann ich mit dem Hund raus?", data(rain={(0, 14), (0, 15)}, now_rain=0.4), NOW).outside()
    assert said.startswith("Gerade regnet es") and "16 Uhr" in said


def test_days_that_are_not_in_the_forecast():
    assert "reicht die Vorhersage nicht" in Ask("Wie wird das Wetter am 20. Januar?", data(), NOW).missing()
    assert Ask("Wie wird das Wetter morgen?", data(), NOW).missing() is None


def test_place_is_named():
    assert "in Neustadt" in Ask("Regnet es morgen in Neustadt?", data(rain={(1, 8)}), NOW, "Neustadt").fall(RAIN, "Regen", "regnet")


class _Resp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({"ok": 1}).encode()


def test_hanging_connection_is_tried_again(monkeypatch):
    waits = []

    def urlopen(req, timeout):
        waits.append(timeout)
        if len(waits) < 3:
            raise urllib.error.URLError(TimeoutError("timed out"))
        return _Resp()
    monkeypatch.setattr(web_json.urllib.request, "urlopen", urlopen)
    assert web_json.get_json("https://example.invalid") == {"ok": 1}
    assert waits == [1.2, 1.5, 3.0]


@pytest.mark.parametrize("code,calls", [(404, 1), (429, 1), (503, 4)])
def test_errors_that_do_not_get_better(monkeypatch, code, calls):
    n = []

    def urlopen(req, timeout):
        n.append(1)
        raise urllib.error.HTTPError("https://example.invalid", code, "x", {}, None)
    monkeypatch.setattr(web_json.urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.HTTPError):
        web_json.get_json("https://example.invalid")
    assert len(n) == calls


# ── Uhrzeiten, die Nacht und Mitternacht (31.12.2026) ───────────────────────

EVE = datetime(2026, 12, 27, 14, 30, tzinfo=ZoneInfo("Europe/Berlin"))


def _rain(text, d, now=EVE):
    return Ask(text, d, now).fall(RAIN, "Regen", "regnet")


@pytest.mark.parametrize("text", ["wie hoch wird die Niederschlagsmenge heute um 22 23 und 24 Uhr", "Wie viel regnet es heute um 22, 23 und 24 Uhr?", "Wie viel regnet es heute um 22 Uhr, 23 Uhr und 24 Uhr?"])
def test_several_hours_one_by_one(text):
    assert _rain(text, data(rain={(0, 22), (1, 0)})) == "Heute: um 22 Uhr etwa 1,0 Liter, um 23 Uhr trocken und um 24 Uhr etwa 1,0 Liter, jeweils auf den Quadratmeter."


def test_several_hours_dry_and_temperature():
    assert _rain("Regnet es heute um 22, 23 und 24 Uhr?", data()) == "Heute um 22, 23 und 24 Uhr bleibt es trocken."
    assert Ask("Wie warm ist es morgen um 8 und 12 Uhr?", data(), EVE).warm() == "Morgen sind es um 8 Uhr etwa 6 Grad und um 12 Uhr etwa 6 Grad."
    assert Ask("Wie wird das Wetter morgen um 8 und 12 Uhr?", data(), EVE).general().startswith("Morgen: um 8 Uhr ")


def test_amount_tonight_is_not_the_amount_so_far():
    said = _rain("Wie viel regnet es heute Nacht?", data(rain={(0, 9), (0, 23), (1, 1)}))
    assert "bisher" not in said and "2,0 Liter" in said and said.startswith("Heute Nacht")
    today = _rain("Wie viel regnet es heute?", data(rain={(0, 9), (0, 23)}))
    assert "bisher etwa 1,0 Liter" in today and "noch etwa 1,0 Liter dazu" in today
    assert "1,0 Liter" in _rain("Wie viel regnet es heute um 23 Uhr?", data(rain={(0, 23)}))


@pytest.mark.parametrize("text, start, hours, label", [
    ("Wie wird das Wetter heute um Mitternacht?", (28, 0), 1, "heute um Mitternacht"), ("Regnet es heute um 24 Uhr?", (28, 0), 1, "heute um Mitternacht"), ("Regnet es heute um 0 Uhr?", (28, 0), 1, "heute um Mitternacht"),
    ("Regnet es an Silvester um Mitternacht?", (32, 0), 1, "am Donnerstag um Mitternacht"), ("Regnet es zwischen 22 und 2 Uhr?", (27, 22), 4, "heute zwischen 22 und 2 Uhr"),
    ("Regnet es von 18 bis 20 Uhr?", (27, 18), 2, "heute zwischen 18 und 20 Uhr"), ("Regnet es heute Nacht um 2 Uhr?", (28, 2), 1, "heute Nacht um 2 Uhr"), ("Regnet es heute Abend um 8?", (27, 20), 1, "heute um 20 Uhr"),
    ("Regnet es ab 18 Uhr?", (27, 18), 6, "heute ab 18 Uhr"), ("Regnet es um 8 Uhr?", (28, 8), 1, "morgen um 8 Uhr"), ("Regnet es in der Silvesternacht?", (31, 22), 8, "in der Nacht am Donnerstag")])
def test_times_of_day(text, start, hours, label):
    from app.services.weather_answers import when
    w = when(text, EVE)
    begin = datetime(2026, 12, 1, start[1], tzinfo=EVE.tzinfo) + timedelta(days=start[0] - 1)
    assert (w.start, w.end - w.start, w.label) == (begin, timedelta(hours=hours), label)


def test_dates_are_not_clock_times():
    from app.services.weather_answers import when
    assert when("Regnet es am 29.12. um 15 Uhr?", EVE).start.day == 29
    assert when("Wie wird das Wetter am 29.12.?", EVE).start is None and when("Wie wird das Wetter in den nächsten 3 Tagen?", EVE).start is None


def test_rain_chance():
    from importlib import import_module
    skill = import_module("app.skills.166_weather")
    for text in ("Wie hoch ist die Regenwahrscheinlichkeit heute Abend?", "wie hoch wird die Niederschlagsmenge an Silvester um 22 23 und 24 Uhr"):
        assert skill.kind_of(text) == "rain"
    said = skill.say("rain", Ask("Wie hoch ist die Regenwahrscheinlichkeit heute Abend?", data(rain={(0, 20)}), EVE))
    assert said == "Heute Abend liegt die Regenwahrscheinlichkeit bei bis zu 90 Prozent, am höchsten gegen 20 Uhr."
