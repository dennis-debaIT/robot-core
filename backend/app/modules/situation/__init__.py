"""Modul „Lagebild“: Einstellungen und Admin-Seite für das Lagebild, das das
Sprachmodell in jedem Gespräch bekommt (Datum, Uhrzeit, Wetter, Termine …).

* Das Lagebild selbst baut ``app/services/situation_service.py`` aus den
  ``ModuleSpec.context``-Zeilen der Module.
* ``config["situation"]``: ``enabled`` (alles an/aus) und ``sources``
  (``{quelle: bool}``, fehlende Quelle = an). Wichtig, weil das Sprachmodell
  in der Cloud laufen kann (z. B. Groq): hier legt der Haushalt fest, was
  dorthin geht.
* ``router.py``: ``/situation/sources`` und ``/situation/preview``
* ``web/admin.js``: Seite „Lagebild“ unter „Erweiterungen“ mit Vorschau
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    raw = section.get("sources")
    sources = {
        str(k).strip(): bool(v)
        for k, v in (raw.items() if isinstance(raw, dict) else [])
        if str(k).strip()
    }
    return {"enabled": bool(section.get("enabled", True)), "sources": sources}


MODULE = ModuleSpec(
    id="situation",
    name="Lagebild",
    routers=(router,),
    config_defaults={"enabled": True, "sources": {}},
    normalize_config=normalize_config,
)
