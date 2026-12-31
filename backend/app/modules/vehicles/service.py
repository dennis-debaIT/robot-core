from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection
from app.services.homeassistant_service import HomeAssistantService


_DE_WEEKDAYS_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
_DE_MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun",
                    "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]


_plugs: dict[str, tuple[float, str]] = {}


def find_plug_entity(item: dict[str, Any]) -> str:
    """Stecker-Sensor: der eingestellte, sonst der vom selben Gerät in Home Assistant. Ohne ihn bot das Display „Laden starten“ an,
    obwohl kein Kabel steckte und Home Assistant das wusste (26.12.2026)."""
    chosen = str(item.get("plug_entity") or "").strip()
    anchor = str(item.get("charging_entity") or item.get("battery_entity") or "").strip().replace("'", "")
    if chosen or not anchor or not item.get("ev_profile_enabled"):
        return chosen
    at, hit = _plugs.get(anchor, (-1e9, ""))
    if time.monotonic() - at < (6 * 3600 if hit else 600):
        return hit
    found = ""
    try:
        from app.search.providers.homeassistant import HomeAssistantProvider
        raw = HomeAssistantProvider()._post("/template", {"template": (
            "{% set ns = namespace(b='', s='') %}{% for e in device_entities(device_id('" + anchor + "')) %}"
            "{% if e.startswith('binary_sensor.') and state_attr(e, 'device_class') == 'plug' %}{% set ns.b = e %}"
            "{% elif e.startswith('sensor.') and 'unplugged' in (state_attr(e, 'options') or []) %}{% set ns.s = e %}{% endif %}{% endfor %}"
            "{{ (ns.b or ns.s) | tojson }}")})      # ohne tojson verwirft _post die Antwort
        found = str(raw or "").strip().strip('"')
        found = found if re.fullmatch(r"(?:binary_)?sensor\.[a-z0-9_]+", found) else ""
    except Exception:  # noqa: BLE001 — dann bleibt der Stecker unbekannt
        found = ""
    _plugs[anchor] = (time.monotonic(), found)
    return found


def is_unplugged(state: Any) -> bool:
    """Nur wenn der Sensor es ausdrücklich meldet; „unknown“ heißt nicht abgesteckt."""
    return str(state or "").strip().lower() in ("off", "unplugged", "disconnected", "not_connected", "false", "0")


