"""PV-Statistik für die App (Erika Plus): heute je Stunde, sieben Tage, jeder Monat. Alle Zahlen und Texte kommen fertig von hier."""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.modules.pv import past
from app.services import energy_hours, premium
from app.services.period import DAYS, MONTHS

_first: dict[str, tuple[float, str]] = {}
FIRST_KEEP_S = 6 * 3600


def _month_name(month: str) -> str:
    return f"{MONTHS[int(month[5:7]) - 1]} {month[:4]}"


def _shift(month: str, by: int) -> str:
    n = int(month[:4]) * 12 + int(month[5:7]) - 1 + by
    return f"{n // 12}-{n % 12 + 1:02d}"


def _kwh(x: float) -> str:
    return f"{x:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".") + " kWh"


def _euro(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".") + " €"


def _run(make: Any, wait: float = 15) -> Any:
    """Einen asynchronen Abruf aus einem gewöhnlichen Aufruf heraus erledigen (auch wenn schon eine Schleife läuft)."""
    box: list[Any] = []

    def work() -> None:
        try:
            box.append(asyncio.run(make()))
        except Exception:  # noqa: BLE001
            pass
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(wait)
    return box[0] if box else None


def first_month(sensors: dict[str, str], today: date, ha: Any) -> str:
    """Ab wann es Aufzeichnungen gibt. Unbekannt: der laufende Monat, dann gibt es nichts zu blättern."""
    this = f"{today:%Y-%m}"
    ids = [sensors[k] for k in ("daily", "power") if sensors.get(k)]
    key = "|".join(ids)
    hit = _first.get(key)
    if hit and time.monotonic() - hit[0] < FIRST_KEEP_S:
        return min(hit[1], this)
    now = datetime.now(timezone.utc)
    got = _run(lambda: ha.get_pv_statistics(ids, now - timedelta(days=3660), now, "month", ["state", "mean", "max"])) if ids else None
    from app.services import power_history
    found = [f"{t.astimezone(power_history.TZ):%Y-%m}" for rows in (got or {}).values() for r in rows or []
             if (t := power_history.at(r.get("start"))) and any(r.get(k) is not None for k in ("state", "mean", "max"))]
    if not found:
        return this
    _first[key] = (time.monotonic(), min(found))
    return min(*found, this)


def _series(key: str, label: str, values: list[float | None], total: float | None = None) -> dict[str, Any]:
    whole = sum(v or 0 for v in values) if total is None else total
    return {"key": key, "label": label, "values": values, "total": _kwh(whole)}


def _balance(cfg: dict[str, Any], pv_cfg: dict[str, Any], made: float, fed: float, bought: float, charged: float) -> list[dict[str, str]]:
    from app.modules.pv import stats as S
    energy = cfg.get("energy") or {}
    tariffs = energy.get("tariffs") or {}
    out = []
    a = S._calc_autarkie(made, fed, bought)
    if energy.get("show_autarkie", True):
        out.append({"label": "Selbst versorgt", "value": f"{a['autarkie_pct']:.0f} %", "hint": "so viel vom Strom im Haus kam von der eigenen Anlage"})
        if made > 0:
            out.append({"label": "Selbst genutzt", "value": f"{a['self_use_pct']:.0f} %", "hint": "so viel vom Sonnenstrom blieb im Haus"})
    if energy.get("show_pv_savings", True) and (tariffs.get("grid_price_ct") or tariffs.get("feed_in_ct")):
        out.append({"label": "Gespart", "value": _euro(S._calc_savings(made, fed, tariffs, charged)["savings_eur"]), "hint": "weniger Strom gekauft, dazu die Vergütung"})
    return out


def _today(cfg: dict[str, Any], pv_cfg: dict[str, Any], sensors: dict[str, str], ha: Any, now: datetime) -> dict[str, Any]:
    from app.modules.pv.today import today_energy
    from app.services import power_history
    # Erst der Zähler des Wechselrichters: Er liefert auch die Tageswerte von Woche und Monat, sonst passen die Balken nicht zur Summe
    made = next((h for eid in (power_history.solar_counter(cfg) if sensors.get("daily") else "", sensors.get("daily"))
                 if eid and (h := energy_hours.from_counter(ha, eid, now)) is not None), None)
    if made is None:
        made = energy_hours.from_power(ha, sensors["power"], now)[0] if sensors.get("power") else {}
    bought, fed = energy_hours.grid(ha, cfg, sensors.get("grid", ""), now)
    e = today_energy(cfg, ha, now) or {}
    whole = {"pv": e.get("pv_kwh"), "imp": e.get("import_kwh"), "exp": e.get("export_kwh")}
    rows = {"pv": energy_hours.series(made, now), "imp": energy_hours.series(bought, now), "exp": energy_hours.series(fed, now)}
    totals = {k: float(whole[k]) if whole[k] is not None else sum(rows[k]) for k in rows}
    n = len(rows["pv"])
    series = [_series("pv", "Erzeugt", rows["pv"], totals["pv"])]
    kpis: list[dict[str, str]] = []
    if sensors.get("grid"):
        series += [_series("imp", "Aus dem Netz", rows["imp"], totals["imp"]), _series("exp", "Eingespeist", rows["exp"], totals["exp"])]
        kpis = _balance(cfg, pv_cfg, totals["pv"], totals["exp"], totals["imp"], 0.0 if e.get("pv_after_battery") else float(e.get("battery_charge_kwh") or 0))
    net = float(e.get("battery_charge_kwh") or 0) - float(e.get("battery_discharge_kwh") or 0)
    if e.get("pv_after_battery") and net > 0:
        kpis.append({"label": "Im Hausakku", "value": "+" + _kwh(net), "hint": "kommt noch dazu: Der Wechselrichter zählt diesen Strom erst, wenn der Akku ihn abgibt"})
    return {"title": "Heute", "labels": [str(h) for h in range(n)], "names": [f"{h} bis {h + 1} Uhr" for h in range(n)], "series": series, "kpis": kpis, "note": ""}


