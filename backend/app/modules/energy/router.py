"""Stromkosten-Endpunkte — Netzbezug + einzelne Verbrauchssensoren ("Strom").

Verbrauch (kWh) ist in allen Editionen sichtbar. Die Kostenberechnung (€)
wird hier ebenfalls immer mitgeliefert (Local-First: Rohdaten/Endpunkte
bleiben frei) — das Frontend blendet die Kosten-Anzeige für Community aus
(Feature `energy_costs`, siehe feature_service.py).
"""
from __future__ import annotations

import calendar
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.admin_auth import require_admin
from app.search.providers.homeassistant import HomeAssistantProvider
from app.services import energy_hours, power_history, premium
from app.services.integration_config_service import IntegrationConfigService

router = APIRouter()

_DE_WEEKDAYS_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
_DE_MONTHS_SHORT   = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun",
                       "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]

try:
    _LOCAL_TZ = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
except ZoneInfoNotFoundError:
    _LOCAL_TZ = ZoneInfo("UTC")


def _safe_float(v: Any) -> float | None:
    try:
        f = float(v)
        return None if f != f else f  # NaN → None
    except (TypeError, ValueError):
        return None


def _energy_sensors(config: dict) -> list[dict[str, str]]:
    return (config.get("energy") or {}).get("sensors") or []


def _energy_tariffs(config: dict) -> tuple[float, float, float, float]:
    """Liefert (Einspeiseverguetung ct/kWh, Strombezugstarif ct/kWh,
    Grundpreis €/Jahr brutto, weitere feste Gebühren €/Jahr brutto).

    Was getrennt bezahlt wird (PV-Miete), ist schon abgezogen: Es geht nicht an den Stromanbieter und macht sonst jede
    Stromrechnung zu hoch, im Dezember 2026 standen 516 statt 350 Euro da."""
    tariffs = (config.get("energy") or {}).get("tariffs") or {}
    feed_in_ct = _safe_float(tariffs.get("feed_in_ct")) or 0.0
    grid_price_ct = _safe_float(tariffs.get("grid_price_ct")) or 0.0
    base_price_eur_year = _safe_float(tariffs.get("base_price_eur_year")) or 0.0
    extra_fees_eur_year = max(0.0, (_safe_float(tariffs.get("extra_fees_eur_year")) or 0.0) - (_safe_float(tariffs.get("separate_eur_month")) or 0.0) * 12)
    return feed_in_ct, grid_price_ct, base_price_eur_year, extra_fees_eur_year


def _stat_to_local(raw: Any) -> datetime | None:
    """Konvertiert einen Statistik-Zeitstempel (Epoch-ms aus der WS-API oder
    ISO-String) in lokale Zeit via zoneinfo."""
    try:
        if isinstance(raw, (int, float)):
            dt = datetime.fromtimestamp(raw / 1000, tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(_LOCAL_TZ).replace(tzinfo=None)
    except Exception:
        return None


def _watts_scale(ha: "HomeAssistantProvider", entity_id: str) -> float:
    """Ermittelt den Umrechnungsfaktor auf Watt für einen Leistungssensor.

    Die Integrationsformel unten rechnet fest in W → kWh; Sensoren, die
    stattdessen in kW melden (z.B. manche Wallbox-/SDongle-Sensoren, im
    Unterschied zu den bisherigen W-Sensoren wie dem Netzzähler), würden ohne
    diese Normalisierung um Faktor 1000 zu niedrig berechnet. Fällt auf 1.0
    (Watt, bisheriges Verhalten) zurück wenn die Einheit nicht ermittelbar ist."""
    try:
        state = ha.get_state(entity_id)
        unit = ((state or {}).get("attributes") or {}).get("unit_of_measurement", "")
        return power_history.scale(unit)
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="energy_costs", message=f"Einheit des Energiesensors {entity_id} konnte nicht von Home Assistant ermittelt werden, nutze Watt als Fallback: {type(exc).__name__}: {exc}")
        return 1.0


