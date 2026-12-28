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


def test_kitchen_evening_only_when_there_is_something_to_do(temp_db, monkeypatch):
    from app.modules.kitchen import service
    todo = {"x": ("Lasagne", "")}
    monkeypatch.setattr(service, "prepare_for", lambda d: todo["x"])
    cfg = _cfg(kitchen={"enabled": True})
    assert _run(cfg, _at(18, 30), FakeHA()) == []
    todo["x"] = ("Lasagne", "Falls eingefroren, heute herausnehmen: Rinderhack.")                 # erst um halb acht geplant
    assert _run(cfg, _at(17, 59), FakeHA()) == [] and _run(_cfg(kitchen={"enabled": False}), _at(19, 30), FakeHA()) == []
    assert _run(cfg, _at(19, 30), FakeHA()) == [("🍳 Morgen gibt es Lasagne", "Falls eingefroren, heute herausnehmen: Rinderhack.", "kitchen")]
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


def test_ev_charge_hint_only_for_idle_not_full_car():
    cfg = _cfg(vehicles={"enabled": True, "items": [DACIA]})
    ha = FakeHA({"binary_sensor.ladestatus": "off", "sensor.batterie": "44"})
    assert he.ev_charge_hint(cfg, ha) == "Guter Moment, den Dacia zu laden (44 %)."
    ha.states["binary_sensor.ladestatus"] = "on"
    assert he.ev_charge_hint(cfg, ha) is None          # lädt schon
    ha.states.update({"binary_sensor.ladestatus": "off", "sensor.batterie": "95"})
    assert he.ev_charge_hint(cfg, ha) is None          # fast voll


def test_disabled_section_sends_nothing(temp_db, monkeypatch):
    class FakeWaste:
        def get_display_data(self, cfg):
            return {"bins": [{"label": "Restmüll", "date": "2026-12-20"}]}
    monkeypatch.setattr("app.modules.waste.service.WasteService", FakeWaste)
    cfg = _cfg(waste={"enabled": True}, house_events=normalize_config({"enabled": False}))
    assert _run(cfg, _at(20), FakeHA()) == []


def test_normalize_config_clamps():
    c = normalize_config({"waste_time": "25:99", "football_goals": 0})
    assert c["waste_time"] == "19:00" and c["football_goals"] is False and c["waste_evening"] is True


def test_config_roundtrip_via_integration_config(temp_db):
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    assert svc.get_config()["house_events"]["enabled"] is True        # Standard: an
    svc.update_config({"house_events": {"football_goals": False, "waste_time": "18:30"}})
    he_cfg = svc.get_config()["house_events"]
    assert he_cfg["football_goals"] is False and he_cfg["waste_time"] == "18:30" and he_cfg["waste_evening"] is True


def test_tapping_the_push_opens_the_right_area(monkeypatch):
    from app.modules.house_events import service
    from app.services import push_service
    sent = []
    monkeypatch.setattr(push_service, "send_notification", lambda **k: sent.append(k["data"].get("area")) or 1)
    for channel in ("kitchen", "waste", "events"):
        service._default_send("Titel", "Text", channel)
    assert sent == ["kitchen", "waste", None]
