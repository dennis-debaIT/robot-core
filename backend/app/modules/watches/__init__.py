"""Wächter: Erinnerungen mit Bedingung („sag Bescheid, wenn Diesel unter 2 Euro
fällt“, „… wenn die Waschmaschine fertig ist“, „… wenn das Garagentor offen ist“).

* ``service.py`` – anlegen, prüfen, auslösen (als normale Erinnerung)
* ``tools.py``   – Werkzeuge ``erinnern_wenn`` / ``waechter_loeschen``
* ``loop.py``    – Prüfung jede Minute
* Lagebild: aktive Wächter, damit Erika weiß, worauf sie wartet
"""
from __future__ import annotations

from app.modules import ModuleSpec

from .loop import watches_loop
from .service import situation_line
from .tools import tools as _tools

MODULE = ModuleSpec(
    id="watches",
    name="Wächter",
    loops=(watches_loop,),
    config_defaults={"enabled": True},
    tools=_tools,
    context=situation_line,
)
