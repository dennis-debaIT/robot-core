"""Was macht der Roboter wirklich, und wie schnell kommt er voran?

``eta.py`` kannte nur den eingestellten Reinigungsmodus. Das reicht nicht:

* Der gemeldete Modus stimmt oft nicht (Start aus der App, ein neuer Auftrag
  wenige Minuten nach dem vorigen). Der Zustand (``sweeping`` / ``mopping`` /
  ``sweeping_and_mopping``) sagt dagegen, was er gerade tut.
* Intensives Wischen, enge Bahnen und zwei Durchgänge meldet die Dreame-
  Integration während der Fahrt nicht ("Standard" bzw. ``unavailable``). Man
  sieht es aber: Bei 40 % Fortschritt sind dann schon 20 statt 11 m² geputzt.
* Der Fortschritt in Prozent läuft nicht gleichmäßig: Am Ende kommen die Ränder,
  92 % sind erst rund 70 % der Zeit. Diese Kurve wird je Roboter gelernt.

Ein *Durchgang* (pass) ist ein Abschnitt, in dem Fläche und Fortschritt von
vorn zählen — bei "erst saugen, dann wischen" sind es zwei. Alles hier ist rein
und ohne Home Assistant testbar.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta
from typing import Any

Timeline = list[tuple[datetime, str]]

DOING = ("sweeping", "mopping", "sweeping_and_mopping")
TWO_PASS = "mopping_after_sweeping"
INVALID = ("", "unavailable", "unknown", "none")
CURVE_STEPS = tuple(range(10, 100, 10))
# Vorgabe, bis eigene Fahrten da sind: Fortschritt → Anteil der Zeit
DEFAULT_CURVE = {10: .16, 20: .23, 30: .30, 40: .37, 50: .44, 60: .51, 70: .59, 80: .67, 90: .76}
# Minuten je m² und Durchgang, nur als Verhältnis der Reinigungsarten zueinander
MODE_WEIGHT = {"sweeping": 1.3, "mopping": 1.7, "sweeping_and_mopping": 1.7, TWO_PASS: 3.0}
MIN_PROGRESS = 8               # darunter sagt der Fortschritt noch nichts
CHARGE_PER_MIN = 0.65          # Zwischenladen, % je Minute
CHARGE_TARGET = 77             # ab hier putzt er weiter
CHARGE_NEEDED = 25             # nur darunter ist ein langer Stopp eine Ladepause
CHARGE_BELOW = 11              # so leer fährt er zum Zwischenladen


def number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def points(timeline: Timeline | None, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    out = []
    for ts, v in timeline or []:
        if start <= ts <= end and (n := number(v)) is not None:
            out.append((ts, n))
    return out


def reached(progress: list[tuple[datetime, float]]) -> float:
    """Höchster Fortschritt im Durchgang. Die Anzeige springt gelegentlich
    zurück (26.12., 3 Min vor Schluss: 95 % → 53 %), geputzt bleibt geputzt."""
    values = [v for _, v in progress]
    while len(values) > 1 and values[0] >= 95 and values[1] < values[0]:
        values.pop(0)            # Rest vom vorigen Auftrag
    return max(values, default=0.0)


def doing(state: Timeline | None, start: datetime, end: datetime) -> str:
    """Was er in dieser Zeit überwiegend getan hat ("" = nicht gemeldet)."""
    spent: dict[str, float] = {}
    rows = state or []
    for i, (ts, v) in enumerate(rows):
        if ts >= end:
            break
        until = rows[i + 1][0] if i + 1 < len(rows) else end
        secs = (min(until, end) - max(ts, start)).total_seconds()
        if v.lower() in DOING and secs > 0:
            spent[v.lower()] = spent.get(v.lower(), 0.0) + secs
    return max(spent, key=spent.get) if spent else ""   # type: ignore[arg-type]


def split_passes(phases: list[tuple[datetime, datetime]], state: Timeline | None,
                 area: Timeline | None) -> list[dict[str, Any]]:
    """Arbeitsabschnitte (zwischen Stationsstopps) → Durchgänge."""
    out: list[dict[str, Any]] = []
    top = 0.0
    for a, b in phases:
        what = doing(state, a, b)
        here = [v for _, v in points(area, a, b)]
        restarted = bool(here) and top >= 3 and min(here) <= 2
        new_kind = bool(out) and bool(what) and out[-1]["doing"] == "sweeping" and what == "mopping"
        if not out or restarted or new_kind:
            out.append({"start": a, "end": b, "doing": what})
            top = 0.0
        else:
            out[-1]["end"] = b
            out[-1]["doing"] = out[-1]["doing"] or what
        # Beim Ankommen setzt der Sensor die Fläche schon auf 0 zurück: Höchstwert zählt
        top = max([top, *here])
        out[-1]["area"] = top or None
    return out


def real_mode(reported: str, passes: list[dict[str, Any]]) -> str:
    """Der Modus, den er wirklich fährt. ``reported`` = eingestellt/gestartet."""
    reported = (reported or "").lower()
    seen = [p["doing"] for p in passes if p["doing"]]
    if len(passes) >= 2 and (not seen or (seen[0] == "sweeping" and seen[-1] == "mopping")):
        return TWO_PASS
    if not seen:
        return reported
    if seen[0] == "sweeping" and reported == TWO_PASS:
        return TWO_PASS          # noch im ersten Durchgang
    return seen[0]


def progress_curve(progress: list[tuple[datetime, float]], start: datetime, end: datetime) -> dict[str, float]:
    """Wann (Anteil der Zeit) waren 10, 20 … 90 % erreicht?"""
    total = (end - start).total_seconds()
    if total <= 0 or not progress or progress[0][1] > MIN_PROGRESS or max(v for _, v in progress) < 80:
        return {}
    out = {}
    for step in CURVE_STEPS:
        hit = next((ts for ts, v in progress if v >= step), None)
        if hit:
            out[str(step)] = round((hit - start).total_seconds() / total, 3)
    return out


def describe(job: dict[str, Any], sig: dict[str, Timeline], phases: list[tuple[datetime, datetime]]) -> dict[str, Any]:
    """Alles, was sich aus den Sensoren über diese Reinigung ablesen lässt."""
    passes = split_passes(phases, sig.get("state"), sig.get("area"))
    out, top, first = [], 0.0, None
    for i, p in enumerate(passes):
        end = passes[i + 1]["start"] if i + 1 < len(passes) else job["end"]
        prog = points(sig.get("progress"), p["start"], end)
        if i == 0 and prog:
            # Mitten im Auftrag angefangen (nach dem Zwischenladen)?
            first = prog[0][1] if prog[0][1] < 95 else 0.0
        # Nach der Ankunft springt die Anzeige auf 0 zurück
        top = max((v for _, v in prog), default=0.0)
        if not sig.get("progress") and p["area"]:
            # Kein Fortschritt gemeldet (z.B. ältere Dreame-Modelle): Fläche nehmen
            prog = [(ts, v / p["area"] * 100) for ts, v in points(sig.get("area"), p["start"], end)]
        out.append({"at": round((p["start"] - job["start"]).total_seconds()),
                    "dur": round((end - p["start"]).total_seconds()), "doing": p["doing"], "area": p["area"],
                    "curve": progress_curve(prog, p["start"], p["end"])})
    has_progress = bool(sig.get("progress"))
    return {"passes": out, "area": out[-1]["area"] if out else None, "first_progress": first,
            "complete": not ((first or 0) > MIN_PROGRESS or (has_progress and 0 < top < 80))}


# ── Lernen ───────────────────────────────────────────────────────────────────

def _median(values: list[float]) -> float:
    return float(statistics.median(values))


def variant(mode: str, route: str) -> str:
    """"Tief"/"intensiv" dauert deutlich länger und wird getrennt gelernt."""
    route = (route or "").lower()
    return mode if route in ("", "standard", *INVALID) else f"{mode}@{route}"


def room_areas(runs: list[dict[str, Any]]) -> dict[str, float]:
    """Fläche je Raum bei *einem* Durchgang, aus Reinigungen einzelner Räume."""
    sure: dict[str, list[float]] = {}
    maybe: dict[str, list[float]] = {}
    for r in runs:
        area = (r.get("detail") or {}).get("area")
        rooms = r.get("planned") or []
        if not area or len(rooms) != 1 or not (r.get("detail") or {}).get("complete", True):
            continue
        if r.get("cycles") and not (r.get("detail") or {}).get("custom"):
            sure.setdefault(rooms[0], []).append(area / max(1, int(r["cycles"])))
        else:
            maybe.setdefault(rooms[0], []).append(area)
    out = {room: _median(v) for room, v in sure.items()}
    for room, v in maybe.items():
        # ohne bekannte Durchgänge: die kleinste Fläche ist der einfache Durchgang
        out.setdefault(room, min(v))
    return out


def plan_key(rooms: list[str]) -> str:
    return "+".join(sorted(rooms))


def plan_areas(runs: list[dict[str, Any]], single: dict[str, float]) -> dict[str, float]:
    """Fläche je Raum und je Raumkombination bei einem Durchgang."""
    combos: dict[str, list[float]] = {}
    for r in runs:
        d = r.get("detail") or {}
        rooms = r.get("planned") or []
        if len(rooms) > 1 and d.get("area") and d.get("complete"):
            combos.setdefault(plan_key(rooms), []).append(d["area"] / max(1, r.get("cycles") or 1))
    out = dict(single)
    # Aus Kombinationen auf fehlende Räume schließen: Bad+Flur 10 m², Bad allein 3 → Flur 7.
    # Nur, wenn der Rest groß ist: Bei kleinen Resten überwiegt die Schwankung der ganzen Fahrt.
    for _ in range(3):
        found: dict[str, list[float]] = {}
        for key, v in combos.items():
            missing = [x for x in key.split("+") if x not in out]
            if len(missing) == 1 and key.count("+") <= 3:
                rest = _median(v) - sum(out[x] for x in key.split("+") if x in out)
                if rest >= max(1, 0.35 * _median(v)):
                    found.setdefault(missing[0], []).append(rest)
        if not found:
            break
        out.update({room: _median(v) for room, v in found.items()})
    for key, v in combos.items():
        if any(x not in single for x in key.split("+")):   # sonst genügt die Summe
            out[key] = _median(v)
    return out


def plan_area(areas: dict[str, float], rooms: list[str]) -> float | None:
    if rooms and plan_key(rooms) in areas:
        return areas[plan_key(rooms)]
    if not rooms or any(r not in areas for r in rooms):
        return None
    return sum(areas[r] for r in rooms)


def cycles_from_area(area: float | None, single: float | None) -> int | None:
    """Wie oft wird jede Stelle geputzt? (zwei Durchgänge oder intensiv)"""
    if not area or not single:
        return None
    times = area / single
    return 1 if times < 1.5 else 2 if times < 2.8 else 3


def learn(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Kurve, Flächen, Tempo und das Verhältnis Wischen/Saugen."""
    areas = plan_areas(runs, room_areas(runs))
    curve: dict[int, list[float]] = {}
    pace: dict[str, list[float]] = {}
    ratio: dict[str, list[float]] = {}
    for r in runs:
        d = r.get("detail") or {}
        if not d.get("complete"):
            continue
        for p in d.get("passes") or []:
            for step, frac in (p.get("curve") or {}).items():
                curve.setdefault(int(step), []).append(frac)
        if r["mode"] == TWO_PASS and len(d.get("passes") or []) == 2:
            one, two = (p["dur"] for p in d["passes"])
            if one > 60:
                ratio.setdefault("*", []).append(two / one)
                ratio.setdefault(plan_key(r.get("planned") or []), []).append(two / one)
        single = plan_area(areas, r.get("planned") or [])
        if single and r["mode"]:
            secs = r["net_s"] / (single * max(1, r.get("cycles") or 1))
            pace.setdefault(variant(r["mode"], d.get("route") or ""), []).append(secs)
    return {
        "areas": areas,
        "curve": {str(k): _median(v) for k, v in curve.items() if len(v) >= 3},
        "pace_s_m2": {k: _median(v[-8:]) for k, v in pace.items()},
        "mop_ratio": {k: _median(v[-6:]) for k, v in ratio.items()},
    }


