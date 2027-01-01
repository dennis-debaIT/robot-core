"""Strom je Gerät: Steckdosen mit Strommessung finden, den üblichen Verbrauch lernen, Auffälliges melden.

* ``find.py``    – welche Steckdosen es gibt, was daran hängt (Name, Art, seit wann)
* ``learn.py``   – reine Rechnung aus Stundenwerten: üblich, Kosten, Auffälligkeiten (ohne Home Assistant testbar)
* ``service.py`` – Stundenwerte holen, melden, Zeilen für Display, Admin und Sprache

Ohne messende Steckdose tut das Modul nichts und meldet nichts."""
from __future__ import annotations

from app.modules import ModuleSpec

from .find import normalize_config
from .loop import plugs_loop
from .router import router

MODULE = ModuleSpec(
    id="plugs",
    name="Strom je Gerät",
    routers=(router,),
    loops=(plugs_loop,),
    config_defaults={"enabled": True, "alerts": True, "devices": {}},
    normalize_config=normalize_config,
)