def _integrate_power_daily_from_history(
    entity_id: str,
    start_utc: datetime,
    end_utc: datetime,
    ha: "HomeAssistantProvider",
    signed: bool,
    scale: float = 1.0,
    min_power_w: float = 0.0,
) -> dict[str, dict[str, float]]:
    """Trennt einen Leistungssensor (W) in tägliche Einspeisung und Netzbezug (kWh).

    signed=True: positiv = Einspeisung (Export), negativ = Netzbezug (Import)
    — Huawei-Konvention (Netzbezugs-Sensor). signed=False: alle Werte gelten
    als Verbrauch/Netzbezug, Einspeisung bleibt 0 (Gerätesensor).
    Greift auf die Rohzustands-History zu (1 API-Aufruf pro 24h-Chunk).
    scale normalisiert Sensoren, die nicht in W melden (siehe _watts_scale).
    min_power_w (nur bei Gerätesensoren, signed=False): Werte darunter zählen
    nicht als Verbrauch — trennt z.B. die Standby-Last einer Wallbox
    (durchgehend ein paar hundert Watt) von echtem Laden."""
    states = ha.get_history(entity_id, start_utc, end_utc, chunk_hours=24)

    result: dict[str, dict[str, float]] = {}
    for day, seconds, value in power_history.segments(states, end_utc):
        bucket = result.setdefault(day, {"einspeisung": 0.0, "netzbezug": 0.0})
        if not power_history.plausible(value * scale):
            continue
        kwh = value * scale * seconds / 3_600_000
        if signed:
            bucket["einspeisung" if kwh > 0 else "netzbezug"] += abs(kwh)      # positiv = Einspeisung, negativ = Bezug
        elif kwh > 0 and value * scale >= min_power_w:                          # Standby unterhalb der Schwelle zählt nicht
            bucket["netzbezug"] += kwh
    return {d: {k: round(x, 2) for k, x in v.items()} for d, v in result.items()}


async def _integrate_power_daily_from_stats(
    entity_id: str,
    start_utc: datetime,
    end_utc: datetime,
    ha: "HomeAssistantProvider",
    signed: bool,
    scale: float = 1.0,
    min_power_w: float = 0.0,
) -> dict[str, dict[str, float]]:
    """Wie _integrate_power_daily_from_history, aber aus der HA-Langzeitstatistik
    (stündliche Mittelwerte) — 1 API-Aufruf statt einem pro Tag.

    Liefert {} wenn der Sensor keine Langzeitstatistik führt; dann greift der
    History-Fallback. scale normalisiert Sensoren, die nicht in W melden
    (siehe _watts_scale). min_power_w siehe _integrate_power_daily_from_history."""
    stats = await ha.get_pv_statistics([entity_id], start_utc, end_utc, "hour", ["mean"])
    rows = stats.get(entity_id) or []
    if not rows:
        return {}

    result: dict[str, dict[str, float]] = {}
    for r in rows:
        mean_w = _safe_float(r.get("mean"))
        if mean_w is None:
            continue
        mean_w *= scale
        if not power_history.plausible(mean_w):
            continue
        if not signed and mean_w < 0:
            continue
        if not signed and min_power_w > 0 and mean_w < min_power_w:
            continue
        dt_loc = _stat_to_local(r.get("start"))
        if not dt_loc:
            continue
        bucket = result.setdefault(dt_loc.strftime("%Y-%m-%d"), {"einspeisung": 0.0, "netzbezug": 0.0})
        kwh = mean_w / 1000  # mean_W über 1h → kWh
        if signed:
            if kwh > 0:
                bucket["einspeisung"] += kwh
            else:
                bucket["netzbezug"] -= kwh
        else:
            bucket["netzbezug"] += kwh

    for v in result.values():
        v["einspeisung"] = round(v["einspeisung"], 2)
        v["netzbezug"] = round(v["netzbezug"], 2)
    return result


