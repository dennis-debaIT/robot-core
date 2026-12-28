"""Strom je Stunde für den heutigen Tag: aus dem Zählerstand, wo es einen gibt, sonst aus der Leistung."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.services import power_history as H

Hours = dict[int, float]


def _spread(out: Hours, first: datetime, last: datetime, kwh: float) -> None:
    """Verteilt eine Menge gleichmäßig auf die Stunden, über die sie angefallen ist."""
    whole = (last - first).total_seconds()
    while first < last and whole > 0:
        cut = min(last, first.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        hour = first.astimezone(H.TZ).hour
        out[hour] = out.get(hour, 0.0) + kwh * (cut - first).total_seconds() / whole
        first = cut


def midnight(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(H.TZ).date(), datetime.min.time(), tzinfo=H.TZ).astimezone(timezone.utc)


def from_counter(ha: Any, entity: str, now: datetime) -> Hours | None:
    """Zuwachs je Stunde. None, wenn der Zähler heute keine Werte hat. Ein Rücksprung (Tageszähler, getauschter Zähler) zählt ab dem neuen Stand."""
    start = midnight(now)
    state = ha.get_state(entity) or {}
    points = sorted((max(t, start), v) for r in ha.get_history(entity, start, now, chunk_hours=24) or []
                    if (t := H.at(r.get("last_changed") or r.get("last_updated"))) and (v := H.num(r.get("state"))) is not None)
    if points and points[0][0] > start + timedelta(minutes=15) and (base := H.level_at(ha, entity, start, now)) is not None:
        points.insert(0, (start, base))
    if points and (live := H.num(state.get("state"))) is not None:
        points.append((now, live))
    if len(points) < 2:
        return None
    factor = H.to_kwh((state.get("attributes") or {}).get("unit_of_measurement"))
    out: Hours = {}
    for (t0, a), (t1, b) in zip(points, points[1:]):
        step = (b - a if b >= a else b) * factor
        if 0 < step <= H.MAX_KWH_STEP:
            _spread(out, t0, t1, step) if t1 > t0 else _spread(out, t0, t0 + timedelta(seconds=1), step)
    return out


def from_power(ha: Any, entity: str, now: datetime) -> tuple[Hours, Hours]:
    """(positiv, negativ) in kWh je Stunde, beide als positive Zahlen."""
    factor = H.scale(((ha.get_state(entity) or {}).get("attributes") or {}).get("unit_of_measurement"))
    start = midnight(now)
    points = sorted(((max(t, start), H.num(r.get("state"))) for r in ha.get_history(entity, start, now, chunk_hours=24) or []
                     if (t := H.at(r.get("last_changed") or r.get("last_updated")))), key=lambda p: p[0])
    up: Hours = {}
    down: Hours = {}
    for i, (t0, value) in enumerate(points):
        t1 = min(points[i + 1][0] if i + 1 < len(points) else now, t0 + timedelta(seconds=H.HOLD_S))
        if value is None or t1 <= t0 or not H.plausible(value * factor):
            continue
        _spread(up if value > 0 else down, t0, t1, abs(value) * factor * (t1 - t0).total_seconds() / 3_600_000)
    return up, down


def grid(ha: Any, config: dict[str, Any], entity: str, now: datetime | None = None, only_meter: bool = False) -> tuple[Hours, Hours]:
    """(Bezug, Einspeisung) je Stunde. Die Leistung zählt positiv als Einspeisung, ohne Solaranlage ist alles Bezug."""
    now = now or datetime.now(timezone.utc)
    found = {export: from_counter(ha, counter, now) if (counter := H.counter(config, export)) else None for export in (False, True)}
    if (found[False] is None or found[True] is None) and entity:
        up, down = from_power(ha, entity, now)
        if only_meter:
            down, up = {h: up.get(h, 0.0) + down.get(h, 0.0) for h in {*up, *down}}, {}
        found = {False: down if found[False] is None else found[False], True: up if found[True] is None else found[True]}
    return found[False] or {}, found[True] or {}


def series(hours: Hours, now: datetime | None = None) -> list[float]:
    """Von 0 Uhr bis zur laufenden Stunde, Stunden ohne Wert sind 0."""
    last = (now or datetime.now(timezone.utc)).astimezone(H.TZ).hour
    return [round(hours.get(h, 0.0), 2) for h in range(last + 1)]
