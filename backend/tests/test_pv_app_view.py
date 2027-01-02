"""PV-Statistik in der App, Strom je Stunde und Fotos von unterwegs."""
from __future__ import annotations

import base64
import time
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.pv import app_view as V, past
from app.services import energy_hours as E, power_history

TZ = power_history.TZ
NOW = datetime(2026, 12, 28, 14, 30, tzinfo=TZ).astimezone(timezone.utc)
TODAY = date(2026, 12, 28)


def row(h, m, value):
    return {"state": str(value), "last_changed": datetime(2026, 12, 28, h, m, tzinfo=TZ).astimezone(timezone.utc).isoformat()}


class HA:
    def __init__(self, rows, states=None, first="2026-05"):
        self.rows, self.states, self.first = rows, states or {}, first

    def get_history(self, entity, start, end, chunk_hours=24):
        return self.rows.get(entity, [])

    def _get(self, path):
        return []

    def get_state(self, entity):
        return self.states.get(entity)

    async def get_pv_statistics(self, ids, start, end, period, types):
        return {ids[0]: [{"start": datetime(int(self.first[:4]), int(self.first[5:]), 1, tzinfo=TZ).isoformat(), "state": 3.0}]}


def test_counter_is_spread_over_the_hours_it_ran():
    ha = HA({"z": [row(0, 0, 100), row(1, 0, 101), row(3, 0, 105), row(14, 0, 105)]}, {"z": {"state": "106", "attributes": {"unit_of_measurement": "kWh"}}})
    hours = E.from_counter(ha, "z", NOW)
    assert [round(hours.get(h, 0), 2) for h in (0, 1, 2, 3, 14)] == [1, 2, 2, 0, 1]
    assert round(sum(hours.values()), 2) == 6 and len(E.series(hours, NOW)) == 15


def test_counter_reset_and_glitch_and_silence():
    assert sum(E.from_counter(HA({"z": [row(0, 0, 9), row(1, 0, 0), row(2, 0, 2)]}), "z", NOW).values()) == 2      # Tageszähler springt auf 0
    assert sum(E.from_counter(HA({"z": [row(0, 0, 5000), row(1, 0, 0), row(2, 0, 5000)]}), "z", NOW).values()) == 0
    assert E.from_counter(HA({"z": [row(0, 0, "unavailable")]}), "z", NOW) is None


def test_power_is_split_by_sign_and_unit():
    ha = HA({"g": [row(9, 30, -1), row(10, 30, 2), row(11, 0, "unavailable")]}, {"g": {"state": "0", "attributes": {"unit_of_measurement": "kW"}}})
    fed, bought = E.from_power(ha, "g", NOW)
    assert {h: round(v, 2) for h, v in bought.items()} == {9: 0.5, 10: 0.5} and {h: round(v, 2) for h, v in fed.items()} == {10: 1.0}
    assert E.grid(ha, {}, "g", NOW, only_meter=True)[0][10] == pytest.approx(1.5)


CFG = {"pv": {"enabled": True, "sensors": {"daily": "d", "power": "p", "grid": "g"}}, "energy": {"tariffs": {"grid_price_ct": 30, "feed_in_ct": 8}}}


@pytest.fixture()
def house(monkeypatch, temp_db):
    from app.search.providers import homeassistant as hap
    from app.services import integration_config_service as ics
    box = {"cfg": CFG, "ha": HA({}), "data": {"pv": {}, "imp": {}, "exp": {}, "batt": {}}, "asked": []}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW
    monkeypatch.setattr(V, "datetime", Clock)
    monkeypatch.setattr(hap, "HomeAssistantProvider", lambda: box["ha"])
    monkeypatch.setattr(ics.IntegrationConfigService, "get_config", lambda self: box["cfg"])
    monkeypatch.setattr(past, "load", lambda cfg, a, b: box["asked"].append((a, b)) or box["data"])
    V._first.clear()
    return box


def fill(box, first, n, pv=10.0, imp=5.0, exp=4.0):
    for i in range(n):
        d = (first + timedelta(days=i)).isoformat()
        box["data"]["pv"][d], box["data"]["imp"][d], box["data"]["exp"][d] = pv, imp, exp


