"""Lagebild-Zeile: aktuelles Wetter und Vorhersage."""
from __future__ import annotations

from typing import Any


def _num(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "?"
    return str(int(round(f))) if abs(f - round(f)) < 0.05 else f"{f:.1f}".replace(".", ",")


def _day(d: dict[str, Any], name: str) -> str | None:
    if not isinstance(d, dict) or d.get("temp_max") is None:
        return None
    text = f"{name} {_num(d.get('temp_min'))} bis {_num(d.get('temp_max'))} °C"
    if d.get("description"):
        text += f", {d['description']}"
    try:
        rain = float(d.get("precipitation") or 0)
    except (TypeError, ValueError):
        rain = 0.0
    if rain >= 0.1:
        text += f", {_num(rain)} mm Niederschlag"
    try:
        wind = float(d.get("windspeed_max") or 0)
    except (TypeError, ValueError):
        wind = 0.0
    if wind >= 40:
        text += f", Wind bis {_num(wind)} km/h"
    return text


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("weather") or {}).get("enabled", True):
        return None
    from .router import get_weather_display

    data = get_weather_display()
    if not isinstance(data, dict) or data.get("error") or data.get("enabled") is False:
        return None
    parts: list[str] = []
    cur = data.get("current") or {}
    if cur.get("temperature") is not None:
        now = f"jetzt {_num(cur['temperature'])} °C"
        if cur.get("feels_like") is not None and cur.get("feels_like") != cur.get("temperature"):
            now += f" (gefühlt {_num(cur['feels_like'])})"
        if cur.get("description"):
            now += f", {cur['description']}"
        if cur.get("windspeed") is not None:
            now += f", Wind {_num(cur['windspeed'])} km/h"
        parts.append(now)
    for d, name in ((data.get("today"), "heute"), (data.get("tomorrow"), "morgen")):
        line = _day(d, name)
        if line:
            parts.append(line)
    for d in (data.get("forecast_days") or [])[:5]:
        line = _day(d, str((d or {}).get("label") or "").strip() or "später")
        if line:
            parts.append(line)
    if not parts:
        return None
    where = f" in {data['location']}" if data.get("location") else ""
    stale = " (letzter bekannter Stand, Wetterdienst gerade nicht erreichbar)" if data.get("stale") else ""
    return f"Wetter{where}{stale}: " + "; ".join(parts) + "."


def _as_of_today(as_of: Any) -> bool:
    """True, wenn der Zeitstempel (ISO, UTC) auf den heutigen lokalen Tag fällt."""
    from datetime import datetime, timezone

    from app.services.situation_service import local_tz, now_local
    try:
        ts = datetime.fromisoformat(str(as_of))
    except (TypeError, ValueError):
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(local_tz()).date() == now_local().date()


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: Wetter jetzt, Regen heute, Sturm heute/morgen."""
    if not (config.get("weather") or {}).get("enabled", True):
        return None
    from .router import get_weather_display

    data = get_weather_display()
    if not isinstance(data, dict) or data.get("error") or data.get("enabled") is False:
        return None
    if data.get("stale") and not _as_of_today(data.get("as_of")):
        return None   # Stand von gestern: "jetzt"/"heute" wären falsch
    parts: list[str] = []
    cur = data.get("current") or {}
    if cur.get("temperature") is not None:
        now = f"jetzt {_num(cur['temperature'])} °C"
        if cur.get("description"):
            now += f", {cur['description']}"
        parts.append(now)
    for d, name in ((data.get("today"), "heute"), (data.get("tomorrow"), "morgen")):
        if not isinstance(d, dict):
            continue
        try:
            rain = float(d.get("precipitation") or 0)
            wind = float(d.get("windspeed_max") or 0)
        except (TypeError, ValueError):
            rain, wind = 0.0, 0.0
        if name == "heute" and rain >= 0.1:
            parts.append(f"heute {d.get('description') or 'Regen'}")
        if wind >= 60:
            parts.append(f"{name} Sturm bis {_num(wind)} km/h")
    return "Wetter: " + "; ".join(parts) + "." if parts else None
