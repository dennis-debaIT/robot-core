"""„Warmweiß“ so, wie es der Haushalt je Lampe eingestellt hat: Helligkeit und Farbe zusammen.

Ohne eigene Einstellung bedeutet Warmweiß 2700 Kelvin bei gleicher Helligkeit. Viele Lampen können aber nur eine Lichtfarbe und
lassen sich bloß dimmen; dort antwortete Erika „die Farbe lässt sich nicht ändern“. Gemerkt wird, wie die Lampe gerade leuchtet.
Knopf in App und Display sowie Sprache nehmen alle diese Werte."""
from __future__ import annotations

from typing import Any

KEY = "light_warm"
KELVIN = 2700
COLORS = ("rgb", "hs", "xy", "rgbw", "rgbww")


class WarmError(ValueError):
    pass


def saved() -> dict[str, dict[str, Any]]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        got = read_state(conn, KEY, {})
    return got if isinstance(got, dict) else {}


def _write(change: dict[str, dict[str, Any] | None]) -> None:
    from app.database.db import get_connection, read_state, write_state
    with get_connection() as conn:
        now = read_state(conn, KEY, {}) or {}
        now.update({k: v for k, v in change.items() if v})
        write_state(conn, KEY, {k: v for k, v in now.items() if k not in change or change[k]})


def _all_lights() -> list[dict[str, Any]]:
    from app.services.homeassistant_service import HomeAssistantService
    return HomeAssistantService().get_lights()


def _same(light: dict[str, Any], lights: list[dict[str, Any]]) -> list[str]:
    """Eine Gruppe aus nur einer Lampe und diese Lampe sind dasselbe Licht."""
    eid = light["entity_id"]
    alone = [str(m) for m in light.get("members") or []] if len(light.get("members") or []) == 1 else []
    return [eid, *alone, *(x["entity_id"] for x in lights if [str(m) for m in x.get("members") or []] == [eid])]


def keep(entity_id: str, lights: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Merkt sich, wie die Lampe gerade leuchtet."""
    lights = lights if lights is not None else _all_lights()
    light = next((x for x in lights if x["entity_id"] == entity_id), None)
    if not light or not entity_id.startswith("light."):
        raise WarmError("Das geht nur bei Lampen, die sich dimmen lassen.")
    name = " ".join(str(light["name"]).split())
    if str(light.get("state")).lower() != "on" or not light.get("brightness_pct"):
        raise WarmError(f"{name} ist gerade aus. Stell die Lampe erst so ein, wie Warmweiß aussehen soll.")
    data: dict[str, Any] = {"brightness_pct": int(light["brightness_pct"])}
    if light.get("color_mode") == "color_temp" and light.get("color_temp_kelvin"):
        data["color_temp_kelvin"] = int(light["color_temp_kelvin"])
    elif light.get("color_mode") in COLORS and light.get("rgb_color"):
        data["rgb_color"] = [int(c) for c in light["rgb_color"]]
    _write({e: data for e in _same(light, lights)})
    publish()
    return data


def forget(entity_id: str, lights: list[dict[str, Any]] | None = None) -> bool:
    lights = lights if lights is not None else _all_lights()
    light = next((x for x in lights if x["entity_id"] == entity_id), {"entity_id": entity_id})
    had = entity_id in saved()
    _write({e: None for e in _same(light, lights)})
    publish()
    return had


def publish() -> None:
    """Gemerktes ändert in Home Assistant nichts, die App erführe es sonst erst mit dem nächsten Schalten."""
    import threading
    from app.services.sync_service import push_lights
    threading.Thread(target=push_lights, daemon=True, name="light-warm").start()


def data_for(entity_id: str) -> dict[str, Any] | None:
    got = saved().get(entity_id)
    return dict(got) if got else None


def _able(light: dict[str, Any]) -> bool:
    return bool(light.get("supports_color_temp") or light.get("supports_color"))


def standard(light: dict[str, Any]) -> dict[str, Any]:
    low, high = light.get("min_color_temp_kelvin") or 0, light.get("max_color_temp_kelvin") or 99999
    return {"color_temp_kelvin": max(low, min(high, KELVIN))}


def button(entity_id: str) -> dict[str, Any] | None:
    """Was der Knopf einstellt: das Gemerkte, sonst 2700 Kelvin bei gleicher Helligkeit"""
    if mine := data_for(entity_id):
        return mine
    light = next((x for x in _all_lights() if x["entity_id"] == entity_id), None)
    return standard(light) if light and _able(light) else None


def _active(light: dict[str, Any], want: dict[str, Any]) -> bool:
    if str(light.get("state")).lower() != "on" or "brightness_pct" in want and abs(int(light.get("brightness_pct") or 0) - want["brightness_pct"]) > 2:
        return False
    if "brightness_pct" not in want and light.get("color_mode") in COLORS:       # Farblampen mischen das übliche Warmweiß aus Farben
        return all(abs(a - b) <= 20 for a, b in zip(light.get("rgb_color") or (999,) * 3, (255, 169, 88)))
    if k := want.get("color_temp_kelvin"):
        return light.get("color_mode") == "color_temp" and abs(int(light.get("color_temp_kelvin") or 0) - k) < 120
    if rgb := want.get("rgb_color"):
        return light.get("color_mode") in COLORS and all(abs(a - b) < 20 for a, b in zip(light.get("rgb_color") or (999,) * 3, rgb))
    return True


def decorate(lights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Den Knopf bekommt jede Lampe, die ihre Lichtfarbe ändern kann; bei den anderen gilt Gemerktes nur für die Sprache."""
    mine = saved()
    for x in lights:
        want = mine.get(x["entity_id"])
        if _able(x):
            x["warm"] = {"saved": bool(want), "active": _active(x, want or standard(x)), "brightness_pct": want["brightness_pct"] if want else None}
    return lights
