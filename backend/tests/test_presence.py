"""Anwesenheit über das Handy im Heimnetz und die Regeln dazu."""
from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.modules.presence import network, service as P
from app.modules.watches import presence_rule as R, service as ws
from app.skills.base import SkillContext

S = import_module("app.skills.002_presence_rules")
T0 = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)
GW, IP, MAC = "192.168.7.1", "192.168.7.20", "aa:bb:cc:dd:ee:01"
LIGHTS = [{"name": n, "entity_id": f"light.{n.lower()}", "is_group": True, "state": "on"} for n in ("Arbeitszimmer", "Flur")]


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.search.providers.homeassistant import HomeAssistantProvider as H
    from app.services import app_keys, equipment
    phones = [{"id": 1, "person": "Tobias", "label": "Handy", "revoked_at": None}]
    net = {GW: "aa:00", IP: MAC}
    done = []
    monkeypatch.setattr(app_keys, "list_devices", lambda: phones)
    monkeypatch.setattr(app_keys, "verified_person", lambda: "Tobias")
    monkeypatch.setattr(network, "gateway", lambda: GW)
    monkeypatch.setattr(network, "table", lambda: dict(net))
    monkeypatch.setattr(network, "ask", lambda ips, settle=0: dict(net))
    monkeypatch.setattr(equipment, "config", lambda: {"watches": {"enabled": True}})
    monkeypatch.setattr(H, "get_lights", lambda self: LIGHTS)
    monkeypatch.setattr(H, "_get", lambda self, path: [])
    monkeypatch.setattr(H, "execute_light_command", lambda self, q: done.append(q) or "Licht aus.")
    P._recent.clear(), P._missing.clear(), S._pending.clear()
    return SimpleNamespace(phones=phones, net=net, done=done)


@pytest.fixture()
def core(monkeypatch):
    from app.integrations.robot_core import RobotCore
    c = RobotCore.__new__(RobotCore)
    monkeypatch.setattr(RobotCore, "_person_names", staticmethod(lambda: ["Tobias", "Lina"]))
    return c


def say(core, text, person="Tobias"):
    return S._handle(SkillContext(message=text, captured=text, person_name=person, core=core))[0]


def present(house):
    P.set_consent("Tobias", True)
    P.contact(house.phones[0], IP)


RULE = "wenn ich nicht zu Hause bin schalte das Licht im Arbeitszimmer aus"


def test_nothing_is_kept_without_consent(house):
    P.contact(house.phones[0], IP)
    P.tick(T0)
    assert P.people() == {} and P._load()["devices"] == {}


def test_a_short_gap_is_not_leaving(house):
    present(house)
    del house.net[IP]
    P.tick(T0), P.tick(T0 + timedelta(minutes=9))
    assert P.is_home("Tobias") is True
    P.tick(T0 + timedelta(minutes=10))
    assert P.is_home("Tobias") is False
    house.net[IP] = MAC
    P.tick(T0 + timedelta(minutes=60))
    assert P.is_home("Tobias") is True


def test_a_broken_network_sends_nobody_away(house):
    present(house)
    house.net.clear()
    for m in range(0, 60, 5):
        P.tick(T0 + timedelta(minutes=m))
    assert P.is_home("Tobias") is True


def test_new_address_and_foreign_device(house):
    present(house)
    house.net[IP] = "11:22:33:44:55:66"             # jemand anders hat die Adresse bekommen
    house.net["192.168.7.31"] = MAC
    P.tick(T0)
    assert P.is_home("Tobias") and P._load()["devices"]["1"]["ip"] == "192.168.7.31"
    del house.net["192.168.7.31"]
    P.tick(T0), P.tick(T0 + timedelta(minutes=11))
    assert P.is_home("Tobias") is False


@pytest.mark.parametrize("ip", ["127.0.0.1", GW, "10.8.0.2"])
def test_contact_through_a_tunnel_says_nothing(house, ip):
    P.set_consent("Tobias", True)
    P.contact(house.phones[0], ip)
    assert P.is_home("Tobias") is None


def test_a_tablet_does_not_count_unless_chosen(house):
    house.phones[0]["label"] = "HUAWEI MediaPad T3"
    present(house)
    assert P.is_home("Tobias") is None
    P.set_counts(1, True)
    P.tick(T0)
    assert P.is_home("Tobias") is True


