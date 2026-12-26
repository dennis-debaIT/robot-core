"""Anzeige-Karten für Antworten (done-Event ``card``).

Die gesprochene Antwort bleibt kurz; die Karte zeigt die Details an (App,
später ggf. Display). Jede Karte ist ein flaches JSON-Objekt mit ``type``
und ``title``; unbekannte Typen ignoriert der Empfänger einfach.

Schema (alle Felder außer type/title optional):

  table    {"type": "table", "title", "columns": [str], "rows": [[str]],
            "highlight": int}                        # Zeilenindex, 0-basiert
  weather  {"type": "weather", "title", "location",
            "current": {"temp", "feels_like", "code", "text", "wind", "humidity"},
            "days": [{"label", "code", "text", "min", "max", "precip_mm"}],
            "focus": int}                            # Index des erfragten Tages
           code = WMO-Wettercode (0 klar … 99 Gewitter), Temperaturen in °C
  list     {"type": "list", "title", "subtitle", "empty": str,
            "items": [{"group", "when", "title", "detail", "color", "icon"}]}
           group = Abschnitt (z. B. "Heute"), wechselt → Zwischenüberschrift;
           color = yellow|brown|black|green|blue|red oder "#RRGGBB";
           icon  = event|waste (Symbol-Hinweis für den Empfänger)
  vehicle  {"type": "vehicle", "title",
            "vehicles": [{"name", "battery", "fuel", "range_km", "charging",
                          "plugged", "remaining_min", "location", "lat", "lon"}]}
           battery/fuel in Prozent (int), remaining_min = Restladezeit
"""
from __future__ import annotations

from datetime import date
from typing import Any


def _int(value: Any) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _float1(value: Any) -> float | None:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    """Leere Werte weglassen — hält die Karte klein."""
    return {k: v for k, v in d.items() if v is not None and v != "" and v != []}


# ── Wetter ──────────────────────────────────────────────────────────────────

def _weather_day(day: dict[str, Any], label: str | None = None) -> dict[str, Any]:
    return _clean({
        "label": label or day.get("label") or "",
        "code": _int(day.get("weathercode")),
        "text": day.get("description") or "",
        "min": _int(day.get("temp_min")),
        "max": _int(day.get("temp_max")),
        "precip_mm": _float1(day.get("precipitation")),
    })


def weather_card(data: dict[str, Any], location: str, focus_iso: str | None = None,
                 max_days: int = 5) -> dict[str, Any] | None:
    """Aus den Display-Wetterdaten (get_weather_display_data): aktuell + Tage."""
    if not isinstance(data, dict):
        return None
    days_raw: list[dict[str, Any]] = []
    for d in [data.get("today"), data.get("tomorrow"), *(data.get("forecast_days") or [])]:
        if isinstance(d, dict) and d.get("iso_date") not in {x.get("iso_date") for x in days_raw}:
            days_raw.append(d)
    days_raw = days_raw[:max_days]
    days = []
    for i, d in enumerate(days_raw):
        label = "Heute" if i == 0 else ("Morgen" if i == 1 else None)
        days.append(_weather_day(d, label))
    c = data.get("current") or {}
    current = _clean({
        "temp": _int(c.get("temperature")),
        "feels_like": _int(c.get("feels_like")),
        "code": _int(c.get("weathercode")),
        "text": c.get("description") or "",
        "wind": _int(c.get("windspeed")),
        "humidity": _int(c.get("humidity")),
    }) if c else {}
    if not days and current.get("temp") is None:
        return None
    card: dict[str, Any] = {"type": "weather", "title": f"Wetter {location}".strip(), "location": location}
    if current.get("temp") is not None:
        card["current"] = current
    card["days"] = days
    if focus_iso:
        idx = next((i for i, d in enumerate(days_raw) if d.get("iso_date") == focus_iso), None)
        if idx is not None:
            card["focus"] = idx
    return card


# ── Termine ─────────────────────────────────────────────────────────────────

def calendar_card(days: list[dict[str, Any]], focus: str = "today", max_items: int = 14) -> dict[str, Any] | None:
    """Termine aus HomeAssistantProvider.get_display_data()["days"].

    focus: today (heute + morgen) | tomorrow | week."""
    by_label = {str(d.get("label") or "").lower(): d for d in days}
    if focus == "tomorrow":
        chosen = [by_label["morgen"]] if "morgen" in by_label else []
        title = "Termine morgen"
    elif focus == "week":
        chosen = list(days)
        title = "Termine der nächsten Tage"
    else:
        chosen = [d for d in (by_label.get("heute"), by_label.get("morgen")) if d]
        title = "Termine heute"
    items: list[dict[str, Any]] = []
    for d in chosen:
        group = str(d.get("label") or "")
        if d.get("label") not in ("Heute", "Morgen") and d.get("date"):
            group = f"{group}, {d['date']}"
        seen: set[tuple[str, str]] = set()
        for ev in d.get("events") or []:
            title_ev = str(ev.get("title") or "").strip()
            t = str(ev.get("time") or "")
            allday = bool(ev.get("is_allday")) or not t or t.lower() == "ganztags"
            key = (title_ev.lower(), "" if allday else t)
            if not title_ev or key in seen:
                continue
            seen.add(key)
            when = "ganztägig" if allday else (f"{t}–{ev['end_time']}" if ev.get("end_time") else t)
            items.append(_clean({
                "group": group,
                "when": when,
                "title": title_ev,
                "detail": str(ev.get("location") or "").strip(),
                "icon": "event",
            }))
            if len(items) >= max_items:
                break
        if len(items) >= max_items:
            break
    if not items:
        return None
    return {"type": "list", "title": title, "items": items}