def test_month_with_neighbours_and_balance(house):
    fill(house, date(2026, 11, 1), 30)
    house["data"]["pv"]["2026-11-07"] = 14.0
    r = V.report("month", "2026-11")
    assert (r["title"], r["before"], r["after"], len(r["labels"])) == ("November 2026", "2026-10", "2026-12", 30)
    assert [s["label"] for s in r["series"]] == ["Erzeugt", "Aus dem Netz", "Eingespeist"] and r["series"][0]["total"] == "304,0 kWh"
    k = {x["label"]: x for x in r["kpis"]}
    assert k["Selbst versorgt"]["value"] == "55 %" and k["Gespart"]["value"] == "64,80 €"
    assert k["Bester Tag"] == {"label": "Bester Tag", "value": "14,0 kWh", "hint": "Samstag, 7.11."}


def test_paging_stops_at_both_ends(house):
    now = V.report("month")
    assert now["title"] == "Dezember 2026" and now["after"] == "" and now["before"] == "2026-11" and len(now["labels"]) == 28
    assert V.report("month", "2026-05")["before"] == ""
    assert V.report("month", "2027-03")["title"] == "November 2026" and V.report("month", "unsinn")["title"] == "November 2026"
    house["ha"].first = "2025-12"
    V._first.clear()
    assert V.report("month", "2026-01")["before"] == "2025-12" and V.report("month", "2025-12")["after"] == "2026-01"


def test_missing_days_stay_empty_and_are_said(house):
    fill(house, date(2026, 11, 1), 30)
    for d in range(1, 11):
        house["data"]["imp"].pop(f"2026-11-{d:02d}")
        house["data"]["exp"].pop(f"2026-11-{d:02d}")
    r = V.report("month", "2026-11")
    assert r["series"][1]["values"][0] is None and "ab dem 11.11." in r["note"]
    house["data"] = {}
    assert "nicht abrufbar" in V.report("7days")["note"]


def test_week_and_today(house, monkeypatch):
    from app.modules.pv import today as T
    fill(house, date(2026, 12, 22), 7)
    w = V.report("7days")
    assert w["labels"] == ["Di", "Mi", "Do", "Fr", "Sa", "So", "Mo"] and w["names"][-1] == "Montag, 28.12." and "before" not in w
    house["ha"] = HA({"d": [row(0, 0, 0), row(10, 0, 0), row(12, 0, 2)], "g": [row(0, 0, -500), row(2, 0, 0)]})
    monkeypatch.setattr(T, "today_energy", lambda cfg, ha, now: {"pv_kwh": 2.1, "import_kwh": 1.0, "export_kwh": 0.0})
    t = V.report("today")
    assert t["series"][0]["values"][9:13] == [0, 1, 1, 0] and t["series"][0]["total"] == "2,1 kWh" and t["series"][1]["values"][:3] == [0.5, 0.5, 0]
    assert len(t["labels"]) == 15 and t["names"][10] == "10 bis 11 Uhr"


def test_counter_behind_the_battery(house):
    """Hybrid-Wechselrichter: 6 kWh gingen in den Akku und fehlen im Ertragszähler."""
    from app.modules.pv import today as T
    states = {"d": {"state": "5", "attributes": {"unit_of_measurement": "kWh"}}}
    rows = {"d": [row(0, 0, 3), row(9, 0, 0), row(13, 0, 5)], "p": [row(9, 0, 5500), row(11, 0, 0)], "g": [row(0, 0, -1000), row(2, 0, 0), row(4, 0, 0), row(6, 0, 0)],
            "b": [row(9, 0, 3000), row(11, 0, 0)]}
    cfg = {**CFG, "pv": {"enabled": True, "sensors": {**CFG["pv"]["sensors"], "battery_power": "b"}}}
    e = T.energy_for_day(cfg, TODAY, HA(rows, states), NOW)
    assert e["pv_after_battery"] and e["house_kwh"] == pytest.approx(7, abs=0.05)
    house["cfg"], house["ha"] = cfg, HA(rows, states)
    T._cache.update(day="", at=0.0)
    r = V.report("today")
    k = {x["label"]: x["value"] for x in r["kpis"]}
    assert r["series"][0]["total"] == "5,0 kWh" and sum(r["series"][0]["values"]) == pytest.approx(5, abs=0.05)
    assert k["Im Hausakku"] == "+6,0 kWh" and k["Selbst versorgt"] == "71 %"
    # Ein Zähler vor dem Akku (11 kWh gezählt) rechnet wie bisher
    states["d"]["state"], rows["d"][2] = "11", row(13, 0, 11)
    e = T.energy_for_day(cfg, TODAY, HA(rows, states), NOW)
    assert "pv_after_battery" not in e and e["house_kwh"] == pytest.approx(7, abs=0.05)


