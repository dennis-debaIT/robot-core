"""Lagebild-Zeile: Fahrzeuge (Akku/Tank, Reichweite, Laden, Standort).

Beim Nachschlagen (``situation_service.is_lookup()``) kommt zum Standort die
Adresse dazu (Reverse-Geocoding, je Koordinate zwischengespeichert)."""
from __future__ import annotations

from typing import Any

_UNKNOWN = {"", "unknown", "unavailable", "none", "null"}


def _val(v: dict[str, Any] | None) -> str | None:
    if not isinstance(v, dict):
        return None
    s = str(v.get("state") or "").strip()
    return None if s.lower() in _UNKNOWN else s


def _address(loc: Any) -> str | None:
    """Adresse zum Standort, mit Uhrzeit der Ortung."""
    if not isinstance(loc, dict) or loc.get("latitude") is None or loc.get("longitude") is None:
        return None
    from .service import VehicleService

    text = VehicleService._reverse_geocode(float(loc["latitude"]), float(loc["longitude"]))
    try:
        from datetime import datetime

        from app.services.situation_service import local_tz
        at = datetime.fromisoformat(str(loc.get("recorded_at")).replace("Z", "+00:00")).astimezone(local_tz())
        text += f" (geortet {at:%H:%M} Uhr)"
    except (TypeError, ValueError):
        pass
    return text


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("vehicles") or {}).get("enabled", True):
        return None
    from app.services.situation_service import is_lookup
    from .router import get_vehicles

    lookup = is_lookup()
    out = []
    for v in (get_vehicles().get("vehicles") or [])[:4]:
        label = str(v.get("label") or v.get("id") or "Fahrzeug")
        bits = []
        bat = _val(v.get("battery"))
        if bat:
            bits.append(f"Akku {bat} %")
        fuel = _val(v.get("fuel_level"))
        if fuel:
            bits.append(f"Tank {fuel} {(v.get('fuel_level') or {}).get('unit') or '%'}")
        rng = _val(v.get("range"))
        if rng:
            bits.append(f"Reichweite {rng} {(v.get('range') or {}).get('unit') or 'km'}")
        charging = _val(v.get("charging"))
        if charging in {"on", "true", "charging"}:
            bits.append("lädt gerade")
        loc = _val(v.get("location"))
        if loc == "home":
            bits.append("steht zu Hause")
        elif loc:
            where = "ist unterwegs" if loc == "not_home" else f"ist bei {loc}"
            address = _address(v.get("location")) if lookup else None
            if address:
                where += f", Standort: {address}"
            bits.append(where)
        if v.get("stale"):
            bits.append("letzter bekannter Stand")
        if bits:
            out.append(f"{label}: " + ", ".join(bits))
    from .carfile import context_line
    lines = ["Fahrzeuge – " + "; ".join(out) + "." if out else None, context_line(config) if lookup else None]
    return "\n".join(x for x in lines if x) or None


LOW_PCT = 20.0


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: nur knapper Akku/Tank."""
    if not (config.get("vehicles") or {}).get("enabled", True):
        return None
    from .router import get_vehicles

    out = []
    for v in (get_vehicles().get("vehicles") or [])[:4]:
        label = str(v.get("label") or v.get("id") or "Fahrzeug")
        for key, name in (("battery", "Akku"), ("fuel_level", "Tank")):
            raw = _val(v.get(key))
            unit = str((v.get(key) or {}).get("unit") or "%")
            try:
                pct = float(raw) if raw is not None else None
            except ValueError:
                pct = None
            if pct is not None and unit == "%" and pct <= LOW_PCT:
                out.append(f"{label}: {name} nur noch {raw} %")
    return "Fahrzeuge – " + "; ".join(out) + "." if out else None