def test_revoking_deletes_the_history(house, core):
    present(house)
    assert P.history("Tobias", T0 - timedelta(days=400), T0 + timedelta(days=400))
    assert "gelöscht" in say(core, "Merk dir nicht mehr, ob ich zu Hause bin")
    assert not P.history("Tobias", T0 - timedelta(days=400), T0 + timedelta(days=400)) and P.people() == {}


def test_rule_switches_once_and_quietly(house, core):
    present(house)
    said = say(core, RULE)
    assert "das Licht im Arbeitszimmer aus" in said and not house.done
    assert ws.check_all(config={}) == 0
    del house.net[IP]
    P.tick(T0), P.tick(T0 + timedelta(minutes=11))
    assert ws.check_all(config={}) == 1 and ws.check_all(config={}) == 0
    assert len(house.done) == 1 and "Arbeitszimmer" in house.done[0]
    from app.database.db import get_connection
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 0
    house.net[IP] = MAC
    P.tick(T0 + timedelta(minutes=30))
    ws.check_all(config={})
    del house.net[IP]
    P.tick(T0 + timedelta(minutes=40)), P.tick(T0 + timedelta(minutes=51))
    assert ws.check_all(config={}) == 1, "beim nächsten Gehen wieder"


def test_reminder_when_already_home_waits_for_the_next_time(house, core, monkeypatch):
    present(house)
    said = say(core, "Erinnere mich, wenn ich nach Hause komme, an die Post")
    assert said.startswith("Okay, ich erinnere dich, wenn du nach Hause kommst: Die Post.")
    assert ws.check_all(config={}) == 0
    P._set(P._load(), "Tobias", False, T0)
    ws.check_all(config={})
    P._set(P._load(), "Tobias", True, T0)
    assert ws.check_all(config={}) == 1 and not ws.active()


def test_consent_is_asked_first_and_only_in_the_app(house, core, monkeypatch):
    assert say(core, RULE) == S.ASK_FIRST and not P.consented("Tobias")
    assert "schalte ich das Licht" in say(core, "Ja") and P.consented("Tobias")
    P.set_consent("Tobias", False)
    from app.services import app_keys
    monkeypatch.setattr(app_keys, "verified_person", lambda: None)
    assert say(core, RULE) == S.IN_APP and "App" in say(core, "Merk dir, ob ich zu Hause bin")
    assert not P.consented("Tobias")


def test_other_people_need_their_own_consent(house, core):
    assert "Lina es selbst" in say(core, "Sag Bescheid, wenn Lina nach Hause kommt")
    P.set_consent("Lina", True)
    assert "wenn Lina nach Hause kommt" in say(core, "Sag Bescheid, wenn Lina nach Hause kommt")


def test_nobody_home_respects_home_assistant(house, core, monkeypatch):
    present(house)
    assert "Von Lina weiß ich nicht" in say(core, "Wenn niemand zu Hause ist, mach alle Lichter aus")
    P._set(P._load(), "Tobias", False, T0)
    K = import_module("app.skills.016_presence")
    monkeypatch.setattr(K, "ha_people", lambda: {"tobias": True, "lina": True})
    assert ws.check_all(config={}) == 0
    monkeypatch.setattr(K, "ha_people", lambda: {"tobias": True, "lina": False})
    assert ws.check_all(config={}) == 1


def test_dark(house, core, monkeypatch):
    present(house)
    assert "dunkel" in say(core, "Wenn ich nach Hause komme und es dunkel ist, mach das Licht im Flur an")
    for dark, fired in ((False, 0), (True, 1)):
        monkeypatch.setattr(R, "dark", lambda d=dark: d)
        P._set(P._load(), "Tobias", False, T0)
        ws.check_all(config={})
        P._set(P._load(), "Tobias", True, T0)
        assert ws.check_all(config={}) == fired


