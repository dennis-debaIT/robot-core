from __future__ import annotations

from typing import Any

from app.services.homeassistant_service import HomeAssistantService

PV_PROVIDERS: dict[str, dict[str, Any]] = {
    "solarman": {
        "label": "Solarman",
        "sensors": {
            "power":       "sensor.solarman_total_ac_output_power_active",
            "daily":       "sensor.solarman_daily_production",
            "temperature": "sensor.solarman_radiator_temperature",
            "last_update": "sensor.solarman_status_lastupdate",
            "battery":        "",
            "grid":           "",
            "battery_power":  "",
        },
    },
    "fronius": {
        "label": "Fronius Solar.web",
        "sensors": {
            "power":       "",
            "daily":       "",
            "temperature": "",
            "last_update": "",
            "battery":        "",
            "grid":           "",
            "battery_power":  "",
        },
    },
    "sma": {
        "label": "SMA",
        "sensors": {
            "power":       "",
            "daily":       "",
            "temperature": "",
            "last_update": "",
            "battery":        "",
            "grid":           "",
            "battery_power":  "",
        },
    },
    "enphase": {
        "label": "Enphase",
        "sensors": {
            "power":       "",
            "daily":       "",
            "temperature": "",
            "last_update": "",
            "battery":        "",
            "grid":           "",
            "battery_power":  "",
        },
    },
    "custom": {
        "label": "Benutzerdefiniert",
        "sensors": {
            "power":       "",
            "daily":       "",
            "temperature": "",
            "last_update": "",
            "battery":        "",
            "grid":           "",
            "battery_power":  "",
        },
    },
}


def _safe_float(v: Any) -> float | None:
    try:
        f = float(v)
        return None if f != f else f
    except (TypeError, ValueError):
        return None


class PvService:
    def __init__(self, ha: HomeAssistantService | None = None) -> None:
        self.ha = ha or HomeAssistantService()

    def get_state(self, sensors: dict[str, str]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, entity_id in sensors.items():
            if not entity_id:
                continue
            state = self.ha.get_state(entity_id)
            if state:
                result[key] = {
                    "value": state.get("state"),
                    "unit":  (state.get("attributes") or {}).get("unit_of_measurement", ""),
                    "entity_id": entity_id,
                }

        _fill_from_last_good(result, sensors)

        # Hausverbrauch berechnen wenn PV-Leistung + Netz-Sensor vorhanden
        # grid:         positiv = Einspeisung (Export), negativ = Netzbezug (Import)
        # battery_power: positiv = Laden (Batterie zieht Strom), negativ = Entladen
        pv_w      = _safe_float((result.get("power")         or {}).get("value"))
        grid_w    = _safe_float((result.get("grid")          or {}).get("value"))
        bat_w     = _safe_float((result.get("battery_power") or {}).get("value"))
        if grid_w is not None:
            # house = PV-Eingang − Batterieladung − Netzeinspeisung + Netzbezug
            # pv_w kann None sein (Sensor unavailable z.B. offline-Balkonkraftwerk) → als 0 behandeln
            house = (pv_w or 0.0) - (bat_w or 0.0) - grid_w
            result["house_consumption"] = {
                "value": str(round(max(0.0, house))),
                "unit": "W",
                "computed": True,
            }

        return result


# HA meldet einzelne PV-Sensoren gelegentlich kurz als nicht verfügbar. Dann
# den letzten Wert zeigen — aber nur kurz, weil Leistungswerte schnell veralten.
# Nur im Arbeitsspeicher: PV wird alle paar Sekunden abgefragt, ständige
# Schreibzugriffe auf die SD-Karte wären es nicht wert.
_PV_FIELD_MAX_AGE_S = 15 * 60
_pv_last: dict[str, tuple[Any, float]] = {}   # key -> (wert, zeitpunkt)


def _fill_from_last_good(result: dict[str, Any], sensors: dict[str, str]) -> None:
    import time as _time
    now = _time.time()
    for key, val in result.items():
        _pv_last[key] = (val, now)
    for key, entity_id in sensors.items():
        if not entity_id or key in result:
            continue
        hit = _pv_last.get(key)
        if hit and now - hit[1] <= _PV_FIELD_MAX_AGE_S:
            result[key] = hit[0]
