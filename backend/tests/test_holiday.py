"""Urlaubsmodus: Licht wie sonst, aufpassen ohne Fehlalarm, Fragen und Antworten."""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.modules.plus import habits, holiday as H

TZ = timezone(timedelta(hours=1))
TODAY = date(2027, 5, 19)                       # Mittwoch
NOW = datetime(2027, 5, 19, 14, 0, tzinfo=TZ)


def _bin(name, cls, state="off", **attrs):
    return {"entity_id": f"binary_sensor.{name}", "state": state, "attributes": {"device_class": cls, "friendly_name": name.title(), **attrs}}


@pytest.fixture()
def house(monkeypatch, temp_db):
    box = {"home": None, "sent": [], "switched": [], "lamps": {"light.wohnzimmer": "off", "light.flur": "off"}, "sensors": [_bin("haustuer", "door"), _bin("kueche", "smoke")], "now": NOW}

    def states():
        sun = {"entity_id": "sun.sun", "state": "x", "attributes": {"next_rising": "2027-05-20T05:00:00+01:00", "next_setting": "2027-05-19T20:00:00+01:00"}}
        return [sun, *box["sensors"], *({"entity_id": e, "state": s, "attributes": {}} for e, s in box["lamps"].items())]

    def switch(entity, on, dimmable=False):
        box["switched"].append((entity, on))
        box["lamps"][entity] = "on" if on else "off"
        return True
    monkeypatch.setattr(H, "_states", states)
    monkeypatch.setattr(H, "_switch", switch)
    monkeypatch.setattr(H, "_send", lambda text, title="", actions=None, quiet=True: box["sent"].append((text, actions)))
    monkeypatch.setattr(H, "someone_home", lambda: box["home"])
    monkeypatch.setattr(H, "_now", lambda: box["now"])
    monkeypatch.setattr(H, "_has", lambda cfg: (True, True, True))
    monkeypatch.setattr(H, "_upcoming", lambda today: box.get("trip"))
    monkeypatch.setattr(habits, "_lamps", lambda cfg: [{"entity_id": e, "name": e.split(".")[1].title(), "state": s, "supports_brightness": True} for e, s in box["lamps"].items()])

    def run(at, **changes):
        box.update(changes)
        box["now"] = at
        H.tick({}, at)
    box["tick"] = run
    return box


def _door(box, state):
    box["sensors"][0]["state"] = state


@pytest.mark.parametrize("text,want", [
    ("Urlaubsmodus bis Sonntag", (TODAY, date(2027, 5, 23))), ("Schalte den Urlaubsmodus bis zum 5. Juni ein", (TODAY, date(2027, 6, 5))),
    ("Urlaubsmodus vom 22.5. bis 29.5.", (date(2027, 5, 22), date(2027, 5, 29))), ("Urlaubsmodus ab morgen für eine Woche", (date(2027, 5, 20), date(2027, 5, 27))),
    ("Urlaubsmodus für 10 Tage", (TODAY, date(2027, 5, 29))), ("Urlaubsmodus an", (TODAY, None)), ("Urlaubsmodus bis zum 5.", (TODAY, date(2027, 6, 5))),
    ("Urlaubsmodus vom 28.12. bis 3.1.", (date(2027, 12, 28), date(2028, 1, 3))), ("Urlaubsmodus ab morgen bis Dienstag", (date(2027, 5, 20), date(2027, 5, 25))),
    ("Urlaubsmodus bis irgendwann", None)])
def test_dates(text, want):
    assert H.span(text, TODAY) == want


def test_talk(house):
    say = lambda t: H.handle(t, "Alex")  # noqa: E731
    assert say("Wir sind wieder da") is None and say("Mach das Licht an") is None        # ohne Urlaub nicht zuständig
    assert "gar nicht an" in say("Urlaubsmodus aus") and say("Ist der Urlaubsmodus an?").startswith("Nein")
    assert "bewohnt" in say("Was ist der Urlaubsmodus?") and H.current() is None
    assert say("Nein, kein Urlaubsmodus") == "Alles klar, dann nicht." and H.current() is None
    assert say("Kannst du auf das Haus aufpassen, wenn wir weg sind?").startswith("Ja, dafür gibt es") and say("Pass auf den Hund auf") is None
    assert "ab morgen" in say("Wir fahren morgen in den Urlaub, pass bitte auf das Haus auf") and say("Kein Urlaubsmodus mehr") and H.current() is None
    assert say("Wenn wir weg sind, Urlaubsmodus an") is None and say("Urlaubsmodus an und Licht aus") is None
    said = say("Pass bitte auf das Haus auf bis Sonntag")
    assert "ab jetzt bis Sonntag, den 23. Mai" in said and "klingelt" in said and H.current()["until"] == "2027-05-23"
    assert "läuft bis Sonntag" in say("Ist der Urlaubsmodus an?")
    assert "weiter auf" in say("Urlaubsmodus nicht ausschalten") and "weiter auf" in say("Nein, Urlaubsmodus anlassen") and H.current()
    assert "bis Montag" in say("Urlaubsmodus bis Montag") and H.current()["until"] == "2027-05-24"
    assert say("Ich bin wieder zu Hause") and H.current() is None