def test_robot_rule_never_starts_while_talking(house, core, monkeypatch):
    from app.services import equipment
    from app.services.robot_service import RobotService
    present(house)
    monkeypatch.setattr(RobotService, "clean_segments", lambda *a: pytest.fail("losgefahren"))
    monkeypatch.setattr(RobotService, "command", lambda *a: pytest.fail("losgefahren"))
    cfg = {"robots": {"vacuum_configs": {"vacuum.willi": {"rooms": [{"id": 3, "name": "Küche"}], "modes": []}}}}
    monkeypatch.setattr(equipment, "config", lambda: cfg)
    monkeypatch.setattr(equipment, "robots", lambda c, d="vacuum": [{"entity_id": "vacuum.willi", "name": "Willi", "domain": "vacuum", "state": "cleaning"}])
    said = say(core, "Wenn niemand zu Hause ist, saug die Küche")
    assert "schicke ich Willi los" in said and "zwischen 8 und 20 Uhr" in said
    p = ws.active()[0]["params"]
    assert p["action"]["segments"] == [3] and p["daily"]
    assert "nicht verstanden" in say(core, "Wenn niemand zu Hause ist, schick Willi zurück zur Station") and len(ws.active()) == 1


@pytest.mark.parametrize("text", [
    "Wenn ich nicht zu Hause bin, was passiert dann?", "Wie warm ist es, wenn ich nach Hause komme?", "Wenn Willi fertig ist, mach das Licht aus",
    "Mach das Licht im Flur aus", "Wer ist zu Hause?", "Wenn es regnet, sag Bescheid", "Erinnere mich um 18 Uhr an die Post", "Wenn ich schlafen gehe, mach das Licht aus",
    "Ich komme nach Hause", "Wenn ich in Hamburg bin, erinnere mich an den Schirm"])
def test_other_sentences_go_on(house, core, text):
    present(house)
    assert say(core, text) is None and not ws.active()


@pytest.mark.parametrize("text,event,who", [
    ("Wenn ich das Haus verlasse, mach alles aus", "away", "tobias"), ("Sobald ich weg bin, schalte das Licht im Flur aus", "away", "tobias"),
    ("Schalte das Licht im Flur aus, wenn ich gehe", "away", "tobias"), ("Wenn alle weg sind, mach alle Lichter aus", "away", "*"),
    ("Wenn keiner mehr da ist, mach das Radio aus", "away", "*"), ("Wenn ich heimkomme, mach das Licht im Flur an", "home", "tobias"),
    ("Kannst du das Licht im Flur ausmachen, wenn ich nicht da bin?", "away", "tobias"), ("Wenn jemand nach Hause kommt, mach das Licht im Flur an", "any_home", "*")])
def test_ways_to_say_it(house, core, text, event, who):
    present(house)
    assert say(core, text).startswith("Okay"), text
    p = ws.active()[0]["params"]
    assert (p["event"], p["who"]) == (event, who)


@pytest.mark.parametrize("text,part", [
    ("Wenn ich nicht zu Hause bin, stell die Heizung runter", "nicht"), ("Wenn ich nach Hause komme, mach das Licht im Partyraum an", "Dieses Licht kenne ich nicht"),
    ("Wenn ich nach Hause komme, mach das Licht an", "Welches Licht"), ("Wenn ich nach Hause komme, spiel Musik im Radio", "nur ausschalten")])
def test_honest_refusals(house, core, text, part):
    present(house)
    assert part in say(core, text) and not ws.active()


def test_list_and_delete(house, core):
    present(house)
    say(core, RULE), say(core, "Wenn ich gehe, mach das Licht im Flur aus")
    assert "2 Regeln" in say(core, "Welche Regeln gibt es?")
    assert "Flur" in say(core, "Lösch die Regel mit dem Flur") and len(ws.active()) == 1


def test_free_tier_gets_nothing(house, core, free_tier):
    assert "Erika Plus" in say(core, RULE) and P.people() == {}
    P.set_consent("Tobias", True)
    P.contact(house.phones[0], IP), P.tick(T0)
    assert P._load()["people"] == {} and ws.check_all(config={}) == 0


def test_everyone_switches_only_themselves_in_the_app(house, monkeypatch):
    from app.services import app_settings as A
    seen = A.view("Tobias")
    assert not seen["allowed"] and [s["title"] for s in seen["sections"]] == ["Für dich"]
    A.change("Tobias", "me.presence", True)
    assert P.consented("Tobias") and not P.consented("Lina")
    with pytest.raises(A.SettingsError):
        A.change("Tobias", "plus.moderation", False)


