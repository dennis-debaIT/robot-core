"""Aus Messwerten Energie machen: Leistung (W) über die Zeit und Zählerstände (kWh).

Home Assistant schreibt nur Änderungen auf. Meldet ein Zähler 40 Minuten lang 405 W, gibt es dafür einen einzigen Eintrag. Bisher
galten solche Abschnitte ab 30 Minuten als Ausfall und zählten gar nicht, ebenso die Zeit vom letzten Wert bis jetzt und über
Mitternacht. Bei Zählern, die selten melden, fehlte so ein Teil des Verbrauchs (26.12.2026)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    TZ = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
except ZoneInfoNotFoundError:
    TZ = ZoneInfo("UTC")

MAX_W = 100_000.0       # mehr kann kein Hausanschluss; ein Wechselrichter meldete einmal 720.897.000 W, daraus wurden 2.770 Euro Ersparnis
MAX_KWH_STEP = 100.0    # größter glaubhafter Sprung eines Zählers zwischen zwei Werten (Aussetzer auf 0 und zurück)
HOLD_S = 2 * 3600       # so lange gilt ein Wert ohne neue Meldung weiter; danach ist er unbekannt


def num(v: Any) -> float | None:
    try:
        x = float(v)
        return None if x != x or x in (float("inf"), float("-inf")) else x
    except (TypeError, ValueError):
        return None


def at(raw: Any) -> datetime | None:
    try:
        d = datetime.fromtimestamp(raw / 1000, tz=timezone.utc) if isinstance(raw, (int, float)) else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def segments(rows: list[dict[str, Any]], end: datetime | None = None) -> Iterator[tuple[str, float, float]]:
    """(lokaler Tag, Sekunden, Wert). „unavailable“ beendet einen Abschnitt, an Mitternacht wird geteilt."""
    points = sorted(((t, num(r.get("state"))) for r in rows or [] if (t := at(r.get("last_changed") or r.get("last_updated")))), key=lambda p: p[0])
    if not points:
        return
    stop = min(end, datetime.now(timezone.utc)) if end else None
    for i, (t0, value) in enumerate(points):
        t1 = points[i + 1][0] if i + 1 < len(points) else stop
        if value is None or t1 is None or t1 <= t0:
            continue
        t1 = min(t1, t0 + timedelta(seconds=HOLD_S))
        while t0 < t1:
            here = t0.astimezone(TZ)
            midnight = datetime.combine(here.date() + timedelta(days=1), datetime.min.time(), tzinfo=TZ).astimezone(timezone.utc)
            cut = min(t1, midnight)
            yield here.strftime("%Y-%m-%d"), (cut - t0).total_seconds(), value
            t0 = cut


def scale(unit: Any) -> float:
    """Faktor auf Watt. „Wh“ an einem Leistungswert ist eine falsch gewählte Einheit in einer Vorlage, gemeint sind Watt."""
    return {"kw": 1000.0, "kwh": 1000.0, "mw": 1_000_000.0}.get(str(unit or "").strip().lower(), 1.0)


def plausible(watt: float) -> bool:
    return abs(watt) <= MAX_W


def counter(config: dict[str, Any], export: bool = False) -> str:
    """Eingestellter Zählerstand (kWh) für Netzbezug oder Einspeisung."""
    key = "export_counter" if export else "import_counter"
    return next((str(s.get(key) or "").strip() for s in (config.get("energy") or {}).get("sensors") or [] if isinstance(s, dict) and s.get("role") == "grid"), "")


def _to_kwh(unit: Any) -> float:
    return {"wh": 0.001, "mwh": 1000.0}.get(str(unit or "kWh").strip().lower(), 1.0)


def counter_today(ha: Any, entity: str, now: datetime | None = None) -> float | None:
    """Zuwachs seit Mitternacht. Ein Rücksprung (Zähler getauscht) zählt ab dem neuen Stand."""
    now = now or datetime.now(timezone.utc)
    start = datetime.combine(now.astimezone(TZ).date(), datetime.min.time(), tzinfo=TZ).astimezone(timezone.utc)
    state = ha.get_state(entity) or {}
    values = [v for r in ha.get_history(entity, start, now, chunk_hours=24) or [] if (v := num(r.get("state"))) is not None]
    if (live := num(state.get("state"))) is not None:
        values.append(live)
    if len(values) < 1:
        return None
    factor = _to_kwh((state.get("attributes") or {}).get("unit_of_measurement"))
    steps = [(b - a if b >= a else b) * factor for a, b in zip(values, values[1:])]
    return round(sum(s for s in steps if s <= MAX_KWH_STEP), 2)


def hourly_growth(rows: list[dict[str, Any]], ha: Any, entity: str) -> dict[datetime, float]:
    """{Stunde (UTC): kWh} aus der Summenstatistik eines Zählers."""
    out: dict[datetime, float] = {}
    if not rows:
        return out
    factor = _to_kwh(((ha.get_state(entity) or {}).get("attributes") or {}).get("unit_of_measurement"))
    last: tuple[datetime, float] | None = None
    for r in rows:
        when, total = at(r.get("start")), num(r.get("sum"))
        if when is None or total is None:
            continue
        when = when.astimezone(timezone.utc)
        if last and when - last[0] == timedelta(hours=1) and 0 <= (step := (total - last[1]) * factor) <= MAX_KWH_STEP:
            out[when] = step
        last = (when, total)
    return out


async def counter_days(ha: Any, entity: str, start: datetime, end: datetime) -> dict[str, float]:
    """{Tag: kWh} aus der Langzeitstatistik, der heutige Tag aus dem Verlauf."""
    out: dict[str, float] = {}
    now = datetime.now(timezone.utc)
    today = now.astimezone(TZ).strftime("%Y-%m-%d")
    # eine Stunde früher anfangen, damit auch der erste Tag einen Anfangsstand hat
    rows = (await ha.get_pv_statistics([entity], start - timedelta(hours=1), end, "hour", ["sum", "state"])).get(entity) or []
    factor = _to_kwh(((ha.get_state(entity) or {}).get("attributes") or {}).get("unit_of_measurement"))
    before: float | None = None
    for r in rows:
        when, total = at(r.get("start")), num(r.get("sum"))
        if when is None or total is None:
            continue
        if before is not None and when >= start and (total - before) * factor <= MAX_KWH_STEP:
            day = when.astimezone(TZ).strftime("%Y-%m-%d")
            out[day] = out.get(day, 0.0) + max(0.0, total - before) * factor
        before = total
    if end.astimezone(TZ).strftime("%Y-%m-%d") >= today and (live := counter_today(ha, entity, now)) is not None:
        out[today] = live
    return {d: round(v, 2) for d, v in out.items()}
