"""Abläufe mit Bedingung und Wiederholung: Satz verstehen, nachfragen, zur Uhrzeit prüfen."""
from datetime import datetime, timedelta
from importlib import import_module
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.modules.watches import routine as RT, service as ws
from app.skills.base import SkillContext

S = import_module("app.skills.001_routines")
TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2027, 1, 4, 20, 0, tzinfo=TZ)          # Montagabend
CAR = {"id": "kombi", "label": "Kombi", "battery_entity": "sensor.kombi_akku", "climate_button_entity": "button.kombi_klima",
       "start_charging_button_entity": "button.kombi_laden", "stop_charging_button_entity": "button.kombi_stopp"}
ROBOT = {"entity_id": "vacuum.berta", "name": "Berta", "domain": "vacuum", "state": "docked"}
ROOMS = {"vacuum_configs": {"vacuum.berta": {"rooms": [{"id": 1, "name": "Küche"}, {"id": 2, "name": "Flur"}], "modes": []}}}


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.integrations.robot_core import RobotCore
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    from app.modules.presence import service as P
    from app.services import equipment, premium, time_parse_de
    from app.services.homeassistant_service import HomeAssistantService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.notification_service import NotificationService
    h = SimpleNamespace(now=NOW, temp=1.0, code=0, wet=0.0, sun="below_horizon", sun_attr={}, told=[], done=[], plus=True, bell=True, weather=True, people={"tobias": True, "lina": True})
    cfg = {"watches": {"enabled": True}, "vehicles": {"enabled": True, "items": [CAR]}, "robots": ROOMS}
    monkeypatch.setattr(equipment, "config", lambda: cfg)
    monkeypatch.setattr(equipment, "robots", lambda c, domain="vacuum": [dict(ROBOT)] if domain == "vacuum" else [])
    monkeypatch.setattr(IntegrationConfigService, "get_config", lambda self: cfg)
    has = premium.has
    monkeypatch.setattr(premium, "has", lambda f: (has(f) if h.plus else False))
    monkeypatch.setattr(time_parse_de, "now_local", lambda now=None: now or h.now)
    monkeypatch.setattr(ws, "_local_now", lambda: h.now)
    monkeypatch.setattr(RT, "weather", lambda fresh=False: {"temperature": h.temp, "weathercode": h.code, "precipitation": h.wet} if h.weather else None)
    monkeypatch.setattr(HomeAssistantService, "get_state", lambda self, e: {"state": h.sun, "attributes": h.sun_attr} if e == "sun.sun" else None)
    monkeypatch.setattr(S, "_bell", lambda: h.bell)
    monkeypatch.setattr(P, "people", lambda: dict(h.people))
    monkeypatch.setattr(P, "consented", lambda who: (who or "").lower() in h.people)
    monkeypatch.setattr(H, "get_lights", lambda self: [{"name": n, "entity_id": f"light.{n.lower()}", "is_group": True, "state": "off"} for n in ("Flur", "Küche")])
    monkeypatch.setattr(H, "_get", lambda self, path: [])
    monkeypatch.setattr(NotificationService, "create_manual_notification", lambda self, text, **k: h.told.append(text))
    monkeypatch.setattr(ws, "_run_action", lambda a: h.done.append(a.get("entity_id") or a.get("command") or a["type"]) or f"{a['label']}: erledigt")
    monkeypatch.setattr(RobotCore, "_person_names", staticmethod(lambda: ["Tobias", "Lina"]))
    S._pending.clear()
    h.core = RobotCore()
    h.say = lambda text, who="Tobias": S._handle(SkillContext(message=text, captured=text, person_name=who, core=h.core))[0]
    h.rows = lambda: [w for w in ws.active() if w["kind"] == RT.KIND]

    def tick(at):
        h.now = at
        return sum(RT.check(w, at) for w in h.rows())
    h.tick = tick
    return h


CLIMA = "wenn es kälter ist als 3 Grad schalte um 7 Uhr die Klimaanlage vom Auto an"
MORNING = datetime(2027, 1, 5, 7, 0, 30, tzinfo=TZ)


