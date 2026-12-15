"""Lagebild-Zeile: nächste Müllabfuhr."""
from __future__ import annotations

from datetime import date
from typing import Any


def situation_line(config: dict[str, Any]) -> str | None:
    if not (config.get("waste") or {}).get("enabled", False):
        return None
    from app.services.situation_service import now_local, relative_day
    from .service import WasteService

    bins = (WasteService().get_display_data(config) or {}).get("bins") or []
    today = now_local().date()
    parts = []
    for b in bins[:5]:
        try:
            d = date.fromisoformat(str(b.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        parts.append(f"{b.get('label') or 'Tonne'} {relative_day(d, today)}")
    if not parts:
        return "Müllabfuhr: im Abfallkalender sind für die nächsten 6 Wochen keine Abholtermine zu finden."
    return "Müllabfuhr: " + ", ".join(parts) + "."