def test_planned_mode_waits_and_can_be_cancelled(house):
    assert "ab morgen" in H.handle("Urlaubsmodus ab morgen bis Sonntag", None)
    house["tick"](NOW + timedelta(hours=8))
    assert not house["sent"] and not house["switched"] and not H.running()
    assert H.handle("Wir sind wieder da", None) is None
    assert "gestrichen" in H.handle("Urlaubsmodus ausschalten", None) and not H._state()["past"]


def test_leaving_the_house_is_no_alarm(house):
    H.handle("Urlaubsmodus bis Sonntag", None)
    for minute, door in ((1, "off"), (5, "on"), (6, "off"), (20, "on"), (21, "off")):
        _door(house, door)
        house["tick"](NOW + timedelta(minutes=minute))
    assert not house["sent"]
    house["lamps"]["light.flur"] = "on"
    house["tick"](NOW + timedelta(minutes=61))
    assert "Noch an: Flur" in house["sent"][0][0] and house["sent"][0][1][0]["say"] == "Schalte alle Lichter aus"
    _door(house, "on")
    house["tick"](NOW + timedelta(minutes=90))
    house["tick"](NOW + timedelta(minutes=91))
    assert len(house["sent"]) == 2 and "Haustuer ist offen, seit 15:30" in house["sent"][1][0] and house["sent"][1][1][0]["say"] == H.BACK
    house["now"] = NOW + timedelta(days=2)
    said = H.handle("Wir sind wieder da", None)
    assert "2 Tage aufgepasst" in said and "Haustuer ging einmal auf, zuletzt am 19.5. um 15:30 Uhr" in said


def test_open_door_at_start_and_lost_sensor_do_not_alarm(house):
    _door(house, "on")
    house["home"] = False
    H.handle("Urlaubsmodus", None)
    house["tick"](NOW)
    assert len(house["sent"]) == 1 and "Noch offen: Haustuer" in house["sent"][0][0]
    for minute, state in ((1, "unavailable"), (2, "on")):
        _door(house, state)
        house["tick"](NOW + timedelta(minutes=minute))
    assert len(house["sent"]) == 1


def test_smoke_counts_even_when_someone_is_home(house):
    H.handle("Urlaubsmodus", None)
    house["sensors"][1]["state"] = "on"
    house["tick"](NOW + timedelta(minutes=1), home=True)
    assert len(house["sent"]) == 1 and "Rauchmelder schlägt an!" in house["sent"][0][0]


def test_motion_inside_only_when_wanted_and_not_with_a_robot(house):
    house["home"] = False
    house["sensors"].append(_bin("diele", "motion"))
    H.handle("Urlaubsmodus", None)
    house["tick"](NOW)
    on = {"plus": {"holiday_motion": True}}
    H.tick(on, NOW + timedelta(minutes=1))
    house["sensors"][2]["state"] = "on"
    house["sensors"].append({"entity_id": "vacuum.berta", "state": "cleaning", "attributes": {}})
    H.tick({}, NOW + timedelta(minutes=2))
    H.tick(on, NOW + timedelta(minutes=3))
    assert len(house["sent"]) == 1
    house["sensors"].pop()
    house["sensors"][2]["state"] = "off"
    H.tick(on, NOW + timedelta(minutes=30))
    house["sensors"][2]["state"] = "on"
    H.tick(on, NOW + timedelta(minutes=31))
    assert len(house["sent"]) == 2 and "Bewegung im Haus (Diele)" in house["sent"][1][0]


