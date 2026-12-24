"""Was in diesem Haushalt eingerichtet ist.

Nicht jeder hat eine Solaranlage, nicht jede Solaranlage einen Speicher, und mancher nur einen Saugroboter
oder gar nichts. Feste Antworten fragen hier nach, statt etwas vorauszusetzen."""
from __future__ import annotations

from typing import Any


def config() -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService
    return IntegrationConfigService().get_config() or {}


def _on(cfg: dict[str, Any], module: str, default: bool = True) -> dict[str, Any]:
    """Konfiguration des Moduls, leer wenn ausgeschaltet."""
    section = cfg.get(module) or {}
    return section if section.get("enabled", default) else {}


def solar(cfg: dict[str, Any]) -> bool:
    s = _on(cfg, "pv", False).get("sensors") or {}
    return bool(s.get("power") or s.get("daily"))


def house_battery(cfg: dict[str, Any]) -> bool:
    return bool((_on(cfg, "pv", False).get("sensors") or {}).get("battery"))


def meter(cfg: dict[str, Any]) -> str:
    """Leistungssensor des Stromzählers, auch ohne Solaranlage."""
    own = str((_on(cfg, "pv", False).get("sensors") or {}).get("grid") or "")
    return own or next((str(s.get("entity_id")) for s in _on(cfg, "energy", False).get("sensors") or []
                        if isinstance(s, dict) and s.get("role") == "grid" and s.get("entity_id")), "")


def feeds_in(cfg: dict[str, Any]) -> bool:
    return solar(cfg) and bool((_on(cfg, "pv", False).get("sensors") or {}).get("grid"))


def energy_config(cfg: dict[str, Any]) -> dict[str, Any] | None:
    """Konfiguration für die Strombilanz. Ohne Solaranlage reicht der Zähler: dann ist alles Bezug."""
    if _on(cfg, "pv", False):
        return cfg
    grid = meter(cfg)
    return {**cfg, "pv": {"enabled": True, "sensors": {"grid": grid}, "only_meter": True}} if grid else None


def vehicles(cfg: dict[str, Any]) -> bool:
    return any(isinstance(v, dict) and str(v.get("label") or "").strip() for v in _on(cfg, "vehicles").get("items") or [])


def waste(cfg: dict[str, Any]) -> bool:
    w = _on(cfg, "waste", False)
    return bool(w.get("calendar_entity") or w.get("bins"))


def fuel(cfg: dict[str, Any]) -> bool:
    f = _on(cfg, "fuel_prices")
    return bool(f.get("selected_station_id") or f.get("selected_entities"))


def chores(cfg: dict[str, Any]) -> bool:
    try:
        import app.modules.chores.service  # noqa: F401 — fehlt in der kostenlosen Fassung
    except ImportError:
        return False
    return bool(_on(cfg, "chores"))


def printer(cfg: dict[str, Any]) -> bool:
    return bool(_on(cfg, "printer", False))


def radio(cfg: dict[str, Any]) -> bool:
    return bool(_on(cfg, "radio"))


def news(cfg: dict[str, Any]) -> bool:
    return bool(_on(cfg, "news"))


def cameras(cfg: dict[str, Any]) -> bool:
    return bool(_on(cfg, "cameras").get("selected_entities"))


def home_assistant() -> str:
    """„fehlt“ (nie eingerichtet), „weg“ (antwortet nicht) oder „da“."""
    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as R
    from app.services.homeassistant_service import HomeAssistantService
    runtime = R.get_config() or {}
    if not (runtime.get("token") or runtime.get("password")):
        return "fehlt"
    return "da" if HomeAssistantService().get_states() else "weg"


def lights() -> bool:
    from app.search.providers.homeassistant import HomeAssistantProvider
    return bool(HomeAssistantProvider().get_lights())


def robots(cfg: dict[str, Any], domain: str = "vacuum") -> list[dict[str, Any]]:
    from app.services.robot_service import RobotService
    return [r for r in RobotService().list_robots_with_config(cfg) if r.get("domain") == domain]