async def _integrate_power_daily(
    entity_id: str,
    start_utc: datetime,
    end_utc: datetime,
    ha: "HomeAssistantProvider",
    signed: bool,
    min_power_w: float = 0.0,
) -> dict[str, dict[str, float]]:
    """Trennt einen Leistungssensor (W) in tägliche Einspeisung und Netzbezug (kWh).

    Für Zeiträume über ~1 Tag wird die HA-Langzeitstatistik genutzt (1 API-Aufruf
    statt einem pro Tag). Der heutige Tag wird per History nachgeladen, da die
    Statistik die laufende Stunde noch nicht enthält.
    """
    now_loc = datetime.now(_LOCAL_TZ)
    today_start_utc = now_loc.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    scale = _watts_scale(ha, entity_id)

    if (end_utc - start_utc) <= timedelta(hours=36):
        return _integrate_power_daily_from_history(entity_id, start_utc, end_utc, ha, signed, scale, min_power_w)

    result = await _integrate_power_daily_from_stats(entity_id, start_utc, end_utc, ha, signed, scale, min_power_w)
    if not result:
        return _integrate_power_daily_from_history(entity_id, start_utc, end_utc, ha, signed, scale, min_power_w)

    if end_utc > today_start_utc:
        today = _integrate_power_daily_from_history(entity_id, max(start_utc, today_start_utc), end_utc, ha, signed, scale, min_power_w)
        result.update(today)

    return result


async def _with_counters(config: dict, daily: dict[str, dict[str, float]], start_utc: datetime, end_utc: datetime, ha: Any) -> dict[str, dict[str, float]]:
    """Echte Zählerstände ersetzen die aus der Leistung geschätzten Tageswerte. Tage ohne Zählerstand bleiben geschätzt."""
    for export, key in ((False, "netzbezug"), (True, "einspeisung")):
        if entity := power_history.counter(config, export):
            for day, kwh in (await power_history.counter_days(ha, entity, start_utc, end_utc)).items():
                daily.setdefault(day, {"einspeisung": 0.0, "netzbezug": 0.0})[key] = kwh
    return daily


def _fixed_costs(start: datetime, end: datetime, annual_eur: float) -> float:
    """Verteilt einen jährlichen Brutto-Fixbetrag (Grundpreis + weitere Gebühren)
    auf den Zeitraum [start, end] (inklusive, lokale Tage), unter Berücksichtigung
    von Schaltjahren — analog zur Tagesanteil-Berechnung auf Stromrechnungen."""
    if annual_eur <= 0:
        return 0.0
    total = 0.0
    d = start.date()
    end_date = end.date()
    while d <= end_date:
        days_in_year = 366 if calendar.isleap(d.year) else 365
        total += annual_eur / days_in_year
        d += timedelta(days=1)
    return round(total, 2)


def _energy_costs(ein_kwh: float, bez_kwh: float, feed_in_ct: float, grid_price_ct: float, fixed_costs: float = 0.0) -> dict[str, float]:
    """Berechnet Einspeiseerlös, Netzbezugskosten und Saldo (€) aus kWh, Cent/kWh-Tarifen
    und anteiligen Fixkosten (Grundpreis + weitere Gebühren) für den Zeitraum."""
    einspeisung_value = round(ein_kwh * feed_in_ct / 100, 2)
    netzbezug_cost    = round(bez_kwh * grid_price_ct / 100, 2)
    result = {
        "einspeisung_value": einspeisung_value,
        "netzbezug_cost":    netzbezug_cost,
        "saldo":             round(einspeisung_value - netzbezug_cost - fixed_costs, 2),
    }
    if fixed_costs:
        result["fixed_costs"] = fixed_costs
    return result


def _daily_series(daily: dict[str, dict[str, float]], label_fn: Callable[[datetime], str]) -> tuple[list[str], list[float], list[float]]:
    labels, ein_vals, bez_vals = [], [], []
    for date_key in sorted(daily):
        dt = datetime.fromisoformat(date_key)
        labels.append(label_fn(dt))
        ein_vals.append(daily[date_key]["einspeisung"])
        bez_vals.append(daily[date_key]["netzbezug"])
    return labels, ein_vals, bez_vals


def _monthly_series(daily: dict[str, dict[str, float]]) -> tuple[list[str], list[float], list[float]]:
    monthly_ein: dict[int, float] = defaultdict(float)
    monthly_bez: dict[int, float] = defaultdict(float)
    for date_key, v in daily.items():
        m = int(date_key[5:7])
        monthly_ein[m] += v["einspeisung"]
        monthly_bez[m] += v["netzbezug"]
    months = sorted(set(list(monthly_ein) + list(monthly_bez)))
    labels   = [_DE_MONTHS_SHORT[m - 1] for m in months]
    ein_vals = [round(monthly_ein[m], 1) for m in months]
    bez_vals = [round(monthly_bez[m], 1) for m in months]
    return labels, ein_vals, bez_vals


