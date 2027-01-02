"""Was ein einzelner Lauf gekostet hat: Energie des Geräts und wie viel davon von der eigenen Solaranlage kam.

Gerechnet wird aus den Messwerten der Steckdose und des Netzzählers, Schritt für Schritt. Aus dem Netz kommt höchstens, was das Haus
in dem Moment bezogen hat; der Rest war eigener Strom und kostet nichts. Ohne Netzzähler gilt der volle Preis."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state
from app.services import power_history as ph

KEY = "plugs_last_runs"
ON_W = 8.0                          # darunter zählt es als Pause oder Bereitschaft
PAUSE = timedelta(minutes=20)       # so lange darf ein Programm stillstehen
STEP_S = 30
LEAST_KWH = 0.03
Points = list[tuple[datetime, float | None]]


def points(ha: Any, entity: str, scale: float, start: datetime, end: datetime) -> Points:
    rows = ha.get_history(entity, start, end, chunk_hours=24) or []
    out = []
    for r in rows:
        at, w = ph.at(r.get("last_changed") or r.get("last_updated")), ph.num(r.get("state"))
        if at is not None:
            out.append((at, w * scale if w is not None and ph.plausible(w * scale) else None))
    return sorted(out, key=lambda p: p[0])


def spans(pts: Points, now: datetime) -> list[tuple[datetime, datetime, bool]]:
    """(Anfang, Ende, läuft noch) je Lauf, Pausen gehören dazu."""
    out: list[list[datetime]] = []
    for i, (at, w) in enumerate(pts):
        if w is None or w < ON_W:
            continue
        until = min(pts[i + 1][0] if i + 1 < len(pts) else now, at + timedelta(seconds=ph.HOLD_S))
        if out and at - out[-1][1] <= PAUSE:
            out[-1][1] = max(out[-1][1], until)
        else:
            out.append([at, until])
    return [(a, b, now - b <= PAUSE) for a, b in out]


def _values(pts: Points, start: datetime, steps: int) -> list[float | None]:
    """Wert zu jedem Schritt; ohne neue Meldung gilt der letzte zwei Stunden weiter."""
    out, i, last = [], 0, None
    for n in range(steps):
        t = start + timedelta(seconds=n * STEP_S + STEP_S / 2)
        while i < len(pts) and pts[i][0] <= t:
            last = pts[i]
            i += 1
        out.append(last[1] if last and last[1] is not None and (t - last[0]).total_seconds() <= ph.HOLD_S else None)
    return out


def _grid(cfg: dict[str, Any]) -> str:
    return next((str(s.get("entity_id") or "") for s in (cfg.get("energy") or {}).get("sensors") or [] if isinstance(s, dict) and s.get("role") == "grid"), "")


def split(own: Points, grid: Points | None, start: datetime, end: datetime) -> dict[str, Any]:
    """``sun``: Anteil eigenen Stroms in Prozent, ``None`` ohne brauchbare Werte vom Netzzähler. Dort ist plus Einspeisung, minus Bezug."""
    steps = max(1, round((end - start).total_seconds() / STEP_S))
    mine = _values(own, start, steps)
    net = _values(grid, start, steps) if grid else [None] * steps
    total = bought = known = 0.0
    for w, g in zip(mine, net):
        if not w or w <= 0:
            continue
        total += w
        if g is not None:
            known += w
            bought += min(w, max(0.0, -g))
    factor = STEP_S / 3_600_000
    sure = bool(known) and known >= total * 0.8
    share = bought / known if sure else 1.0
    return {"kwh": total * factor, "bought": total * share * factor, "sun": round((1 - share) * 100) if sure else None}


def measure(cfg: dict[str, Any], ha: Any, entity: str, scale: float, start: datetime, end: datetime) -> dict[str, Any] | None:
    """{kwh, sun, cost, start, end}; ``cost`` in Euro, ``None`` ohne Strompreis."""
    from app.modules.plugs.service import price
    from app.services import equipment
    early = start - timedelta(hours=2)
    own = points(ha, entity, scale, early, end)
    if not any(w for _at, w in own):
        return None
    grid = None
    if equipment.solar(cfg) and (meter := _grid(cfg)):
        unit = ((ha.get_state(meter) or {}).get("attributes") or {}).get("unit_of_measurement")
        grid = points(ha, meter, ph.scale(unit), early, end)
    out = split(own, grid, start, end)
    if out["kwh"] < LEAST_KWH:
        return None
    ct = price(cfg)
    return {**out, "cost": out["bought"] * ct / 100 if ct else None, "start": start, "end": end}


def last(cfg: dict[str, Any], ha: Any, entity: str, scale: float, now: datetime | None = None, hours: int = 72) -> dict[str, Any] | None:
    """Der laufende oder letzte Lauf der vergangenen drei Tage."""
    now = now or datetime.now(timezone.utc)
    found = spans(points(ha, entity, scale, now - timedelta(hours=hours), now), now)
    for start, end, on in reversed(found):
        if (run := measure(cfg, ha, entity, scale, start, now if on else end)) is not None:
            return {**run, "running": on}
    return None


def euro(x: float) -> str:
    """„38 Cent“, „1,25 Euro“"""
    if x < 0.005:
        return "nichts"
    return f"{max(1, int(x * 100 + 0.5 + 1e-9))} Cent" if x < 0.995 else f"{x:.2f} Euro".replace(".", ",")


def sentence(run: dict[str, Any], solar: bool = False) -> str:
    """Zusatz zur Fertig-Ansage. Leer, wenn es nichts zu sagen gibt."""
    sun = run.get("sun")
    if run.get("cost") is None:
        return f"Gebraucht hat der Lauf etwa {_kwh(run['kwh'])} Kilowattstunden."
    if sun is not None and sun >= 95:
        return "Der Strom dafür kam ganz von der Sonne."
    upto = "bis zu" if solar and sun is None else "etwa"
    return f"Gekostet hat der Lauf {upto} {euro(run['cost'])}" + (f", {sun} Prozent vom Strom kamen von der Sonne." if sun is not None and sun >= 10 else ".")


def _kwh(x: float) -> str:
    return f"{x:.1f}".replace(".", ",") if x >= 0.095 else f"{x:.2f}".replace(".", ",")


def finished(cfg: dict[str, Any], ha: Any, entity: str, start: datetime, end: datetime) -> str:
    """Nach „Geräte fertig“: Satz für die Ansage, und merken fürs Display. Gehört zu Erika Plus."""
    from app.modules.plugs.service import FEATURE
    from app.services import equipment, premium
    if not premium.has(FEATURE):
        return ""
    unit = ((ha.get_state(entity) or {}).get("attributes") or {}).get("unit_of_measurement")
    run = measure(cfg, ha, entity, ph.scale(unit), start, end)
    if run is None:
        return ""
    with get_connection() as conn:
        kept = read_state(conn, KEY, {}) or {}
        kept[entity] = {"at": end.isoformat(timespec="seconds"), "kwh": round(run["kwh"], 2), "cost": None if run["cost"] is None else round(run["cost"], 2), "sun": run["sun"]}
        write_state(conn, KEY, kept)
    return sentence(run, equipment.solar(cfg))


def kept() -> dict[str, dict[str, Any]]:
    with get_connection() as conn:
        return read_state(conn, KEY, {}) or {}
