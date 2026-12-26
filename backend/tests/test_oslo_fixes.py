from datetime import date

from app.modules.threads import travel
from app.search.providers.weather import WeatherProvider

TODAY = date(2026, 12, 21)


def test_travel_detect():
    t = travel.detect("und wie ist das Wetter in den nächsten Tagen in Oslo? ich fahre vom 22.12 - 24.12 dort hin.", TODAY)
    assert t == {"dest": "Oslo", "start": date(2026, 12, 22), "end": date(2026, 12, 24)}
    t = travel.detect("Wir fliegen am 3.1. nach Gran Canaria", TODAY)
    assert t["dest"] == "Gran Canaria" and t["start"] == date(2027, 1, 3)
    assert travel.detect("Wie wird das Wetter vom 22.12 bis 24.12 in Oslo?", TODAY) is None   # keine Reise genannt
    assert travel.detect("ich fahre nach Hamburg", TODAY) is None                              # kein Datum
    assert travel.detect("ich war vom 1.12 bis 3.12 in Oslo", TODAY) is None                   # vorbei


def test_travel_remember(temp_db, monkeypatch):
    from app.modules.threads import service as ts
    note = travel.remember("Tobias", "ich fahre vom 22.12 - 24.12 nach Oslo", TODAY)
    assert note == "Ich hab mir deine Reise nach Oslo vom 22.12. bis 24.12. gemerkt."
    t = ts.open_for("Tobias")[0]
    assert t["kind"] == "termin" and t["question"] == "Wie war es in Oslo?"
    assert t["next_ask_at"] >= "2026-12-25"     # nach der Rückkehr, nie davor
    assert travel.remember("Tobias", "ich fahre vom 22.12 - 24.12 nach Oslo", TODAY) is None   # schon bekannt


def test_weather_requested_days():
    r = WeatherProvider._requested_days
    assert r("wetter vom 22.12 - 24.12 in oslo", TODAY) == [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)]
    assert r("wie ist das wetter in den nächsten tagen in oslo", TODAY) == [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)]
    assert r("wetter am wochenende", TODAY) == [date(2026, 12, 26), date(2026, 12, 27)]
    assert r("wetter morgen", TODAY) is None
    assert r("wecker um 7.30", TODAY) is None


def test_weather_multi_day_snippet(monkeypatch):
    import app.search.providers.weather as wm
    days = [{"iso_date": f"2026-12-{d}", "description": "Schneefall", "temp_min": -3, "temp_max": 0,
             "precipitation": 1.2} for d in range(21, 30)]
    data = {"current": {"description": "bewölkt"}, "location": "Oslo", "today": days[0], "tomorrow": days[1],
            "forecast_days": days[2:]}
    monkeypatch.setattr(wm, "get_weather_display_data", lambda s, loc: data)
    monkeypatch.setattr(wm, "_get_weather_settings", lambda: {})
    monkeypatch.setattr(wm, "_weather_card", lambda *a, **k: None)
    monkeypatch.setattr(wm, "date", date, raising=False)
    w = WeatherProvider.__new__(WeatherProvider)
    import datetime as _dt

    class _D(_dt.date):
        @classmethod
        def today(cls):
            return TODAY
    monkeypatch.setattr(_dt, "date", _D)
    out = w.search("wie ist das Wetter in den nächsten Tagen in Oslo? ich fahre vom 22.12 - 24.12 dort hin.")
    assert out["snippet"].startswith("Wetter in Oslo: Di 22.12.: Schneefall, -3 bis 0 °C, 1.2 mm;")
    assert "Do 24.12." in out["snippet"]


def test_topics_skip_verbs_and_time_words():
    from app.conversation.service import ConversationService
    c = ConversationService.__new__(ConversationService)
    assert c.extract_topics("ich fahre vom 22.12 - 24.12 dort hin. Am Samstag zum Flughafen") == ["flughafen"]
    assert "fahre" in c.extract_topics("ich fahre gern rad")       # alles klein (Sprache) → wie bisher


def test_template_false_positives(monkeypatch):
    from app.search.providers.football import FootballProvider
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.search.providers.weather import WeatherProvider
    teams = {"essen": None, "darmstadt": {"name": "SV Darmstadt 98"}, "wolfsburg": {"name": "VfL Wolfsburg"}}
    teams = {k: v for k, v in teams.items() if v}
    monkeypatch.setattr(FootballProvider, "_get_teams", lambda self: teams)
    f = FootballProvider()
    assert not f.can_handle("Essen Katzen Mäuse?")
    assert not f.can_handle("ich möchte heute fußball spielen.")
    assert f.can_handle("Auf welchem Platz ist Darmstadt 98?")
    assert f.can_handle("gegen wen spielt Wolfsburg")
    assert not f.can_handle("gegen wen spielt mein Bruder")
    monkeypatch.setattr(HomeAssistantProvider, "__init__", lambda self, *a, **k: None)
    h = HomeAssistantProvider()
    for q in ("Wann hat Jürgen Klopp Geburtstag?", "erstelle einen Termin für morgen 10 Uhr",
              "lösche den Eintrag Test 3 aus meinem Kalender", "Kalendereintrag für morgen 13 Uhr mit dem Namen Test",
              "Such im Internet wer am 16.6 Geburtstag hat"):
        assert not h.can_handle(q), q
    assert h.can_handle("Welche Termine habe ich am Samstag?") and h.can_handle("was steht morgen an?")
    assert not WeatherProvider().can_handle("nicht das wetter. einfach so.")


def test_calendar_weekday_answer(temp_db, monkeypatch):
    from app.search.providers.homeassistant import HomeAssistantProvider
    days = [{"label": "Heute", "weekday": "Montag", "events": [{"title": "A", "time": "08:00"}]},
            {"label": "Samstag", "weekday": "Samstag", "events": [{"title": "Kino", "time": "20:00"}]}]
    monkeypatch.setattr(HomeAssistantProvider, "get_display_data", lambda self, **k: {"days": days, "date": "x"})
    h = HomeAssistantProvider()
    assert h.search("Welche Termine habe ich am Samstag?")["snippet"] == "Am Samstag: 20:00 Kino."
    assert h.search("Was ist am Freitag?")["snippet"] == "Am Freitag sind keine Termine eingetragen."
