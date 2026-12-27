"""Aus Messwerten Energie machen: Leistung (W) über die Zeit und Zählerstände (kWh).

Home Assistant schreibt nur Änderungen auf. Meldet ein Zähler 40 Minuten lang 405 W, gibt es dafür einen einzigen Eintrag. Bisher
galten solche Abschnitte ab 30 Minuten als Ausfall und zählten gar nicht, ebenso die Zeit vom letzten Wert bis jetzt und über
Mitternacht. Bei Zählern, die selten melden, fehlte so ein Teil des Verbrauchs (26.12.2026)."""
from __future__ import annotations

import os
import re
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


AUTO_KEY = "energy_auto_counters"


def counter(config: dict[str, Any], export: bool = False) -> str:
    """Zählerstand (kWh) für Netzbezug oder Einspeisung: der eingestellte, sonst der selbst gefundene (``find_auto``)."""
    key = "export_counter" if export else "import_counter"
    grid = next((s for s in (config.get("energy") or {}).get("sensors") or [] if isinstance(s, dict) and s.get("role") == "grid"), None)
    if grid is None:
        return ""
    if chosen := str(grid.get(key) or "").strip():
        return chosen
    if grid.get("import_counter") or grid.get("export_counter"):
        return ""                               # von Hand eingestellt, dann ist auch das leere Feld gewollt
    auto = _auto()
    return str(auto.get("export" if export else "import") or "") if auto.get("grid") == grid.get("entity_id") else ""