def test_coming_home_early_pauses_and_asks_once(house):
    house["home"] = False
    H.handle("Urlaubsmodus bis Sonntag", None)
    house["tick"](NOW)
    evening = NOW.replace(hour=20, minute=45)
    house["tick"](evening)
    assert [e for e, on in house["switched"] if on]
    lit = len(house["switched"])
    _door(house, "on")
    house["tick"](evening + timedelta(minutes=1), home=True)
    house["tick"](evening + timedelta(minutes=2))
    assert len(house["sent"]) == 2 and "beenden?" in house["sent"][1][0] and [a["say"] for a in house["sent"][1][1]] == [H.BACK, "Nein, Urlaubsmodus anlassen"]
    assert len(house["switched"]) == lit and H.current()["mine"] == []          # das Licht bleibt an
    assert H.handle(H.BACK, None).startswith("Willkommen zurück!") and H.current() is None


def test_ends_by_itself_or_keeps_going_when_nobody_is_back(house):
    H.handle("Urlaubsmodus bis Freitag", None)
    after = datetime(2027, 5, 22, 0, 0, tzinfo=TZ)
    house["tick"](after, home=False)
    house["tick"](after + timedelta(minutes=1))
    assert H.current() and sum("noch niemand" in t for t, _a in house["sent"]) == 1
    house["tick"](after + timedelta(minutes=2), home=None)
    assert H.current() is None and "Willkommen zurück" in house["sent"][-1][0]


def _log(day, *events):
    return [(f"light.{lamp}", lamp.title(), state, f"{day.isoformat()}T{at}:00") for lamp, state, at in events]


def test_plan_copies_a_real_evening_but_only_in_the_dark(temp_db):
    lamps = [{"entity_id": "light.wohnzimmer", "name": "Wohnzimmer"}, {"entity_id": "light.flur", "name": "Flur"}, {"entity_id": "light.diele", "name": "Diele"}]
    rows = _log(TODAY - timedelta(days=1), ("wohnzimmer", "on", "15:00"), ("flur", "on", "12:00"), ("flur", "off", "13:00"), ("diele", "on", "20:30"), ("diele", "off", "23:00"), ("flur", "on", "21:00"), ("flur", "off", "21:20"))
    rows += _log(TODAY, ("wohnzimmer", "off", "01:00")) + _log(TODAY - timedelta(days=3), ("flur", "on", "20:30"), ("flur", "off", "23:00"))
    for seed in range(40):
        spans = H.plan(rows, lamps, TODAY, 5 * 60, 20 * 60, {"light.diele"}, random.Random(seed))
        assert [s["entity"] for s in sorted(spans, key=lambda s: s["entity"])] == ["light.flur", "light.wohnzimmer"]
        assert all(20 * 60 <= s["on"] < s["off"] <= 23 * 60 + 59 for s in spans)
        assert next(s for s in spans if "wohn" in s["entity"])["off"] >= 23 * 60 + 30


@pytest.mark.parametrize("sunset", [16 * 60, 18 * 60, 21 * 60 + 40, 22 * 60 + 20])
def test_without_a_log_there_is_a_simple_evening(temp_db, sunset):
    lamps = [{"entity_id": f"light.{n}", "name": n} for n in ("flur", "wohnzimmer")]
    for seed in range(40):
        spans = H.plan([], lamps, TODAY, 300, sunset, set(), random.Random(seed))
        assert spans and all(sunset <= s["on"] < s["off"] < 1440 for s in spans), spans
    assert H.plan([], [], TODAY, 300, sunset, set(), random.Random(1)) == []


def test_only_its_own_lights_are_switched_off(house):
    house["home"] = False
    house["lamps"]["light.flur"] = "on"                                        # hat jemand brennen lassen
    H.handle("Urlaubsmodus bis Sonntag", None)
    at = NOW
    while at < NOW + timedelta(hours=11):
        house["tick"](at)
        at += timedelta(minutes=5)
    assert house["lamps"] == {"light.wohnzimmer": "off", "light.flur": "on"}
    assert house["switched"] == [("light.wohnzimmer", True), ("light.wohnzimmer", False)]


def test_no_light_on_the_day_of_return_when_presence_is_unknown(house):
    H.handle("Urlaubsmodus bis Freitag", None)
    house["tick"](datetime(2027, 5, 21, 21, 30, tzinfo=TZ))
    assert not house["switched"]


def test_offer_the_evening_before(house):
    house["trip"] = ("„Urlaub“", date(2027, 5, 20), date(2027, 5, 27))
    for hour in (12, 18, 19):
        house["tick"](NOW.replace(hour=hour))
    (text, actions), = house["sent"]
    assert "beginnt morgen" in text
    assert "ab morgen bis Donnerstag, den 27. Mai" in H.handle(actions[0]["say"], None)


