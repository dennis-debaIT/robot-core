"""Strombilanz von heute (seit Mitternacht): PV, Netzbezug, Einspeisung,
Hausakku und daraus der Hausverbrauch in kWh.

Bevorzugt Zählerstände (überstehen Ausfälle der Integration, z.B. Huawei am
20.12. von 12:16 bis 15:59 Uhr), sonst Integration der Leistungssensoren.
Die Zähler am Netzzähler/Akku werden über das Namenspräfix der
konfigurierten Leistungssensoren gefunden ("sensor.stromzahler_wirkleistung"
→ "sensor.stromzahler_verbrauch" / "…_exportierte_energie").

Hausverbrauch = PV + Netzbezug − Einspeisung − (Akku laden − Akku entladen),
wie die Live-Rechnung in pv_service. Bewusst ohne stats.py (fehlt im
Community-Build).
"""
from __future__ import annotations

import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    _TZ = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
except ZoneInfoNotFoundError:
    _TZ = ZoneInfo("UTC")

_CACHE_S = 300
_cache: dict[str, Any] = {"at": 0.0, "day": "", "value": None}

_EXPORT = re.compile(r"export|einspeis|feed|zur[uü]ck|returned|abgegeben|ausgespeist", re.I)
_IMPORT = re.compile(r"import|verbrauch|bezug|bezogen|consum|delivered|eingekauft", re.I)
_CHARGE = re.compile(r"tagesladung|day_charge|daily_charge|charge_today|heute_geladen", re.I)
_DISCHARGE = re.compile(r"tagesentladung|day_discharge|daily_discharge|discharge_today|heute_entladen", re.I)
_BAD = ("unavailable", "unknown", "", None)


def _f(v: Any) -> float | None:
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def _kwh(state: dict | None) -> float | None:
    if not state or state.get("state") in _BAD:
        return None
    v = _f(state.get("state"))
    if v is None:
        return None
    unit = str((state.get("attributes") or {}).get("unit_of_measurement") or "kWh")
    return v / 1000 if unit == "Wh" else v * 1000 if unit == "MWh" else v


def _prefix(entity_id: str) -> str:
    obj = (entity_id or "").split(".", 1)[-1]
    return f"sensor.{obj.split('_', 1)[0]}_" if "_" in obj else ""


def _energy_counters(states: list[dict], prefix: str) -> list[dict]:
    out = []
    for s in states:
        eid = str(s.get("entity_id", ""))
        a = s.get("attributes") or {}
        if not prefix or not eid.startswith(prefix):
            continue
        if a.get("device_class") == "energy" or a.get("unit_of_measurement") in ("kWh", "Wh", "MWh"):
            out.append(s)
    return out


def find_counters(states: list[dict], sensors: dict[str, str]) -> dict[str, str]:
    """Zähler für Netzbezug/Einspeisung (Gesamtzähler) und Akku heute geladen/entladen."""
    found: dict[str, str] = {}
    for s in _energy_counters(states, _prefix(sensors.get("grid", ""))):
        if str((s.get("attributes") or {}).get("state_class")) != "total_increasing":
            continue
        name = f"{s['entity_id']} {(s.get('attributes') or {}).get('friendly_name', '')}"
        if _EXPORT.search(name):
            found.setdefault("export", s["entity_id"])
        elif _IMPORT.search(name):
            found.setdefault("import", s["entity_id"])
    for s in _energy_counters(states, _prefix(sensors.get("battery_power", ""))):
        if _DISCHARGE.search(s["entity_id"]):
            found.setdefault("battery_discharge", s["entity_id"])
        elif _CHARGE.search(s["entity_id"]):
            found.setdefault("battery_charge", s["entity_id"])
    return found


def _first_numeric(rows: list[dict]) -> float | None:
    for r in rows or []:
        v = _f(r.get("state"))
        if v is not None:
            return v
    return None


def _counter_delta(ha: Any, entity_id: str, start: datetime, end: datetime, now: datetime,
                   current: float | None) -> float | None:
    """Zuwachs eines Gesamtzählers zwischen start und end (end ≥ now → aktueller Stand)."""
    first = _first_numeric(ha.get_history(entity_id, start, min(now, start + timedelta(minutes=15)), chunk_hours=24))
    rows = None
    from app.services import power_history
    if first is None:
        first = power_history.level_at(ha, entity_id, start, now)
    if first is None:
        rows = ha.get_history(entity_id, start, min(now, end), chunk_hours=24) or []
        first = _first_numeric(rows)
    if first is None:
        return None
    if end >= now:
        last = current
    else:
        last = _first_numeric(ha.get_history(entity_id, end, min(now, end + timedelta(minutes=15)), chunk_hours=24))
        if last is None:
            last = power_history.level_at(ha, entity_id, end, now)
        if last is None:
            rows = rows if rows is not None else (ha.get_history(entity_id, start, end, chunk_hours=24) or [])
            nums = [v for v in (_f(r.get("state")) for r in rows) if v is not None]
            last = nums[-1] if nums else None
    if last is None:
        return None
    return round(last - first, 2) if last >= first else round(last, 2)