def one(house):
    rows = house.rows()
    assert len(rows) == 1
    return rows[0]


@pytest.mark.parametrize("answer,repeat,rule,until", [
    ("nur morgen", 0, None, None), ("einmal", 0, None, None), ("werktags", 1, "w1:0,1,2,3,4", None), ("jeden Tag", 1, "d1", None), ("für immer", 1, "d1", None),
    ("drei Tage lang", 1, "d1", "2027-01-07"), ("die ganze Woche", 1, "d1", "2027-01-10"), ("diese Woche", 1, "d1", "2027-01-10"), ("bis März bitte", 1, "d1", "2027-03-31"),
    ("am Wochenende", 1, "w1:5,6", None), ("montags und mittwochs", 1, "w1:0,2", None), ("jeden Tag bis Ende Februar", 1, "d1", "2027-02-28"), ("für zwei Wochen", 1, "d1", "2027-01-18"),
    ("bis zum 20. Januar", 1, "d1", "2027-01-20"), ("den ganzen Winter", 1, "d1", "2027-03-31"), ("bis Freitag", 1, "d1", "2027-01-08")])
def test_erika_asks_how_often(house, answer, repeat, rule, until):
    assert "nur morgen um 7 Uhr" in house.say(CLIMA) and not house.rows()
    assert house.say(answer).startswith("Okay")
    w = one(house)
    p = w["params"]
    assert (w["repeat"], p["trigger"].get("rule"), p.get("until")) == (repeat, rule, until)
    assert p["cond"] == [{"type": "temp", "op": "lt", "value": 3.0}] and p["action"]["entity_id"] == "button.kombi_klima"


def test_answers_that_are_not_an_answer(house):
    house.say(CLIMA)
    assert house.say("nein") == "In Ordnung, dann lege ich nichts an." and not house.rows()
    house.say(CLIMA)
    assert house.say("Wie wird das Wetter?") is None and house.say("jeden Tag") is None and not house.rows()
    house.say(CLIMA)
    assert "Wie oft" in house.say("ja") and house.say("egal") is None and not house.rows()
    house.say(CLIMA)
    assert house.say("werktags", who="Lina") is None


@pytest.mark.parametrize("text,at,rule,conds", [
    ("Schalte werktags um 7 Uhr die Klimaanlage im Kombi ein, wenn es unter 3 Grad ist", "2027-01-05T07:00", "w1:0,1,2,3,4", 1),
    ("Mach morgen um 7 Uhr die Klimaanlage vom Kombi an, aber nur wenn es draußen kälter als minus 2 Grad ist", "2027-01-05T07:00", None, 1),
    ("Wenn es morgen früh kälter als 3 Grad ist, schalte um 7 Uhr die Klimaanlage im Auto an", "2027-01-05T07:00", None, 1),
    ("Kannst du werktags um sieben die Klimaanlage vom Auto einschalten, wenn es draußen weniger als fünf Grad hat?", "2027-01-05T07:00", "w1:0,1,2,3,4", 1),
    ("Mach die Klimaanlage vom Auto jeden Morgen um 7 an, wenn's friert", "2027-01-05T07:00", "d1", 1), ("Heize werktags um 6:30 Uhr das Auto vor, aber nur bei Minusgraden", "2027-01-05T06:30", "w1:0,1,2,3,4", 1),
    ("Schalte am Mittwoch um 7 Uhr die Klimaanlage vom Auto an, wenn es friert", "2027-01-06T07:00", None, 1),
    ("Wenn es dunkel und kälter als 2 Grad ist, mach täglich um 18 Uhr das Licht im Flur an", "2027-01-05T18:00", "d1", 2),
    ("Schalte jeden Tag um 7 Uhr die Klimaanlage im Auto an", "2027-01-05T07:00", "d1", 0), ("Saug jeden Montag um 10 Uhr die Küche", "2027-01-11T10:00", "w1:0", 0),
    ("Saug werktags um 10 Uhr die Küche, wenn niemand zu Hause ist", "2027-01-05T10:00", "w1:0,1,2,3,4", 1), ("Lade das Auto jeden Tag um 2 Uhr bis 80 Prozent", "2027-01-05T02:00", "d1", 0),
    ("Mach jeden Tag um 23 Uhr das Radio aus, wenn jemand zu Hause ist", "2027-01-04T23:00", "d1", 1), ("Schalte die Klimaanlage im Auto in 2 Stunden ein, wenn es unter 3 Grad ist", "2027-01-04T22:00", None, 1)])
