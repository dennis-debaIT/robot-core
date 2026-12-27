"""Abfahrts-Erinnerung: Termine mit Ort früher ankündigen, mit Fahrzeit.

Die Termin-Erinnerung (main._appointment_announce_loop) meldet sich
``appointment_reminder_minutes_before`` Minuten vor Beginn. Steht im Termin
ein Ort, schätzt Erika die Fahrzeit von zu Hause (``zone.home``) und meldet
sich rechtzeitig zum Losfahren: Fahrzeit + Puffer, bei Frost zusätzlich Zeit
zum Scheibenkratzen.

Fahrzeit ohne Routing-Dienst: Luftlinie × Umwegfaktor bei einer
Durchschnittsgeschwindigkeit je Entfernung. Das ist bewusst grob ("ca."),
reicht aber, um rechtzeitig loszufahren. Den Ort sucht OpenStreetMap
(Nominatim, wie bei der Fahrtenaufzeichnung); Treffer und Fehlschläge werden
je Ortstext in system_state gespeichert, jeder Ort wird also nur einmal
nachgeschlagen.
"""
from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any

DETOUR = 1.3            # Straße statt Luftlinie
BUFFER_MIN = 10         # Parkplatz suchen, ankommen
FROST_EXTRA_MIN = 5     # Scheiben frei kratzen
FROST_C = 1.0
MIN_TRAVEL_MIN = 5      # zu Fuß erreichbar → normale Termin-Erinnerung
MAX_TRAVEL_MIN = 300    # weiter weg = vermutlich falsch gefundener Ort
CACHE_PREFIX = "geo_search:"


def enabled(attention: dict[str, Any]) -> bool:
    """Eigener Schalter; ohne Einstellung wie bisher zusammen mit der Termin-Erinnerung."""
    own = attention.get("departure_enabled")
    return bool(attention.get("appointment_reminder_enabled")) if own is None else bool(own)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def travel_minutes(km: float) -> int:
    road = km * DETOUR
    speed = 30 if road < 5 else 50 if road < 30 else 75   # Ort / Landstraße / mit Autobahn
    return max(1, round(road / speed * 60))


def lead_minutes(travel_min: int, frost: bool, default_before: int) -> int:
    """Wie viele Minuten vor Terminbeginn erinnern?"""
    if travel_min < MIN_TRAVEL_MIN:
        return default_before
    return max(default_before, travel_min + BUFFER_MIN + (FROST_EXTRA_MIN if frost else 0))


def _home() -> tuple[float, float] | None:
    from app.services.homeassistant_service import HomeAssistantService
    attrs = ((HomeAssistantService().get_state("zone.home") or {}).get("attributes") or {})
    try:
        return float(attrs["latitude"]), float(attrs["longitude"])
    except (KeyError, TypeError, ValueError):
        return None


def geocode(place: str, near: tuple[float, float] | None = None) -> tuple[float, float] | None:
    from app.database.db import get_connection, read_state, write_state
    text = " ".join(str(place or "").split())[:200]
    if not text:
        return None
    key = CACHE_PREFIX + text.lower()
    with get_connection() as conn:
        cached = read_state(conn, key, None)
    if isinstance(cached, dict):
        return (cached["lat"], cached["lon"]) if cached.get("lat") is not None else None
    params = {"format": "json", "limit": 1, "q": text, "countrycodes": "de"}
    if near:   # Treffer in der Nähe bevorzugen ("Zahnarzt Müller, Hauptstraße 3")
        params["viewbox"] = f"{near[1] - 1},{near[0] + 0.7},{near[1] + 1},{near[0] - 0.7}"
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(params)
    result: dict[str, Any] = {"lat": None, "lon": None}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ErikaRobot/1.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read())
        if data:
            result = {"lat": float(data[0]["lat"]), "lon": float(data[0]["lon"])}
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="departure", message=f"Ort nicht nachschlagbar: {type(exc).__name__}: {exc}")
        return None          # Netzfehler nicht merken, nächstes Mal erneut versuchen
    with get_connection() as conn:
        write_state(conn, key, result)
    return (result["lat"], result["lon"]) if result["lat"] is not None else None


def frost_now() -> bool:
    try:
        from app.modules.weather.router import get_weather_display
        cur = (get_weather_display() or {}).get("current") or {}
        return float(cur.get("temperature")) <= FROST_C
    except Exception:
        return False


def plan(location: str) -> dict[str, Any] | None:
    """Fahrzeit zum Termin-Ort, oder None (kein Ort, nicht gefunden, zu Fuß)."""
    if not str(location or "").strip():
        return None
    home = _home()
    if not home:
        return None
    dest = geocode(location, near=home)
    if not dest:
        return None
    travel = travel_minutes(distance_km(home, dest))
    if travel < MIN_TRAVEL_MIN or travel > MAX_TRAVEL_MIN:
        return None
    return {"travel_min": travel, "frost": frost_now()}


def short_place(location: str) -> str:
    """„Praxis Dr. Müller, Hauptstraße 3, 12345 Neustadt, Deutschland“ → „Praxis Dr. Müller“."""
    first = str(location or "").split(",")[0].strip()
    return first[:60]


def message(summary: str, start_local: datetime, location: str, info: dict[str, Any]) -> str:
    extra = FROST_EXTRA_MIN if info.get("frost") else 0
    leave = start_local - timedelta(minutes=info["travel_min"] + BUFFER_MIN + extra)
    text = (f"{summary} um {start_local:%H:%M} Uhr ({short_place(location)}): ca. {info['travel_min']} Min Fahrt, "
            f"also spätestens um {leave:%H:%M} Uhr los.")
    if info.get("frost"):
        text += " Draußen friert es, plant ein paar Minuten zum Scheibenkratzen ein."
    return text
