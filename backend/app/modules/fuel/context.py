"""Lagebild-Zeile: aktuelle Spritpreise der gewählten Tankstelle."""
from __future__ import annotations

from typing import Any


def _euro(price: Any) -> str | None:
    try:
        return f"{float(price):.3f}".replace(".", ",")
    except (TypeError, ValueError):
        return None


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("fuel_prices") or {}).get("enabled", True):
        return None
    from app.services import last_good
    from .service import FuelService

    data = FuelService().get_display_data(config) or last_good.recall("fuel", max_age_s=6 * 3600)
    if not data:
        return None
    parts = []
    for card in data.get("cards") or []:
        primary = card.get("primary") or {}
        price = _euro(primary.get("price"))
        if price:
            parts.append(f"{card.get('label') or primary.get('fuel_type') or 'Sprit'} {price} Euro pro Liter")
        for alt in (card.get("alternatives") or [])[:2]:
            p = _euro(alt.get("price"))
            if p:
                parts.append(f"bei {alt.get('_station_name') or alt.get('name')} {p} Euro")
    if not parts:
        return None
    station = " ".join(str(data.get("station_name") or "").split())
    stale = " (letzter bekannter Stand)" if data.get("stale") else ""
    return f"Spritpreise{(' bei ' + station) if station else ''}: " + ", ".join(parts) + f"{stale}."
