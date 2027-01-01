"""Störungsübersicht: eine Liste mit allem, was gerade nicht läuft, jeweils mit dem nächsten Handgriff.

Sammelt nur, was Erika ohnehin weiß (Ausfälle, Roboterfehler, Steckdosen, Batterien, Dienste), und meldet selbst nichts: Pushes
kommen wie bisher von ``outage_alerts`` und ``plugs``. Läuft alles, ist am Display und in der App nichts davon zu sehen."""
from __future__ import annotations

from app.modules import ModuleSpec

from .router import router

MODULE = ModuleSpec(id="faults", name="Störungsübersicht", routers=(router,))
