"""Geräte-fertig-Erkennung (Waschmaschine & Co.)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.modules.appliances import service

T0 = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)


def _dev(**kw):
    return service.normalize_config({"enabled": True, "devices": [
        {"name": "Waschmaschine", "power_entity": "sensor.wm_power", **kw}]})["devices"][0]


def _run(dev, samples):
    """samples: [(minuten, watt)] -> Liste der fertig-Laufzeiten (Sekunden)."""
    st, done = {"phase": "idle"}, []
    for minute, w in samples:
        st, fin = service.step(dev, st, w, None, T0 + timedelta(minutes=minute))
        if fin is not None:
            done.append(fin)
    return st, done


def test_normalize_drops_incomplete_and_dedupes_ids():
    cfg = service.normalize_config({"enabled": 1, "devices": [
        {"name": "Waschmaschine", "power_entity": "sensor.a"},
        {"name": "Waschmaschine", "power_entity": "sensor.b", "stop_watts": 999, "start_watts": 20},
        {"name": "ohne Sensor"}, "kaputt", {"power_entity": "sensor.c"}]})
    assert cfg["enabled"] is True
    assert [d["id"] for d in cfg["devices"]] == ["waschmaschine", "waschmaschine_2"]
    assert cfg["devices"][1]["stop_watts"] == 20  # nie über der Startschwelle
    assert cfg["devices"][0]["done_states"] == service.DEFAULT_DONE_STATES


def test_full_wash_cycle_with_pause_announces_once():
    dev = _dev()  # start 10 W, stop 5 W für 5 min, mind. 10 min
    samples = [(0, 2), (1, 1800), (20, 60), (30, 3), (32, 2), (33, 400),  # 3-min-Pause: kein Ende
               (60, 500), (90, 3), (93, 2), (95, 1), (96, 1)]
    st, done = _run(dev, samples)
    assert len(done) == 1
    assert done[0] == 89 * 60  # 1 → 90 min (Beginn der Ruhephase zählt als Ende)
    assert st["phase"] == "idle"


def test_short_blip_is_ignored():
    dev = _dev()
    _, done = _run(dev, [(0, 50), (2, 1), (8, 1)])
    assert done == []


def test_unavailable_power_keeps_state():
    dev = _dev()
    st, _ = _run(dev, [(0, 500)])
    st2, fin = service.step(dev, st, None, None, T0 + timedelta(minutes=30))
    assert st2["phase"] == "running" and fin is None
    assert service._watts({"state": "unavailable"}) is None
    assert service._watts({"state": "0.5", "attributes": {"unit_of_measurement": "kW"}}) == 500


def test_status_entity_transition_to_finished():
    dev = service.normalize_config({"devices": [
        {"name": "Spülmaschine", "status_entity": "sensor.dw_state"}]})["devices"][0]
    st = {"phase": "idle"}
    seq = [(0, "Ready"), (1, "Run"), (100, "Run"), (121, "Finished"), (130, "Finished")]
    done = []
    for m, s in seq:
        st, fin = service.step(dev, st, None, s, T0 + timedelta(minutes=m))
        if fin is not None:
            done.append(fin)
    assert done == [120 * 60]


def test_status_finished_at_first_sight_is_not_announced():
    dev = service.normalize_config({"devices": [
        {"name": "Trockner", "status_entity": "sensor.t"}]})["devices"][0]
    _, fin = service.step(dev, {"phase": "idle"}, None, "finished", T0)
    assert fin is None  # nach Neustart/Neukonfiguration nicht nachträglich ansagen


def test_check_announces_and_persists(temp_db, monkeypatch):
    said = []
    monkeypatch.setattr(service, "announce", lambda dev, sec: said.append((dev["name"], sec)) or "fertig")
    cfg = {"appliances": service.normalize_config({"enabled": True, "devices": [
        {"name": "Waschmaschine", "power_entity": "sensor.wm"}]})}

    class HA:
        w = "0"
        def get_state(self, eid):
            return {"state": self.w, "attributes": {"unit_of_measurement": "W"}}

    ha = HA()
    for minute, w in [(0, "0"), (1, "900"), (60, "2"), (66, "2")]:
        ha.w = w
        service.check(cfg, ha=ha, now=T0 + timedelta(minutes=minute))
    assert said == [("Waschmaschine", 59 * 60)]
    assert service.live_status(cfg)[0]["phase"] == "idle"


def test_check_disabled_does_nothing(temp_db):
    assert service.check({"appliances": {"enabled": False, "devices": []}}, ha=object()) == []


def test_fmt_duration():
    assert service.fmt_duration(30 * 60) == "30 Min"
    assert service.fmt_duration(120 * 60) == "2 Std"
    assert service.fmt_duration(95 * 60) == "1 Std 35 Min"
