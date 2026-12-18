"""Lagebild-Zeile: welche Lichter gerade an sind."""
from __future__ import annotations

from typing import Any


def situation_line(config: dict[str, Any]) -> str | None:
    from .service import LightService
    lights = LightService().list_lights(config) or []
    if not lights:
        return None
    in_group = {m for l in lights if l.get("is_group") for m in (l.get("members") or [])}
    on = [l for l in lights if l.get("state") == "on" and l.get("entity_id") not in in_group]
    if not on:
        return "Licht: alle Lichter sind aus."
    names = [f"{l.get('name')}{(' ' + str(l.get('brightness_pct')) + ' %') if l.get('brightness_pct') else ''}" for l in on[:8]]
    return "Licht an: " + ", ".join(names) + ("" if len(on) <= 8 else f" und {len(on) - 8} weitere") + "."
