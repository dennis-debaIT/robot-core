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
from datetime import datetime, timedelta, timezone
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


def _counter_today(ha: Any, entity_id: str, midnight: datetime, now: datetime, current: float) -> float | None:
    """Zuwachs eines Gesamtzählers seit Mitternacht."""
    start = None
    for window in (timedelta(minutes=15), now - midnight):
        rows = ha.get_history(entity_id, midnight, min(now, midnight + window), chunk_hours=24) or []
        for r in rows:
            v = _f(r.get("state"))
            if v is not None:
                start = v
                break
        if start is not None:
            break
    if start is None:
        return None
    return round(current - start, 2) if current >= start else round(current, 2)


def _integrate_signed(ha: Any, entity_id: str, midnight: datetime, now: datetime) -> tuple[float, float]:
    """Leistungssensor (W, kW) über heute integrieren → (negativ_kwh, positiv_kwh)."""
    unit = str(((ha.get_state(entity_id) or {}).get("attributes") or {}).get("unit_of_measurement") or "W")
    scale = 1000.0 if unit.lower() == "kw" else 1.0
    pts = []
    for r in ha.get_history(entity_id, midnight, now, chunk_hours=24) or []:
        v = _f(r.get("state"))
        ts = r.get("last_changed") or r.get("last_updated")
        if v is None or not ts:
            continue
        try:
            pts.append((datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp(), v * scale))
        except ValueError:
            continue
    pts.sort()
    neg = pos = 0.0
    for (t0, w), (t1, _) in zip(pts, pts[1:]):
        dt = t1 - t0
        if 0 < dt <= 1800:
            kwh = abs(w) * dt / 3_600_000
            if w < 0:
                neg += kwh
            else:
                pos += kwh
    return round(neg, 2), round(pos, 2)


def today_energy(config: dict[str, Any], ha: Any = None, now: datetime | None = None,
                 use_cache: bool = True) -> dict[str, Any] | None:
    """{house_kwh, pv_kwh, import_kwh, export_kwh, battery_charge_kwh,
    battery_discharge_kwh, estimated} oder None, wenn nichts Belastbares da ist."""
    pv_cfg = config.get("pv") or {}
    if not pv_cfg.get("enabled"):
        return None
    sensors = pv_cfg.get("sensors") or {}
    now = now or datetime.now(timezone.utc)
    day = now.astimezone(_TZ).strftime("%Y-%m-%d") + repr(sorted(sensors.items()))
    if use_cache and _cache["day"] == day and time.monotonic() - _cache["at"] < _CACHE_S:
        return _cache["value"]
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService().provider
    midnight = now.astimezone(_TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    states = ha._get("/states") or []
    by_id = {s.get("entity_id"): s for s in states if isinstance(s, dict)}
    result: dict[str, Any] = {"estimated": False}

    # Fester Tagesverbrauch-Sensor hat Vorrang
    own = _kwh(by_id.get(sensors.get("daily_consumption") or ""))
    if own is not None:
        result["house_kwh"] = round(own, 2)

    pv = _kwh(by_id.get(sensors.get("daily") or ""))
    if pv is None and sensors.get("power"):
        pv = _integrate_signed(ha, sensors["power"], midnight, now)[1]
        result["estimated"] = True
    result["pv_kwh"] = pv

    counters = find_counters(states, sensors)
    imp = exp = None
    for key in ("import", "export"):
        eid = counters.get(key)
        cur = _kwh(by_id.get(eid)) if eid else None
        if cur is not None:
            val = _counter_today(ha, eid, midnight, now, cur)
            if key == "import":
                imp = val
            else:
                exp = val
    if (imp is None or exp is None) and sensors.get("grid"):
        neg, pos = _integrate_signed(ha, sensors["grid"], midnight, now)   # negativ = Bezug
        imp = neg if imp is None else imp
        exp = pos if exp is None else exp
        result["estimated"] = True
    result["import_kwh"], result["export_kwh"] = imp, exp

    charge = _kwh(by_id.get(counters.get("battery_charge", "")))
    discharge = _kwh(by_id.get(counters.get("battery_discharge", "")))
    if (charge is None or discharge is None) and sensors.get("battery_power"):
        neg, pos = _integrate_signed(ha, sensors["battery_power"], midnight, now)   # positiv = laden
        charge = pos if charge is None else charge
        discharge = neg if discharge is None else discharge
        result["estimated"] = True
    result["battery_charge_kwh"], result["battery_discharge_kwh"] = charge, discharge

    if "house_kwh" not in result and imp is not None:
        house = (pv or 0.0) + imp - (exp or 0.0) - ((charge or 0.0) - (discharge or 0.0))
        result["house_kwh"] = round(max(0.0, house), 2)
    value = result if result.get("house_kwh") is not None else None
    _cache.update(at=time.monotonic(), day=day, value=value)
    return value


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def consumption_reply(e: dict[str, Any]) -> str:
    """Gesprochene Antwort auf "Wie viel Strom habe ich heute verbraucht?"."""
    house = e["house_kwh"]
    text = f"Heute habt ihr bisher etwa {_n(house)} Kilowattstunden Strom verbraucht."
    imp = e.get("import_kwh")
    if imp is not None and house > 0:
        own = max(0.0, house - imp)
        if own >= 0.05:
            text += f" Davon kamen {_n(imp)} aus dem Netz und {_n(own)} von der PV-Anlage und dem Akku."
        else:
            text += " Alles davon kam aus dem Netz."
    exp = e.get("export_kwh")
    if exp and exp >= 0.05:
        text += f" Eingespeist hast du {_n(exp)} Kilowattstunden."
    return text
