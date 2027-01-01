"""Modul „Küche“: Rezepte, Schritt für Schritt kochen, Wochenplan.

* ``core.py``    – Mengen, Suche, Plan: reiner Code, in der App noch einmal gleich (``Kitchen.kt``) und auf dem Sync-Server
* ``store.py``   – Kopie auf dieser Erika und Abgleich mit Sync-Server und App
* ``service.py`` – was Display, Sprache und Admin benutzen
* ``talk.py``    – Sprache („Was können wir heute kochen?“, „Weiter“, „Plane die Woche“)
* ``ideas.py``   – neue Rezepte vom Sprachmodell oder vom Foto, immer erst als Vorschlag
* ``freezer.py``, ``freezer_talk.py`` – was im Gefrierschrank liegt, nur auf dieser Erika
* ``startrezepte.md`` – gemeinsame Rezepte für den ersten Start; danach pflegt sie die Redaktion auf dem Sync-Server

Rezepte und Kochen sind frei, Wochenplan, Foto und Ideen gehören zu Erika Plus. Alles geht ohne Sprachmodell außer Foto und Ideen."""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import kitchen_loop
from .router import router


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    return {"enabled": bool(section.get("enabled", True))}


def _today(cfg: dict[str, Any]) -> str | None:
    if not (cfg.get("kitchen") or {}).get("enabled", True):
        return None
    from . import service
    if c := service.cooking():
        return f"Es wird gerade gekocht: {c['title']}, Schritt {c['step'] + 1} von {len(c['steps'])}."
    m = service.next_meal()
    return f"Essensplan {m['name']}: {m['title']}." if m else None


MODULE = ModuleSpec(
    id="kitchen",
    name="Küche",
    routers=(router,),
    loops=(kitchen_loop,),
    config_defaults={"enabled": True},
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("kitchen") or {}).get("enabled", True)),
    widgets=(("kitchen", "Heute gibt es"),),
    context=_today,
)
