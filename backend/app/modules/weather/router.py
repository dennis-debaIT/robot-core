from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.services import last_good as _last_good
from app.services.integration_config_service import IntegrationConfigService

router = APIRouter()


def _alerts() -> list[dict[str, Any]]:
    """Amtliche Warnungen für das Zuhause, für die Wetterkarte auf Display und App."""
    try:
        from app.modules.storm import service
        return service.display(IntegrationConfigService().get_config())
    except Exception:  # noqa: BLE001 — das Wetter selbst zeigt sich auch ohne
        return []


@router.get("/weather")
def get_weather_display(location: str | None = None) -> dict[str, Any]:
    from app.search.providers.weather import get_weather_display_data

    config = IntegrationConfigService().get_weather_config()
    if not config.get("enabled", True):
        return {"enabled": False}
    key = "weather:" + (location or "").strip().lower()
    result = get_weather_display_data(config, location)
    if result:
        _last_good.remember(key, result)
        return {**result, "alerts": _alerts()} if key == "weather:" else result
    # Internet weg: letzten Stand (max. 24 h) mit Zeitstempel statt Fehler
    if key == "weather:":                   # Ein fremder Ort, nach dem einmal jemand fragt, ist kein Ausfall: danach fragt nie wieder wer
        _last_good.mark_failed(key, "Wetter", "api.open-meteo.com")
    stale = _last_good.recall(key, max_age_s=24 * 3600)
    if stale:
        return {**stale, "alerts": _alerts()} if key == "weather:" else stale
    return {"enabled": True, "error": "unavailable"}