@pytest.mark.parametrize("text,home,want", [
    ("bin ich zu Hause?", False, "Nein, du bist seit 12:11 Uhr unterwegs, zumindest ist dein Handy seitdem nicht im WLAN."), ("Bin ich gerade zuhause", True, "Ja, du bist seit 12:11 Uhr zu Hause."),
    ("Erika, bin ich unterwegs?", False, "Ja, du bist seit 12:11 Uhr unterwegs."), ("Weißt du, ob ich zu Hause bin?", False, "Nein, du bist seit 12:11 Uhr unterwegs, zumindest ist dein Handy seitdem nicht im WLAN."),
    ("bin ich zu Hause oder unterwegs?", True, "Ja, du bist seit 12:11 Uhr zu Hause."), ("Seit wann bin ich schon weg?", False, "Du bist seit 12:11 Uhr unterwegs."),
    ("Wo bin ich gerade?", False, "Du bist seit 12:11 Uhr unterwegs. Wo genau, weiß ich nicht."), ("bin ich nicht zu Hause?", True, "Nein, du bist seit 12:11 Uhr zu Hause."),
    ("seit wann bin ich wieder zu Hause", True, "Du bist seit 12:11 Uhr zu Hause."), ("Bin ich wieder da?", True, "Ja, du bist seit 12:11 Uhr zu Hause."),
    ("seit wann bin ich wieder zu Hause", False, "Dein Handy ist seit 12:11 Uhr nicht im WLAN, deshalb habe ich dich noch als unterwegs. Schau mal, ob das WLAN am Handy an ist.")])
def test_am_i_at_home(house, core, monkeypatch, text, home, want):
    K = import_module("app.skills.016_presence")
    from app.brain.tools import local_tz
    at = datetime(2027, 3, 4, 12, 11, tzinfo=local_tz())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) + timedelta(minutes=27)
    monkeypatch.setattr(K, "datetime", Clock)
    P.set_consent("Tobias", True)
    P._set(P._load(), "Tobias", home, at.astimezone(timezone.utc))
    ask = lambda who, t=text: K._handle(SkillContext(message=t, captured=t, person_name=who, core=core))[0]  # noqa: E731
    assert ask("Tobias") == want
    assert "wer fragt" in ask(None) and ask("Lina").startswith("Das weiß ich nicht")
    assert "erlauben" not in ask("Lina", "Wann war ich gestern zu Hause?")


HOME_DAY = [(8, 0, False), (9, 0, True), (14, 1, False), (16, 53, True)]


@pytest.mark.parametrize("text,extra,want", [
    ("Wann bin ich nach Hause gekommen?", None, "Du bist heute um 16:53 Uhr nach Hause gekommen."), ("wann war ich wieder zu Hause", None, "Du bist heute um 16:53 Uhr nach Hause gekommen."),
    ("Wann bin ich heute losgefahren?", None, "Du bist heute um 14:01 Uhr losgegangen."),
    ("War ich heute unterwegs?", None, "Ja, heute warst du von 08:00 bis 09:00 Uhr und von 14:01 bis 16:53 Uhr unterwegs. Zusammen sind das 3 Stunden und 52 Minuten."),
    ("weißt du, dass ich unterwegs war?", None, "Ja, heute warst du von 08:00 bis 09:00 Uhr und von 14:01 bis 16:53 Uhr unterwegs. Zusammen sind das 3 Stunden und 52 Minuten."),
    ("wie lange war ich weg", None, "Zuletzt warst du 2 Stunden und 52 Minuten unterwegs, bis 16:53 Uhr."),
    ("Wie lange war ich weg?", (20, 4), "Du bist seit 20:04 Uhr unterwegs, das sind 1 Stunde und 2 Minuten."),
    ("Wann war ich heute unterwegs?", (20, 4), "Heute warst du von 08:00 bis 09:00 Uhr, von 14:01 bis 16:53 Uhr und ab 20:04 Uhr unterwegs. Zusammen sind das 4 Stunden und 54 Minuten."),
    ("seit wann bin ich wieder zu Hause", (20, 4), "Dein Handy ist seit 20:04 Uhr nicht im WLAN, deshalb habe ich dich noch als unterwegs. Davor warst du ab 16:53 Uhr zu Hause. Schau mal, ob das WLAN am Handy an ist."),
    ("Wann bin ich gestern nach Hause gekommen?", None, "Dass du gestern nach Hause gekommen bist, habe ich nicht mitbekommen."), ("War ich gestern unterwegs?", None, "Nein, gestern warst du die ganze Zeit zu Hause.")])