def test_calendar_and_trips_for_the_offer(monkeypatch, temp_db):
    from app.services import household_plans as plans
    d = lambda n: TODAY + timedelta(days=n)  # noqa: E731
    trips, events = [{"person": "Alex", "dest": "Oslo", "with": "wir", "start": d(1).isoformat(), "end": d(4).isoformat()}], [(d(1), d(1), "", "Urlaub"), (d(0), d(5), "", "Urlaub"), (d(1), d(3), "", "Messe")]
    monkeypatch.setattr(plans, "_load", lambda t: trips)
    monkeypatch.setattr(plans, "calendar_events", lambda a, b, t: (events, True))
    assert H._upcoming(TODAY) is None                                          # nur für eine Person gesagt: könnte eine Überraschung sein
    events.append((d(1), d(6), "", "Sommerurlaub"))
    assert H._upcoming(TODAY) == ("„Sommerurlaub“", d(1), d(6))
    trips[0]["with"] = "alle"
    assert H._upcoming(TODAY)[0] == "Eure Reise nach Oslo"


def test_holidays_are_no_habit(house, monkeypatch):
    house["home"] = False
    H.handle("Urlaubsmodus bis Sonntag", None)
    assert H.covers(TODAY) and H.covers(TODAY + timedelta(days=4)) and not H.covers(TODAY - timedelta(days=1))
    monkeypatch.setattr(habits, "enabled", lambda cfg: True)
    monkeypatch.setattr(habits, "collect", lambda cfg, now: True)
    monkeypatch.setattr(habits, "sample", lambda *a: pytest.fail("im Urlaub"))
    monkeypatch.setattr(habits, "suggest", lambda *a: pytest.fail("im Urlaub"))
    habits.tick({}, NOW.replace(hour=18))
    house["now"] = NOW + timedelta(days=2)
    H.handle("Wir sind zurück", None)
    assert H.covers(TODAY + timedelta(days=1)) and not H.covers(TODAY + timedelta(days=3))


def test_cameras_tell_more_during_the_holiday(house, monkeypatch):
    from app.modules.cameras import events, push
    from app.services import push_service
    sent = []
    monkeypatch.setattr(push_service, "send_notification", lambda name, text, **k: sent.append((text, k.get("person"))) or 1)
    monkeypatch.setattr(push, "_sent", {})
    kinds = {1: {"motion"}, 2: {"motion"}, 3: {"motion", "person"}, 4: {"ring"}}
    monkeypatch.setattr(events, "kinds_of", lambda i: kinds[i])
    assert push.notify(1, "camera.hof", "Hof") == 0
    house["home"] = False
    H.handle("Urlaubsmodus bis Sonntag", None)
    for i in (1, 1, 2, 3, 4, 4):
        push.notify(i, "camera.hof", "Hof")
    assert sent == [("Bewegung erkannt.", None), ("Person erkannt.", None), ("Es hat geklingelt.", None)]
    push.change("Alex", "camera.garten", "person", True)
    sent.clear()
    push.notify(4, "camera.hof", "Hof")
    assert sent == [("Es hat geklingelt.", "Alex")]
    house["home"] = True
    push._sent.clear()
    assert push.notify(3, "camera.hof", "Hof") == 0


def test_free_edition(house, free_tier):
    assert "Erika Plus" in H.handle("Urlaubsmodus bis Sonntag", None)
    assert H._state().get("run") is None and H.camera_wants({"ring"}, "camera.hof") == set()
    assert import_module("app.skills.003_holiday").SKILL.name == "holiday"


def test_expired_licence_switches_its_lights_off(house, monkeypatch):
    house["home"] = False
    H.handle("Urlaubsmodus", None)
    house["tick"](NOW.replace(hour=20, minute=45))
    assert H.current()["mine"]
    monkeypatch.setattr("app.services.premium.has", lambda f: False)
    house["tick"](NOW.replace(hour=20, minute=46))
    assert "on" not in house["lamps"].values()


def test_admin_dates(house):
    with pytest.raises(ValueError):
        H.switch(True, "2027-05-20", "2027-05-01")
    H.switch(True, "", "2027-05-23")
    assert H.view()["on"] and H.view()["until"] == "2027-05-23"
    H.switch(False)
    assert H.view() == {"on": False, "from": "", "until": "", "text": "Der Urlaubsmodus ist aus."}


# ── Lampen selbst wählen ──────────────────────────────────────────────

def _own(*lamps):
    return {"plus": {"holiday_own": True, "holiday_lamps": list(lamps)}}


