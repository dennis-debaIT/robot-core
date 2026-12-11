"""Geräte-fertig-Modul: Erika sagt an, wenn Waschmaschine, Trockner,
Spülmaschine & Co. fertig sind (Leistung über smarte Steckdose oder
Status-Sensor aus Home Assistant). Konfiguration in ``config["appliances"]``.
"""
from __future__ import annotations

from app.modules import ModuleSpec

from .loop import appliances_loop
from .router import router
from .service import normalize_config

MODULE = ModuleSpec(
    id="appliances",
    name="Geräte fertig",
    routers=(router,),
    loops=(appliances_loop,),
    config_defaults={"enabled": False, "devices": []},
    normalize_config=normalize_config,
)
