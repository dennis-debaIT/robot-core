"""Radio: Lieblingssender über einen Home-Assistant-Lautsprecher abspielen.

Sprachbefehle: Skill app/skills/035_radio.py. Display: solange Radio läuft,
ersetzt eine Ansicht mit Senderlogo/Cover, Sender, Interpret und Titel das Gesicht.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router
from .service import MAX_FAVORITES


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    section["player"] = str(section.get("player") or "").strip()[:120]
    if not section["player"].startswith("media_player."):
        section["player"] = ""      # leer = Erika selbst (der Browser/das Display, das gefragt wurde)
    favs = []
    for f in section.get("favorites") or []:
        if not isinstance(f, dict):
            continue
        url = str(f.get("url") or "").strip()
        name = " ".join(str(f.get("name") or "").split())[:80]
        if name and url.startswith(("http://", "https://")):
            logo = str(f.get("logo") or "").strip()
            favs.append({"name": name, "url": url[:500],
                         "logo": logo[:500] if logo.startswith(("http://", "https://")) else ""})
    section["favorites"] = favs[:MAX_FAVORITES]
    return section


MODULE = ModuleSpec(
    id="radio",
    name="Radio",
    routers=(router,),
    config_defaults={"enabled": True, "player": "", "favorites": []},
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("radio") or {}).get("enabled", True)),
)