def test_said_completely_nothing_is_asked(house, text, at, rule, conds):
    assert house.say(text).startswith("Okay"), text
    p = one(house)["params"]
    assert (p["trigger"]["next"][:16], p["trigger"].get("rule"), len(p["cond"])) == (at, rule, conds)


def test_robots_only_repeat_when_told(house):
    assert house.say("Wenn es nicht regnet, saug um 10 Uhr die Küche").startswith("Okay, morgen um 10 Uhr")
    assert one(house)["repeat"] == 0
    assert house.say("Saug jeden Tag die Küche") == "Um wie viel Uhr soll ich das machen?"
    assert house.say("um 11").startswith("Okay, jeden Tag um 11 Uhr")


@pytest.mark.parametrize("text", [
    "Schalte heute um 22 Uhr die Klimaanlage vom Auto an", "Mach um 7 Uhr das Licht im Flur an", "Schalte jeden Abend um 20 Uhr das Licht im Flur an", "Wenn er fertig ist, saug den Flur",
    "Lade das Auto bis 80 Prozent", "Lade das Auto um 2 Uhr bis 80 Prozent", "Erinnere mich um 7 Uhr ans Auto, wenn es friert", "Sag mir Bescheid, wenn es unter 3 Grad ist", "Ist es draußen unter 3 Grad?",
    "Wie kalt ist es, wenn die Klimaanlage an ist?", "Wenn niemand zu Hause ist, saug die Küche", "Wenn ich nicht zu Hause bin, schalte das Licht im Flur aus", "Wenn Berta fertig ist, mach das Licht im Flur aus",
    "Mach das Licht im Flur an, sobald es dunkel wird", "Lass das Licht im Flur an", "Mach morgen nicht das Licht an", "Spiel Radio", "Schalte die Klimaanlage im Auto ein", "Heute nicht saugen",
    "Wenn der Akku unter 20 ist, lade das Auto um 2 Uhr", "Saug die Küche"])
def test_everything_else_stays_as_it_was(house, text):
    assert house.say(text) is None and not house.rows() and not S._pending


def test_two_floors_ask_which_one(house, monkeypatch):
    from app.integrations.robot_core import RobotCore
    real = RobotCore._vacuum_command

    def which(self, q, *a, **k):
        return real(self, q.replace(" unten", ""), *a, **k) if "unten" in q or "berta" in q else "Den Flur gibt es oben und unten. Welcher soll fahren?"
    monkeypatch.setattr(RobotCore, "_vacuum_command", which)
    assert house.say("Saug jeden Montag um 10 Uhr den Flur").endswith("Welcher soll fahren?")
    assert house.say("Mit Berta").startswith("Okay, jeden Montag um 10 Uhr")
    assert house.say("Saug jeden Montag um 10 Uhr den Flur").endswith("?") and house.say("Berta").startswith("Okay")
    assert house.say("Saug morgen um 10 Uhr den Flur, wenn es nicht regnet").endswith("?") and house.say("Wie spät ist es?") is None and len(house.rows()) == 2
    house.say("Saug morgen um 10 Uhr den Flur, wenn es nicht regnet")
    assert house.say("Unten").startswith("Okay, morgen um 10 Uhr")
    assert [{"type": "rain", "is": False}] in [r["params"]["cond"] for r in house.rows()]