def test_when_was_i_out(house, core, monkeypatch, text, extra, want):
    """„Seit wann bin ich wieder zu Hause?“ landete bei den Reisen: „Von einer Reise weiß ich gerade nichts.“ """
    K = import_module("app.skills.016_presence")
    from app.brain.tools import local_tz
    day = datetime(2027, 3, 4, tzinfo=local_tz())
    now = day.replace(hour=21, minute=6)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)
    monkeypatch.setattr(K, "datetime", Clock)
    monkeypatch.setattr(P, "_now", lambda: now.astimezone(timezone.utc))
    P.set_consent("Tobias", True)
    P._set(P._load(), "Tobias", True, (day - timedelta(days=2)).astimezone(timezone.utc))
    for h, m, home in HOME_DAY + ([(*extra, False)] if extra else []):
        P._set(P._load(), "Tobias", home, day.replace(hour=h, minute=m).astimezone(timezone.utc))
    ask = lambda who: K._handle(SkillContext(message=text, captured=text, person_name=who, core=core))[0]  # noqa: E731
    assert ask("Tobias") == want
    assert "gestern" in text or ask("Lina").startswith("Das weiß ich nicht")


@pytest.mark.parametrize("text", ["Wann bin ich wieder zu Hause?", "Wann war ich beim Arzt?", "Wie lange war ich krank?", "Wann bin ich dran?", "bin ich zu dick?", "Wenn ich weg bin, mach das Licht aus", "Wo bin ich geboren?", "Bin ich da eigentlich falsch?", "Wie lange bin ich krank?"])
def test_other_questions_about_me_go_on(house, core, text):
    K = import_module("app.skills.016_presence")
    assert K._handle(SkillContext(message=text, captured=text, person_name="Tobias", core=core)) == (None, None)


def test_yesterday_comes_from_the_phone(house):
    K = import_module("app.skills.016_presence")
    from app.brain.tools import local_tz
    P.set_consent("Tobias", True)
    day = datetime.now(local_tz()).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    d = P._load()
    d["consent"]["tobias"]["since"] = (day - timedelta(days=2)).isoformat()
    P._save(d)
    for home, at in ((True, day - timedelta(hours=5)), (False, day + timedelta(hours=9)), (True, day + timedelta(hours=17))):
        P._set(P._load(), "Tobias", home, at.astimezone(timezone.utc))
    assert K._my_day("gestern", "Tobias") == "Gestern warst du bis 09:00 Uhr und ab 17:00 Uhr zu Hause."


def test_the_app_proves_who_is_talking(temp_db, monkeypatch):
    """Zustimmen darf nur das eigene Handy: Der Schlüssel muss bis in den laufenden Gesprächsstrom reichen."""
    import secrets

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routers import chat
    from app.modules.sync import erika_relay
    from app.services import app_keys, person_resolve, sync_service

    class Core:
        def stream_chat(self, _message, *_a, **_k):
            yield f'event: done\ndata: {{"reply": "{app_keys.verified_person()}"}}\n\n'

    monkeypatch.setattr(chat, "get_core", lambda: Core())
    app = FastAPI()
    app.add_middleware(app_keys.AppKeyMiddleware)
    app.include_router(chat.router)
    key = secrets.token_urlsafe(32)
    app_keys.register(app_keys.hash_key(key), "Tobias", "Handy")
    c, body = TestClient(app), {"message": "Hallo", "person_name": "Tobias"}
    assert '"Tobias"' in c.post("/chat/stream", json=body, headers={"X-Erika-Key": key}).text
    assert '"None"' in c.post("/chat/stream", json=body).text, "ein Name allein beweist nichts"

    sent = []
    import app.api.deps as deps
    monkeypatch.setattr(deps, "get_core", lambda: Core())
    monkeypatch.setattr(person_resolve, "person_for_sync_user", lambda _u: "Tobias")
    monkeypatch.setattr(sync_service, "_sync_request", lambda _m, _p, b=None: sent.append(b))
    erika_relay.run_chat({"id": 1, "user_id": 5, "message": "Hallo"})
    assert "Tobias" in str(sent) and app_keys.verified_person() is None
