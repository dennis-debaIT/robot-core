"""Lagebild-Zeile: PV-Anlage, Hausakku, Netz."""
from __future__ import annotations

from typing import Any


def _f(state: dict[str, Any], key: str) -> float | None:
    try:
        return float((state.get(key) or {}).get("value"))
    except (TypeError, ValueError):
        return None


def _n(x: float) -> str:
    return str(int(round(x))) if abs(x) >= 10 else f"{x:.1f}".replace(".", ",")


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("pv") or {}).get("enabled", False):
        return None
    from .router import get_pv_state

    state = (get_pv_state() or {}).get("state") or {}
    parts = []
    power = _f(state, "power")
    if power is not None:
        parts.append(f"erzeugt jetzt {_n(power)} W")
    daily = _f(state, "daily")
    if daily is not None:
        parts.append(f"heute bisher {_n(daily)} kWh")
    house = _f(state, "house_consumption")
    if house is not None:
        parts.append(f"Hausverbrauch {_n(house)} W")
    grid = _f(state, "grid")  # positiv = Einspeisung, negativ = Netzbezug
    if grid is not None:
        parts.append(f"speist {_n(grid)} W ins Netz ein" if grid > 0
                     else f"bezieht {_n(-grid)} W aus dem Netz" if grid < 0 else "Netz ausgeglichen")
    bat = _f(state, "battery")
    if bat is not None:
        parts.append(f"Hausakku {_n(bat)} %")
    if not parts:
        return "PV-Anlage: gerade keine Messwerte (Sensoren nicht erreichbar)."
    return "PV-Anlage: " + ", ".join(parts) + "."