def test_half_a_condition_is_never_taken(house):
    for text in ("Wenn ich nach Hause komme und es dunkel ist, mach das Licht im Flur an", "Wenn es dunkel ist und Berta fertig ist, mach das Licht im Flur aus",
                 "Mach das Licht im Flur aus, wenn es dunkel ist und Berta fertig ist", "Wenn Kim kommt und es regnet, mach das Licht im Flur an"):
        assert house.say(text) is None and not house.rows() and not S._pending, text
    assert "zwei Sätzen" in house.say("Wenn es dunkel ist, schalte um 18 Uhr das Licht im Flur an und um 22 Uhr aus") and not house.rows()
    assert "zwei Sätzen" in house.say("Mach jeden Tag nach Sonnenuntergang das Licht im Flur an und um 23 Uhr aus") and not house.rows()


def test_keeping_a_lamp_off_does_not_stop_the_routine(house):
    house.say("Wenn es dunkel ist, schalte jeden Tag um 18 Uhr das Licht im Flur an")
    assert house.say("Lass das Licht im Flur aus") is None and not one(house)["params"].get("paused")
    assert "lasse ich heute aus" in house.say("Lass das Licht im Flur heute aus")


def test_unknown_conditions_are_never_swallowed(house):
    assert "Ab wie viel Grad" in house.say("Wenn es kalt ist schalte um 7 Uhr das Licht im Flur an")
    for text in ("Wenn der Mond scheint schalte um 20 Uhr das Licht im Flur an", "Wenn das Wohnzimmer über 25 Grad hat, schalte um 20 Uhr das Licht im Flur an"):
        assert "verstehe ich noch nicht" in house.say(text)
    assert not house.rows()
    # auch der ältere Weg beim Auto schaltet dann nicht blind
    assert house.core._parse_vehicle_condition("schalte um 7 uhr die klima an wenn es unter 3 grad ist", "climate") == {"unknown": True}


def test_car_needs_a_time(house):
    assert house.say("Wenn es unter 3 Grad ist, schalte die Klimaanlage vom Auto an") == "Um wie viel Uhr soll ich das machen?"
    assert "nur morgen um 7 Uhr" in house.say("um sieben")
    assert house.say("werktags").startswith("Okay, an jedem Werktag um 7 Uhr")
    house.say("Wenn es unter 3 Grad ist, schalte die Klimaanlage vom Auto an")
    assert "an jedem Werktag um 6:30 Uhr" in house.say("werktags um halb sieben")


def test_condition_is_checked_when_it_is_time(house):
    house.say("Schalte werktags um 7 Uhr die Klimaanlage vom Auto an, wenn es unter 3 Grad ist")
    assert house.tick(MORNING - timedelta(minutes=2)) == 0 and not house.done
    assert house.tick(MORNING) == 1 and house.done == ["button.kombi_klima"]
    assert house.tick(MORNING + timedelta(minutes=1)) == 0 and len(house.done) == 1              # nicht doppelt
    house.temp = 3.0
    assert house.tick(MORNING + timedelta(days=1)) == 0 and len(house.done) == 1 and not house.told
    assert "nicht nötig, 3 Grad" in one(house)["last_value"]
    house.temp = 2.9
    house.tick(MORNING + timedelta(days=2))
    assert len(house.done) == 2
    house.tick(MORNING + timedelta(days=3)), house.tick(MORNING + timedelta(days=4))             # Samstag
    assert len(house.done) == 3 and one(house)["params"]["trigger"]["next"][:10] == "2027-01-11"


def test_one_time_says_why_nothing_happened(house):
    house.say("Schalte morgen um 7 Uhr die Klimaanlage vom Auto an, wenn es unter 3 Grad ist")
    house.temp = 5.4
    assert house.tick(MORNING) == 1 and not house.done and not house.rows()
    assert "nicht geschaltet" in house.told[0] and "5,4 Grad" in house.told[0]


def test_without_weather_nothing_is_switched(house):
    house.say("Schalte jeden Tag um 7 Uhr die Klimaanlage vom Auto an, wenn es unter 3 Grad ist")
    house.weather = False
    assert house.tick(MORNING) == 0 and not house.told
    house.tick(MORNING + timedelta(minutes=11))
    assert not house.done and "nicht prüfen" in house.told[0]
    house.weather = True
    house.tick(MORNING + timedelta(minutes=12))
    assert not house.done
    house.tick(MORNING + timedelta(days=1))
    assert house.done


