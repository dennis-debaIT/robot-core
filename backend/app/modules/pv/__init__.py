"""PV-Modul: Photovoltaik-Anzeige (Leistung, Tagesertrag, Batterie, Netz).

Router (``/ha/pv/*``), Schnell-Sync-Loop, Standard-Konfiguration,
Bereinigung und Display-Schalter liegen hier (vorher main.py,
IntegrationConfigService, content.py). ``app/services/pv_service.py`` bleibt
in ``app/services`` (auch von Insights/Begrüßung genutzt). Die
PV-Statistik (``stats.py``, ``/ha/pv/history``) ist Plus: der Community-Build
löscht die Datei, dann fehlt nur dieser Endpunkt.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import pv_fast_sync_loop
from .context import situation_line
from .router import router

try:  # Plus: PV-Statistik
    from .stats import router as _stats_router
    _ROUTERS: tuple = (router, _stats_router)
except ImportError:
    _ROUTERS = (router,)

SENSOR_KEYS = ("power", "daily", "temperature", "last_update", "grid", "battery_power",
               "daily_consumption", "daily_feed_in")
WIDGET_FIELDS = (("power", True), ("house_consumption", True), ("grid", True), ("daily", True),
                 ("battery", True), ("temperature", False))


def normalize_config(pv: dict[str, Any]) -> dict[str, Any]:
    from app.modules.energy import sanitize_tariff_ct, sanitize_tariff_eur_year
    pv["enabled"] = bool(pv.get("enabled", False))
    pv["provider"] = str(pv.get("provider") or "solarman").strip()
    sensors = pv.get("sensors") if isinstance(pv.get("sensors"), dict) else {}
    for k in SENSOR_KEYS:
        sensors[k] = str(sensors.get(k) or "").strip()
    pv["sensors"] = sensors
    wf = pv.get("widget_fields") if isinstance(pv.get("widget_fields"), dict) else {}
    for k, default in WIDGET_FIELDS:
        wf[k] = bool(wf.get(k, default))
    pv["widget_fields"] = wf
    tariffs = pv.get("tariffs") if isinstance(pv.get("tariffs"), dict) else {}
    tariffs["feed_in_ct"] = sanitize_tariff_ct(tariffs.get("feed_in_ct"))
    tariffs["grid_price_ct"] = sanitize_tariff_ct(tariffs.get("grid_price_ct"))
    tariffs["base_price_eur_year"] = sanitize_tariff_eur_year(tariffs.get("base_price_eur_year"))
    tariffs["extra_fees_eur_year"] = sanitize_tariff_eur_year(tariffs.get("extra_fees_eur_year"))
    pv["tariffs"] = tariffs
    return pv


def _tools(config: dict[str, Any]) -> list:
    from app.services.equipment import energy_config
    if not energy_config(config):               # ein Stromzähler ohne Solaranlage genügt
        return []
    from app.brain.history_tools import ENERGY_TOOL
    return [ENERGY_TOOL]


MODULE = ModuleSpec(
    id="pv",
    name="PV",
    routers=_ROUTERS,
    loops=(pv_fast_sync_loop,),
    config_defaults={
        "enabled": False,
        "provider": "solarman",
        "sensors": {
            "power":       "sensor.solarman_total_ac_output_power_active",
            "daily":       "sensor.solarman_daily_production",
            "temperature": "sensor.solarman_radiator_temperature",
            "last_update": "sensor.solarman_status_lastupdate",
        },
        "tariffs": {
            "feed_in_ct":   0.0,
            "grid_price_ct": 0.0,
            "base_price_eur_year": 0.0,
            "extra_fees_eur_year": 0.0,
        },
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("pv") or {}).get("enabled", False)),
    context=situation_line,
    tools=_tools,
)