# ── Müll ────────────────────────────────────────────────────────────────────

_WEEKDAYS_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def _relative(d: date, today: date) -> str:
    diff = (d - today).days
    if diff == 0:
        return "Heute"
    if diff == 1:
        return "Morgen"
    if diff == 2:
        return "Übermorgen"
    return f"{_WEEKDAYS_SHORT[d.weekday()]}, {d.day:02d}.{d.month:02d}."


def waste_card(bins: list[dict[str, Any]], today: date | None = None, max_items: int = 6) -> dict[str, Any] | None:
    """Nächste Abholtermine aus WasteService.get_display_data()["bins"]."""
    today = today or date.today()
    items = []
    for b in bins or []:
        try:
            d = date.fromisoformat(str(b.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        if d < today:
            continue
        diff = (d - today).days
        items.append(_clean({
            "when": _relative(d, today),
            "title": str(b.get("label") or "Tonne"),
            "detail": "" if diff <= 2 else f"in {diff} Tagen",
            "color": str(b.get("color") or "").lower(),
            "icon": "waste",
        }))
        if len(items) >= max_items:
            break
    if not items:
        return None
    return {"type": "list", "title": "Müllabfuhr", "items": items}


# ── Fahrzeuge ───────────────────────────────────────────────────────────────

_CHARGING_STATES = {"on", "charging", "in_charge", "charge_in_progress", "plugged_in", "connected",
                    "true", "1", "laden", "lädt", "active", "start"}
_NOT_CHARGING_STATES = {"not_charging", "not charging", "charge_error", "charge error", "stopped", "stop",
                        "error", "off", "false", "0", "nicht am laden", "nicht_am_laden", "no_charging"}
_PLUGGED_STATES = _CHARGING_STATES | {"plugged", "plugged_waiting_for_charge", "plug_in", "angeschlossen"}
_UNPLUGGED_STATES = {"off", "unplugged", "disconnected", "not_connected", "false", "0"}
_PLACE_STATES = {"home": "Zuhause", "not_home": "Unterwegs"}


def _state(entity: Any) -> str:
    return str((entity or {}).get("state") or "").lower() if isinstance(entity, dict) else ""


def _cached_address(lat: float, lon: float) -> str | None:
    """Nur aus dem Geocode-Cache (kein Netzabruf im Sprachpfad)."""
    try:
        import json
        from app.database.db import get_connection
        key = f"geocode_{round(lat, 4)}_{round(lon, 4)}"
        with get_connection() as conn:
            row = conn.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
        if row:
            value = json.loads(row["value"])
            return str(value) if value else None
    except Exception:  # noqa: BLE001
        pass
    return None


def vehicle_entry(v: dict[str, Any]) -> dict[str, Any]:
    """Ein Fahrzeug (VehicleService.list_vehicles) als Karteneintrag."""
    charge_state, plug_state = _state(v.get("charging")), _state(v.get("plug"))
    rct = _int(_state(v.get("remaining_charge_time")) or 0) or 0
    battery = _int((v.get("battery") or {}).get("state")) if v.get("battery") else None
    explicitly_not = charge_state in _NOT_CHARGING_STATES
    charging = battery is not None and (
        charge_state in _CHARGING_STATES or plug_state in _CHARGING_STATES or (rct > 0 and not explicitly_not))
    # None = unbekannt (kein/stummer Stecker-Sensor) → Karte sagt nur "Lädt nicht"
    plugged: bool | None = True if (charging or plug_state in _PLUGGED_STATES) else (
        False if plug_state in _UNPLUGGED_STATES else None)
    rng = v.get("range") or {}
    entry: dict[str, Any] = {
        "name": str(v.get("label") or v.get("id") or "Fahrzeug"),
        "battery": battery,
        "fuel": _int((v.get("fuel_level") or {}).get("state")) if v.get("fuel_level") else None,
        "range_km": _int(rng.get("state")) if rng else None,
    }
    if battery is not None:
        entry["charging"] = charging
        if plugged is not None:
            entry["plugged"] = plugged
        if charging and rct > 0:
            entry["remaining_min"] = rct
    loc = v.get("location") if isinstance(v.get("location"), dict) else None
    if loc:
        lat, lon = loc.get("latitude"), loc.get("longitude")
        place = loc.get("address") or None
        state = str(loc.get("state") or "")
        if not place and state.lower() == "home":
            place = _PLACE_STATES["home"]
        if not place and lat is not None and lon is not None:
            place = _cached_address(float(lat), float(lon))
        if not place and state and state.lower() not in ("unknown", "unavailable"):
            place = _PLACE_STATES.get(state.lower(), state)
        entry["location"] = place
        if lat is not None and lon is not None:
            entry["lat"], entry["lon"] = lat, lon
    return {k: v for k, v in entry.items() if v is not None and v != ""}


def vehicle_card(vehicles: list[dict[str, Any]]) -> dict[str, Any] | None:
    entries = [vehicle_entry(v) for v in vehicles or [] if isinstance(v, dict)]
    if not entries:
        return None
    title = entries[0]["name"] if len(entries) == 1 else "Fahrzeuge"
    return {"type": "vehicle", "title": title, "vehicles": entries}