def test_households_without_meter_or_plant(house):
    house["cfg"] = {"pv": {"enabled": True, "sensors": {"power": "p"}}}
    r = V.report("today")
    assert [s["key"] for s in r["series"]] == ["pv"] and r["kpis"] == []
    house["cfg"] = {}
    assert V.report("month") == {"licensed": True, "configured": False}


def test_statistics_need_the_licence_on_every_route(house, free_tier):
    from app.services import app_info
    assert app_info.view("pv_stats", None, {"period": "month"}, cloud=True) == {"licensed": False} == app_info.view("pv_stats") and not house["asked"]


# ── Foto von unterwegs ──

@pytest.fixture()
def relay(monkeypatch, temp_db):
    from app.modules.plus import photo_note
    from app.modules.sync import erika_relay as R
    from app.services import sync_service
    box = {"pic": (b"\xff\xd8\xffbrief", "image/jpeg"), "done": [], "read": [], "fetched": 0, "cmds": [{"id": "f1", "type": "photo_read", "payload": {}, "user_id": "u"}]}

    def request(method, path, body=None):
        if path.startswith("/erika/pending"):
            return {"commands": list(box["cmds"])}
        if path == "/erika/done":
            box["done"].append(body)
            box["cmds"].clear()
        return {"ok": True}

    def fetch(method, path, body=None, content_type=None, **_):
        box["fetched"] += 1
        return box["pic"]

    def read(data):
        box["read"].append(base64.b64decode(data))
        time.sleep(0.2)
        return {"title": "Elternbrief", "entries": []}
    monkeypatch.setattr(sync_service, "_sync_request", request)
    monkeypatch.setattr(sync_service, "_sync_request_bytes", fetch)
    monkeypatch.setattr(photo_note, "read", read)
    R._executed.clear()
    R._reading.clear()
    box["poll"] = lambda chat=True: R.poll({"sync": {"enabled": True, "modules": {"chat": chat, "robots": True}}})
    return box


def finish(box, chat=True):
    end = time.monotonic() + 5
    while not box["done"] and time.monotonic() < end:
        box["poll"](chat)
        time.sleep(0.03)
    return box["done"][0]["results"]["f1"]


def test_photo_is_read_once_and_does_not_block(relay):
    began = time.monotonic()
    relay["poll"]()
    assert time.monotonic() - began < 0.15 and not relay["done"]
    assert finish(relay) == {"ok": True, "title": "Elternbrief", "entries": []}
    assert relay["read"] == [b"\xff\xd8\xffbrief"] and relay["fetched"] == 1


def test_photo_problems_are_said(relay, monkeypatch):
    from app.modules.plus import photo_note

    def broken(data):
        raise photo_note.PhotoError("Der PC antwortet nicht.")
    monkeypatch.setattr(photo_note, "read", broken)
    assert finish(relay) == {"ok": False, "error": "Der PC antwortet nicht."}


def test_photo_lost_or_area_off(relay):
    relay["pic"] = None
    assert "nicht bei mir angekommen" in finish(relay)["error"]


def test_photo_with_chat_switched_off(relay):
    assert finish(relay, chat=False) == {"ok": False, "error": "Bereich aus"} and not relay["read"]
