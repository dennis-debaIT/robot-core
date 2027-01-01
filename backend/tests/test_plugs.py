"""Strom je Gerät: Steckdosen finden, Üblichen Verbrauch lernen, einmal melden, Sprache, Sperre ohne Lizenz."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.modules.plugs import find, learn, service
from app.services import power_history as ph

NOW = datetime(2026, 11, 20, 12, 20, tzinfo=ph.TZ)
START = NOW.replace(minute=0) - timedelta(days=30)


def fridge(watt=90.0, duty=0.35, last=0, last_duty=None, open_h=0, dead_h=0):
    """Kompressor mit Pausen; zuletzt ``last`` Tage mit anderer Laufzeit, offene Tür oder Stillstand."""
    out = {}
    for i in range(30 * 24):
        at = START + timedelta(hours=i)
        left = 30 * 24 - i
        part = last_duty if last and at.date() >= (NOW - timedelta(days=last)).date() else duty
        part += 0.05 if at.hour in (12, 18) else 0
        out[at] = (watt, watt * 0.9, watt) if left <= open_h else (0.5, 0.5, 0.5) if left <= dead_h else (watt * part, 0.5, watt)
    return out


def test_normal_fridge_is_quiet_and_changes_are_found():
    assert learn.judge("cool", fridge(), NOW) is None
    hit = learn.judge("cool", fridge(last=3, last_duty=0.6), NOW)
    assert hit["code"] == "more" and 55 <= hit["pct"] <= 80
    assert learn.judge("cool", fridge(last=1, last_duty=0.6), NOW) is None                # ein Tag ist Zufall
    assert learn.judge("cool", fridge(last=3, last_duty=0.40), NOW) is None               # etwas mehr ist normal
    assert learn.judge("cool", fridge(open_h=4), NOW) is None                             # eingeräumt
    assert learn.judge("cool", fridge(open_h=8), NOW) == {"code": "running", "hours": 8}
    assert learn.judge("cool", fridge(dead_h=8), NOW) == {"code": "silent", "hours": 8}
    assert learn.judge("other", fridge(last=3, last_duty=0.6), NOW) is None


def test_steady_compressor_and_long_pauses_are_normal():
    steady = {at: (35.0, 30.0, 45.0) for at in fridge()}                                   # Inverter: läuft immer
    assert learn.judge("cool", steady, NOW) is None
    rare = {at: (40.0, 0.5, 90.0) if i % 5 == 0 else (0.5, 0.5, 0.5) for i, at in enumerate(fridge())}      # gute Truhe im kalten Keller
    assert learn.judge("cool", rare, NOW) is None


def test_gaps_and_short_learning_say_nothing():
    h = fridge(last=3, last_duty=0.6)
    assert learn.judge("cool", {k: v for k, v in h.items() if k >= NOW - timedelta(days=6)}, NOW) is None
    assert learn.judge("cool", {k: v for k, v in h.items() if k.date() != (NOW - timedelta(days=2)).date()}, NOW) is None
    old = {k: v for k, v in fridge(dead_h=30).items() if k < NOW - timedelta(hours=5)}
    assert learn.judge("cool", old, NOW) is None                                          # Steckdose weg: nichts behaupten


def test_standby():
    tv = {at: (110.0, 100.0, 130.0) if 19 <= at.hour < 23 else (8.0, 7.5, 9.0) for at in fridge()}
    assert learn.standby(tv) == 8.0 and learn.standby(fridge()) is None
    assert learn.standby({at: (9.0, 9.0, 9.0) for at in fridge()}) is None                # Router: läuft, ruht nicht


@pytest.mark.parametrize("name,kind", [("Gefrierschrank", "cool"), ("Kühlschrank Küche", "cool"), ("Tiefkühltruhe", "cool"), ("Waschmaschine", "program"), ("Wäschetrockner", "program"), ("Router", "always"),
                                       ("Kühler 3D-Drucker", "other"), ("3D-Drucker", "other"), ("Backofen", "heat"), ("Bügeleisen", "heat"), ("Kaminofen", "other"), ("Heizlüfter", "heat")])
def test_kind(name, kind):
    assert find.kind_of(name) == kind


class HA:
    def __init__(self, hours=None):
        self.states, self.devices, self.hours, self.calls = [], {}, hours or {}, 0

    def plug(self, slug, label, watt=50, on="on", extra=(), suffix="leistung", unit="W", switch=True, changed=NOW - timedelta(days=3)):
        sensor = f"sensor.{slug}_{suffix}"
        self.states.append({"entity_id": sensor, "state": str(watt), "attributes": {"unit_of_measurement": unit, "device_class": "power", "friendly_name": f"{label} Leistung"}})
        switches = [f"switch.{slug}"] if switch else []
        if switch:
            self.states.append({"entity_id": f"switch.{slug}", "state": on, "attributes": {}, "last_changed": changed.astimezone(timezone.utc).isoformat()})
        self.devices[sensor] = [slug, switches + list(extra), label]
        return sensor

    def _get(self, path):
        return self.states

    def _post(self, path, payload):
        return [[e, *v] for e, v in self.devices.items() if e in payload["template"]] + [None]

    async def get_pv_statistics(self, ids, start, end, period, types):
        self.calls += 1
        return {e: [{"start": at.astimezone(timezone.utc).isoformat(), "mean": m, "min": lo, "max": hi} for at, (m, lo, hi) in self.hours[e].items()] for e in ids if e in self.hours}


@pytest.fixture
def home(monkeypatch, temp_db):
    from app.services import equipment, situation_service
    from app.services.integration_config_service import IntegrationConfigService
    ha = HA()
    monkeypatch.setattr(service, "_ha", lambda: ha)
    monkeypatch.setattr(equipment, "config", lambda: IntegrationConfigService().get_config())
    monkeypatch.setattr(situation_service, "now_local", lambda: NOW)
    real = service.rows
    monkeypatch.setattr(service, "rows", lambda cfg=None, now=None, *a, **k: real(cfg, now or NOW, *a, **k))
    for c in (find._cache, service._stats):
        c.update(at=-1e9, key=None, data={})
    IntegrationConfigService().update_config({"energy": {"enabled": True, "tariffs": {"grid_price_ct": 30.0}}})
    yield ha
    for c in (find._cache, service._stats):
        c.update(at=-1e9, key=None, data={})


def _cfg():
    from app.services.integration_config_service import IntegrationConfigService
    return IntegrationConfigService().get_config()


def _ask(text):
    warn = []
    core = SimpleNamespace(audit=SimpleNamespace(log_warn=lambda **k: warn.append(k)))
    said = import_module("app.skills.010_device_power").SKILL.handle(SimpleNamespace(message=text, person_name="Kim", core=core))[0]
    assert not warn, warn
    return said


def test_finds_plugs_but_not_meters(home):
    home.plug("gefrierschrank", "Gefrierschrank", extra=("switch.gefrierschrank_led", "switch.gefrierschrank_child_lock"))
    home.plug("plug_4f2a", "Shelly Plug 4F2A")
    home.plug("wechselrichter", "Wechselrichter")
    home.plug("balkonkraftwerk", "Balkonkraftwerk")
    home.plug("stromzahler", "Stromzähler", switch=False)
    home.plug("fernseher", "Fernseher", watt=0.1, unit="kW")
    rows = {r["name"]: r for r in service.found(_cfg())}
    assert set(rows) == {"Gefrierschrank", "Shelly Plug 4F2A", "Fernseher"}
    assert rows["Gefrierschrank"]["switch"] == "switch.gefrierschrank" and rows["Gefrierschrank"]["named"]
    assert not rows["Shelly Plug 4F2A"]["named"] and rows["Fernseher"]["named"] and rows["Fernseher"]["watt"] == 100


def test_configured_solar_plug_is_no_consumer(home):
    e = home.plug("schuppen", "Schuppen")
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"pv": {"enabled": True, "sensors": {"power": e}}})
    assert service.found(_cfg()) == []


def test_power_strip_keeps_each_socket(home):
    for n in (1, 2):
        s = home.plug(f"leiste_{n}", f"Leiste {n}")
        home.devices[s] = ["leiste", ["switch.leiste_1", "switch.leiste_2"], "Leiste"]
    assert [r["switch"] for r in service.found(_cfg())] == ["switch.leiste_1", "switch.leiste_2"]


def _check(now=NOW, **k):
    sent = []
    service.check(_cfg(), now, send=lambda t, b, e, quiet=False: sent.append((t, b) if not quiet else (t, b, "leise")), fresh=True, **k)
    return sent


def test_welcome_once_then_alert_once(home):
    e = home.plug("gefrierschrank", "Gefrierschrank")
    home.hours[e] = fridge()
    first = _check()
    assert len(first) == 1 and "was der Gefrierschrank an Strom braucht" in first[0][1]
    assert _check() == []
    home.hours[e] = fridge(last=3, last_duty=0.6)
    hit = _check()
    assert len(hit) == 1 and "seit drei Tagen" in hit[0][1] and "Tür" in hit[0][1] and "Euro mehr" in hit[0][1]
    assert _check() == []
    home.hours[e] = {}                                                                    # Werte fehlen: kein „wieder normal“
    assert _check() == []
    home.hours[e] = fridge(open_h=9)
    assert "ohne Pause" in _check()[0][1]
    home.hours[e] = fridge()
    assert _check()[0][0].startswith("✅") and _check() == []


def test_night_waits_and_switch_off_warns_without_plus(home, free_tier, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: False)
    home.plug("truhe", "Gefriertruhe", on="off", changed=NOW - timedelta(hours=1))
    night = NOW.replace(hour=23)
    assert _check(night) == [] and home.calls == 0
    said = _check()
    assert any("Steckdose für die Gefriertruhe ist seit 11:20 Uhr aus, sie kühlt also nicht" in b for _t, b in said) and home.calls == 0
    assert _check() == []
    home.states[1]["state"] = "on"
    assert _check()[0][0].startswith("✅")
    view = service.view(_cfg())[0]
    assert view["watt"] == 50 and view["kwh_day"] is None and view["cost_year"] is None and view["days"] is None
    said = _ask("Was kostet die Gefriertruhe im Jahr?")
    assert "50 Watt" in said and "Plus" in said and "im Jahr" not in said


def test_alerts_off_and_single_device_off(home):
    e = home.plug("gefrierschrank", "Gefrierschrank")
    home.hours[e] = fridge(dead_h=9)
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"plugs": {"alerts": False}})
    assert _check() == []
    IntegrationConfigService().update_config({"plugs": {"alerts": True}})
    service.assign(e, watch=False)
    assert _check() == []
    service.assign(e, watch=True)
    assert "nicht angesprungen" in _check()[0][1]


def test_new_device_on_the_plug_learns_anew(home):
    e = home.plug("plug_1", "Steckdose 1")
    home.hours[e] = fridge()
    assert "hängt der Gefrierschrank" in _check()[0][1]
    assert "Gemerkt, an der Steckdose Steckdose 1 hängt" not in _ask("An der neuen Steckdose hängt der Gefrierschrank")
    row = service.rows(_cfg(), fresh=True)[0]
    assert row["name"] == "Gefrierschrank" and row["kind"] == "cool" and row["named"] and row["days"] == 0        # Werte von vorher zählen nicht


@pytest.mark.parametrize("text", ["An der Steckdose 2 hängt die Waschmaschine", "Die Waschmaschine hängt an der Steckdose 2", "An der Steckdose 2 ist jetzt die Waschmaschine angeschlossen", "Erika, die Waschmaschine steckt jetzt in der Steckdose 2."])
def test_naming_a_washer_also_tells_when_done(home, text):
    home.plug("dose_1", "Steckdose 1")
    e = home.plug("dose_2", "Steckdose 2")
    said = _ask(text)
    assert "die Waschmaschine" in said and "wenn sie fertig ist" in said
    a = _cfg()["appliances"]
    assert a["enabled"] and [(d["name"], d["power_entity"], d["enabled"]) for d in a["devices"]] == [("Waschmaschine", e, True)]
    assert service.tell_when_done(e, "Waschmaschine") is False
    service.tell_when_done(e, "Waschmaschine", False)
    assert _cfg()["appliances"]["devices"][0]["enabled"] is False


def test_naming_asks_when_unclear(home):
    home.plug("dose_1", "Steckdose 1")
    home.plug("dose_2", "Steckdose 2")
    assert "Welche Steckdose" in _ask("An der neuen Steckdose hängt der Trockner")
    assert _cfg()["plugs"]["devices"] == {}


@pytest.fixture
def full(home):
    a, b, c = home.plug("gefrierschrank", "Gefrierschrank", 92), home.plug("fernseher", "Fernseher", 8), home.plug("drucker", "3D-Drucker", 140)
    home.hours[a] = fridge()
    home.hours[b] = {at: (110.0, 100.0, 130.0) if 19 <= at.hour < 23 else (8.0, 7.5, 9.0) for at in fridge()}
    home.hours[c] = {at: (120.0, 90.0, 200.0) if at.weekday() == 5 else (0.0, 0.0, 0.0) for at in fridge()}
    return home


@pytest.mark.parametrize("text,parts", [
    ("Was verbraucht der Gefrierschrank?", ("gerade 92 Watt", "0,8 Kilowattstunden am Tag", "Euro")),
    ("Wie viel Strom braucht der Fernseher?", ("gerade 8 Watt", "Im Standby zieht er dauernd etwa 8 Watt")),
    ("Was kostet mich der Fernseher im Monat?", ("Euro Strom im Monat",)),
    ("Was kostet der 3D-Drucker im Jahr?", ("Der 3D-Drucker kostet etwa", "im Jahr")),
    ("Was hat der Gefrierschrank gestern verbraucht?", ("Gestern hat der Gefrierschrank 0,8 Kilowattstunden",)),
    ("Ist beim Gefrierschrank alles normal?", ("auffällig ist nichts",)),
    ("Läuft der Gefrierschrank noch?", ("gerade 92 Watt", "auffällig ist nichts")),
    ("Wer ist der größte Stromfresser?", ("am meisten: Gefrierschrank", "Danach kommen")),
    ("Welches Gerät verbraucht am meisten Strom?", ("am meisten: ",)),
    ("Was zieht gerade am meisten Strom?", ("3D-Drucker 140 Watt, Gefrierschrank 92 Watt",)),
    ("Ist ein Gerät auffällig?", ("keins auffällig",)),
    ("Verbraucht ein Gerät mehr als sonst?", ("keins auffällig",)),
])
def test_answers(full, text, parts):
    said = _ask(text) or ""
    for p in parts:
        assert p in said, (text, said)


def test_alert_is_part_of_the_answer(full):
    full.hours["sensor.gefrierschrank_leistung"] = fridge(last=3, last_duty=0.6)
    assert "seit drei Tagen" in _ask("Was verbraucht der Gefrierschrank?")
    assert "seit drei Tagen" in _ask("Ist ein Gerät auffällig?")


@pytest.mark.parametrize("text", ["Was kostet ein neuer Gefrierschrank?", "Wie viel Strom verbrauchen wir gerade?", "Läuft der Fernseher noch?", "Wie warm ist es draußen?", "Was läuft heute im Fernseher?", "Setz Milch auf die Liste",
                                  "Was verbraucht die Waschmaschine?", "Was hat der Strom gestern gekostet?", "Ist Tobias noch wach?", "Mach den Fernseher an", "Der Router ist an der Wand", "Was kostet das Auto im Jahr?"])
def test_leaves_other_questions_alone(full, text):
    assert _ask(text) is None


def test_without_plugs_nothing_changes(home):
    assert _check() == [] and _ask("Was verbraucht der Kühlschrank?") is None and "kein Gerät" in _ask("Wer ist der größte Stromfresser?")
    assert "sehe ich noch nicht" in _ask("An der neuen Steckdose hängt der Trockner")


def test_admin_routes(full):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.admin_auth import require_admin
    from app.modules.plugs.router import router
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_admin] = lambda: None
    c = TestClient(app)
    d = c.get("/plugs").json()
    assert {x["name"] for x in d["devices"]} == {"Gefrierschrank", "Fernseher", "3D-Drucker"} and d["price"]
    assert c.put("/plugs/sensor.fernseher_leistung", json={"name": "Trockner", "done": True}).status_code == 200
    row = next(x for x in c.get("/plugs").json()["devices"] if x["id"] == "sensor.fernseher_leistung")
    assert row["name"] == "Trockner" and row["kind"] == "program" and row["done"]
    assert c.put("/plugs/sensor.gibtsnicht", json={}).status_code == 404 and c.put("/plugs/sensor.fernseher_leistung", json={"kind": "x"}).status_code == 400


def test_short_names_and_adjectives(home):
    a, b = home.plug("dose_1", "Steckdose 1", 88), home.plug("dose_2", "Steckdose 2", 140)
    assert "hängt die alte TK" in _ask("An der Steckdose 1 hängt die alte TK")
    assert "der 3D Drucker" in _ask("An der Steckdose 2 hängt der 3D Drucker")
    rows = {r["id"]: r for r in service.found(_cfg())}
    assert rows[a]["kind"] == "cool" and rows[b]["kind"] == "other"
    assert "88 Watt" in _ask("Was verbraucht die TK?") and "88 Watt" in _ask("Wie viel Strom braucht der Gefrierschrank?")
    assert "140 Watt" in _ask("Was zieht der Drucker gerade an Strom?")


def test_display_report_carries_devices_without_meter(full):
    from app.modules.plus import power_check
    d = power_check.full_report()
    assert d["missing"] and [x["name"] for x in d["devices"]][0] == "Gefrierschrank" and d["devices"][0]["cost_year"] > 50


def _oven(minutes, now=NOW, off=0):
    """Heizt 5 Minuten, pausiert 10 (nur Lampe aus, 2 W), seit ``minutes``; zuletzt ``off`` Minuten aus."""
    out, at = [(now - timedelta(hours=13), 2.0)], now - timedelta(minutes=minutes)
    while at < now - timedelta(minutes=off):
        out += [(at, 2400.0), (at + timedelta(minutes=5), 2.0)]
        at += timedelta(minutes=15)
    return [p for p in out if p[0] <= now]


def test_running_since_survives_thermostat_pauses():
    assert learn.running_since(_oven(200), NOW) == NOW - timedelta(minutes=200)
    assert learn.running_since(_oven(200, off=40), NOW) is None
    early = [(a - timedelta(hours=5), w) for a, w in _oven(60)]                            # mittags gebacken, jetzt wieder
    assert learn.running_since(early + _oven(30)[1:], NOW) == NOW - timedelta(minutes=30)
    assert learn.running_since(_oven(200) + [(NOW, None)], NOW) is None and learn.running_since([], NOW) is None


@pytest.fixture
def oven(home, monkeypatch):
    e = home.plug("backofen", "Backofen", 2400)
    box = {"points": [], "asked": 0}

    def history(entity, start, end, chunk_hours=2):
        box["asked"] += 1
        return [{"state": str(w), "last_changed": a.astimezone(timezone.utc).isoformat()} for a, w in box["points"]]
    home.get_history = history

    def put(points, now=NOW):
        box["points"] = points
        home.states[0].update(state=str(points[-1][1]), last_changed=points[-1][0].astimezone(timezone.utc).isoformat())
    box["put"], box["id"] = put, e
    put(_oven(0))
    _check()                                     # Begrüßung
    return box


def test_forgotten_oven_is_reported_twice_at_most_then_all_clear(oven, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: False)                                   # Sicherheit kostet nichts
    oven["put"](_oven(170))
    assert _check() == []
    oven["put"](_oven(185))
    said = _check()
    assert said == [("🔥 Backofen ist noch an", "Der Backofen läuft seit etwa 3 Stunden. Ist das Absicht?")] and _check() == []
    oven["put"](_oven(365))
    assert len(_check()) == 1 and _check() == []
    oven["put"](_oven(600))
    assert _check() == []
    oven["put"](_oven(600, off=45))
    assert _check() == [("✅ Backofen ist aus", "Der Backofen ist jetzt aus.")] and _check() == []


def test_oven_alert_comes_at_night_without_speaking(oven):
    night = NOW.replace(hour=23)
    oven["put"](_oven(190, night))
    assert _check(night)[0][2] == "leise"


def test_cold_oven_needs_no_query_and_missing_value_says_nothing(oven, home):
    oven["put"]([(NOW - timedelta(hours=9), 2.0)])
    before = oven["asked"]
    assert _check() == [] and oven["asked"] == before
    oven["put"](_oven(200))
    assert len(_check()) == 1
    home.states[0]["state"] = "unavailable"                                              # Steckdose weg: nicht „ist aus“ behaupten
    assert _check() == []


def test_own_limit(oven):
    service.assign(oven["id"], hours=5)
    oven["put"](_oven(200))
    assert _check() == []
    service.assign(oven["id"], hours=1)
    assert len(_check()) == 1


@pytest.mark.parametrize("text", ["Ist der Backofen noch an?", "Ist der Backofen aus?", "Habe ich den Backofen ausgemacht?", "Läuft der Backofen noch?", "Hab ich den Backofen angelassen?", "Seit wann läuft der Backofen?", "Ist der Backofen ausgeschaltet?"])
def test_is_the_oven_on(oven, text, monkeypatch):
    now = datetime.now(timezone.utc)
    real = service.rows
    monkeypatch.setattr(service, "rows", lambda cfg=None, n=None, *a, **k: real(cfg, now, *a, **k))
    oven["put"](_oven(42, now))
    assert _ask(text) == "Der Backofen ist an, seit etwa 40 Minuten."
    oven["put"]([(now - timedelta(hours=2), 2.0)])
    assert "Der Backofen ist aus" in _ask(text)


def test_naming_an_oven(home):
    home.plug("dose_1", "Steckdose 1")
    assert "Läuft er länger als drei Stunden, frage ich nach" in _ask("An der neuen Steckdose hängt der Backofen")


def test_run_size():
    wash = {at: (450.0, 2.0, 2100.0) if at.hour in (10, 11) and at.day % 2 else (1.0, 1.0, 1.0) for at in fridge()}
    assert learn.run_size(wash) == (0.9, 2)
    assert learn.run_size({k: v for k, v in list(wash.items())[:60]}) is None


def test_machines_for_the_forecast(full):
    w = full.plug("wasch", "Waschmaschine")
    full.hours[w] = {at: (450.0, 2.0, 2100.0) if at.hour in (10, 11) else (1.0, 1.0, 1.0) for at in fridge()}
    got = {m["name"]: m["size"] for m in service.machines(_cfg())}
    assert set(got) == {"Waschmaschine", "3D-Drucker"} and got["Waschmaschine"] == (0.9, 2)          # Gefrierschrank und Fernseher kann man nicht verschieben


def _gone(home, slug, minutes, back=None):
    for s in home.states:
        if s["entity_id"] in (f"sensor.{slug}_leistung", f"switch.{slug}"):
            s.update(state=back[s["entity_id"].split(".")[0]] if back else "unavailable", last_changed=(NOW - timedelta(minutes=minutes)).astimezone(timezone.utc).isoformat())


def test_lost_plug_of_the_freezer_is_reported_once(home):
    e = home.plug("tk", "Alte TK")
    home.plug("drucker", "3D-Drucker")
    home.hours[e] = fridge()
    _check()
    _gone(home, "tk", 10)
    _gone(home, "drucker", 600)                          # Stecker gezogen: kein Fehler
    assert _check() == []
    _gone(home, "tk", 45)
    hit = _check()
    assert len(hit) == 1 and "Die Steckdose für die alte TK antwortet seit 11:35 Uhr nicht mehr" in hit[0][1] and "ob sie noch kühlt" in hit[0][1]
    assert _check() == [] and _check(NOW.replace(hour=23)) == []
    assert "antwortet seit 11:35 Uhr nicht" in _ask("Wie viel Strom braucht die alte TK?")
    assert {r["name"]: r["lost"] for r in service.view(_cfg())} == {"Alte TK": True, "3D-Drucker": True}
    _gone(home, "tk", 1, {"sensor": "80", "switch": "on"})
    back = _check()
    assert len(back) == 1 and back[0][0].startswith("✅") and "ist wieder da" in back[0][1] and _check() == []


def test_lost_plug_without_plus_and_back_but_off(home, monkeypatch):
    from app.services import premium
    monkeypatch.setattr(premium, "has", lambda f: False)
    home.plug("truhe", "Gefriertruhe")
    _check()
    _gone(home, "truhe", 31)
    assert "antwortet" in _check()[0][1]
    _gone(home, "truhe", 20, {"sensor": "0", "switch": "off"})
    said = _check()
    assert len(said) == 1 and "sie kühlt also nicht" in said[0][1]


def test_only_the_sensor_missing_is_no_outage(home):
    home.plug("truhe", "Gefriertruhe")
    _check()
    home.states[0].update(state="unavailable", last_changed=(NOW - timedelta(hours=3)).isoformat())
    assert _check() == []