def test_a_missed_time_is_not_made_up(house):
    house.say("Schalte jeden Tag um 7 Uhr die Klimaanlage vom Auto an")
    house.tick(MORNING + timedelta(hours=3))
    assert not house.done and one(house)["params"]["trigger"]["next"][:16] == "2027-01-06T07:00"


def test_ends_after_the_last_day(house):
    house.say("Heize drei Tage lang um 7 Uhr das Auto vor")
    for day in range(5):
        house.tick(MORNING + timedelta(days=day))
    assert len(house.done) == 3 and not house.rows()


def test_pause_and_skip(house):
    house.say("Schalte werktags um 7 Uhr die Klimaanlage vom Auto an")
    assert "lasse ich morgen aus" in house.say("Lass die Klimaanlage morgen aus")
    house.tick(MORNING)
    assert not house.done
    house.tick(MORNING + timedelta(days=1))
    assert len(house.done) == 1
    assert "bis einschließlich 10.1." in house.say("Diese Woche bitte die Klimaanlage nicht")
    house.tick(MORNING + timedelta(days=2))
    assert len(house.done) == 1
    assert "läuft wieder" in house.say("Setz die Klimaanlage fort")
    house.tick(MORNING + timedelta(days=3))
    assert len(house.done) == 2
    w = one(house)
    assert RT.pause(w["id"], True) and one(house)["params"]["paused"]
    house.tick(MORNING + timedelta(days=6))
    assert len(house.done) == 2
    assert RT.pause(w["id"], False) and one(house)["params"]["trigger"]["next"][:16] == "2027-01-12T07:00"
    item = next(i for i in ws.list_for_app() if i["id"] == w["id"])
    assert item["can_pause"] and not item["paused"]


def test_list_for_the_app_has_only_true_and_false(house):
    """Ein erledigter Auftrag lieferte 0 statt false, daran brach in der App die ganze Liste ab."""
    house.say("Schalte morgen um 7 Uhr die Klimaanlage vom Auto an")
    house.say("Schalte werktags um 7 Uhr die Klimaanlage vom Auto an")
    with ws._conn() as conn:
        conn.execute("UPDATE watches SET fired_at=? WHERE id=(SELECT min(id) FROM watches)", (datetime.now(ZoneInfo("UTC")).isoformat(),))
    items = ws.list_for_app()
    assert items and all(type(i[k]) is bool for i in items for k in ("can_pause", "paused", "no_end", "repeat"))


def test_sun_every_day_once(house):
    assert "jeden Tag bei Sonnenuntergang" in house.say("Schalte jeden Tag bei Sonnenuntergang das Licht im Flur ein")
    house.sun_attr = {"next_setting": "2027-01-05T15:30:00+00:00"}
    day = datetime(2027, 1, 5, 12, 0, tzinfo=TZ)
    assert house.tick(day) == 0 and house.tick(day.replace(hour=16, minute=29)) == 0
    assert house.tick(day.replace(hour=16, minute=30)) == 1
    house.sun_attr = {"next_setting": "2027-01-06T15:31:00+00:00"}
    assert house.tick(day.replace(hour=16, minute=31)) == 0 and house.tick(day.replace(day=6, hour=16, minute=31)) == 1 and len(house.done) == 2


def test_only_a_condition_switches_when_it_starts(house):
    assert house.say("Wenn es regnet, schalte das Licht in der Küche an") == "Nur beim nächsten Mal oder jedes Mal?"
    assert "jedes Mal, wenn es regnet" in house.say("jedes Mal")
    assert house.tick(NOW) == 0
    house.code = 61
    assert house.tick(NOW) == 1 and house.tick(NOW + timedelta(minutes=5)) == 0
    house.code = 3
    house.tick(NOW + timedelta(hours=1))
    house.code = 61
    assert house.tick(NOW + timedelta(hours=2)) == 1


def test_already_true_waits_for_the_next_time(house):
    house.code = 61
    assert "Gerade ist das schon so" in house.say("Immer wenn es regnet, schalte das Licht in der Küche an")
    assert house.tick(NOW) == 0