def test_chosen_lamps_go_on_every_evening_and_no_others(temp_db):
    lamps = [{"entity_id": e, "name": e} for e in ("light.wohnzimmer", "light.flur", "switch.tresen", "switch.kugeln", *(f"light.l{i}" for i in range(8)))]
    rows = _log(TODAY - timedelta(days=1), ("wohnzimmer", "on", "20:15"), ("wohnzimmer", "off", "23:00"), ("flur", "on", "20:30"), ("flur", "off", "22:00"))
    day = (TODAY - timedelta(days=2)).isoformat()
    for m in range(0, 120, 8):                                                    # Bewegungsmelder: ständig an und aus
        rows += [("switch.tresen", "Tresen", "on", f"{day}T{20 + m // 60}:{m % 60:02d}:00"), ("switch.tresen", "Tresen", "off", f"{day}T{20 + (m + 4) // 60}:{(m + 4) % 60:02d}:00")]
    assert habits.restless(rows, TODAY) == {"switch.tresen"}
    want = {"light.wohnzimmer", "switch.tresen", "switch.kugeln", *(f"light.l{i}" for i in range(8))}
    for seed in range(40):
        spans = H.plan(rows, lamps, TODAY, 300, 20 * 60, {"switch.tresen"}, random.Random(seed), want)
        assert {s["entity"] for s in spans} == want and all(20 * 60 <= s["on"] < s["off"] < 1440 for s in spans)
        assert sum(s["entity"] == "switch.tresen" for s in spans) == 1             # ein ruhiger Abschnitt, kein Flackern
        for sunset in (16 * 60, 22 * 60 + 20, 23 * 60 + 20):
            assert all(sunset <= s["on"] < s["off"] < 1440 for s in H.plan([], lamps, TODAY, 300, sunset, set(), random.Random(seed), want))
    assert H.plan(rows, lamps, TODAY, 300, 20 * 60, set(), random.Random(1), set()) == []


def test_choice_before_and_after_the_first_tick():
    lamps = [{"entity_id": e} for e in ("light.a", "switch.b", "switch.c")]
    assert H.chosen({}, lamps, {"switch.b"}) is None
    assert H.chosen({"holiday_own": True, "holiday_lamps": None}, lamps, {"switch.b"}) == {"light.a", "switch.c"}
    assert H.chosen({"holiday_own": True, "holiday_lamps": ["switch.b", "light.weg"]}, lamps, {"switch.b"}) == {"switch.b"}
    from app.modules.plus import normalize_config
    assert normalize_config({"holiday_lamps": ["switch.b", "switch.b", "lock.tuer", 3]})["holiday_lamps"] == ["switch.b"]


def test_new_choice_counts_at_once_and_a_socket_timer_does_not_win(house):
    house["home"] = False
    house["lamps"] = {"light.wohnzimmer": "off", "switch.tresen": "off"}
    H.handle("Urlaubsmodus bis Sonntag", None)
    at = datetime(2027, 5, 19, 20, 1, tzinfo=TZ)
    H.tick(_own("light.wohnzimmer"), at)
    assert {s["entity"] for s in H._state()["run"]["plan"]["spans"]} == {"light.wohnzimmer"}
    while house["lamps"]["switch.tresen"] == "off" and at.hour < 23:
        at += timedelta(minutes=1)
        H.tick(_own("switch.tresen"), at)
    assert house["lamps"] == {"light.wohnzimmer": "off", "switch.tresen": "on"}
    house["lamps"]["switch.tresen"] = "off"                                       # der Bewegungsmelder-Timer schaltet aus
    H.tick(_own("switch.tresen"), at)
    assert house["lamps"]["switch.tresen"] == "on"


def test_choosing_in_the_app(house, monkeypatch):
    from app.services import app_settings as A
    from app.services.integration_config_service import IntegrationConfigService as C
    house["lamps"] = {"light.wohnzimmer": "off", "switch.tresen": "off"}
    ids = lambda: [i.id for _t, items in A._catalog(C().get_config()) for i in items if "holiday" in i.id]  # noqa: E731
    assert "plus.holiday_own" in ids() and not any("lamp." in i for i in ids())
    C().update_config({"plus": {"holiday_own": True}})
    assert "holiday.lamp.switch.tresen" in ids()
    H.choose("switch.tresen", False)
    assert C().get_config()["plus"]["holiday_lamps"] == ["light.wohnzimmer"]
    H.choose("switch.tresen", True)
    assert {x["id"]: x["on"] for x in H.lamp_choice()["lamps"]} == {"light.wohnzimmer": True, "switch.tresen": True}
    C().update_config({"plus": {"holiday_own": False}})
    assert not any("lamp." in i for i in ids()) and C().get_config()["plus"]["holiday_lamps"]
