"""Lichter-Modul: Home-Assistant-Lichter und -Schalter anzeigen und schalten.

* ``service.py``  – ``LightService`` (Liste, Auswahl, Schalten über HA)
* ``router.py``   – ``/ha/lights*``
* ``loop.py``     – Abgleich mit der Erika-App: Befehle vom Sync Server holen
                    und Zustandsänderungen sofort hochschieben (nur wenn
                    ``sync.modules.lights`` an ist)

Konfiguration: ``config["lights"]``.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import situation_line
from .loop import ha_lights_ws_loop, light_command_poll_loop
from .router import router
from .tools import tools as _tools


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    section["selected_entities"] = _string_list(section.get("selected_entities"))
    return section


MODULE = ModuleSpec(
    id="lights",
    name="Lichter",
    routers=(router,),
    loops=(light_command_poll_loop, ha_lights_ws_loop),
    config_defaults={"enabled": True, "selected_entities": []},
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("lights") or {}).get("enabled", True))
    and bool((cfg.get("lights") or {}).get("selected_entities")),
    tools=_tools,
    context=situation_line,
)
