"""Modul „Lagebild“: Einstellungen und Admin-Seite für das Lagebild, das das
Sprachmodell in jedem Gespräch bekommt (Datum, Uhrzeit, Wetter, Termine …).

* Das Lagebild selbst baut ``app/services/situation_service.py`` aus den
  ``ModuleSpec.context``-Zeilen der Module.
* ``config["situation"]``: ``enabled`` (alles an/aus) und ``sources``
  (``{quelle: bool}``, fehlende Quelle = an). Wichtig, weil das Sprachmodell
  in der Cloud laufen kann (z. B. Groq): hier legt der Haushalt fest, was
  dorthin geht.
* ``config["situation"]["actions_enabled"]`` / ``["actions"]``: Werkzeuge,
  mit denen Erika im Gespräch handelt (``app/brain/tools.py``)
* ``router.py``: ``/situation/sources``, ``/situation/preview``,
  ``/situation/actions``
* ``web/admin.js``: Seite „Lagebild“ unter „Erweiterungen“ mit Vorschau
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router


def _switches(raw: Any) -> dict[str, bool]:
    return {
        str(k).strip(): bool(v)
        for k, v in (raw.items() if isinstance(raw, dict) else [])
        if str(k).strip()
    }


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    return {
        "enabled": bool(section.get("enabled", True)),
        "sources": _switches(section.get("sources")),
        "actions_enabled": bool(section.get("actions_enabled", True)),
        "actions": _switches(section.get("actions")),
    }


MODULE = ModuleSpec(
    id="situation",
    name="Lagebild & Aktionen",
    routers=(router,),
    config_defaults={"enabled": True, "sources": {}, "actions_enabled": True, "actions": {}},
    normalize_config=normalize_config,
)