def _daily_max(ha: Any, entity_id: str, start: datetime, end: datetime, now: datetime,
               current: float | None) -> float | None:
    """Tageszähler: was seit Mitternacht dazukam.

    Viele springen erst zurück, wenn der Wechselrichter morgens aufwacht. Um 0 Uhr steht dort noch der Wert von gestern; der Höchststand
    des Tages war dann der falsche Tag (8,0 statt 1,6 kWh, 26.12.2026)."""
    today = end >= now >= start
    rows = ha.get_history(entity_id, start, min(end, now), chunk_hours=24) or []
    nums = [v for v in (_f(r.get("state")) for r in rows) if v is not None]
    if today and current is not None:
        nums.append(current)
    if not nums:
        return None
    if len(nums) == 1:
        # nur ein Wert: ohne Verlauf ist es der laufende Stand, sonst hat sich an dem Tag nichts bewegt
        return round(nums[0], 2) if not rows else 0.0
    runs: list[list[float]] = [[nums[0]]]
    for v in nums[1:]:
        if v < runs[-1][-1]:
            runs.append([v])                    # zurückgesprungen
        else:
            runs[-1].append(v)
    # Beginnt die Aufzeichnung erst im Lauf des Tages, zählt ihr erster Stand mit; um Mitternacht ist es der Rest von gestern
    began = power_at(rows[0]) if rows else None
    leftover = 0.0 if began and (began - start).total_seconds() > 300 else runs[0][0]
    return round(max([runs[0][-1] - leftover, *(r[-1] for r in runs[1:])]), 2)


def power_at(row: dict[str, Any]) -> datetime | None:
    from app.services import power_history
    return power_history.at(row.get("last_changed") or row.get("last_updated"))


def _integrate_signed(ha: Any, entity_id: str, start: datetime, end: datetime) -> tuple[float, float]:
    """Leistungssensor (W, kW) integrieren → (negativ_kwh, positiv_kwh)."""
    unit = str(((ha.get_state(entity_id) or {}).get("attributes") or {}).get("unit_of_measurement") or "W")
    from app.services import power_history
    scale = power_history.scale(unit)
    neg = pos = 0.0
    for _day, seconds, w in power_history.segments(ha.get_history(entity_id, start, end, chunk_hours=24), end):
        if not power_history.plausible(w * scale):
            continue
        kwh = abs(w) * scale * seconds / 3_600_000
        if w < 0:
            neg += kwh
        else:
            pos += kwh
    return round(neg, 2), round(pos, 2)


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=_TZ)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def counts_after_battery(ha: Any, power_id: str, pv: float | None, net: float, start: datetime, end: datetime) -> bool:
    """Misst der Ertragszähler hinter dem Hausakku? Manche Hybrid-Wechselrichter zählen Sonnenstrom erst, wenn er den Akku wieder verlässt.
    Dann fehlt beim Tagesertrag genau das, was netto in den Akku ging (28.12.2026: 5,5 gezählt, 11,5 vom Dach, 6,0 im Akku), und der
    Hausverbrauch kam um denselben Betrag zu klein heraus, weil der Akku ein zweites Mal abgezogen wurde."""
    if pv is None or not power_id or abs(net) < 0.5:
        return False
    return abs(_integrate_signed(ha, power_id, start, end)[1] - pv - net) <= max(0.3, 0.35 * abs(net))


