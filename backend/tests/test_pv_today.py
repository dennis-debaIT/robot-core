from datetime import datetime, timezone

import pytest

from app.modules.pv import today as T

NOW = datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc)   # 19:00 Ortszeit
CFG = {"pv": {"enabled": True, "sensors": {
    "power": "sensor.wechselrichter_eingangsleistung", "daily": "sensor.wechselrichter_tagesertrag",
    "grid": "sensor.stromzahler_wirkleistung", "battery_power": "sensor.batterien_lade_entladeleistung",
    "daily_consumption": ""}}}


def st(eid, state, unit="kWh", sc="total_increasing", name=""):
    return {"entity_id": eid, "state": str(state),
            "attributes": {"unit_of_measurement": unit, "state_class": sc, "device_class": "energy",
                           "friendly_name": name}}


class FakeHA:
    def __init__(self, states, history):
        self.states, self.history, self.calls = states, history, []

    def _get(self, path):
        return self.states

    def get_state(self, eid):
        return next((s for s in self.states if s["entity_id"] == eid), None)

    def get_history(self, eid, start, end, chunk_hours=2):
        self.calls.append(eid)
        return self.history.get(eid, [])


def huawei(import_now=15918.0, import_midnight=15880.0):
    states = [
        st("sensor.wechselrichter_tagesertrag", 2.53),
        st("sensor.stromzahler_verbrauch", import_now, name="Stromzähler Verbrauch"),
        st("sensor.stromzahler_exportierte_energie", 20575.81, name="Stromzähler Exportierte Energie"),
        st("sensor.stromzahler_wirkleistung", -700, unit="W", sc="measurement"),
        st("sensor.batterien_tagesladung", 1.2),
        st("sensor.batterien_tagesentladung", 0.7),
        st("sensor.batterien_gesamtladung", 8776.0, sc="total"),
    ]
    history = {"sensor.stromzahler_verbrauch": [{"state": "unavailable"}, {"state": str(import_midnight)}],
               "sensor.stromzahler_exportierte_energie": [{"state": "20575.31"}]}
    return FakeHA(states, history)


def test_counters_found_by_prefix():
    c = T.find_counters(huawei().states, CFG["pv"]["sensors"])
    assert c == {"import": "sensor.stromzahler_verbrauch", "export": "sensor.stromzahler_exportierte_energie",
                 "battery_charge": "sensor.batterien_tagesladung",
                 "battery_discharge": "sensor.batterien_tagesentladung"}


def test_house_consumption_from_counters():
    e = T.today_energy(CFG, huawei(), NOW, use_cache=False)
    # 2,53 PV + 38 Bezug − 0,5 Einspeisung − (1,2 − 0,7) Akku
    assert e["import_kwh"] == 38.0 and e["export_kwh"] == 0.5 and not e["estimated"]
    assert e["house_kwh"] == pytest.approx(39.53)
    text = T.consumption_reply(e)
    assert text.startswith("Heute habt ihr bisher etwa 39,5 Kilowattstunden Strom verbraucht.")
    assert "38,0 aus dem Netz" in text and "Eingespeist hast du 0,5" in text


def test_fixed_daily_consumption_sensor_wins():
    ha = huawei()
    ha.states.append(st("sensor.haus_heute", 12.3))
    cfg = {"pv": {"enabled": True, "sensors": dict(CFG["pv"]["sensors"], daily_consumption="sensor.haus_heute")}}
    assert T.today_energy(cfg, ha, NOW, use_cache=False)["house_kwh"] == 12.3


def test_falls_back_to_power_integration_without_counters():
    t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc).timestamp()
    iso = lambda m: datetime.fromtimestamp(t0 + m * 60, timezone.utc).isoformat()
    ha = FakeHA([st("sensor.netz_leistung", -1000, unit="W", sc="measurement")],
                {"sensor.netz_leistung": [{"state": "-1000", "last_changed": iso(0)},
                                          {"state": "-1000", "last_changed": iso(30)},
                                          {"state": "0", "last_changed": iso(60)}]})
    cfg = {"pv": {"enabled": True, "sensors": {"grid": "sensor.netz_leistung"}}}
    e = T.today_energy(cfg, ha, NOW, use_cache=False)
    assert e["import_kwh"] == 1.0 and e["house_kwh"] == 1.0 and e["estimated"]


def test_disabled_or_nothing_known():
    assert T.today_energy({"pv": {"enabled": False}}, huawei(), NOW, use_cache=False) is None
    assert T.today_energy({"pv": {"enabled": True, "sensors": {}}}, FakeHA([], {}), NOW, use_cache=False) is None


@pytest.mark.parametrize("q,hit", [
    ("wie viel Strom habe ich heute verbraucht", True),
    ("Wie hoch ist der Stromverbrauch heute?", True),
    ("was haben wir heute bisher an Strom verbraucht", True),
    ("wie ist unser Tagesverbrauch", True),
    ("wie viel verbraucht das Haus gerade", False),
    ("wie viel Strom haben wir letzte Woche verbraucht", False),
    ("wie viel hat die PV-Anlage heute erzeugt", False),
])
def test_consumption_question_routing(temp_db, monkeypatch, q, hit):
    from app.integrations.robot_core import RobotCore
    monkeypatch.setattr(T, "today_energy", lambda cfg: {"house_kwh": 40.57, "import_kwh": 38.04, "export_kwh": 0.0})
    core = RobotCore.__new__(RobotCore)
    core.audit = type("A", (), {"log_warn": lambda self, **k: print(k)})()
    out = core._try_consumption_today(q)
    assert (out is not None) == hit
    if hit:
        assert "40,6 Kilowattstunden" in out


def test_yesterday_consumption(temp_db, monkeypatch):
    from app.integrations.robot_core import RobotCore
    seen = {}
    def fake_day(cfg, day):
        seen["day"] = day
        return {"house_kwh": 31.0, "import_kwh": 30.0, "export_kwh": 0.0, "partial_day": False}
    monkeypatch.setattr(T, "energy_for_day", fake_day)
    core = RobotCore.__new__(RobotCore)
    core.audit = type("A", (), {"log_warn": lambda self, **k: print(k)})()
    out = core._try_consumption_today("wie viel Strom haben wir gestern verbraucht")
    assert out.startswith("Gestern habt ihr etwa 31,0 Kilowattstunden") and "bisher" not in out
    from app.services.situation_service import now_local
    assert (now_local().date() - seen["day"]).days == 1


def test_energy_for_past_day_uses_counter_at_both_midnights():
    from datetime import date
    ha = huawei()
    ha.history = {"sensor.stromzahler_verbrauch": [{"state": "15800"}], "sensor.wechselrichter_tagesertrag": [
        {"state": "0"}, {"state": "3.1"}, {"state": "0.2"}]}
    calls = []
    orig = ha.get_history
    def hist(eid, start, end, chunk_hours=2):
        calls.append((eid, start, end))
        if eid == "sensor.stromzahler_verbrauch":
            return [{"state": "15800" if start.hour == 23 and start.day == 18 else "15830"}]
        return orig(eid, start, end, chunk_hours)
    ha.get_history = hist
    e = T.energy_for_day(CFG, date(2026, 12, 19), ha, NOW)
    assert e["import_kwh"] == 30.0 and e["pv_kwh"] == 3.1 and not e["partial_day"]
