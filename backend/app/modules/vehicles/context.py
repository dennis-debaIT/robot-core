"""Lagebild-Zeile: Fahrzeuge (Akku/Tank, Reichweite, Laden, Standort)."""
from __future__ import annotations

from typing import Any

_UNKNOWN = {"", "unknown", "unavailable", "none", "null"}


def _val(v: dict[str, Any] | None) -> str | None:
    if not isinstance(v, dict):
        return None
    s = str(v.get("state") or "").strip()
    return None if s.lower() in _UNKNOWN else s


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("vehicles") or {}).get("enabled", True):
        return None
    from .router import get_vehicles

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
        elif loc == "not_home":
            bits.append("ist unterwegs")
        if v.get("stale"):
            bits.append("letzter bekannter Stand")
        if bits:
            out.append(f"{label}: " + ", ".join(bits))
    return "Fahrzeuge – " + "; ".join(out) + "." if out else None
