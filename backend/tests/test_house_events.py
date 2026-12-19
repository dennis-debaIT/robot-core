"""Ereignis-Meldungen: Müll am Vorabend, Auto geladen, Tore, PV-Überschuss."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.modules.house_events import normalize_config
from app.modules.house_events import service as he

TZ = he._tz()


def _at(h, m=0, day=19):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


class FakeHA:
    def __init__(self, states=None):
        self.states = dict(states or {})

    def get_state(self, entity_id):
        v = self.states.get(entity_id)
        if v is None:
            return None
        if isinstance(v, tuple):
            return {"state": v[0], "attributes": {"unit_of_measurement": v[1]}}
        return {"state": v, "attributes": {}}


def _cfg(**over):
    cfg = {
        "house_events": normalize_config({}),
        "waste": {"enabled": False},
        "vehicles": {"enabled": True, "items": []},
        "liga": {"enabled": False},
        "pv": {"enabled": False},
    }
    cfg.update(over)
    return cfg


def _run(cfg, now, ha):
    sent = []
    he.check(cfg, now=now, send=lambda t, b, c: sent.append((t, b, c)), ha=ha)
    return sent


DACIA = {"id": "dacia", "label": "Dacia", "enabled": True, "ev_profile_enabled": True,
         "charging_entity": "binary_sensor.ladestatus", "battery_entity": "sensor.batterie",
         "range_entity": "sensor.reichweite"}


def test_vehicle_charged_once_on_transition(temp_db):
    cfg = _cfg(vehicles={"enabled": True, "items": [DACIA]})
    ha = FakeHA({"binary_sensor.ladestatus": "on", "sensor.batterie": "80", "sensor.reichweite": "150"})
    assert _run(cfg, _at(10), ha) == []
    ha.states.update({"binary_sensor.ladestatus": "off", "sensor.batterie": "100", "sensor.reichweite": "230"})
    sent = _run(cfg, _at(10, 1), ha)
    assert sent == [("🔋 Dacia ist voll geladen", "Akku 100 %, Reichweite 230 km.", "notifications")]
    assert _run(cfg, _at(10, 2), ha) == []          # nur einmal


def test_vehicle_unknown_state_keeps_previous(temp_db):
    cfg = _cfg(vehicles={"enabled": True, "items": [DACIA]})
    ha = FakeHA({"binary_sensor.ladestatus": "on", "sensor.batterie": "60"})
    _run(cfg, _at(10), ha)
    ha.states["binary_sensor.ladestatus"] = "unavailable"
    assert _run(cfg, _at(10, 1), ha) == []
    ha.states["binary_sensor.ladestatus"] = "off"
    sent = _run(cfg, _at(10, 2), ha)
    assert sent and sent[0][0] == "🔌 Dacia: Laden beendet"


def test_waste_evening_once_after_time(temp_db, monkeypatch):
    tomorrow = (_at(18) + timedelta(days=1)).strftime("%Y-%m-%d")

    class FakeWaste:
        def get_display_data(self, cfg):
            return {"bins": [{"label": "Restmüll", "date": tomorrow}, {"label": "Gelbe Tonne", "date": tomorrow},
                             {"label": "Bio", "date": "2027-01-05"}]}
    monkeypatch.setattr("app.modules.waste.service.WasteService", FakeWaste)
    cfg = _cfg(waste={"enabled": True})
    assert _run(cfg, _at(18, 59), FakeHA()) == []
    sent = _run(cfg, _at(19, 0), FakeHA())
    assert sent == [("🗑️ Morgen Müllabfuhr",
                     "Morgen werden Restmüll und Gelbe Tonne abgeholt — denk dran, die Tonne rauszustellen.", "waste")]
    assert _run(cfg, _at(20), FakeHA()) == []


def _match(status, h, a, mid=1):
    return {"id": mid, "status": status, "utcDate": "2026-12-19T14:30:00Z",
            "homeTeam": {"id": 118, "shortName": "Darmstadt"}, "awayTeam": {"id": 9, "shortName": "Hertha"},
            "score": {"fullTime": {"home": h, "away": a}}}


def test_football_goals_and_final_whistle(temp_db, monkeypatch):
    seq = {"m": _match("TIMED", None, None)}

    class FakeLiga:
        def __init__(self, api_key):  # wie LigaService: Schlüssel ist Pflicht
            pass

        def get_state(self, codes):
            return [{"code": "BL2", "matches": [seq["m"]]}]
    monkeypatch.setattr("app.services.liga_service.LigaService", FakeLiga)
    cfg = _cfg(liga={"enabled": True, "leagues": ["BL2"], "favorite_team_id": 118, "favorite_team_name": "SV Darmstadt 98"})
    assert _run(cfg, _at(15), FakeHA()) == []
    seq["m"] = _match("IN_PLAY", 0, 0)
    assert _run(cfg, _at(15, 31), FakeHA()) == []     # Anpfiff: nur merken
    seq["m"] = _match("IN_PLAY", 1, 0)
    assert _run(cfg, _at(15, 50), FakeHA()) == [("⚽ Tor für Darmstadt!", "Darmstadt 1:0 Hertha", "notifications")]
    seq["m"] = _match("IN_PLAY", 1, 1)
    assert _run(cfg, _at(16, 5), FakeHA())[0][0] == "Gegentor für Darmstadt"
    seq["m"] = _match("FINISHED", 1, 1)
    assert _run(cfg, _at(16, 25), FakeHA()) == [("Abpfiff: Unentschieden für Darmstadt", "Darmstadt 1:1 Hertha", "notifications")]
    assert _run(cfg, _at(16, 30), FakeHA()) == []


def test_football_restart_during_match_does_not_replay_goals(temp_db, monkeypatch):
    class FakeLiga:
        def __init__(self, api_key):  # wie LigaService: Schlüssel ist Pflicht
            pass

        def get_state(self, codes):
            return [{"code": "BL2", "matches": [_match("IN_PLAY", 2, 0)]}]
    monkeypatch.setattr("app.services.liga_service.LigaService", FakeLiga)
    cfg = _cfg(liga={"enabled": True, "leagues": ["BL2"], "favorite_team_id": 118})
    assert _run(cfg, _at(15, 40), FakeHA()) == []


def _pv_cfg(**sec):
    he_cfg = normalize_config(dict(sec))
    return _cfg(house_events=he_cfg, pv={"enabled": True, "sensors": {"grid": "sensor.netz"}},
                vehicles={"enabled": True, "items": [DACIA]})


def test_pv_surplus_after_sustained_export_with_ev_hint(temp_db):
    cfg = _pv_cfg()
    ha = FakeHA({"sensor.netz": ("2300", "W"), "binary_sensor.ladestatus": "off", "sensor.batterie": "44"})
    assert _run(cfg, _at(12, 0), ha) == []
    assert _run(cfg, _at(12, 5), ha) == []
    sent = _run(cfg, _at(12, 10), ha)
    assert sent == [("☀️ PV-Überschuss",
                     "Gerade gehen 2,3 kW ins Netz. Guter Moment, den Dacia zu laden (44 %).", "notifications")]
    assert _run(cfg, _at(13, 30), ha) == []       # höchstens einmal am Tag


def test_pv_surplus_resets_when_export_drops_and_respects_window(temp_db):
    cfg = _pv_cfg()
    ha = FakeHA({"sensor.netz": ("2.0", "kW"), "binary_sensor.ladestatus": "on", "sensor.batterie": "50"})
    _run(cfg, _at(12, 0), ha)
    ha.states["sensor.netz"] = ("-0.4", "kW")      # Wolke / Bezug
    _run(cfg, _at(12, 5), ha)
    ha.states["sensor.netz"] = ("2.0", "kW")
    assert _run(cfg, _at(12, 10), ha) == []        # Zähler neu gestartet
    sent = _run(cfg, _at(12, 20), ha)
    assert sent and "Waschmaschine" in sent[0][1]  # Auto lädt schon → allgemeiner Tipp
    cfg2 = _pv_cfg()
    assert _run(cfg2, _at(19, 0, day=20), FakeHA({"sensor.netz": ("3000", "W")})) == []  # außerhalb Fenster


def test_disabled_section_sends_nothing(temp_db):
    cfg = _pv_cfg(enabled=False)
    assert _run(cfg, _at(12), FakeHA({"sensor.netz": ("5000", "W")})) == []


def test_normalize_config_clamps():
    c = normalize_config({"waste_time": "25:99", "pv_surplus_min_w": 5, "pv_surplus_minutes": "abc"})
    assert c["waste_time"] == "19:00" and c["pv_surplus_min_w"] == 200 and c["pv_surplus_minutes"] == 10


def test_config_roundtrip_via_integration_config(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    assert svc.get_config()["house_events"]["enabled"] is True        # Standard: an
    svc.update_config({"house_events": {"pv_surplus": False, "waste_time": "18:30"}})
    he_cfg = svc.get_config()["house_events"]
    assert he_cfg["pv_surplus"] is False and he_cfg["waste_time"] == "18:30" and he_cfg["vehicle_charged"] is True
