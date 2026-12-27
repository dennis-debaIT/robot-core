"""Was das Auto gemacht hat: gefahrene Kilometer, Zeiten zu Hause und unterwegs, Ladetempo, Alter der Werte.

Der Kilometerstand wird je Tag festgehalten (``vehicle_odometer_daily``); beim ersten Mal füllt der Verlauf aus
Home Assistant die letzten Tage nach."""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any

from app.database.db import get_connection

from .service import VehicleService

_filled: set[str] = set()
_stamps: dict[str, tuple[float, str]] = {}


def _tz() -> Any:
    from app.services.situation_service import local_tz
    return local_tz()


def _num(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _km(state: dict[str, Any] | None) -> float | None:
    value = _num((state or {}).get("state"))
    unit = str((state or {}).get("unit") or "km").lower()
    return value * 1.609344 if value is not None and unit in ("mi", "miles") else value


def statistics(entity: str, types: list[str], days: int = 400) -> list[tuple[datetime, dict[str, Any]]] | None:
    """Stundenwerte aus der Langzeitstatistik von Home Assistant; ``None``, wenn sie nicht zu bekommen sind."""
    import asyncio
    from app.search.providers.homeassistant import HomeAssistantProvider
    now, tz, out = datetime.now(timezone.utc), _tz(), []
    try:
        got = asyncio.run(HomeAssistantProvider().get_pv_statistics([entity], now - timedelta(days=days), now, "hour", types))
    except Exception:  # noqa: BLE001
        return None
    for r in (got or {}).get(entity) or []:
        raw = r.get("start")
        try:
            at = datetime.fromtimestamp(raw / 1000, timezone.utc) if isinstance(raw, (int, float)) else datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        out.append((at.astimezone(tz), r))
    return out


# ── Kilometer ───────────────────────────────────────────────────────────────

def _keep(conn: Any, vehicle_id: str, day: str, km: float) -> None:
    conn.execute("INSERT INTO vehicle_odometer_daily(vehicle_id, day, first_km, last_km) VALUES (?,?,?,?) ON CONFLICT(vehicle_id, day) DO UPDATE SET "
                 "first_km=min(first_km, excluded.first_km), last_km=max(last_km, excluded.last_km)", (vehicle_id, day, km, km))


def record_odometer(config: dict[str, Any], service: VehicleService | None = None) -> None:
    svc, today = service or VehicleService(), datetime.now(_tz()).date().isoformat()
    for cfg in svc._vehicle_configs(config):
        if not cfg.get("enabled", True) or not cfg.get("odometer_entity"):
            continue
        km = _km(svc._read_entity(cfg["odometer_entity"]))
        if km is None or km <= 0:
            continue
        if cfg["id"] not in _filled:
            _filled.add(cfg["id"])
            _backfill(cfg)
        with get_connection() as conn:
            row = conn.execute("SELECT last_km FROM vehicle_odometer_daily WHERE vehicle_id=? AND day=?", (cfg["id"], today)).fetchone()
            if not row or row["last_km"] != km:
                _keep(conn, cfg["id"], today, km)


def _backfill(cfg: dict[str, Any]) -> None:
    with get_connection() as conn:
        if conn.execute("SELECT 1 FROM vehicle_odometer_daily WHERE vehicle_id=? LIMIT 1", (cfg["id"],)).fetchone():
            return
    now, tz = datetime.now(timezone.utc), _tz()
    old = statistics(cfg["odometer_entity"], ["state"])
    if old:                                        # Langzeitstatistik reicht oft Monate zurück
        with get_connection() as conn:
            for at, r in old:
                if km := _num(r.get("state")):
                    _keep(conn, cfg["id"], at.date().isoformat(), km)
        return
    try:
        from app.search.providers.homeassistant import HomeAssistantProvider
        rows = HomeAssistantProvider().get_history(cfg["odometer_entity"], now - timedelta(days=10), now, chunk_hours=48) or []
    except Exception:  # noqa: BLE001 — dann beginnt die Aufzeichnung heute
        return
    with get_connection() as conn:
        for r in rows:
            km = _num(r.get("state"))
            try:
                at = datetime.fromisoformat(str(r.get("last_changed") or r.get("last_updated")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if km:
                _keep(conn, cfg["id"], at.astimezone(tz).date().isoformat(), km)


def driven(vehicle_id: str, first: date, last: date) -> tuple[float, date] | None:
    """(Kilometer, ab welchem Tag gerechnet). Der Stand vor dem Zeitraum zählt als Anfang."""
    with get_connection() as conn:
        before = conn.execute("SELECT last_km FROM vehicle_odometer_daily WHERE vehicle_id=? AND day<? ORDER BY day DESC LIMIT 1", (vehicle_id, first.isoformat())).fetchone()
        rows = conn.execute("SELECT day, first_km, last_km FROM vehicle_odometer_daily WHERE vehicle_id=? AND day BETWEEN ? AND ? ORDER BY day",
                            (vehicle_id, first.isoformat(), last.isoformat())).fetchall()
    if not rows:
        return (0.0, first) if before else None
    start = before["last_km"] if before else rows[0]["first_km"]
    return max(0.0, rows[-1]["last_km"] - start), first if before else date.fromisoformat(rows[0]["day"])


# ── Standort ────────────────────────────────────────────────────────────────

def _points(vehicle_id: str) -> list[dict[str, Any]]:
    out = []
    for p in VehicleService().location_history(vehicle_id, 14)["points"]:
        try:
            out.append({**p, "at": datetime.fromisoformat(str(p["recorded_at"]).replace("Z", "+00:00")).astimezone(_tz())})
        except ValueError:
            continue
    return out


def home_since(vehicle_id: str) -> datetime | None:
    """Seit wann das Auto ohne Unterbrechung zu Hause steht; ``None`` ohne aufgezeichnete Ankunft."""
    points = _points(vehicle_id)
    if not points or points[-1]["state"] != "home":
        return None
    i = len(points) - 1
    while i and points[i - 1]["state"] == "home":
        i -= 1
    return points[i]["at"] if i else None


def away(vehicle_id: str, day: date) -> list[dict[str, Any]] | None:
    """Zeiten außer Haus an einem Tag: von, bis, Halte (Punkte). ``None``, wenn für den Tag nichts bekannt ist."""
    points = _points(vehicle_id)
    begin = datetime(day.year, day.month, day.day, tzinfo=_tz())
    end = min(begin + timedelta(days=1), datetime.now(_tz()))
    if not points or points[0]["at"] >= end:
        return None
    out: list[dict[str, Any]] = []
    for i, p in enumerate(points):
        until = points[i + 1]["at"] if i + 1 < len(points) else end
        if until <= begin or p["at"] >= end or p["state"] == "home":
            continue
        a, b = max(p["at"], begin), min(until, end)
        if out and out[-1]["to"] == a:
            out[-1]["to"] = b
            out[-1]["points"].append(p)
        else:
            out.append({"from": a, "to": b, "points": [p]})
    return out


def place(point: dict[str, Any]) -> str:
    """Name der Zone aus Home Assistant, sonst Straße und Ort."""
    state = str(point.get("state") or "")
    if state and state not in ("not_home", "home", "unknown", "unavailable"):
        return state
    text = VehicleService._reverse_geocode(float(point["latitude"]), float(point["longitude"]))
    parts = [x.strip() for x in text.split(",") if x.strip() and not re.fullmatch(r"\d+\s?[a-z]?(?:\s?[-/]\s?\d+\s?[a-z]?)?", x.strip())]
    return "" if re.fullmatch(r"[\d., -]+", text) else ", ".join(parts[:2])


# ── Laden ───────────────────────────────────────────────────────────────────

def charge_rate(vehicle_id: str) -> float | None:
    """Übliches Ladetempo in Prozent je Stunde aus den letzten fünf Wochen."""
    with get_connection() as conn:
        rows = conn.execute("SELECT battery_pct, recorded_at FROM vehicle_charging_history WHERE vehicle_id=? AND is_charging=1 ORDER BY recorded_at", (vehicle_id,)).fetchall()
    rates, run = [], []
    for r in [*rows, None]:
        at = datetime.fromisoformat(r["recorded_at"]) if r else None
        if run and (at is None or at - run[-1][0] > timedelta(minutes=20)):
            hours, gain = (run[-1][0] - run[0][0]).total_seconds() / 3600, run[-1][1] - run[0][1]
            if hours >= 0.5 and gain >= 5:
                rates.append(gain / hours)
            run = []
        if r:
            run.append((at, float(r["battery_pct"])))
    return median(rates) if rates else None


def hourly_levels(rows: list[tuple[datetime, dict[str, Any]]]) -> dict[str, list[float]]:
    """Akkustände je Tag aus Stundenwerten (niedrigster/höchster). Welcher zuerst kam, zeigt der Anschluss an die Stunde davor.
    Springt der Stand in einer Stunde weit hoch und ist danach wieder unten, war das eine Fehlmeldung des Autos."""
    hours = [(at, low, high) for at, r in rows if (low := _num(r.get("min"))) is not None and (high := _num(r.get("max"))) is not None]
    out: dict[str, list[float]] = {}
    last: float | None = None
    for i, (at, low, high) in enumerate(hours):
        if last is not None and i + 1 < len(hours):
            around = max(last, hours[i + 1][2])
            if high - around >= 15:
                high = max(low, around)
        up = last is None or abs(last - low) <= abs(last - high)
        out.setdefault(at.date().isoformat(), []).extend((low, high) if up else (high, low))
        last = high if up else low
    return out


_repair_tried: dict[str, float] = {}


def repair_charging(config: dict[str, Any]) -> None:
    """Alte Ladetage einmal neu rechnen. Bis Mitte Dezember 2026 galt höchster minus niedrigster Stand als geladen: Jede Fahrt
    zählte mit, im November standen 1.019 statt rund 540 Prozent da und die Ladekosten waren fast doppelt so hoch.
    Die alten Zahlen bleiben unter ``vehicle_daily_before_repair:<id>`` erhalten."""
    from app.database.db import read_state, write_state
    for cfg in VehicleService()._vehicle_configs(config):
        vid, entity = cfg["id"], cfg.get("battery_entity")
        if not entity or not cfg.get("ev_profile_enabled") or time.monotonic() - _repair_tried.get(vid, -1e9) < 3600:
            continue
        _repair_tried[vid] = time.monotonic()
        with get_connection() as conn:
            if read_state(conn, f"vehicle_daily_repaired:{vid}", None):
                continue
            stored = {r["day"]: dict(r) for r in conn.execute("SELECT day, min_pct, max_pct, charged_pct FROM vehicle_charging_daily WHERE vehicle_id=?", (vid,)).fetchall()}
            raw = conn.execute("SELECT battery_pct, recorded_at FROM vehicle_charging_history WHERE vehicle_id=? ORDER BY recorded_at", (vid,)).fetchall()
        hourly = statistics(entity, ["mean", "min", "max"]) if stored else []
        if hourly is None:
            continue                                # Home Assistant weg: in einer Stunde noch einmal
        tz = _tz()
        new = {d: VehicleService.charged_from_series(v) for d, v in hourly_levels(hourly).items()}
        exact: dict[str, list[float]] = {}
        for r in raw:
            if d := VehicleService._day_key(r["recorded_at"], tz):
                exact.setdefault(d, []).append(float(r["battery_pct"]))
        for d in sorted(exact)[1:]:                  # der erste Rohtag ist angeschnitten
            new[d] = VehicleService.charged_from_series(exact[d])
        today = datetime.now(tz).date().isoformat()
        wrong = {d: s["charged_pct"] for d, s in stored.items() if d < today and d in new and abs(s["charged_pct"] - (s["max_pct"] - s["min_pct"])) < 0.15 and new[d] < s["charged_pct"] - 0.5}
        with get_connection() as conn:
            if wrong:
                write_state(conn, f"vehicle_daily_before_repair:{vid}", wrong)
                conn.executemany("UPDATE vehicle_charging_daily SET charged_pct=? WHERE vehicle_id=? AND day=?", [(new[d], vid, d) for d in wrong])
            write_state(conn, f"vehicle_daily_repaired:{vid}", True)
        if wrong:
            from app.modules.plus.month_report import refresh_cars
            refresh_cars(config)
            from app.audit.service import AuditService
            AuditService().log_info(source="vehicle", message=f"Ladeverlauf vom {cfg['label']} neu berechnet: {len(wrong)} Tage zählten Fahrten als Laden mit")


def reported_at(cfg: dict[str, Any], vehicle: dict[str, Any]) -> datetime | None:
    """Wann das Auto den Akkustand selbst gemeldet hat. Home Assistant datiert Werte nach jedem Ausfall neu,
    manche Hersteller liefern dafür einen eigenen Zeitstempel."""
    anchor = str(cfg.get("battery_entity") or cfg.get("range_entity") or cfg.get("fuel_level_entity") or "").replace("'", "")
    raw = None
    if anchor:
        at, entity = _stamps.get(anchor, (-1e9, ""))
        if time.monotonic() - at > 6 * 3600:
            try:
                from app.search.providers.homeassistant import HomeAssistantProvider
                found = HomeAssistantProvider()._post("/template", {"template": (
                    "{% set ns = namespace(x='') %}{% for e in device_entities(device_id('" + anchor + "')) %}{% if e.startswith('sensor.') and state_attr(e, 'device_class') == 'timestamp' "
                    "and ('batter' in e or 'akku' in e or 'last_update' in e or 'last_seen' in e) %}{% set ns.x = e %}{% endif %}{% endfor %}{{ ns.x | tojson }}")})
                entity = str(found or "").strip().strip('"')
                entity = entity if re.fullmatch(r"sensor\.[a-z0-9_]+", entity) else ""
            except Exception:  # noqa: BLE001
                entity = ""
            _stamps[anchor] = (time.monotonic(), entity)
        if entity:
            raw = (VehicleService().ha.get_state(entity) or {}).get("state")
    for value in (raw, (vehicle.get("battery") or vehicle.get("fuel_level") or vehicle.get("odometer") or {}).get("updated_at")):
        try:
            at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return at.astimezone(_tz()) if at.tzinfo else None
        except ValueError:
            continue
    return None
