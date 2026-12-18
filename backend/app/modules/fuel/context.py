"""Lagebild-Zeile: aktuelle Spritpreise der gewählten Tankstelle."""
from __future__ import annotations

from typing import Any


def _euro(price: Any) -> str | None:
    try:
        return f"{float(price):.3f}".replace(".", ",")
    except (TypeError, ValueError):
        return None


def week_stats(entity_id: str | None, cur: float) -> dict[str, Any] | None:
    """Wochentief/-schnitt/-hoch und ob der aktuelle Preis günstig ist."""
    if not entity_id:
        return None
    try:
        from datetime import datetime
        from app.search.providers.homeassistant import HomeAssistantProvider
        from app.services.insight_service import InsightService
        prices = InsightService._fuel_history(HomeAssistantProvider(), entity_id, datetime.now().astimezone())
    except Exception:  # noqa: BLE001
        return None
    if len(prices) < 3:
        return None
    lo, hi, avg = min(prices), max(prices), sum(prices) / len(prices)
    return {"lo": lo, "hi": hi, "avg": avg, "cheap": cur <= lo + 0.005 or cur <= avg - 0.01}


def _week_note(primary: dict[str, Any]) -> str:
    """„(letzte 7 Tage: Tief 2,019, Schnitt 2,081, Hoch 2,139 — eher teuer)" — damit
    „Lohnt sich Tanken?" eine echte Antwort bekommt. Historie aus HA, 1 h Cache."""
    try:
        cur = float(primary.get("price"))
    except (TypeError, ValueError):
        return ""
    stats = week_stats(primary.get("entity_id"), cur)
    if not stats:
        return ""
    lo, hi, avg = stats["lo"], stats["hi"], stats["avg"]
    if cur <= lo + 0.005:
        verdict = "aktuell am Wochentief, gut zum Tanken"
    elif cur <= avg - 0.01:
        verdict = "unter dem Wochenschnitt, eher günstig"
    elif cur >= hi - 0.005:
        verdict = "am Wochenhoch, eher warten"
    elif cur >= avg + 0.01:
        verdict = "über dem Wochenschnitt, eher teuer"
    else:
        verdict = "etwa Wochenschnitt"
    return (f" (letzte 7 Tage: Tief {_euro(lo)}, Schnitt {_euro(avg)}, Hoch {_euro(hi)} — {verdict}; "
            "Preise schwanken im Tagesverlauf, abends meist günstiger)")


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
            parts.append(f"{card.get('label') or primary.get('fuel_type') or 'Sprit'} {price} Euro pro Liter"
                         + _week_note(primary))
        for alt in (card.get("alternatives") or [])[:2]:
            p = _euro(alt.get("price"))
            if p:
                parts.append(f"bei {alt.get('_station_name') or alt.get('name')} {p} Euro")
    if not parts:
        return None
    station = " ".join(str(data.get("station_name") or "").split())
    stale = " (letzter bekannter Stand)" if data.get("stale") else ""
    return f"Spritpreise{(' bei ' + station) if station else ''}: " + ", ".join(parts) + f"{stale}."
