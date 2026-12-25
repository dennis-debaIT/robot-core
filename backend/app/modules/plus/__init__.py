"""Modul „Erika Plus“: Erika denkt mit. Alles hier braucht eine Lizenz (app/services/premium.py).

* ``character.py``    – Charakter: herzlich, trocken, frech, norddeutsch
* ``wishes.py``       – freie Wünsche („Mach es gemütlich“): Vorschlag, Rückfrage, Lernen, „wie vorher“
* ``moderation.py``   – Morgensendung aus Wetter, Terminen und Hausdaten
* ``stories.py``      – Gutenachtgeschichten mit den Namen aus dem Haus, mit Fortsetzung
* ``week_review.py``  – Wochenrückblick, auf Nachfrage und sonntags

Grundsatz: Zahlen, Namen und Aktionen kommen immer aus festem Code; das Sprachmodell formuliert nur. Alles funktioniert auch
ohne Sprachmodell (feste Fassungen im Wechsel) und in Haushalten, denen Geräte fehlen."""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .character import CHARACTERS
from .loop import week_review_loop
from .router import router


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    who = str(section.get("character") or "normal")
    at = str(section.get("week_review_time") or "18:30")
    ok = len(at) == 5 and at[2] == ":" and at.replace(":", "").isdigit() and int(at[:2]) < 24 and int(at[3:]) < 60
    return {
        "character": who if who in CHARACTERS else "normal",
        "moderation": bool(section.get("moderation", True)),
        "week_review": bool(section.get("week_review", True)),
        "week_review_time": at if ok else "18:30",
    }


MODULE = ModuleSpec(
    id="plus",
    name="Erika Plus",
    routers=(router,),
    loops=(week_review_loop,),
    config_defaults={"character": "normal", "moderation": True, "week_review": True, "week_review_time": "18:30"},
    normalize_config=normalize_config,
)
