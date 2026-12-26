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
        # Leistungen einheitlich in Watt: Ein Zähler in kW machte aus 0,405 kW „0 W Verbrauch“
        from app.services import power_history
        for key in ("power", "grid", "battery_power"):
            entry = result.get(key)
            value = _safe_float((entry or {}).get("value"))
            if value is not None and str(entry.get("unit") or "W") != "W":
                result[key] = {**entry, "value": f"{value * power_history.scale(entry.get('unit')):g}", "unit": "W"}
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


# Fällt der Wechselrichter in HA aus („unavailable"), den letzten guten Wert
# zeigen — mit stale/as_of, damit das Display „Stand 10:15" anzeigen kann.
# Im Arbeitsspeicher (PV wird alle paar Sekunden abgefragt, ständige SD-Schreib-
# zugriffe wären es nicht wert). Nach einem Neustart ist der Speicher leer: dann
# einmalig (max. alle 5 Min je Sensor) den letzten guten Wert aus der HA-Historie.
_PV_FIELD_MAX_AGE_S = 6 * 60 * 60
_PV_HISTORY_RETRY_S = 5 * 60
_PV_BAD_VALUES = {"unavailable", "unknown", "none", "null", ""}
_pv_last: dict[str, tuple[Any, float]] = {}   # key -> (wert, zeitpunkt)
_pv_history_tried: dict[str, float] = {}      # entity_id -> letzter Versuch


def _pv_value_ok(val: Any) -> bool:
    return isinstance(val, dict) and str(val.get("value", "")).strip().casefold() not in _PV_BAD_VALUES


def _pv_last_from_history(entity_id: str, now: float) -> tuple[Any, float] | None:
    from datetime import datetime, timedelta
    if now - _pv_history_tried.get(entity_id, 0.0) < _PV_HISTORY_RETRY_S:
        return None
    _pv_history_tried[entity_id] = now
    try:
        from app.search.providers.homeassistant import HomeAssistantProvider
        end = datetime.now().astimezone()
        rows = HomeAssistantProvider().get_history(entity_id, end - timedelta(hours=6), end, chunk_hours=6) or []
    except Exception:
        return None
    # Zeitpunkt = bis wann der Wert galt (Beginn des Ausfalls danach), nicht
    # wann er sich zuletzt geändert hat — ein Akku bleibt oft stundenlang bei 3 %.
    valid_until: str | None = None
    for row in reversed(rows):
        state = str(row.get("state", "")).strip()
        if state.casefold() in _PV_BAD_VALUES:
            valid_until = row.get("last_changed")
            continue
        try:
            ts = datetime.fromisoformat(str(valid_until or row.get("last_changed", "")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
        unit = (row.get("attributes") or {}).get("unit_of_measurement", "")
        return {"value": state, "unit": unit, "entity_id": entity_id}, ts
    return None


def _fill_from_last_good(result: dict[str, Any], sensors: dict[str, str]) -> None:
    import time as _time
    from datetime import datetime
    now = _time.time()
    broken: dict[str, Any] = {}
    for key in list(result):
        val = result[key]
        if _pv_value_ok(val):
            _pv_last[key] = (val, now)
        else:
            broken[key] = result.pop(key)
    for key, entity_id in sensors.items():
        if not entity_id or key in result:
            continue
        hit = _pv_last.get(key)
        if not (hit and now - hit[1] <= _PV_FIELD_MAX_AGE_S):
            hit = _pv_last_from_history(entity_id, now)
            if hit:
                if broken.get(key, {}).get("unit") and not hit[0].get("unit"):
                    hit = ({**hit[0], "unit": broken[key]["unit"]}, hit[1])
                _pv_last[key] = hit
        if hit and now - hit[1] <= _PV_FIELD_MAX_AGE_S:
            stale = now - hit[1] > 120   # kurze Aussetzer nicht als „alt" markieren
            result[key] = {**hit[0], "stale": stale,
                           "as_of": datetime.fromtimestamp(hit[1]).astimezone().isoformat(timespec="seconds")} \
                if stale else hit[0]
        elif key in broken:
            result[key] = broken[key]