def _auto() -> dict[str, Any]:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            return read_state(conn, AUTO_KEY, {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def solar_counter(config: dict[str, Any]) -> str:
    """Gesamtzähler des Wechselrichters, selbst gefunden. Der Tageswert fehlt an Tagen mit Funkpause, der Gesamtzähler holt sie nach."""
    daily = str(((config.get("pv") or {}).get("sensors") or {}).get("daily") or "")
    auto = _auto()
    return str(auto.get("solar") or "") if daily and auto.get("daily") == daily else ""


_LIFETIME = re.compile(r"(?=.*(?:gesamt|total|lifetime|kumuliert))(?=.*(?:ertrag|produ[ck]tion|erzeug|yield|energie|energy))(?!.*(?:dc_|eingang|input|jahr|year|monat|month|tag|dai?ly|stund|hour|verbrauch|consum|bezug|einspeis|export|import|batter|_\d+$))", re.I)


async def find_auto(config: dict[str, Any], ha: Any) -> dict[str, str] | None:
    """Sucht zum Leistungssensor den Zählerstand vom selben Gerät und prüft ihn: Er gilt nur, wenn er an normalen Tagen dasselbe sagt.

    Fällt die Anbindung eines Wechselrichters stundenweise aus, fehlt in der Leistung der Verbrauch, im Zähler nicht (im Dezember
    2026 waren es 724 statt 894 kWh)."""
    from statistics import median
    from app.modules.energy.router import _integrate_power_daily
    from app.modules.pv.today import find_counters
    grid = next((str(s.get("entity_id") or "") for s in (config.get("energy") or {}).get("sensors") or [] if isinstance(s, dict) and s.get("role") == "grid"), "")
    daily = str(((config.get("pv") or {}).get("sensors") or {}).get("daily") or "")
    if not grid and not daily:
        return None
    states = ha._get("/states") or []
    hit = find_counters(states, {"grid": grid}) if grid else {}
    out = {"grid": grid, "import": "", "export": "", "daily": daily, "solar": ""}
    now = datetime.now(timezone.utc)
    start = datetime.combine((now - timedelta(days=21)).astimezone(TZ).date(), datetime.min.time(), tzinfo=TZ).astimezone(timezone.utc)
    if hit.get("import"):
        power = await _integrate_power_daily(grid, start, now, ha, True)
        count = await counter_days(ha, hit["import"], start, now)
        ratio = [count[d] / v["netzbezug"] for d, v in power.items() if d in count and v["netzbezug"] >= 1.0]
        if len(ratio) >= 5 and 0.93 <= median(ratio) <= 1.10:
            out["import"] = hit["import"]
            if hit.get("export"):
                sold, fed = await counter_days(ha, hit["export"], start, now), sum(v["einspeisung"] for v in power.values())
                if fed < 3 or 0.8 <= sum(sold.values()) / fed <= 1.6:
                    out["export"] = hit["export"]
    if daily:
        from app.modules.pv.today import _prefix
        rows = (await ha.get_pv_statistics([daily], start, now, "day", ["state"])).get(daily) or []
        made = {t.astimezone(TZ).strftime("%Y-%m-%d"): v for r in rows if (t := at(r.get("start"))) and (v := num(r.get("state"))) is not None}
        for s in states:
            entity, a = str(s.get("entity_id") or ""), s.get("attributes") or {}
            if not entity.startswith(_prefix(daily) or "?") or a.get("device_class") != "energy" or a.get("state_class") not in ("total", "total_increasing") or not _LIFETIME.match(entity.split(".", 1)[-1]):
                continue
            count = await counter_days(ha, entity, start, now)
            ratio = [count[d] / v for d, v in made.items() if v >= 0.3 and d in count]
            # Nach Funkpausen steht im Gesamtzähler mehr als im Tageswert, an den meisten Tagen aber dasselbe
            if len(ratio) >= 5 and 0.85 <= median(ratio) <= 1.20:
                out["solar"] = entity
                break
            if len(ratio) < 5 and len(made) >= 10 and max(count.values(), default=0.0) <= 30:
                # dunkle Jahreszeit bei kleiner Anlage: Es gibt nichts zu vergleichen, der Name und die Größe passen
                out["solar"] = entity
                break
    return out


def refresh_auto(config: dict[str, Any], ha: Any = None) -> dict[str, str] | None:
    """Einmal am Tag aus der Hintergrundschleife."""
    import asyncio
    from app.database.db import get_connection, write_state
    if ha is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
    found = asyncio.run(find_auto(config, ha))
    if found:
        with get_connection() as conn:
            write_state(conn, AUTO_KEY, found)
    return found


def _to_kwh(unit: Any) -> float:
    return {"wh": 0.001, "mwh": 1000.0}.get(str(unit or "kWh").strip().lower(), 1.0)


def level_at(ha: Any, entity: str, when: datetime, now: datetime) -> float | None:
    """Zählerstand zu einem Zeitpunkt. War der Zähler da gerade nicht erreichbar, anteilig zwischen dem letzten Stand davor und dem
    ersten danach. Vorher zählte der Verbrauch rund um einen Ausfall an Mitternacht zu keinem der beiden Tage (26.12.2026)."""
    rows = ha.get_history(entity, when - timedelta(hours=12), min(now, when + timedelta(hours=12)), chunk_hours=24) or []
    points = sorted((t, v) for r in rows if (t := at(r.get("last_changed") or r.get("last_updated"))) and (v := num(r.get("state"))) is not None)
    before, after = [p for p in points if p[0] <= when], [p for p in points if p[0] > when]
    if not before or not after:
        return before[-1][1] if before else after[0][1] if after else None
    (t0, a), (t1, b) = before[-1], after[0]
    return a + (b - a) * ((when - t0) / (t1 - t0)) if b >= a else a


def counter_today(ha: Any, entity: str, now: datetime | None = None) -> float | None:
    """Zuwachs seit Mitternacht. Ein Rücksprung (Zähler getauscht) zählt ab dem neuen Stand."""
    now = now or datetime.now(timezone.utc)
    start = datetime.combine(now.astimezone(TZ).date(), datetime.min.time(), tzinfo=TZ).astimezone(timezone.utc)
    state = ha.get_state(entity) or {}
    rows = [(at(r.get("last_changed") or r.get("last_updated")), v) for r in ha.get_history(entity, start, now, chunk_hours=24) or [] if (v := num(r.get("state"))) is not None]
    values = [v for _, v in rows]
    if rows and rows[0][0] and rows[0][0] > start + timedelta(minutes=15) and (base := level_at(ha, entity, start, now)) is not None:
        values.insert(0, base)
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
    # zehn Tage früher anfangen: Begann ein Ausfall vor dem Zeitraum, fehlte sonst der Stand davor und mit ihm der ganze Zuwachs
    # und zehn Tage weiter lesen: Im November fehlten 10 kWh vom 30., weil der Zähler erst am 2. Dezember wieder da war
    rows = (await ha.get_pv_statistics([entity], start - timedelta(days=10), min(end + timedelta(days=10), max(now, end)), "hour", ["sum", "state"])).get(entity) or []
    factor = _to_kwh(((ha.get_state(entity) or {}).get("attributes") or {}).get("unit_of_measurement"))
    last: tuple[datetime, float] | None = None
    for r in rows:
        when, total = at(r.get("start")), num(r.get("sum"))
        if when is None or total is None:
            continue
        if last:
            step, gap = (total - last[1]) * factor, max(1, round((when - last[0]).total_seconds() / 3600))
            if 0 <= step <= max(MAX_KWH_STEP, 25.0 * gap):
                # Nach einem Ausfall steht der ganze Zuwachs in einer Stunde: gleichmäßig auf die fehlenden Stunden verteilen
                for h in range(gap):
                    hour = when - timedelta(hours=h)
                    if start <= hour < end:
                        day = hour.astimezone(TZ).strftime("%Y-%m-%d")
                        out[day] = out.get(day, 0.0) + step / gap
        last = (when, total)
    if end.astimezone(TZ).strftime("%Y-%m-%d") >= today and (live := counter_today(ha, entity, now)) is not None:
        out[today] = live
    return {d: round(v, 2) for d, v in out.items()}