def energy_for_day(config: dict[str, Any], day: date, ha: Any = None, now: datetime | None = None,
                   states: list[dict] | None = None, pv_only: bool = False) -> dict[str, Any] | None:
    """Strombilanz eines Kalendertags (lokal). Heute: bis jetzt. ``pv_only``: auch ohne Stromzähler,
    dann fehlt ``house_kwh``."""
    from app.services.equipment import energy_config
    config = energy_config(config) or {}
    pv_cfg = config.get("pv") or {}
    if not pv_cfg.get("enabled"):
        return None
    sensors = pv_cfg.get("sensors") or {}
    now = now or datetime.now(timezone.utc)
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService().provider
    start, end = day_bounds(day)
    if start >= now:
        return None
    is_today = end > now
    if states is None:
        states = ha._get("/states") or []
    by_id = {s.get("entity_id"): s for s in states if isinstance(s, dict)}
    result: dict[str, Any] = {"day": day.isoformat(), "partial_day": is_today, "estimated": False}

    own_id = sensors.get("daily_consumption") or ""
    if own_id:
        own = _daily_max(ha, own_id, start, end, now, _kwh(by_id.get(own_id)))
        if own is not None:
            result["house_kwh"] = round(own, 2)

    daily_id = sensors.get("daily") or ""
    pv = _daily_max(ha, daily_id, start, end, now, _kwh(by_id.get(daily_id))) if daily_id else None
    if daily_id:
        from app.services import power_history
        if (eid := power_history.solar_counter(config)) and (total := _counter_delta(ha, eid, start, end, now, _kwh(by_id.get(eid)))) is not None:
            pv = total
    counted = pv is not None
    if pv is None and sensors.get("power"):
        pv = _integrate_signed(ha, sensors["power"], start, min(end, now))[1]
        result["estimated"] = True
    result["pv_kwh"] = pv

    counters = find_counters(states, sensors)
    vals: dict[str, float | None] = {"import": None, "export": None}
    for key in vals:
        eid = counters.get(key)
        if eid:
            vals[key] = _counter_delta(ha, eid, start, end, now, _kwh(by_id.get(eid)))
    from app.services import power_history
    for key, export in (("import", False), ("export", True)):            # im Admin eingestellter Zählerstand hat Vorrang
        if eid := power_history.counter(config, export):
            own_count = _counter_delta(ha, eid, start, end, now, _kwh(by_id.get(eid)))
            vals[key] = own_count if own_count is not None else vals[key]
    imp, exp = vals["import"], vals["export"]
    if (imp is None or exp is None) and sensors.get("grid"):
        neg, pos = _integrate_signed(ha, sensors["grid"], start, min(end, now))   # negativ = Bezug
        if pv_cfg.get("only_meter"):            # ohne Solaranlage gibt es nur Bezug, egal wie der Zähler zählt
            neg, pos = neg + pos, 0.0
        imp = neg if imp is None else imp
        exp = pos if exp is None else exp
        result["estimated"] = True
    result["import_kwh"], result["export_kwh"] = imp, exp

    cid, did = counters.get("battery_charge"), counters.get("battery_discharge")
    charge = _daily_max(ha, cid, start, end, now, _kwh(by_id.get(cid))) if cid else None
    discharge = _daily_max(ha, did, start, end, now, _kwh(by_id.get(did))) if did else None
    if (charge is None or discharge is None) and sensors.get("battery_power"):
        neg, pos = _integrate_signed(ha, sensors["battery_power"], start, min(end, now))   # positiv = laden
        charge = pos if charge is None else charge
        discharge = neg if discharge is None else discharge
        result["estimated"] = True
    result["battery_charge_kwh"], result["battery_discharge_kwh"] = charge, discharge

    if "house_kwh" not in result and imp is not None:
        net = (charge or 0.0) - (discharge or 0.0)
        if counted and counts_after_battery(ha, sensors.get("power") or "", pv, net, start, min(end, now)):
            result["pv_after_battery"], net = True, 0.0
        house = (pv or 0.0) + imp - (exp or 0.0) - net
        result["house_kwh"] = round(max(0.0, house), 2)
    if result.get("house_kwh") is None and not (pv_only and pv is not None):
        return None
    return result


def today_energy(config: dict[str, Any], ha: Any = None, now: datetime | None = None,
                 use_cache: bool = True) -> dict[str, Any] | None:
    """{house_kwh, pv_kwh, import_kwh, export_kwh, battery_charge_kwh,
    battery_discharge_kwh, estimated} für heute oder None (5 Min. Cache)."""
    from app.services.equipment import energy_config
    config = energy_config(config) or {}
    if not (config.get("pv") or {}).get("enabled"):
        return None
    sensors = (config.get("pv") or {}).get("sensors") or {}
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(_TZ).date()
    key = today.isoformat() + repr(sorted(sensors.items()))
    if use_cache and _cache["day"] == key and time.monotonic() - _cache["at"] < _CACHE_S:
        return _cache["value"]
    value = energy_for_day(config, today, ha, now)
    _cache.update(at=time.monotonic(), day=key, value=value)
    return value


_WD = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def consumption_reply(e: dict[str, Any], when: str = "Heute") -> str:
    """Gesprochene Antwort auf "Wie viel Strom habe ich heute/gestern verbraucht?"."""
    house = e["house_kwh"]
    so_far = " bisher" if e.get("partial_day", when == "Heute") else ""
    text = f"{when} habt ihr{so_far} etwa {_n(house)} Kilowattstunden Strom verbraucht."
    from app.services import premium
    if not so_far and not premium.has("pv_stats"):
        return text                     # der Anteil der Solaranlage an vergangenen Tagen gehört zu Plus
    imp = e.get("import_kwh")
    if imp is not None and house > 0 and e.get("pv_kwh") is not None:
        own = max(0.0, house - imp)
        if own >= 0.05:
            text += f" Davon kamen {_n(imp)} aus dem Netz und {_n(own)} von der PV-Anlage{' und dem Akku' if e.get('battery_discharge_kwh') is not None else ''}."
        else:
            text += " Alles davon kam aus dem Netz."
    exp = e.get("export_kwh")
    if exp and exp >= 0.05:
        text += f" Eingespeist {'hast du' if so_far or when == 'Heute' else 'wurden'} {_n(exp)} Kilowattstunden."
    return text