def _days(cfg: dict[str, Any], pv_cfg: dict[str, Any], sensors: dict[str, str], first: date, last: date, title: str, week: bool) -> dict[str, Any]:
    data = past.load(cfg, first, last) or {}
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    pick = {k: {d.isoformat(): v for d in days if (v := (data.get(k) or {}).get(d.isoformat())) is not None} for k in ("pv", "imp", "exp", "batt")}

    def values(k: str) -> list[float | None]:
        return [round(v, 2) if (v := pick[k].get(d.isoformat())) is not None else None for d in days]
    series = [_series("pv", "Erzeugt", values("pv"))]
    kpis: list[dict[str, str]] = []
    note = "" if data else "Die Werte sind gerade nicht abrufbar. Versuch es gleich noch einmal."
    if sensors.get("grid"):
        series += [_series("imp", "Aus dem Netz", values("imp")), _series("exp", "Eingespeist", values("exp"))]
        # Bilanz nur aus Tagen mit Werten vom Stromzähler. Meldet der Wechselrichter an dunklen Tagen nichts, sind das 0 kWh.
        both = sorted(d for d in {*pick["imp"], *pick["exp"]} if pick["pv"] and d >= min(pick["pv"]))
        if both:
            total = {k: sum(pick[k].get(d, 0.0) for d in both) for k in pick}
            kpis = _balance(cfg, pv_cfg, total["pv"], total["exp"], total["imp"], total["batt"])
            if (date.fromisoformat(both[0]) - date.fromisoformat(min(pick["pv"]))).days > 2:
                note = f"Selbst versorgt und gespart zählen ab dem {date.fromisoformat(both[0]):%d.%m.}, vorher fehlen Werte vom Stromzähler."
    best = max(pick["pv"], key=lambda d: pick["pv"][d], default="")
    if best and pick["pv"][best] > 0:
        d = date.fromisoformat(best)
        kpis.append({"label": "Bester Tag", "value": _kwh(pick["pv"][best]), "hint": f"{DAYS[d.weekday()]}, {d.day}.{d.month}."})
    return {"title": title, "labels": [DAYS[d.weekday()][:2] if week else str(d.day) for d in days],
            "names": [f"{DAYS[d.weekday()]}, {d.day}.{d.month}." for d in days], "series": series, "kpis": kpis, "note": note}


def report(period: str = "today", month: str = "") -> dict[str, Any]:
    from app.modules.plus.month_report import valid
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import power_history
    from app.services.integration_config_service import IntegrationConfigService
    if not premium.has("pv_stats"):
        return {"licensed": False}
    cfg = IntegrationConfigService().get_config()
    pv_cfg = cfg.get("pv") or {}
    sensors = pv_cfg.get("sensors") or {}
    if not pv_cfg.get("enabled") or not (sensors.get("power") or sensors.get("daily")):
        return {"licensed": True, "configured": False}
    now = datetime.now(timezone.utc)
    today = now.astimezone(power_history.TZ).date()
    ha = HomeAssistantProvider()
    out: dict[str, Any]
    if period == "month":
        this = f"{today:%Y-%m}"
        month = valid(month, today) if month else this
        oldest = first_month(sensors, today, ha)
        first = date(int(month[:4]), int(month[5:7]), 1)
        last = min(today, date(int(_shift(month, 1)[:4]), int(_shift(month, 1)[5:7]), 1) - timedelta(days=1))
        out = _days(cfg, pv_cfg, sensors, first, last, _month_name(month), week=False)
        out.update(month=month, before=_shift(month, -1) if month > oldest else "", after=_shift(month, 1) if month < this else "")
    elif period == "7days":
        out = _days(cfg, pv_cfg, sensors, today - timedelta(days=6), today, "Letzte 7 Tage", week=True)
    else:
        period, out = "today", _today(cfg, pv_cfg, sensors, ha, now)
    return {"licensed": True, "configured": True, "period": period, "unit": "kWh", **out}