class VehicleService:
    def __init__(self, ha: HomeAssistantService | None = None) -> None:
        self.ha = ha or HomeAssistantService()

    @staticmethod
    def default_vehicle() -> dict[str, Any]:
        return {
            "id": "fahrzeug_1",
            "label": "Fahrzeug 1",
            "enabled": True,
            "location_entity": "",
            "odometer_entity": "",
            "activity_entity": "",
            "ev_profile_enabled": False,
            "battery_entity": "",
            "range_entity": "",
            "fuel_level_entity": "",
            "adblue_level_entity": "",
            "charging_entity": "",
            "remaining_charge_time_entity": "",
            "plug_entity": "",
            "stop_charging_button_entity": "",
            "start_charging_button_entity": "",
            "climate_button_entity": "",
            "battery_capacity_kwh": None,
        }

    @staticmethod
    def from_ev_vehicle(vehicle: dict[str, Any]) -> dict[str, Any]:
        default = VehicleService.default_vehicle()
        merged = {**default, **(vehicle or {})}
        merged["enabled"] = True
        merged["ev_profile_enabled"] = True
        return merged

    def list_vehicles(self, config: dict[str, Any]) -> dict[str, Any]:
        vehicle_configs = self._vehicle_configs(config)
        from .carfile import connected            # Autos ohne Verbindung stehen nur in der Auto-Akte: hier geht es um Werte
        vehicles = [self._resolve_vehicle(item) for item in vehicle_configs if connected(item)]
        vehicles = [item for item in vehicles if item]
        return {"enabled": bool((config.get("vehicles") or {}).get("enabled", True)), "vehicles": vehicles}

    def record_charging(self, config: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc)
        cutoff_charging = now - timedelta(days=35)
        with get_connection() as conn:
            for vehicle_cfg in self._vehicle_configs(config):
                if not vehicle_cfg.get("enabled", True) or not vehicle_cfg.get("ev_profile_enabled"):
                    continue
                battery_entity = self._read_entity(vehicle_cfg.get("battery_entity"))
                if not battery_entity:
                    continue
                try:
                    battery_pct = float(battery_entity["state"])
                except (TypeError, ValueError):
                    continue
                charging_entity = self._read_entity(vehicle_cfg.get("charging_entity"))
                plug_entity = self._read_entity(find_plug_entity(vehicle_cfg))
                is_charging_bool = self._is_charging_state((charging_entity or {}).get("state", ""))
                plug_connected_bool = (
                    self._is_plug_connected_state((plug_entity or {}).get("state", ""))
                    if plug_entity else is_charging_bool
                )
                is_charging = int(is_charging_bool)
                plug_connected = int(plug_connected_bool)
                try:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO vehicle_charging_history(
                            vehicle_id, battery_pct, is_charging, plug_connected, recorded_at, imported_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (vehicle_cfg["id"], battery_pct, is_charging, plug_connected,
                         now.replace(microsecond=0).isoformat(), now.isoformat()),
                    )
                except Exception:
                    pass
                try:
                    self._update_charging_daily(conn, vehicle_cfg["id"], now)
                except Exception:
                    pass
            conn.execute(
                "DELETE FROM vehicle_charging_history WHERE recorded_at < ?",
                (cutoff_charging.isoformat(),),
            )

    @staticmethod
    def _local_tz():
        import os
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            return ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
        except ZoneInfoNotFoundError:
            return timezone.utc

    @staticmethod
    def _day_key(recorded_at: str, tz) -> str | None:
        try:
            dt = datetime.fromisoformat(recorded_at)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(tz).strftime("%Y-%m-%d")
        except Exception:
            return None

    # Schwankungen unter 1 %-Punkt gelten als Messrauschen, nicht als Laden
    CHARGE_NOISE_PCT = 1.0

    @classmethod
    def charged_from_series(cls, vals: list[float], noise: float | None = None) -> float:
        """Geladene Prozentpunkte eines Tages: Summe der Anstiege der
        SoC-Reihe (zeitlich sortiert). Früher max−min — das zählte Fahrten
        (Entladen) mit und übersah zweimaliges Laden am selben Tag. Kleine
        Zacken (< ``noise``) unterbrechen einen Anstieg nicht und zählen
        nicht als eigener Anstieg."""
        noise = cls.CHARGE_NOISE_PCT if noise is None else noise
        if not vals:
            return 0.0
        total = 0.0
        low = high = float(vals[0])
        for raw in vals[1:]:
            v = float(raw)
            if v >= high:
                high = v
            elif high == low:
                low = high = v          # fällt weiter (Fahrt) — Startpunkt mitziehen
            elif high - v >= noise:
                if high - low >= noise:  # echter Abfall nach einem Anstieg: Segment abschließen
                    total += high - low
                low = high = v
            # sonst: Rauschen unterhalb des Hochpunkts — ignorieren
        if high - low >= noise:
            total += high - low
        return round(total, 1)

    @classmethod
    def _upsert_daily(cls, conn, vehicle_id: str, day: str, vals: list[float], now: datetime) -> None:
        if not vals:
            return
        lo, hi = min(vals), max(vals)
        conn.execute(
            """
            INSERT OR REPLACE INTO vehicle_charging_daily(
                vehicle_id, day, min_pct, max_pct, charged_pct, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (vehicle_id, day, round(lo, 1), round(hi, 1), cls.charged_from_series(vals), now.isoformat()),
        )

    def _update_charging_daily(self, conn, vehicle_id: str, now: datetime) -> None:
        tz = self._local_tz()
        has_any = conn.execute(
            "SELECT 1 FROM vehicle_charging_daily WHERE vehicle_id = ? LIMIT 1",
            (vehicle_id,),
        ).fetchone()
        if not has_any:
            # Einmaliger Backfill aus vorhandener Rohhistorie (≤35 Tage)
            rows = conn.execute(
                """
                SELECT battery_pct, recorded_at FROM vehicle_charging_history
                WHERE vehicle_id = ? ORDER BY recorded_at ASC
                """,
                (vehicle_id,),
            ).fetchall()
            by_day: dict[str, list[float]] = {}
            for row in rows:
                day = self._day_key(row["recorded_at"], tz)
                if day:
                    by_day.setdefault(day, []).append(float(row["battery_pct"]))
            for day, vals in by_day.items():
                self._upsert_daily(conn, vehicle_id, day, vals, now)
        else:
            # Inkrementell: heutigen Tag neu berechnen
            today_key = now.astimezone(tz).strftime("%Y-%m-%d")
            start_of_today_utc = now.astimezone(tz).replace(
                hour=0, minute=0, second=0, microsecond=0
            ).astimezone(timezone.utc)
            rows = conn.execute(
                """
                SELECT battery_pct FROM vehicle_charging_history
                WHERE vehicle_id = ? AND recorded_at >= ?
                ORDER BY recorded_at ASC
                """,
                (vehicle_id, start_of_today_utc.isoformat()),
            ).fetchall()
            self._upsert_daily(conn, vehicle_id, today_key, [float(r["battery_pct"]) for r in rows], now)

    def charging_history(self, vehicle_id: str, period: str = "7days", battery_entity: str = "") -> dict[str, Any]:
        tz = self._local_tz()
        now = datetime.now(tz)

        if period == "year":
            return self._charging_history_year(vehicle_id, now)

        if period == "month":
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            days_count = (now - start).days + 1
            labels   = [(start + timedelta(days=i)).strftime("%d.%m") for i in range(days_count)]
            day_keys = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days_count)]
        else:
            start    = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
            # deutsche Kurz-Wochentage statt locale-abhängigem %a (im Container englisch)
            labels   = [f"{_DE_WEEKDAYS_SHORT[d.weekday()]} {d:%d.%m}"
                        for d in (now - timedelta(days=6 - i) for i in range(7))]
            day_keys = [(now - timedelta(days=6 - i)).strftime("%Y-%m-%d") for i in range(7)]

        start_utc = start.astimezone(timezone.utc)
        now_utc   = now.astimezone(timezone.utc)

        # ── Primär: gepflegtes Tages-Aggregat ───────────────────
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT day, min_pct, max_pct, charged_pct FROM vehicle_charging_daily
                WHERE vehicle_id = ? AND day >= ?
                """,
                (vehicle_id, day_keys[0]),
            ).fetchall()
        daily_agg = {row["day"]: row for row in rows}

        # ── Fallback: HA-History für Tage ohne Aggregat ─────────
        # (z.B. neu hinzugefügtes Fahrzeug oder direkt nach Deploy,
        # bevor der erste Poll das Aggregat befüllt hat)
        by_day: dict[str, list[tuple[str, float]]] = {}
        missing_days = [dk for dk in day_keys if dk not in daily_agg]
        if battery_entity and missing_days:
            try:
                from app.search.providers.homeassistant import HomeAssistantProvider
                ha = HomeAssistantProvider()
                states = ha.get_history(battery_entity, start_utc, now_utc)
                for s in states:
                    try:
                        v = float(s.get("state", ""))
                    except (TypeError, ValueError):
                        continue
                    raw_ts = s.get("last_changed") or s.get("last_updated") or ""
                    day = self._day_key(raw_ts, tz)
                    if day in missing_days:
                        by_day.setdefault(day, []).append((raw_ts, v))
            except Exception:
                pass

        min_pct, max_pct, charged_pct = [], [], []
        for dk in day_keys:
            if dk in daily_agg:
                row = daily_agg[dk]
                min_pct.append(row["min_pct"])
                max_pct.append(row["max_pct"])
                charged_pct.append(row["charged_pct"])
                continue
            vals = [v for _ts, v in sorted(by_day.get(dk, []), key=lambda item: item[0])]
            if vals:
                lo, hi = min(vals), max(vals)
                min_pct.append(round(lo, 1))
                max_pct.append(round(hi, 1))
                charged_pct.append(self.charged_from_series(vals))
            else:
                min_pct.append(None)
                max_pct.append(None)
                charged_pct.append(None)

        return {
            "vehicle_id": vehicle_id,
            "period": period,
            "labels": labels,
            "min_pct": min_pct,
            "max_pct": max_pct,
            "charged_pct": charged_pct,
        }

    def _charging_history_year(self, vehicle_id: str, now: datetime) -> dict[str, Any]:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT day, min_pct, max_pct, charged_pct FROM vehicle_charging_daily
                WHERE vehicle_id = ? AND day LIKE ?
                """,
                (vehicle_id, f"{now.year}-%"),
            ).fetchall()

        monthly: dict[int, dict[str, Any]] = {}
        for row in rows:
            month = int(row["day"][5:7])
            entry = monthly.setdefault(month, {"min": [], "max": [], "charged": 0.0})
            entry["min"].append(row["min_pct"])
            entry["max"].append(row["max_pct"])
            entry["charged"] += row["charged_pct"]

        labels, min_pct, max_pct, charged_pct = [], [], [], []
        for month in sorted(monthly):
            labels.append(_DE_MONTHS_SHORT[month - 1])
            min_pct.append(round(min(monthly[month]["min"]), 1))
            max_pct.append(round(max(monthly[month]["max"]), 1))
            charged_pct.append(round(monthly[month]["charged"], 1))

        return {
            "vehicle_id": vehicle_id,
            "period": "year",
            "labels": labels,
            "min_pct": min_pct,
            "max_pct": max_pct,
            "charged_pct": charged_pct,
        }

    def record_locations(self, config: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=self._history_days(config))
        inserted = 0
        skipped = 0

        with get_connection() as conn:
            for vehicle_cfg in self._vehicle_configs(config):
                if not vehicle_cfg.get("enabled", True):
                    continue
                location = self._read_location(vehicle_cfg)
                if not location:
                    skipped += 1
                    continue

                latest = conn.execute(
                    """
                    SELECT latitude, longitude, recorded_at
                    FROM vehicle_location_history
                    WHERE vehicle_id = ?
                    ORDER BY recorded_at DESC
                    LIMIT 1
                    """,
                    (vehicle_cfg["id"],),
                ).fetchone()
                if latest and self._same_point(latest["latitude"], latest["longitude"], location["latitude"], location["longitude"]):
                    skipped += 1
                    continue

                conn.execute(
                    """
                    INSERT OR IGNORE INTO vehicle_location_history(
                        vehicle_id, vehicle_label, source_entity_id, latitude, longitude,
                        accuracy, speed, heading, state, recorded_at, imported_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vehicle_cfg["id"],
                        vehicle_cfg["label"],
                        location["entity_id"],
                        location["latitude"],
                        location["longitude"],
                        location.get("accuracy"),
                        location.get("speed"),
                        location.get("heading"),
                        location.get("state"),
                        location["recorded_at"],
                        now.isoformat(),
                    ),
                )
                inserted += 1

            conn.execute(
                "DELETE FROM vehicle_location_history WHERE recorded_at < ?",
                (cutoff.isoformat(),),
            )

        return {"inserted": inserted, "skipped": skipped, "retention_days": self._history_days(config)}

    @staticmethod
    def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        from math import radians, sin, cos, sqrt, atan2
        R = 6_371_000
        φ1, φ2 = radians(lat1), radians(lat2)
        dφ = radians(lat2 - lat1)
        dλ = radians(lon2 - lon1)
        a = sin(dφ / 2) ** 2 + cos(φ1) * cos(φ2) * sin(dλ / 2) ** 2
        return R * 2 * atan2(sqrt(a), sqrt(1 - a))

    @staticmethod
    def _reverse_geocode(lat: float, lon: float) -> str:
        import json
        import time
        import urllib.request
        cache_key = f"geocode_{round(lat, 4)}_{round(lon, 4)}"
        with get_connection() as conn:
            cached = conn.execute(
                "SELECT value FROM system_state WHERE key = ?", (cache_key,)
            ).fetchone()
        if cached:
            try:
                return json.loads(cached["value"])
            except Exception:
                pass
        try:
            url = (
                f"https://nominatim.openstreetmap.org/reverse"
                f"?format=json&lat={lat}&lon={lon}&zoom=18&addressdetails=1"
            )
            req = urllib.request.Request(url, headers={"User-Agent": "ErikaRobot/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
            addr = data.get("address") or {}
            parts = [
                addr.get("road") or addr.get("pedestrian") or addr.get("path") or "",
                addr.get("house_number") or "",
                addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or "",
            ]
            result = ", ".join(p for p in parts if p).strip(", ") or data.get("display_name", f"{lat:.4f}, {lon:.4f}")
            with get_connection() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO system_state(key, value) VALUES (?, ?)",
                    (cache_key, json.dumps(result)),
                )
            time.sleep(1.1)  # Nominatim rate limit: 1 req/s
            return result
        except Exception as exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="vehicle", message=f"Reverse-Geocoding fehlgeschlagen (lat={lat}, lon={lon}): {type(exc).__name__}: {exc}")
            return f"{lat:.4f}, {lon:.4f}"

    def location_history_clustered(self, vehicle_id: str, days: int = 14) -> dict[str, Any]:
        """Gibt geclusterte Standorte OHNE Geocoding zurück (sofort, kein Rate-Limit)."""
        data = self.location_history(vehicle_id, days)
        points = data["points"]
        if not points:
            return {"vehicle_id": vehicle_id, "locations": []}

        clusters: list[dict[str, Any]] = []
        cur: dict[str, Any] | None = None
        THRESHOLD_M = 150

        for pt in points:
            lat, lon = pt["latitude"], pt["longitude"]
            if cur is None:
                cur = {"lat": lat, "lon": lon, "from": pt["recorded_at"],
                       "to": pt["recorded_at"], "count": 1}
            else:
                dist = self._haversine_m(cur["lat"], cur["lon"], lat, lon)
                if dist <= THRESHOLD_M:
                    cur["to"] = pt["recorded_at"]
                    cur["count"] += 1
                    cur["lat"] = (cur["lat"] * (cur["count"] - 1) + lat) / cur["count"]
                    cur["lon"] = (cur["lon"] * (cur["count"] - 1) + lon) / cur["count"]
                else:
                    clusters.append(cur)
                    cur = {"lat": lat, "lon": lon, "from": pt["recorded_at"],
                           "to": pt["recorded_at"], "count": 1}
        if cur:
            clusters.append(cur)

        for i in range(len(clusters) - 1):
            clusters[i]["to"] = clusters[i + 1]["from"]

        locations = []
        for cl in clusters:
            try:
                from_dt = datetime.fromisoformat(cl["from"]).astimezone(timezone.utc)
                to_dt   = datetime.fromisoformat(cl["to"]).astimezone(timezone.utc)
                duration = int((to_dt - from_dt).total_seconds() / 60)
            except Exception:
                duration = 0
            locations.append({
                "address":          None,   # Frontend lädt per /geocode nach
                "lat":              round(cl["lat"], 5),
                "lon":              round(cl["lon"], 5),
                "from":             cl["from"],
                "to":               cl["to"],
                "duration_minutes": duration,
                "point_count":      cl["count"],
            })

        return {"vehicle_id": vehicle_id, "locations": list(reversed(locations))}

    def location_history(self, vehicle_id: str, days: int = 14) -> dict[str, Any]:
        safe_days = max(1, min(int(days or 14), 14))
        cutoff = datetime.now(timezone.utc) - timedelta(days=safe_days)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT vehicle_id, vehicle_label, source_entity_id, latitude, longitude,
                       accuracy, speed, heading, state, recorded_at
                FROM vehicle_location_history
                WHERE vehicle_id = ? AND recorded_at >= ?
                ORDER BY recorded_at ASC
                """,
                (vehicle_id, cutoff.isoformat()),
            ).fetchall()
        return {
            "vehicle_id": vehicle_id,
            "days": safe_days,
            "points": [dict(row) for row in rows],
        }

    def _vehicle_configs(self, config: dict[str, Any]) -> list[dict[str, Any]]:
        vehicles_cfg = config.get("vehicles") or {}
        configured = vehicles_cfg.get("items")
        if isinstance(configured, list) and configured:
            return [self._sanitize_vehicle(item, index) for index, item in enumerate(configured) if isinstance(item, dict)]

        ev_vehicles = (config.get("ev") or {}).get("vehicles") or []
        if ev_vehicles:
            return [self.from_ev_vehicle(item) for item in ev_vehicles if isinstance(item, dict)]
        return [self.default_vehicle()]

    def _resolve_vehicle(self, vehicle_cfg: dict[str, Any]) -> dict[str, Any] | None:
        if not vehicle_cfg.get("enabled", True):
            return None
        result = {
            "id": vehicle_cfg["id"],
            "label": vehicle_cfg["label"],
            "ev_profile_enabled": bool(vehicle_cfg.get("ev_profile_enabled", False)),
        }
        location = self._read_location(vehicle_cfg)
        if location:
            result["location"] = location
        odometer = self._read_entity(vehicle_cfg.get("odometer_entity"))
        if odometer:
            result["odometer"] = odometer
        activity = self._read_entity(vehicle_cfg.get("activity_entity"))
        if activity:
            result["activity"] = activity

        if result["ev_profile_enabled"]:
            for key, target in (
                ("battery_entity", "battery"),
                ("range_entity", "range"),
                ("charging_entity", "charging"),
                ("remaining_charge_time_entity", "remaining_charge_time"),
            ):
                entity = self._read_entity(vehicle_cfg.get(key))
                if entity:
                    result[target] = entity
            plug = self._read_entity(find_plug_entity(vehicle_cfg))
            if plug:
                result["plug"] = plug
            result["stop_charging_button_entity"] = str(vehicle_cfg.get("stop_charging_button_entity") or "").strip()
            result["start_charging_button_entity"] = str(vehicle_cfg.get("start_charging_button_entity") or "").strip()
            if plug and is_unplugged(plug.get("state")):
                result["start_charging_button_entity"] = ""        # ohne Kabel kein Knopf, in Display und App
            cap = vehicle_cfg.get("battery_capacity_kwh")
            if cap is not None:
                try:
                    result["battery_capacity_kwh"] = float(cap)
                except (TypeError, ValueError):
                    pass
            fuel = self._read_entity(vehicle_cfg.get("fuel_level_entity"))        # Plug-in-Hybrid
            if fuel:
                result["fuel_level"] = fuel
        else:
            for key, target in (
                ("fuel_level_entity", "fuel_level"),
                ("adblue_level_entity", "adblue_level"),
                ("range_entity", "range"),
            ):
                entity = self._read_entity(vehicle_cfg.get(key))
                if entity:
                    result[target] = entity

        result["climate_button_entity"] = str(vehicle_cfg.get("climate_button_entity") or "").strip()

        if len(result) <= 3:
            return None
        return result

    def _read_location(self, vehicle_cfg: dict[str, Any]) -> dict[str, Any] | None:
        entity_id = str(vehicle_cfg.get("location_entity") or "").strip()
        if not entity_id:
            return None
        state = self.ha.get_state(entity_id)
        if not state:
            return None
        attrs = state.get("attributes") or {}
        lat = self._float_or_none(attrs.get("latitude"))
        lon = self._float_or_none(attrs.get("longitude"))
        if lat is None or lon is None:
            return None
        return {
            "entity_id": entity_id,
            "latitude": lat,
            "longitude": lon,
            "accuracy": self._float_or_none(attrs.get("gps_accuracy")),
            "speed": self._float_or_none(attrs.get("speed")),
            "heading": self._float_or_none(attrs.get("course") or attrs.get("heading")),
            "state": state.get("state", ""),
            "recorded_at": state.get("last_updated") or state.get("last_changed") or datetime.now(timezone.utc).isoformat(),
        }

    def _read_entity(self, entity_id: Any) -> dict[str, Any] | None:
        entity_id = str(entity_id or "").strip()
        if not entity_id:
            return None
        state = self.ha.get_state(entity_id)
        if not state:
            return None
        raw = state.get("state")
        if raw in ("unavailable", "unknown", None, ""):
            return None
        attrs = state.get("attributes") or {}
        return {
            "entity_id": entity_id,
            "state": raw,
            "unit": attrs.get("unit_of_measurement", ""),
            "name": attrs.get("friendly_name", entity_id),
            "updated_at": state.get("last_updated") or state.get("last_changed"),
        }

    @staticmethod
    def sanitize_vehicle(item: dict[str, Any], index: int = 0) -> dict[str, Any]:
        return VehicleService._sanitize_vehicle(item, index)

    @staticmethod
    def _sanitize_vehicle(item: dict[str, Any], index: int = 0) -> dict[str, Any]:
        default = VehicleService.default_vehicle()
        label = str(item.get("label") or default["label"] or f"Fahrzeug {index + 1}").strip()
        vehicle_id = str(item.get("id") or label.lower().replace(" ", "_")).strip() or f"vehicle_{index + 1}"
        result = {**default, **item}
        result["id"] = vehicle_id
        result["label"] = label
        result["enabled"] = bool(item.get("enabled", True))
        result["ev_profile_enabled"] = bool(item.get("ev_profile_enabled", item.get("battery_entity") or item.get("range_entity") and not item.get("fuel_level_entity")))
        for key in (
            "location_entity",
            "odometer_entity",
            "activity_entity",
            "battery_entity",
            "range_entity",
            "fuel_level_entity",
            "adblue_level_entity",
            "charging_entity",
            "remaining_charge_time_entity",
            "plug_entity",
            "stop_charging_button_entity",
            "start_charging_button_entity",
            "climate_button_entity",
        ):
            result[key] = str(result.get(key) or "").strip()
        cap = result.get("battery_capacity_kwh")
        if cap is not None:
            try:
                result["battery_capacity_kwh"] = float(cap)
            except (TypeError, ValueError):
                result["battery_capacity_kwh"] = None
        return result

    @staticmethod
    def _history_days(config: dict[str, Any]) -> int:
        try:
            days = int((config.get("vehicles") or {}).get("location_history_days", 14))
        except (TypeError, ValueError):
            days = 14
        return max(1, min(days, 14))

    @staticmethod
    def _same_point(a_lat: Any, a_lon: Any, b_lat: float, b_lon: float) -> bool:
        try:
            return round(float(a_lat), 6) == round(float(b_lat), 6) and round(float(a_lon), 6) == round(float(b_lon), 6)
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _is_charging_state(value: str) -> bool:
        return (value or "").strip().lower() in ("on", "charging", "in_charge", "true", "1")

    @staticmethod
    def _is_plug_connected_state(value: str) -> bool:
        return (value or "").strip().lower() in (
            "on", "plugged_in", "plugged", "plugged_waiting_for_charge", "connected", "true", "1", "charging", "in_charge",
        )