def _vehicle_charged_daily(
    vehicle_id: str, start_utc: datetime, end_utc: datetime, config: dict,
) -> dict[str, dict[str, float]]:
    """Tägliche Ladeenergie eines E-Autos (kWh) aus dem Fahrzeug-Tagesaggregat:
    geladene Akku-Prozentpunkte × Akkukapazität. Das ist die im Akku
    angekommene Energie (ohne Ladeverluste) — gemessen vom Auto selbst statt
    über einen Hausstrom-Sensor. Ohne Kapazität im Fahrzeug-Profil: {}."""
    items = ((config.get("vehicles") or {}).get("items")) or []
    vehicle = next((v for v in items if isinstance(v, dict) and v.get("id") == vehicle_id), None)
    capacity = _safe_float((vehicle or {}).get("battery_capacity_kwh")) or 0.0
    if capacity <= 0:
        return {}
    first_day = start_utc.astimezone(_LOCAL_TZ).strftime("%Y-%m-%d")
    last_day = end_utc.astimezone(_LOCAL_TZ).strftime("%Y-%m-%d")
    from app.database.db import get_connection
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT day, charged_pct FROM vehicle_charging_daily"
            " WHERE vehicle_id = ? AND day >= ? AND day <= ?",
            (vehicle_id, first_day, last_day),
        ).fetchall()
    result: dict[str, dict[str, float]] = {}
    for row in rows:
        pct = _safe_float(row["charged_pct"]) or 0.0
        result[row["day"]] = {"einspeisung": 0.0, "netzbezug": round(max(0.0, pct) * capacity / 100, 3)}
    return result


@router.get("/ha/energy/counters", dependencies=[Depends(require_admin)])
def energy_counters() -> dict[str, Any]:
    """Vorschläge für die Einstellung: Zählerstände in kWh, die nur steigen."""
    out = []
    for s in HomeAssistantProvider()._get("/states") or []:
        a = s.get("attributes") or {}
        if a.get("device_class") == "energy" and a.get("state_class") in ("total", "total_increasing") and str(a.get("unit_of_measurement")).lower() in ("kwh", "wh", "mwh"):
            out.append({"entity_id": s.get("entity_id"), "name": a.get("friendly_name") or s.get("entity_id"), "state": s.get("state"), "unit": a.get("unit_of_measurement")})
    return {"counters": sorted(out, key=lambda x: str(x["name"]).lower())[:300]}


