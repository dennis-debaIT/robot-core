"""Stromcheck: Hochrechnung nach Jahreszeit, Abschlag, Dauerverbrauch, Ausreißer, Sprache und Sperre ohne Lizenz."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.plus import power_check as P

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 26, 15, tzinfo=TZ)
TODAY = NOW.date()


def _cfg(advance=0, start="", price=30.0, feed=8.0):
    return {"energy": {"enabled": True, "tariffs": {"grid_price_ct": price, "feed_in_ct": feed, "base_price_eur_year": 146, "extra_fees_eur_year": 0, "advance_eur_month": advance, "billing_start": start},
                       "sensors": [{"entity_id": "sensor.netz", "role": "grid"}]}}


def _daily(first, kwh):
    return {d.isoformat(): (kwh(d) if callable(kwh) else kwh) for d in P._span(first, TODAY)}


@pytest.fixture
def house(monkeypatch, temp_db):
    from app.modules.plus import forecast
    from app.modules.pv import past
    from app.services import equipment, situation_service
    box = {"cfg": _cfg(), "data": {"imp": _daily(date(2026, 1, 1), 10.0), "exp": {}, "pv": {}, "batt": {}}, "night": 200.0, "extra": {}}

    def history(cfg):
        grid, t = {}, NOW.replace(hour=0) - timedelta(days=30)
        while t < NOW:
            w = box["night"] if t.hour < 5 else 500.0
            if t.hour == 19:
                w = 1500.0 + box["extra"].get(t.date(), 0) * 1000
            grid[t.astimezone(timezone.utc)] = -w / 1000
            t += timedelta(hours=1)
        return {"pv": {}, "grid": grid, "batt": {}}
    monkeypatch.setattr(forecast, "history", history)
    monkeypatch.setattr(past, "load", lambda cfg, a, b: box["data"])
    monkeypatch.setattr(equipment, "config", lambda: box["cfg"])
    monkeypatch.setattr(situation_service, "now_local", lambda: NOW)
    P._cache.update(at=-1e9, key=None)
    yield box
    P._cache.update(at=-1e9, key=None)


def test_year_and_advance(house):
    y = P.report()["year"]                      # 3.650 kWh × 0,30 + 146 € Grundpreis
    assert y["kwh"] == pytest.approx(3650, abs=30) and y["cost"] == pytest.approx(1241, abs=12) and y["measured"] == 98 and "Trag deinen Abschlag" in y["text"]
    house["cfg"] = _cfg(advance=130)
    y = P.report()["year"]
    assert y["balance"] == pytest.approx(319, abs=12) and "zurück" in y["text"] and y["level"] == "good"
    house["cfg"] = _cfg(advance=60)
    y = P.report()["year"]
    assert y["balance"] == pytest.approx(-521, abs=12) and "nachzahlen" in y["text"] and "Passend wären" in y["text"] and y["level"] == "bad"
    house["cfg"] = _cfg(advance=103)
    assert "ungefähr" in P.report()["year"]["text"]


def test_winter_is_not_the_whole_year(house):
    """Mit großer Solaranlage: 30 Wintertage mit 25 kWh sind kein Jahr mit 9.000 kWh."""
    first = date(2026, 11, 27)
    house["data"] = {"imp": _daily(first, 25.0), "exp": _daily(first, 0.2), "pv": _daily(first, 40.0), "batt": {}}
    y = P.report()["year"]
    assert 3300 < y["kwh"] < 4700 and y["high"] - y["low"] > y["cost"] * 0.4
    house["data"] = {"imp": _daily(first, 25.0), "exp": {}, "pv": {}, "batt": {}}
    P._cache.update(key=None)
    assert P.report()["year"]["kwh"] > 7500


def test_same_month_of_last_year_wins():
    values = {d.isoformat(): 4.0 for d in P._span(date(2026, 1, 1), date(2026, 1, 31))} | {d.isoformat(): 10.0 for d in P._span(date(2026, 11, 1), date(2026, 12, 25))}
    assert P.project(values, P._span(date(2027, 1, 1), date(2027, 1, 31)), P.PLAIN) == (124.0, 0)


@pytest.mark.parametrize("start,want", [("", (date(2026, 1, 1), date(2026, 12, 31))), ("01.03.", (date(2026, 3, 1), date(2027, 2, 28))), ("27.12.", (date(2025, 12, 27), date(2026, 12, 26))), ("Quatsch", (date(2026, 1, 1), date(2026, 12, 31)))])
def test_billing_year(start, want):
    assert P.billing_year(start, TODAY) == want


def test_month_end(house):
    m = P.report()["month"]
    assert m["kwh"] == pytest.approx(310, abs=2) and m["cost"] == pytest.approx(105.4, abs=1) and m["before"] == pytest.approx(102, abs=1) and m["before_name"] == "November"


def test_baseload_and_change(house):
    b = P.report()["base"]
    assert b["watt"] == 200 and b["level"] == "normal" and b["cost_year"] == pytest.approx(526, abs=2) and b["change"] is None
    hours = {datetime(2026, 12, d, h, tzinfo=TZ): (0.30 if d >= 20 else 0.20) for d in range(1, 26) for h in range(6)}
    assert P.baseload(hours, 30)["change"]["watt"] == 100 and P.baseload(dict(list(hours.items())[:12]), 30) is None


def test_profile_and_unusual_day(house):
    house["extra"] = {date(2026, 12, 20): 15}
    r = P.report()
    assert r["profile"]["top"] == 19 and sum(b["share"] for b in r["profile"]["blocks"]) in (99, 100, 101)
    assert len(r["unusual"]) == 1 and r["unusual"][0]["text"].startswith("Sonntag, 20. Dezember: 26 statt üblich 12 kWh") and "4,50 € mehr" in r["unusual"][0]["text"]
    assert "Das Auto hat" in P.outliers({datetime(2026, 12, d, h, tzinfo=TZ): (2.0 if d == 20 else 0.5) for d in range(1, 26) for h in range(24)}, 30, {"2026-12-20": 30.0})[0]["text"]


def test_too_little_data_and_no_price(house):
    house["data"] = {"imp": _daily(date(2026, 12, 15), 10.0), "exp": {}, "pv": {}, "batt": {}}
    r = P.report()
    assert r["year"] is None and "21 Tage" in r["learning"] and P.handle("Reicht mein Abschlag?")[0] == r["learning"]
    house["data"], house["cfg"] = {"imp": _daily(date(2026, 1, 1), 10.0), "exp": {}, "pv": {}, "batt": {}}, _cfg(price=0, feed=0)
    P._cache.update(key=None)
    assert "fehlt der Strompreis" in P.handle("Reicht mein Abschlag?")[0] and "Kilowattstunden aus dem Netz" in P.handle("Was wird der Strom diesen Monat voraussichtlich kosten?")[0]
    house["cfg"] = {}
    assert "Stromzähler" in P.report()["missing"] and "nicht eingerichtet" in P.handle("Wie hoch ist unsere Grundlast?")[0]


@pytest.mark.parametrize("text,what", [("Reicht mein Abschlag?", "year"), ("Muss ich beim Strom nachzahlen?", "year"), ("Wie hoch ist unsere Grundlast?", "base"), ("Wie viel Strom brauchen wir nachts?", "base"), ("Mach einen Stromcheck", "check"),
                                       ("Was wird der Strom dieses Jahr voraussichtlich kosten?", "ahead"), ("Wann verbrauchen wir am meisten Strom?", "when"), ("Gab es einen Tag mit auffällig viel Strom?", "odd"),
                                       ("Was hat der Strom gestern gekostet?", None), ("Wie viel Strom verbrauchen wir gerade?", None), ("Erinnere mich an den Abschlag", None), ("Reicht der Speicher über die Nacht?", None), ("Wie viel hat das Auto nachts geladen?", None)])
def test_questions(text, what):
    assert P.wanted(text) == what


def test_only_plus(house, free_tier):
    from fastapi.testclient import TestClient
    from app.main import app
    assert set(P.report()) == {"licensed", "message"} and TestClient(app).get("/plus/power").status_code == 403
    for q in ("Reicht mein Abschlag?", "Wie hoch ist unsere Grundlast?", "Mach einen Stromcheck"):
        said, view = P.handle(q)
        assert "Erika Plus" in said and not view and not any(c.isdigit() for c in said)


def _sun(silent_from=None, first=date(2026, 5, 20)):
    return {d.isoformat(): 0.0 if silent_from and d >= silent_from else round(1.5 * P.SUN[d.month - 1] * (0.4 if d.day % 3 else 1.3), 2) for d in P._span(first, TODAY)}


def test_app_view_only_plus(house, free_tier):
    from app.services import app_info
    assert set(app_info.view("power_check", "Alex", {}, cloud=True)) == {"licensed", "message"}


def test_silent_solar_plant():
    assert P.solar_fault(_sun(), TODAY) is None
    big = {d: v * 10 for d, v in _sun(date(2026, 10, 4)).items()}
    hit = P.solar_fault(big, TODAY)
    assert hit["since"] in ("2026-10-03", "2026-10-01") and "Wechselrichter" in hit["text"] and "Oktober" in hit["text"]
    # kleine Balkonanlage mit schlechter Lage: im Winter ist nichts normal, im Juni nicht
    assert P.solar_fault(_sun(date(2026, 10, 4)), TODAY) is None
    assert P.solar_fault({d: v for d, v in _sun(date(2026, 8, 1)).items() if d < "2026-08-20"}, date(2026, 8, 20))
    # im Vorjahr lief sie im Dezember
    year = {d.isoformat(): 0.6 for d in P._span(date(2025, 12, 1), date(2025, 12, 31))}
    assert P.solar_fault(_sun(date(2026, 10, 4)) | year, TODAY)
    assert P.solar_fault(_sun(date(2026, 12, 20)), TODAY) is None and P.solar_fault({"2026-12-01": 1.0}, TODAY) is None


def test_solar_warning_comes_once(house, monkeypatch):
    from app.services import equipment
    from app.services.notification_service import NotificationService as N
    sent = []
    monkeypatch.setattr(N, "create_manual_notification", lambda self, text, **k: sent.append(k["title"]))
    monkeypatch.setattr(equipment, "solar", lambda cfg: True)
    house["data"]["pv"] = {d: v * 10 for d, v in _sun(date(2026, 10, 4)).items()}
    assert P.watch_solar({}, NOW) and not P.watch_solar({}, NOW) and not P.watch_solar({}, NOW + timedelta(days=1)) and P.watch_solar({}, NOW + timedelta(days=31))
    assert sent == ["☀️ Solaranlage prüfen"] * 2 and not P.watch_solar({}, NOW.replace(hour=3))


def test_settings_are_checked():
    from app.modules.energy import normalize_config
    t = normalize_config({"tariffs": {"advance_eur_month": "120", "billing_start": "1.3."}})["tariffs"]
    assert t["advance_eur_month"] == 120.0 and t["billing_start"] == "01.03." and normalize_config({"tariffs": {"billing_start": "40.99"}})["tariffs"]["billing_start"] == ""


def test_feed_in_payment_does_not_lower_the_bill(house):
    """Die Vergütung kommt vom Netzbetreiber, nicht vom Stromanbieter (27.12.2026)."""
    house["cfg"] = _cfg(advance=60)
    plain = P.report()
    house["data"] = {**house["data"], "exp": _daily(date(2026, 1, 1), 12.0)}
    P._cache.update(at=-1e9, key=None)
    r = P.report()
    assert r["year"]["balance"] == plain["year"]["balance"] and r["month"] == plain["month"] and r["year"]["credit"] > 100
    assert "Einspeisevergütung vom Netzbetreiber" in r["year"]["text"] and "Einspeise" not in plain["year"]["text"]


def test_separate_rent_is_not_part_of_the_bill(house):
    """PV-Miete steht bei den festen Gebühren, wird aber getrennt bezahlt: keine Nachzahlung dafür."""
    house["cfg"] = _cfg(advance=104)
    plain = P.report()
    house["cfg"] = _cfg(advance=104)
    house["cfg"]["energy"]["tariffs"].update(extra_fees_eur_year=2252.4, separate_eur_month=187.7)
    P._cache.update(at=-1e9, key=None)
    r = P.report()
    assert r["year"]["balance"] == plain["year"]["balance"] and r["year"]["cost"] == plain["year"]["cost"] and r["month"]["cost"] == plain["month"]["cost"]
    assert "187,70 € im Monat, die du getrennt zahlst" in r["year"]["text"] and "getrennt" not in plain["year"]["text"]
    house["cfg"]["energy"]["tariffs"].update(separate_eur_month=0)
    P._cache.update(at=-1e9, key=None)
    assert P.report()["year"]["balance"] < plain["year"]["balance"] - 2000
