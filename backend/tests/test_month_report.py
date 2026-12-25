"""Monatsbericht: nur Plus, Zahlen aus den Aufzeichnungen, passend zum Haus."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.plus import month_report as mr

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
CFG = {"pv": {"enabled": True, "sensors": {"power": "sensor.p", "daily": "sensor.d", "grid": "sensor.g"}},
       "energy": {"enabled": True, "tariffs": {"grid_price_ct": 30.0, "feed_in_ct": 8.0, "base_price_eur_year": 365.0}},
       "vehicles": {"enabled": True, "items": [{"id": "z", "label": "Zoe", "enabled": True, "battery_entity": "sensor.z", "battery_capacity_kwh": 50}]}, "plus": {"month_report": True, "month_report_time": "10:00"}}


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.modules.pv import past
    from app.modules.plus import week_review as W
    data, d = {"pv": {}, "imp": {}, "exp": {}, "batt": {}}, date(2026, 9, 1)
    while d <= NOW.date():
        k = d.isoformat()
        data["pv"][k], data["imp"][k], data["exp"][k] = 10.0, (10.0 if d.month == 11 else 5.0), 2.0
        d += timedelta(days=1)
    data["imp"]["2026-11-14"] = 40.0
    box = {"data": data, "loads": 0}

    def load(cfg, a, b):
        box["loads"] += 1
        return box["data"]
    monkeypatch.setattr(past, "load", load)
    monkeypatch.setattr(W, "collect", lambda *a: ["Ihr habt 20-mal mit mir gesprochen."])
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("INSERT INTO vehicle_charging_daily(vehicle_id, day, charged_pct, min_pct, max_pct, updated_at) VALUES ('z', '2026-11-05', 40, 20, 60, 'x')")
    return box


def test_full_month_in_euro(house):
    d = mr.report(None, CFG, NOW)
    assert d["month"] == "2026-11" and d["complete"] and not d["empty"] and d["title"] == "November 2026"
    k = {x["id"]: x for x in d["kpis"]}
    assert k["cost"]["value"] == "124,20 €"          # 330 kWh × 30 ct + 30 € Grundpreis − 60 kWh × 8 ct
    assert k["cost"]["change"] == {"text": "2,1-mal so viel wie im Vormonat", "good": False} or "mehr als im Vormonat" in k["cost"]["change"]["text"]
    assert k["saved"]["value"] == "76,80 €"          # 240 kWh × 30 ct + 60 × 8 ct
    text = str(d)
    assert "Samstag, dem 14. November" in text and "Zoe: an einem Tag geladen, zusammen etwa 20 kWh" in text and "Im Haus" in text
    assert len(d["chart"]["days"]) == 30 == len(d["chart"]["grid"]) == len(d["chart"]["solar"])
    assert d["months"][0]["month"] == "2026-12" and d["months"][-1]["month"] == "2026-09"


def test_finished_month_is_kept_running_month_is_not(house):
    mr.report("2026-11", CFG, NOW)
    n = house["loads"]
    mr.report("2026-11", CFG, NOW)
    assert house["loads"] == n
    now = mr.report("2026-12", CFG, NOW)
    assert not now["complete"] and "läuft noch" in now["note"] and all(k["change"] is None for k in now["kpis"])
    assert "2026-12" not in mr._state()["done"]


def test_unreachable_data_is_not_kept(house):
    good, house["data"] = house["data"], {}
    d = mr.report("2026-11", CFG, NOW)
    assert "nicht erreichbar" in d["missing"] and "done" not in mr._state()
    house["data"] = good
    assert mr.report("2026-11", CFG, NOW)["kpis"]


def test_only_plus_on_every_way(house, free_tier):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import app_info
    d = mr.report("2026-11", CFG, NOW)
    assert set(d) == {"licensed", "message"} and not any(c.isdigit() for c in d["message"]) and house["loads"] == 0
    assert TestClient(app).get("/plus/report").status_code == 403
    assert app_info.view("report", "Alex", {"month": "2026-11"}, cloud=True) == {"licensed": False, "message": d["message"]}
    assert mr.handle("Zeig mir den Monatsbericht") == d["message"] and mr.tick(CFG, datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc), print) is None


def test_flat_without_solar_or_meter(house):
    d = mr.report("2026-11", {"plus": {}}, NOW)
    assert d["kpis"] == [] and [s["title"] for s in d["sections"]] == ["Im Haus"] and "chart" not in d and "Im Haus" not in mr.spoken(d) and "gesprochen" in mr.spoken(d)


@pytest.mark.parametrize("text,yes", [("Zeig mir den Monatsbericht", True), ("Wie war unser Monat?", True), ("Bericht für November", True), ("Mach mir eine Monatsübersicht", True),
                                      ("Erinnere mich an den Monatsbericht", False), ("Ich muss den Monatsbericht für die Arbeit schreiben", False), ("Was machen wir diesen Monat?", False), ("Wie war das Wetter im November?", False)])
def test_question(text, yes):
    assert mr.wanted(text) is yes


def test_spoken_is_short_and_opens_display(house, monkeypatch):
    from app.services import equipment, situation_service
    monkeypatch.setattr(equipment, "config", lambda: CFG)
    monkeypatch.setattr(situation_service, "now_local", lambda: NOW)
    said = mr.handle("Zeig mir den Monatsbericht für November")
    assert "124,20 Euro" in said and len(said) < 330 and "€" not in said
    import json
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        shown = json.loads(read_state(conn, "display_intent"))
    assert shown["mode"] == "month_report" and shown["month"] == "2026-11"


def test_notice_once_on_the_first(house):
    said: list[str] = []
    first = datetime(2026, 12, 1, 10, 1, tzinfo=timezone.utc)
    mr.tick(CFG, first - timedelta(minutes=5), said.append)
    mr.tick(CFG, first, said.append)
    mr.tick(CFG, first + timedelta(minutes=1), said.append)
    mr.tick(CFG, first + timedelta(days=1), said.append)
    assert len(said) == 1 and "November" in said[0] and "124,20 €" in said[0]
    assert not mr.due({"plus": {"month_report": False}}, first) and not mr.due(CFG, first + timedelta(days=9))


@pytest.mark.parametrize("bad", ["2026-13", "x", "2027-05", None, "2026-11'; DROP", 5])
def test_month_is_checked(bad):
    assert mr.valid(bad, NOW.date()) == "2026-11"