@router.get("/ha/energy/history")
async def get_energy_history(view: str = Query("today")) -> dict[str, Any]:
    config = IntegrationConfigService().get_config()
    sensors_cfg = _energy_sensors(config)
    if not sensors_cfg:
        raise HTTPException(404, "Keine Energie-Sensoren konfiguriert")

    feed_in_ct, grid_price_ct, base_price_eur_year, extra_fees_eur_year = _energy_tariffs(config)
    if not premium.has("energy_costs"):       # Kosten gibt es nur mit Lizenz, auch nicht als Rohdaten
        feed_in_ct = grid_price_ct = base_price_eur_year = extra_fees_eur_year = 0.0
    annual_fixed_eur = base_price_eur_year + extra_fees_eur_year
    costs_enabled = feed_in_ct > 0 or grid_price_ct > 0 or annual_fixed_eur > 0

    ha      = HomeAssistantProvider()
    now_loc = datetime.now(_LOCAL_TZ)
    now_utc = now_loc.astimezone(timezone.utc)
    start_utc = now_loc.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    if view == "today":
        period_start_utc = start_utc
    elif view == "7days":
        period_start_utc = start_utc - timedelta(days=6)
    elif view == "month":
        period_start_utc = now_loc.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    elif view == "year":
        period_start_utc = now_loc.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    else:
        raise HTTPException(400, f"Unbekannte View: {view}")

    period_start_loc = now_loc if view == "today" else period_start_utc.astimezone(_LOCAL_TZ)

    # Frei ist der Verbrauch; Einspeisung und Ladeverlauf vergangener Tage sind Rückblick (docs/ERIKA_PLUS.md)
    past = view != "today"
    hide_feed_in = past and not premium.has("pv_stats")
    hide_charging = past and not premium.has("vehicle_history")

    result_sensors: list[dict[str, Any]] = []
    for sensor in sensors_cfg:
        signed = sensor.get("role") == "grid"
        if hide_charging and sensor.get("role") == "vehicle":
            result_sensors.append({"id": sensor["id"], "label": sensor["label"], "role": "device", "unit": "kWh", "source": "vehicle", "locked": True})
            continue
        if sensor.get("role") == "vehicle":
            daily = _vehicle_charged_daily(sensor.get("vehicle_id") or "", period_start_utc, now_utc, config)
        else:
            min_power_w = _safe_float(sensor.get("min_power_w")) or 0.0
            daily = await _integrate_power_daily(sensor["entity_id"], period_start_utc, now_utc, ha, signed, min_power_w)
            if signed:
                daily = await _with_counters(config, daily, period_start_utc, now_utc, ha)

        # Das Display kennt nur "grid" und "device" — ein Fahrzeug wird wie ein Gerät angezeigt.
        entry: dict[str, Any] = {
            "id": sensor["id"], "label": sensor["label"],
            "role": "grid" if signed else "device", "unit": "kWh",
        }
        if sensor.get("role") == "vehicle":
            entry["source"] = "vehicle"

        if view == "today":
            today = daily.get(now_loc.strftime("%Y-%m-%d"), {"einspeisung": 0.0, "netzbezug": 0.0})
            if signed:
                entry["einspeisung"] = today["einspeisung"]
                entry["netzbezug"] = today["netzbezug"]
                try:
                    bought, fed = energy_hours.grid(ha, config, sensor["entity_id"], now_utc)
                    entry["hours"] = {"labels": [str(h) for h in range(now_loc.hour + 1)],
                                      "netzbezug": energy_hours.series(bought, now_utc), "einspeisung": energy_hours.series(fed, now_utc)}
                except Exception as exc:  # noqa: BLE001 - die Zahlen des Tages sind wichtiger als das Diagramm
                    from app.audit.service import AuditService
                    AuditService().log_warn(source="energy_costs", message=f"Strom je Stunde nicht berechenbar: {type(exc).__name__}: {exc}")
                if costs_enabled:
                    fixed = _fixed_costs(now_loc, now_loc, annual_fixed_eur)
                    entry["costs"] = _energy_costs(today["einspeisung"], today["netzbezug"], feed_in_ct, grid_price_ct, fixed)
            else:
                entry["verbrauch"] = today["netzbezug"]
                if grid_price_ct > 0:
                    entry["cost"] = round(today["netzbezug"] * grid_price_ct / 100, 2)
        else:
            if view == "7days":
                labels, ein_vals, bez_vals = _daily_series(daily, lambda dt: _DE_WEEKDAYS_SHORT[dt.weekday()])
            elif view == "month":
                labels, ein_vals, bez_vals = _daily_series(daily, lambda dt: str(dt.day))
            else:  # year
                labels, ein_vals, bez_vals = _monthly_series(daily)

            ein_total = round(sum(ein_vals), 1)
            bez_total = round(sum(bez_vals), 1)

            if signed:
                entry["labels"] = labels
                entry["einspeisung"] = ein_vals
                entry["netzbezug"] = bez_vals
                entry["einspeisung_total"] = ein_total
                entry["netzbezug_total"] = bez_total
                if costs_enabled:
                    # Grundpreis nur für Tage, für die es auch einen Verbrauch gibt
                    first = datetime.fromisoformat(min(daily)) if daily else period_start_loc
                    late = (first.date() - period_start_loc.date()).days > 2          # ein einzelner Ausfalltag kürzt nichts
                    fixed = _fixed_costs(first if late else period_start_loc, now_loc, annual_fixed_eur)
                    if late:
                        entry["since"] = min(daily)
                    entry["costs"] = _energy_costs(ein_total, bez_total, feed_in_ct, grid_price_ct, fixed)
            else:
                entry["labels"] = labels
                entry["verbrauch"] = bez_vals
                entry["verbrauch_total"] = bez_total
                if grid_price_ct > 0:
                    entry["cost"] = round(bez_total * grid_price_ct / 100, 2)

        if signed and hide_feed_in:
            entry.pop("einspeisung", None)
            entry.pop("einspeisung_total", None)
            entry["feed_in_locked"] = True
        result_sensors.append(entry)

    return {"view": view, "sensors": result_sensors}