# ── Anwenden ─────────────────────────────────────────────────────────────────

def time_share(progress: float, curve: dict[str, float] | None) -> float:
    """Fortschritt (0–100 %) → Anteil der Zeit (0–1)."""
    known = {0: 0.0, **DEFAULT_CURVE, **{int(k): v for k, v in (curve or {}).items()}, 100: 1.0}
    pts, low = [], 0.0
    for k in sorted(known):
        low = max(low, known[k])
        pts.append((k, low))
    progress = max(0.0, min(100.0, progress))
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if progress <= x1:
            return y0 + (y1 - y0) * (progress - x0) / (x1 - x0)
    return 1.0


def by_area(profile: dict[str, Any], rooms: list[str], mode: str, route: str, cycles: int) -> float | None:
    """Dauer (s) aus Fläche und Tempo, wenn es genau diesen Auftrag noch nie gab."""
    single = plan_area(profile.get("areas") or {}, rooms)
    paces = profile.get("pace_s_m2") or {}
    if not single or not mode or not paces:
        return None
    pace = paces.get(variant(mode, route)) or paces.get(mode)
    if pace is None and mode in MODE_WEIGHT:
        scaled = [v / MODE_WEIGHT[k] for k, v in paces.items() if k in MODE_WEIGHT]
        pace = _median(scaled) * MODE_WEIGHT[mode] if scaled else None
    return pace * single * max(1, cycles) if pace else None


def recharge_left(battery: float) -> float:
    """Sekunden, bis er nach dem Zwischenladen weiterputzt."""
    return max(CHARGE_TARGET - battery, 0) / CHARGE_PER_MIN * 60


def recharge_ahead(rest_s: float, battery: Timeline | None, start: datetime, now: datetime) -> float:
    """Reicht der Akku nicht bis zum Ende, kommt eine Ladepause dazu (s)."""
    rows = points(battery, start - timedelta(minutes=5), now)
    if len(rows) < 2:
        return 0.0
    # Verbrauch seit dem höchsten Stand (Zwischenstopps laden nur wenig nach)
    top = max(rows, key=lambda x: (x[1], x[0]))
    mins, used = (now - top[0]).total_seconds() / 60, top[1] - rows[-1][1]
    if mins < 20 or used < 8:
        return 0.0
    rate, left, extra = used / mins, rows[-1][1] - CHARGE_BELOW, 0.0
    need = rest_s / 60 * rate
    while need > left and extra < 6 * 3600:
        need -= max(left, 0)
        extra += (CHARGE_TARGET - CHARGE_BELOW) / CHARGE_PER_MIN * 60
        left = CHARGE_TARGET - CHARGE_BELOW
    return extra
