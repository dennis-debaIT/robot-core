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
