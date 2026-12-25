"""Elfte Runde (25.12.2026): Kalenderzeiträume, Stromkosten, Ladestopps, Wiederholungen, Einkauf, Timer, Brüche."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from zoneinfo import ZoneInfo

import pytest

from app.services import repeating
from tests.test_households import S, _ctx, _said, home  # noqa: F401

cal = import_module("app.skills.061_calendar_ask")
cost = import_module("app.skills.057_power_cost")
every = import_module("app.skills.109_every")
later = import_module("app.skills.029_later_and_regular")
status = import_module("app.skills.160_home_status")
shop = import_module("app.skills.145_shopping_list")
timer = import_module("app.skills.130_timer")
TZ, TODAY = ZoneInfo("Europe/Berlin"), date(2026, 12, 25)
NOW = datetime(2026, 12, 25, 10, 0, tzinfo=TZ)


def _user(text, person="Alex"):
    from app.database.db import get_connection
    with get_connection() as c:
        c.execute("INSERT INTO conversation_messages(role, person_name, message, created_at) VALUES ('user',?,?,?)", (person, text, datetime.now(timezone.utc).isoformat()))


@pytest.mark.parametrize("text,first,last", [
    ("Was sind meine Termine im Januar?", date(2027, 1, 1), date(2027, 1, 31)), ("Was steht in den nächsten 7 Tagen an?", TODAY, date(2027, 1, 1)),
    ("Termine nächsten Monat", date(2027, 1, 1), date(2027, 1, 31)), ("Termine im Dezember", TODAY, date(2026, 12, 31)), ("Ende Februar", date(2027, 2, 20), date(2027, 2, 28)),
    ("in zwei Wochen", date(2027, 1, 4), date(2027, 1, 10)), ("am 5. Januar", date(2027, 1, 5), date(2027, 1, 5)), ("letzten Sonntag", date(2026, 12, 20), date(2026, 12, 20)),
    ("diese Woche", TODAY, date(2026, 12, 27)), ("in den nächsten zwei Wochen", TODAY, date(2027, 1, 8)),
])
def test_periods(text, first, last):
    assert cal.period(text, TODAY)[1:] == (first, last)


def test_period_leaves_simple_days_to_the_template():
    assert all(cal.period(t, TODAY) is None for t in ("Was steht heute an?", "Was steht morgen an?", "Welche Termine habe ich am Samstag?"))


@pytest.fixture
def diary(home, monkeypatch):
    from app.services import time_parse_de as T
    monkeypatch.setattr(T, "now_local", lambda now=None: NOW)
    home.asked = []
    rows = [("Erster Weihnachtstag", "2026-12-25", None), ("Quiz", "2026-12-27T14:00:00", "2026-12-27T15:00:00"), ("Zahnarzt Dr. Test", "2027-01-05T08:30:00", "2027-01-05T09:00:00")] + \
        [("Training", f"{date(2026, 12, 29) + timedelta(days=7 * i)}T19:00:00", f"{date(2026, 12, 29) + timedelta(days=7 * i)}T20:00:00") for i in range(5)]

    def fetch(first, last):
        home.asked.append((first, last))
        out = []
        for title, start, end in rows:
            at = datetime.fromisoformat(start)
            if first <= at.date() <= last:
                out.append({"day": at.date(), "to": at.date(), "time": f"{at:%H:%M}" if end else "", "until": "", "end": datetime.fromisoformat(end) if end else None, "title": title, "where": ""})
        return sorted(out, key=lambda r: (r["day"], r["time"]))
    monkeypatch.setattr(cal, "fetch", fetch)
    monkeypatch.setattr(cal, "_none_there", lambda: None)
    return home


def test_calendar_conversation(diary):
    ask = lambda t: cal._handle(_ctx(t, diary))[0]  # noqa: E731
    out = ask("was steht in den nächsten 7 Tagen an?")
    assert "heute Erster Weihnachtstag" in out and "übermorgen um 14:00 Uhr Quiz" in out and "7 Tagen:" in out and "Training" in out
    out = ask("was sind meine Termine im Januar?")
    assert out.startswith("Im Januar: ") and "dienstags um 19:00 Uhr Training" in out and "Dienstag, 5.1. um 08:30 Uhr Zahnarzt" in out and "Weihnacht" not in out
    assert ask("mehr nicht?") is None                                   # ohne Kalenderfrage davor
    _user("was steht in den nächsten 7 Tagen an?")
    assert ask("mehr nicht?").startswith("Danach stehen noch an: ") and diary.asked[-1][0] == date(2027, 1, 2)
    assert ask("und im März?") == "Im März ist nichts im Kalender eingetragen."
    assert ask("Wann ist der Zahnarzt?") == "Dienstag, 5.1. um 08:30 Uhr Zahnarzt Dr. Test." and ask("Wann ist Ostern?") is None
    assert "Quiz" in ask("Wann ist mein nächster Termin?")
    for other in ("Trag im Januar einen Termin ein", "Wie wird das Wetter im Januar?", "Was steht heute an?", "Mach das Licht an", "Wer spielt im Januar?"):
        assert ask(other) is None, other


def test_power_cost_like_the_display(home, monkeypatch):
    from app.services.feature_service import FeatureService as F
    home.cfg = {"energy": {"enabled": True, "sensors": [{"id": "n", "entity_id": "sensor.g", "role": "grid"}], "tariffs": {"grid_price_ct": 30}}}
    monkeypatch.setattr(F, "has_feature", lambda self, f: True)
    monkeypatch.setattr(cost, "display_data", lambda view: {"sensors": [{"role": "grid", "netzbezug": 10.0, "netzbezug_total": 100.0, "costs": {"netzbezug_cost": 3.0 if view == "today" else 30.0, "fixed_costs": 0.5, "einspeisung_value": 0.0}}]})
    assert cost.answer("wie hoch waren meine Stromkosten heute?") == "Heute bisher 10,0 Kilowattstunden aus dem Netz, das kostet 3,00 Euro. Mit Grundpreis und festen Gebühren sind es 3,50 Euro."
    assert cost.answer("Was hat der Strom diesen Monat gekostet?").startswith("Diesen Monat bisher 100,0")
    _said("Heute bisher 10,0 Kilowattstunden aus dem Netz, das kostet 3,00 Euro.")
    assert cost._handle(_ctx("und diesen Monat?", home))[0].startswith("Diesen Monat bisher") and cost._handle(_ctx("und morgen?", home))[0] is None
    for other in ("Was kostet der Strom gerade?", "Lohnt sich ein anderer Stromanbieter?", "Was hat das Laden gekostet?", "Wie viel Strom verbrauchen wir?"):
        assert cost.answer(other) is None, other
    monkeypatch.setattr(F, "has_feature", lambda self, f: False)
    assert "Erika Plus" in cost.answer("Stromkosten heute")
    home.cfg = {}
    assert "kein Stromzähler" in cost.answer("Wie hoch waren meine Stromkosten heute?")


def test_charging_stops_use_the_trip_before(home, monkeypatch):
    from app.services import drive_time
    rng = import_module("app.skills.068_car_range")
    monkeypatch.setattr(drive_time, "trip", lambda t, h: ("Hamburg", 145, 105) if "Hamburg" in t else None)
    home.cfg = {"vehicles": {"enabled": True, "items": [{"id": "z", "label": "Zoe", "battery_entity": "sensor.b", "range_entity": "sensor.r", "ev_profile_enabled": True, "battery_capacity_kwh": 27}]}, "energy": {"tariffs": {"grid_price_ct": 30}}}
    home.states = [S("sensor.b", "64"), S("sensor.r", "87", unit_of_measurement="km")]
    ask = lambda t: rng._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("wie oft muss ich das Auto laden bei der Strecke?") is None              # keine Strecke bekannt
    _user("wie weit ist es nach Hamburg?")
    out = ask("wie oft muss ich das Auto laden bei der Strecke?")
    assert "145 Kilometer" in out and "unterwegs einmal laden" in out and "voll geladen etwa 136" in out
    assert "Euro" in ask("was kostet mich die Fahrt?") and "290 Kilometer" in ask("Wie oft muss ich hin und zurück laden?")
    assert "unterwegs" in ask("schaffe ich das ohne laden?") and ask("Reicht das Geld dafür?") is None
    home.states = [S("sensor.b", "40"), S("sensor.r", "150", unit_of_measurement="km")]
    assert "reicht nur knapp" in ask("schaffe ich das ohne laden?")
    home.states = [S("sensor.b", "100"), S("sensor.r", "300", unit_of_measurement="km")]
    assert "nicht laden" in ask("schaffe ich das ohne laden?")
    home.cfg = {}
    assert "nicht eingerichtet" in ask("wie oft muss ich laden bei der Strecke?")


@pytest.mark.parametrize("text,rule", [
    ("jeden Montag um 19 Uhr", "w1:0"), ("jeden Tag um 8", "d1"), ("täglich", "d1"), ("alle zwei Wochen", "w2:"), ("jeden zweiten Dienstag", "w2:1"), ("montags und donnerstags", "w1:0,3"), ("jeden Montag und Freitag", "w1:0,4"),
    ("werktags um 7", "w1:0,1,2,3,4"), ("am 1. jedes Monats", "m1:1"), ("jeden Monat am 15.", "m1:15"), ("jeden Abend um 8", "d1"), ("alle drei Tage", "d3"), ("jede Woche", "w1:"), ("jeden Freitagabend um 6", "w1:4"),
    ("am Montag um 8", None), ("morgen Abend", None), ("in zwei Wochen", None), ("jeder weiß das", None), ("alle Lichter aus", None),
])
def test_repeat_rules(text, rule):
    hit = repeating.parse(text)
    assert (hit[0] if hit else None) == rule


def test_repeat_dates():
    rule, at = repeating.first("w1:0", 19, 0, NOW)
    assert at.date() == date(2026, 12, 28) and repeating.following("w1:0", at, at).date() == date(2027, 1, 4)
    assert repeating.following("w2:0", at, at).date() == date(2027, 1, 11) and repeating.following("d3", at, at).date() == date(2026, 12, 31)
    assert repeating.first("d1", 8, 0, NOW)[1].date() == date(2026, 12, 26) and repeating.first("d1", 11, 0, NOW)[1].date() == TODAY
    end = datetime(2027, 1, 31, 9, 0, tzinfo=TZ)
    assert repeating.following("m1:31", end, end).date() == date(2027, 2, 28)
    summer = datetime(2027, 3, 27, 8, 0, tzinfo=TZ)                    # Zeitumstellung: bleibt 8 Uhr
    assert repeating.following("d1", summer, summer).hour == 8
    assert repeating.following("d1", datetime(2026, 12, 1, 8, 0, tzinfo=TZ), NOW).date() == date(2026, 12, 26)       # war lange aus


def test_repeating_reminder_goes_on(home):
    from app.database.db import get_connection
    ask = lambda t: every._handle(_ctx(t, home))[0]  # noqa: E731
    out = ask("Erinnere mich jeden Montag um 19 Uhr an die Blumen")
    assert "jeden Montag um 19:00 Uhr an: Blumen" in out
    with get_connection() as c:
        old = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        for _ in range(2):                                              # zweimal fällig: höchstens eine offene bleibt stehen
            c.execute("UPDATE reminders SET fire_at=?, notified=1 WHERE notified=0", (old,))
            repeating.advance(c)
        rows = [tuple(r) for r in c.execute("SELECT notified, dismissed, repeat_rule FROM reminders ORDER BY id")]
    assert rows == [(1, 1, None), (1, 0, None), (0, 0, "w1:0")]
    assert "Blumen jeden Montag" in home.core._try_reminder_command("Welche Erinnerungen habe ich?", "Alex")
    home.core._try_reminder_command("Lösche die Erinnerung an die Blumen", "Alex")
    with get_connection() as c:
        c.execute("UPDATE reminders SET notified=notified")
        assert repeating.advance(c) == 0 and c.execute("SELECT count(*) FROM reminders WHERE dismissed=0").fetchone()[0] == 0


def test_repeat_asks_for_the_time(home):
    ask = lambda t: every._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("Erinnere mich jeden Donnerstag an die Biotonne") == "Um wie viel Uhr?"
    assert "jeden Donnerstag um 18:00 Uhr an: Biotonne" in ask("um 18 Uhr")
    assert "24 Stunden" in ask("Stell den Wecker jeden Tag auf 6 Uhr") and ask("Erinnere mich morgen um 8 an Tee") is None


def test_regular_light(home, monkeypatch):
    from app.database.db import get_connection
    from app.services import equipment
    monkeypatch.setattr(equipment, "lights", lambda: True)
    out = later._handle(_ctx("Mach jeden Abend um 8 das Licht im Flur an", home))[0]
    assert "jeden Tag um 20:00 Uhr" in out and "Lösche die Erinnerung Licht im Flur" in out
    with get_connection() as c:
        r = c.execute("SELECT light_command, repeat_rule FROM reminders").fetchone()
    assert r["light_command"] == "Mach das Licht im Flur an" and r["repeat_rule"] == "d1"
    assert "gelöscht" in home.core._try_reminder_command("Lösche die Erinnerung Licht im Flur", "Alex")


@pytest.mark.parametrize("text,want", [("Was ist ein Drittel plus ein Viertel?", "7/12"), ("Was ist zwei Drittel von 90?", "ergibt 60."), ("Was ist die Hälfte von 7?", "3,5"), ("Was ist 3/4 + 1/8?", "7/8"), ("Was ist ein Viertel?", None), ("Was ist 12 mal 12?", None)])
def test_fractions(text, want):
    out = status.fraction_answer(text)
    assert want in out if want else out is None


def test_dates_and_clock():
    count = import_module("app.skills.056_countdown")
    assert status.date_in("Welcher Tag ist in drei Wochen?", TODAY) == "Das ist Freitag, der 15. Januar 2027."
    assert count.until_clock("Wie lange noch bis Mitternacht?", NOW) == "Noch 14 Stunden." and "8 Stunden" in count.until_clock("Wie lange noch bis 18 Uhr?", NOW)
    assert count.until_clock("Wie lange noch bis Ostern?", NOW) is None


def test_leaving_the_house_switches_nothing(home):
    assert home.core._try_light_command("Wir gehen jetzt alle aus dem Haus") is None and home.started == []


def test_shopping(home, monkeypatch):
    from app.services import sync_service as sy
    items = [{"id": 1, "text": "Milch"}, {"id": 2, "text": "Äpfel"}]
    monkeypatch.setattr(sy, "list_items", lambda: list(items))
    monkeypatch.setattr(sy, "delete_item", lambda i: items.__delitem__(next(n for n, x in enumerate(items) if x["id"] == i)))
    monkeypatch.setattr(sy, "create_item", lambda t: items.append({"id": len(items) + 10, "text": t}))
    ask = lambda t: shop._handle(_ctx(t, home))[0]  # noqa: E731
    assert ask("Ist Butter auf der Liste?") == "Nein, Butter steht nicht auf der Einkaufsliste." and ask("Ist Milch auf der Einkaufsliste?").startswith("Ja")
    assert "Äpfel" in home.core._try_shopping_command("Zwei Packungen Mehl und ein Kilo Reis auf die Einkaufsliste") or len(items) == 4
    _said("Auf die Einkaufsliste gesetzt: Milch, Äpfel.")
    assert "gestrichen: Äpfel" in ask("die Äpfel wieder weg")
    out = ask("Leere die Einkaufsliste")
    assert out.endswith(shop.SURE) and items
    _said(out)
    assert ask("ja") == "Okay, die Einkaufsliste ist jetzt leer." and not items


def test_timers(home):
    from app.api.routers.timer import cancel_timer, get_timer_status
    ask = lambda t: timer._handle(_ctx(t, home))[0]  # noqa: E731
    cancel_timer()
    assert "Pizza" in ask("Timer Pizza 12 Minuten und Timer Nudeln 8 Minuten") and len(get_timer_status()["timers"]) == 2
    cancel_timer()
    _said(ask("Stell einen Timer auf 10 Minuten"))
    assert ask("noch fünf Minuten länger").startswith("Okay, noch 1") and len(get_timer_status()["timers"]) == 1
    assert home.core._try_timer_command("Wecker aus") == "Es ist kein Wecker gestellt."
    cancel_timer()


def test_small_ones(home, monkeypatch):
    tell, emergency, radio = (import_module(f"app.skills.{n}") for n in ("017_tell_person", "001_emergency", "035_radio"))
    assert tell.parse("Sag Max er soll sein Zimmer aufräumen", ["Max"]) == ("Max", "Du sollst dein Zimmer aufräumen.")
    assert emergency.answer("Mein Mann ist umgekippt") == emergency.LIFE and emergency.answer("Der Weihnachtsbaum ist umgekippt") is None
    assert not radio._ARTIST.match("spiel was mit mir") and radio._ARTIST.match("spiel was von queen")


def test_date_without_a_clock_means_morning(home):
    from app.brain import tools as T
    day = date.today() + timedelta(days=9)
    ctx = lambda t: T.ToolContext(person_name="Alex", core=home.core, user_message=t)  # noqa: E731
    assert "um 09:00 Uhr" in T._reminder({"text": "Post", "zeitpunkt": f"{day}T16:23"}, ctx(f"Erinnere mich am {day.day}.{day.month}. an die Post"))
    assert "um 16:00 Uhr" in T._reminder({"text": "Post", "zeitpunkt": f"{day}T16:00"}, ctx(f"Erinnere mich am {day.day}.{day.month}. um 16 Uhr an die Post"))
