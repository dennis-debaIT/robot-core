"""Unwetter-Wächter: lesen, einmal melden, vor Beginn an Offenes erinnern, Auskunft geben."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.modules.storm import advice, alerts, service

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 11, 20, 14, 0, tzinfo=TZ)


def raw(event="STURMBÖEN", severity="moderate", start=NOW + timedelta(hours=4), hours=12, text="", head=None, **more):
    return {"event_de": event, "severity": severity, "onset": start.isoformat(), "expires": (start + timedelta(hours=hours)).isoformat(), "status": "actual", "response_type": "prepare",
            "headline_de": head or f"Amtliche WARNUNG vor {event}", "description_de": text, "instruction_de": "Gegenstände sichern.", **more}


@pytest.fixture
def house(monkeypatch, temp_db):
    rows: list = []
    monkeypatch.setattr(service, "home", lambda: (54.0, 10.0))
    monkeypatch.setattr(service, "_tz", lambda: TZ)
    monkeypatch.setattr(alerts, "fetch", lambda lat, lon, now=None: alerts.read(rows, now or NOW))
    monkeypatch.setattr(alerts, "peek", lambda lat, lon, now: alerts.read(rows, NOW))
    monkeypatch.setattr(advice, "_date", lambda *a: "")
    monkeypatch.setattr(advice, "_mower", lambda cfg: "")
    return rows


def run(now=NOW, cfg=None, states=()):
    sent: list = []
    service.check(cfg or {}, now, lambda *a: sent.append(a), list(states))
    return sent


def test_reads_plain_words():
    a = alerts.read([raw("SCHWERE STURMBÖEN", head="Amtliche WARNUNG vor SCHWEREN STURMBÖEN",
                         text="Es treten Sturmböen mit Geschwindigkeiten zwischen 70 km/h (20 m/s, 38 kn, Bft 8) und 95 km/h (26 m/s) auf.")], NOW)[0]
    assert (a.kind, a.rank, a.what, a.detail) == ("storm", 2, "schweren Sturmböen", "Böen bis 95 Kilometer pro Stunde")
    b = alerts.read([raw("STARKER SCHNEEFALL", "severe", head="Amtliche UNWETTERWARNUNG vor STARKEM SCHNEEFALL",
                         text="oberhalb 600 m starker Schneefall mit Mengen zwischen 10 cm und 20 cm")], NOW)[0]
    assert (b.kind, b.what, b.detail) == ("snow", "starkem Schneefall", "bis 20 Zentimeter Schnee, oberhalb von 600 Metern")
    c = alerts.read([raw("SCHWERES GEWITTER mit ORKANBÖEN", "severe", head="Amtliche UNWETTERWARNUNG vor SCHWEREM GEWITTER mit ORKANBÖEN und HEFTIGEM STARKREGEN")], NOW)[0]
    assert (c.kind, c.what) == ("thunder", "schwerem Gewitter mit Orkanböen und heftigem Starkregen")
    assert [alerts.read([raw(e)], NOW)[0].kind for e in ("GLÄTTE", "STARKREGEN", "STRENGER FROST", "STARKE HITZE", "SCHNEEVERWEHUNG", "WINDBÖEN", "TAUWETTER")] == ["ice", "rain", "frost", "heat", "snow", "storm", "rain"]


def test_app_gets_the_warnings_at_home_and_away(house, monkeypatch):
    """Die App liest /app/weather und unterwegs den hochgeladenen Stand, beides kommt von hier."""
    from importlib import import_module
    from app.modules.sync import erika_relay
    from app.search.providers import weather
    monkeypatch.setattr(weather, "get_weather_display_data", lambda c, l: {"current": {"temperature": 4}, "forecast_days": []})
    monkeypatch.setattr(import_module("app.modules.weather.router"), "_alerts", lambda: [{"title": "Sturmböen"}])
    assert erika_relay.weather_snapshot()["alerts"] == [{"title": "Sturmböen"}]


def test_official_advice_without_form_headings():
    a = raw()
    a["instruction_de"] = "Hinweis auf: Rutschgefahr. Handlungsempfehlungen: Verhalten im Straßenverkehr anpassen"
    assert alerts.read([a], NOW)[0].advice == "Rutschgefahr. Verhalten im Straßenverkehr anpassen"


def test_mountain_warnings_do_not_reach_the_valley(house, monkeypatch):
    house += [raw("STARKER SCHNEEFALL", "severe", text="Es tritt oberhalb 600 m starker Schneefall auf."), raw(text="Es treten Sturmböen auf. In Hochlagen oberhalb 800 m bis 110 km/h.")]
    monkeypatch.setattr(alerts, "elevation", lambda *a: 120.0)
    assert [a.kind for a in service.current({}, NOW)] == ["storm"]
    monkeypatch.setattr(alerts, "elevation", lambda *a: 570.0)
    assert len(service.current({}, NOW)) == 2
    monkeypatch.setattr(alerts, "elevation", lambda *a: None)
    assert len(service.current({}, NOW)) == 2


def test_ignores_tests_past_and_weaker_duplicates():
    rows = [raw(status="test"), raw(response_type="allclear"), raw(start=NOW - timedelta(hours=20), hours=2), raw("VORABINFORMATION SCHWERER STURM"),
            raw("WINDBÖEN", "minor", NOW + timedelta(hours=5), 4), raw("ORKANBÖEN", "severe")]
    assert [a.what for a in alerts.read(rows, NOW)] == ["Orkanböen"]


def test_tells_once_and_again_only_when_stronger_or_new(house):
    house.append(raw())
    title, body, quiet = run()[0]
    assert title == "🌪️ Wetterwarnung: Sturmböen" and not quiet
    assert body == "Der Deutsche Wetterdienst warnt vor Sturmböen, heute ab 18 Uhr bis morgen, 6 Uhr. Sichert, was draußen wegfliegen kann."
    house[0] = raw(start=NOW + timedelta(hours=5))            # erneuert, sonst gleich
    assert run(NOW + timedelta(minutes=10)) == []
    house[0] = raw("ORKANBÖEN", "severe")
    assert run(NOW + timedelta(minutes=20))[0][0] == "🌪️ Unwetterwarnung: Orkanböen"
    house[0] = raw(start=NOW + timedelta(days=2))
    assert run(NOW + timedelta(days=1, hours=20)) != []


def test_minor_warnings_stay_silent_but_ice_counts(house):
    house.append(raw("WINDBÖEN", "minor"))
    assert run() == []
    assert run(cfg={"storm": {"minor": True}}) != []
    house[:] = [raw("GLÄTTE", "minor")]
    assert run(cfg={"storm": {"ice": False}}) == []
    assert "denkt ans Streuen" in run()[0][1]
    house[:] = [raw("GLÄTTE", "minor", NOW + timedelta(days=1, hours=4))]       # Frostwoche: nicht jede Nacht
    assert run(NOW + timedelta(days=1)) == []


def test_night_waits_unless_it_is_severe(house):
    night = NOW.replace(hour=23)
    house.append(raw(start=night + timedelta(hours=1)))
    assert run(night) == []
    assert len(run(NOW.replace(hour=6) + timedelta(days=1))) == 1
    house[:] = [raw("STARKREGEN", "severe", night + timedelta(hours=1))]
    assert run(night)[0][2] is True                          # nachts aufs Handy, ohne Ansage


WINDOW = {"entity_id": "binary_sensor.bad", "state": "on", "attributes": {"device_class": "window", "friendly_name": "Fenster Bad"}}
AWNING = {"entity_id": "cover.markise", "state": "open", "attributes": {"device_class": "awning", "friendly_name": "Markise"}}


def test_says_what_is_still_open_shortly_before(house):
    house.append(raw(start=NOW + timedelta(hours=9)))
    assert "offen" not in run(states=[WINDOW])[0][1]         # bis dahin ist es längst zu
    assert run(NOW + timedelta(hours=5), states=[WINDOW]) == []
    later = NOW + timedelta(hours=7, minutes=50)
    (title, body, _), = run(later, states=[WINDOW, AWNING])
    assert title == "🌪️ Gleich geht es los: Sturmböen" and body.startswith("Noch offen: Fenster Bad und Markise.")
    assert run(later + timedelta(minutes=10), states=[WINDOW]) == []


def test_everything_closed_needs_no_second_message(house):
    house.append(raw(start=NOW + timedelta(hours=5)))
    run()
    assert run(NOW + timedelta(hours=4)) == [] and run(NOW + timedelta(hours=4, minutes=10), states=[WINDOW]) == []


def test_open_things_in_first_message_are_not_repeated(house):
    house.append(raw(start=NOW + timedelta(minutes=30)))
    assert "Noch offen: Fenster Bad." in run(states=[WINDOW])[0][1]
    assert run(NOW + timedelta(minutes=10), states=[WINDOW]) == []


def test_two_warnings_are_one_message(house):
    house += [raw(), raw("STARKREGEN", "severe")]
    (title, body, _), = run()
    assert title.startswith("🌧️ Unwetterwarnung: Starkregen") and "Dazu Sturmböen, heute ab 18 Uhr" in body


def test_bins_only_for_wind(monkeypatch):
    from app.modules.waste.service import WasteService
    monkeypatch.setattr(WasteService, "get_display_data", lambda self, cfg: {"bins": [{"label": "Papier", "date": "2026-11-21"}, {"label": "Bio", "date": "2026-11-28"}]})
    cfg = {"waste": {"enabled": True}}
    storm, rain = alerts.read([raw()], NOW)[0], alerts.read([raw("STARKREGEN")], NOW)[0]
    assert advice._bins(cfg, storm, TZ) == "In der Zeit wird abgeholt: Papier. Stellt die Tonnen windgeschützt."
    assert advice._bins(cfg, rain, TZ) == "" and advice._bins({}, storm, TZ) == ""


def test_next_appointment(monkeypatch):
    import importlib
    cal = importlib.import_module("app.modules.calendar.router")
    monkeypatch.setattr(cal, "get_calendar", lambda *a, **k: {"days": [{"date_key": "2026-11-20", "events": [{"title": "Turnen", "time": "15:00"}]},
                                                                     {"date_key": "2026-11-21", "events": [{"title": "Urlaub", "is_allday": True}, {"title": "Zahnarzt", "time": "05:30"}]}]})
    ice = alerts.read([raw("GLÄTTE", "minor")], NOW)[0]
    assert advice._date(ice, NOW, TZ) == "In die Zeit fällt „Zahnarzt“ um 05:30 Uhr."


def test_switched_off_or_no_answer(house, monkeypatch):
    house.append(raw())
    assert run(cfg={"storm": {"enabled": False}}) == []
    monkeypatch.setattr(alerts, "fetch", lambda *a, **k: None)
    assert run() == [] and service.current({}) is None


def test_outage_is_not_no_warning(monkeypatch):
    from app.services import web_json
    alerts._cache.clear()
    monkeypatch.setattr(web_json, "get_json", lambda *a, **k: {"alerts": [raw()]})
    assert len(alerts.fetch(54.0, 10.0, NOW)) == 1
    key = (54.0, 10.0)
    alerts._cache[key] = (alerts._cache[key][0] - 1200, alerts._cache[key][1])

    def down(*a, **k):
        raise OSError("weg")
    monkeypatch.setattr(web_json, "get_json", down)
    assert len(alerts.fetch(54.0, 10.0, NOW)) == 1           # letzter Stand gilt weiter
    alerts._cache.clear()
    assert alerts.fetch(54.0, 10.0, NOW) is None
    alerts._cache.clear()


def test_spoken_and_display(house):
    assert service.spoken([], NOW) == "Nein, der Deutsche Wetterdienst warnt bei euch gerade vor nichts."
    house.append(raw("ORKANBÖEN", "severe"))
    assert service.spoken(alerts.read(house, NOW), NOW) == "Ja. Der Deutsche Wetterdienst warnt vor Orkanböen, heute ab 18 Uhr bis morgen, 6 Uhr. Das ist eine Unwetterwarnung."
    row, = service.display({}, NOW)
    assert (row["title"], row["level"], row["when"]) == ("Orkanböen", 3, "heute ab 18 Uhr bis morgen, 6 Uhr")


@pytest.mark.parametrize("text,kind", [
    ("Gibt es eine Unwetterwarnung?", "warning"), ("Warnt der Wetterdienst vor etwas?", "warning"), ("Gibt es Warnungen vom Wetterdienst?", "warning"),
    ("Gibt es morgen eine Sturmwarnung?", "warning"), ("Ist es draußen glatt?", "ice"), ("Wird es heute Nacht glatt?", "ice"), ("Muss ich morgen streuen?", "ice"),
    ("Gibt es Glatteis?", "ice"), ("Wird es morgen stürmisch?", "wind"), ("Gibt es heute Nacht Frost?", "frost")])
def test_questions(text, kind):
    import importlib
    assert importlib.import_module("app.skills.166_weather").kind_of(text) == kind