def _usage_only(config: dict[str, Any], first: date, last: date, ha: Any, now: datetime, states: list[dict]) -> str:
    """Vergangene Tage ohne Plus: nur der Hausverbrauch, nichts über die Solaranlage."""
    rows, total, day = [], 0.0, first
    while day <= last:
        used = float((energy_for_day(config, day, ha, now, states) or {}).get("house_kwh") or 0)
        rows.append(f"{_WD[day.weekday()]} {day:%d.%m.%Y}: Verbrauch {_n(used)} kWh" if used else f"{day:%d.%m.%Y}: keine Daten")
        total, day = total + used, day + timedelta(days=1)
    if not total:
        return "Für diesen Zeitraum gibt es keine Aufzeichnungen."
    return "\n".join(rows + [f"Summe: Verbrauch {_n(total)} kWh"])


def energy_summary(config: dict[str, Any], first: date, last: date, ha: Any = None,
                   now: datetime | None = None) -> str:
    """Für das Werkzeug: Bilanz je Tag und Summe (höchstens 31 Tage)."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(_TZ).date()
    last = min(last, today)
    if first > last:
        return "Keine Daten: der Zeitraum liegt in der Zukunft."
    if (last - first).days > 30:
        first = last - timedelta(days=30)
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService().provider
    states = ha._get("/states") or []
    from app.services.equipment import energy_config
    solar = not ((energy_config(config) or {}).get("pv") or {}).get("only_meter")
    from app.services import premium
    if solar and first < today and not premium.has("pv_stats"):
        return _usage_only(config, first, last, ha, now, states)
    rows, total = [], {"house_kwh": 0.0, "pv_kwh": 0.0, "import_kwh": 0.0, "export_kwh": 0.0}
    day, no_meter = first, False
    while day <= last:
        e = energy_for_day(config, day, ha, now, states, pv_only=True)
        # Vor der Einrichtung liefert Home Assistant lauter Nullen: das sind fehlende Daten, kein Verbrauch von 0
        if e and e.get("house_kwh") is None and e.get("pv_kwh"):
            no_meter = True
            rows.append(f"{_WD[day.weekday()]} {day:%d.%m.%Y}{' (bis jetzt)' if e.get('partial_day') else ''}: PV {_n(e['pv_kwh'])} kWh")
            total["pv_kwh"] += float(e["pv_kwh"])
        elif e and not solar and e.get("house_kwh"):
            rows.append(f"{_WD[day.weekday()]} {day:%d.%m.%Y}{' (bis jetzt)' if e.get('partial_day') else ''}: Verbrauch {_n(e['house_kwh'])} kWh")
            total["house_kwh"] += float(e["house_kwh"])
        elif e and any(float(e.get(k) or 0) for k in total):
            rows.append(f"{_WD[day.weekday()]} {day:%d.%m.%Y}{' (bis jetzt)' if e.get('partial_day') else ''}: "
                        f"Verbrauch {_n(e['house_kwh'])} kWh, PV {_n(e.get('pv_kwh') or 0)} kWh, "
                        f"Netzbezug {_n(e.get('import_kwh') or 0)} kWh, Einspeisung {_n(e.get('export_kwh') or 0)} kWh"
                        + (" (teils geschätzt)" if e.get("estimated") else ""))
            for k in total:
                total[k] += float(e.get(k) or 0)
        else:
            rows.append(f"{day:%d.%m.%Y}: keine Daten")
        day += timedelta(days=1)
    if not any("kWh" in r for r in rows):
        return "Für diesen Zeitraum gibt es keine Aufzeichnungen."
    if no_meter:
        rows.append(f"Summe: PV {_n(total['pv_kwh'])} kWh. Verbrauch unbekannt, es ist kein Stromzähler eingerichtet.")
    elif not solar:
        rows.append(f"Summe: Verbrauch {_n(total['house_kwh'])} kWh")
    elif len(rows) > 1:
        rows.append(f"Summe: Verbrauch {_n(total['house_kwh'])} kWh, PV {_n(total['pv_kwh'])} kWh, "
                    f"Netzbezug {_n(total['import_kwh'])} kWh, Einspeisung {_n(total['export_kwh'])} kWh")
    return "\n".join(rows)
