"""Wetter-Modul: Wetter-Widget auf dem Display.

* ``router.py`` – ``/weather`` (Offline-Stand bis 24 h)

Die Wetterdaten selbst holt ``app/search/providers/weather.py`` (Open-Meteo,
yr.no, OpenWeatherMap), weil auch die Sprachabfrage sie braucht.
Konfiguration: ``config["weather"]``; der alte Ort ``system.weather`` wird in
``IntegrationConfigService`` übernommen.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .context import highlight, situation_line
from .router import router

PROVIDERS = ("open_meteo", "yrno", "openweathermap")
_SHOW_FLAGS = ("show_feels_like", "show_wind", "show_humidity", "show_precipitation", "show_minmax",
               "show_hourly", "show_hourly_temperature", "show_hourly_precip_probability",
               "show_hourly_precipitation", "show_hourly_wind")


def normalize_config(data: dict[str, Any]) -> dict[str, Any]:
    def _int(key: str, default: int, minimum: int, maximum: int) -> int:
        try:
            parsed = int(data.get(key, default))
        except (TypeError, ValueError):
            parsed = default
        return max(minimum, min(parsed, maximum))

    provider = str(data.get("provider") or "open_meteo").strip()
    if provider not in PROVIDERS:
        provider = "open_meteo"
    result: dict[str, Any] = {
        "enabled": bool(data.get("enabled", True)),
        "provider": provider,
        "api_key": str(data.get("api_key") or "").strip(),
        "hourly_past_hours": _int("hourly_past_hours", 0, 0, 12),
        "hourly_future_hours": _int("hourly_future_hours", 5, 1, 24),
    }
    for flag in _SHOW_FLAGS:
        result[flag] = bool(data.get(flag, True))
    return result


MODULE = ModuleSpec(
    id="weather",
    name="Wetter",
    routers=(router,),
    config_defaults={
        "enabled": True,
        "provider": "open_meteo",
        "api_key": "",
        "hourly_past_hours": 0,
        "hourly_future_hours": 5,
        "show_feels_like": True,
        "show_wind": True,
        "show_humidity": True,
        "show_precipitation": True,
        "show_minmax": True,
        "show_hourly": True,
    },
    normalize_config=normalize_config,
    context=situation_line,
    highlight=highlight,
)