def test_doorbell(house):
    assert "wenn es klingelt und es dunkel ist" in house.say("Immer wenn es klingelt und es dunkel ist, schalte das Licht im Flur an")
    house.sun = "above_horizon"
    assert RT.ring() == 0
    house.sun = "below_horizon"
    assert RT.ring() == 1 and RT.ring() == 1 and len(house.done) == 2
    house.bell = False
    assert "Türklingel" in house.say("Wenn es klingelt, mach das Licht im Flur an")


def test_home_is_asked_at_the_time(house, monkeypatch):
    from app.modules.watches import presence_rule
    now = {"met": False}
    monkeypatch.setattr(presence_rule, "met", lambda c: now["met"])
    monkeypatch.setattr(presence_rule, "someone_else_home", lambda: False)
    house.say("Saug werktags um 10 Uhr die Küche, wenn niemand zu Hause ist")
    house.tick(datetime(2027, 1, 5, 10, 0, tzinfo=TZ))
    assert not house.done
    now["met"] = True
    house.tick(datetime(2027, 1, 6, 10, 0, tzinfo=TZ))
    assert house.done == ["vacuum.berta"]
    house.people.clear()
    assert "zu Hause ist. Das schaltet" in house.say("Saug morgen um 10 Uhr die Küche, wenn niemand zu Hause ist")


def test_without_plus_once_is_free(house):
    house.plus = False
    assert house.say(CLIMA).startswith("Okay, morgen um 7 Uhr") and one(house)["repeat"] == 0
    assert "Erika Plus" in house.say("Schalte werktags um 7 Uhr die Klimaanlage vom Auto an, wenn es unter 3 Grad ist")
    assert len(house.rows()) == 1


def test_repeating_rests_without_licence(house):
    house.say("Schalte jeden Tag um 7 Uhr die Klimaanlage vom Auto an")
    house.plus = False
    assert house.tick(MORNING) == 0
    house.plus = True
    house.tick(MORNING + timedelta(hours=2)), house.tick(MORNING + timedelta(days=1))
    assert len(house.done) == 1


def test_charging_plans_anew_each_time(house, monkeypatch):
    from app.modules.watches import car_charge
    seen = []
    monkeypatch.setattr(car_charge, "plan", lambda v, name, pct, at, who: seen.append((v["id"], name, pct)))
    assert RT.charge({"type": "car_charge", "vehicle_id": "kombi", "pct": 80, "label": "Laden", "name": "Kombi"}) == "Laden: erledigt" and seen == [("kombi", "Kombi", 80)]
    assert "nicht ausgeführt" in RT.charge({"vehicle_id": "weg"})


def test_listing_and_deleting_by_voice(house):
    house.say("Schalte werktags um 7 Uhr die Klimaanlage vom Auto an, wenn es unter 3 Grad ist")
    K = import_module("app.skills.105_tasks")
    ask = lambda t: K._handle(SkillContext(message=t, captured=t, person_name="Tobias", core=house.core))[0]  # noqa: E731
    said = ask("Welche Aufträge hast du?")
    assert "07:00 Uhr" in said and "kälter als 3 Grad" in said
    assert "gelöscht" in ask("Lösche den Auftrag mit der Klimaanlage")
    assert not house.rows()


def test_pause_from_the_app(house):
    from app.modules.sync.erika_relay import execute_command
    router = import_module("app.modules.sync.router")
    house.say("Schalte werktags um 7 Uhr die Klimaanlage vom Auto an")
    tid = one(house)["id"]
    assert router.app_task_pause(tid, {"on": True}) == {"ok": True} and ws.list_for_app()[0]["paused"] and ws.list_for_app()[0]["no_end"]
    assert execute_command({"type": "task_pause", "payload": {"id": tid, "on": False}}, {}, {"chat"}) == {"ok": True} and not ws.list_for_app()[0]["paused"]
    assert execute_command({"type": "task_pause", "payload": {"id": tid}}, {}, set())["ok"] is False
    assert router.app_task_pause(999, {}) == {"ok": False}
