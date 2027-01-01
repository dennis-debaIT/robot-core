"""Was ist für dieses Gerät üblich, und was ist es nicht? Reine Rechnung aus Stundenwerten in Watt.

Gemeldet wird nur, was sich belegen lässt:
* ``more``    – Kühlgeräte und Dauerläufer: drei volle Tage hintereinander klar über dem Üblichen
* ``running`` – Kühlgerät läuft viele Stunden ohne Pause, obwohl es sonst Pausen macht (Tür offen, vereist)
* ``silent``  – Kühlgerät ist viele Stunden nicht angesprungen
* ``left``    – Backofen, Bügeleisen und Ähnliches laufen ungewöhnlich lange (``running_since``)
Waschmaschine, Fernseher und Ähnliches werden nur ausgewertet: Ihr Verbrauch hängt davon ab, wie oft man sie benutzt."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from math import ceil
from statistics import median
from typing import Any

MIN_DAYS = 7             # so lange lernt Erika, bevor sie etwas auffällig findet
RECENT = 3
BASE_DAYS = 28
FULL = 22                # Stunden, ab denen ein Tag als vollständig gilt (kurze Ausfälle werden hochgerechnet)
MORE = 1.3
Hour = tuple[float, float, float]      # Mittel, kleinster, größter Wert


def days(hours: dict[datetime, Hour]) -> dict[date, float]:
    """kWh je vollem Tag, Ortszeit (die Schlüssel tragen sie)."""
    by: dict[date, list[float]] = defaultdict(list)
    for at, (mean, _lo, _hi) in hours.items():
        by[at.date()].append(max(0.0, mean))
    return {d: sum(v) / len(v) * 24 / 1000 for d, v in by.items() if len(v) >= FULL}


def usual(daily: dict[date, float], today: date, span: int = 30) -> float | None:
    """Mittlerer Tagesverbrauch der letzten Wochen."""
    v = [x for d, x in daily.items() if today - timedelta(days=span) <= d < today]
    return sum(v) / len(v) if len(v) >= RECENT else None


def standby(hours: dict[datetime, Hour]) -> float | None:
    """Was ein Gerät zieht, wenn es nichts tut. ``None``, wenn es gar nicht ruht oder nichts zieht."""
    if len(hours) < MIN_DAYS * FULL:
        return None
    means = sorted(m for m, _lo, _hi in hours.values())
    low, top = means[len(means) // 5], max(hi for _m, _lo, hi in hours.values())
    return round(low, 1) if 2 <= low <= 60 and top >= low * 3 else None


def _streaks(flags: list[tuple[datetime, bool]]) -> tuple[list[int], int]:
    """(Längen der abgeschlossenen Serien, Länge der laufenden Serie). Eine Lücke in den Daten beendet eine Serie."""
    done, n, last = [], 0, None
    for at, hit in flags:
        if last is not None and at - last > timedelta(hours=1):
            if n:
                done.append(n)
            n = 0
        if hit:
            n += 1
        elif n:
            done.append(n)
            n = 0
        last = at
    return done, n


def run_size(hours: dict[datetime, Hour]) -> tuple[float, int] | None:
    """(kWh, Stunden) eines üblichen Laufs, aus den letzten zehn. Zusammenhängende Stunden gelten als ein Lauf."""
    runs, last = [], None
    for at, (mean, _lo, _hi) in sorted(hours.items()):
        if mean < 30:
            continue
        if last is not None and at - last <= timedelta(hours=1):
            runs[-1].append(mean)
        else:
            runs.append([mean])
        last = at
    done = [r for r in runs if sum(r) >= 150][-10:]
    if len(done) < 3:
        return None
    return round(median(sum(r) for r in done) / 1000, 2), max(1, round(median(len(r) for r in done)))


def more(daily: dict[date, float], today: date) -> dict[str, Any] | None:
    recent = [daily.get(today - timedelta(days=i)) for i in range(1, RECENT + 1)]
    base = sorted(v for d, v in daily.items() if today - timedelta(days=RECENT + BASE_DAYS) <= d < today - timedelta(days=RECENT))
    if None in recent or len(base) < MIN_DAYS:
        return None
    now, before = median(recent), median(base)
    high = base[min(len(base) - 1, int(len(base) * 0.9))]
    if before < 0.05 or now < before * MORE or now - before < 0.15 or min(recent) < before * 1.2 or now <= high:
        return None
    return {"code": "more", "now": now, "before": before, "pct": round((now / before - 1) * 100)}


def cooling(hours: dict[datetime, Hour], now: datetime) -> dict[str, Any] | None:
    """Läuft ohne Pause oder springt gar nicht mehr an. Verglichen wird mit dem, was genau dieses Gerät sonst tut."""
    rows = sorted(hours.items())
    if not rows or now - rows[-1][0] > timedelta(hours=2, minutes=30):
        return None
    edge = rows[-1][0] - timedelta(hours=24)
    base = [(at, h) for at, h in rows if edge - timedelta(days=21) <= at <= edge]
    if len(base) < (MIN_DAYS - 2) * FULL:
        return None
    level = median(hi for _at, (_m, _lo, hi) in base)
    if level < 10:
        return None                                  # läuft kaum, nichts zu vergleichen
    rests = lambda h: h[1] <= level * 0.25           # noqa: E731 — in dieser Stunde stand der Kompressor still
    quiet = lambda h: h[2] <= level * 0.25           # noqa: E731 — in dieser Stunde lief er nie
    tail = [(at, h) for at, h in rows if at >= edge - timedelta(days=21)]
    found = None
    if sum(rests(h) for _at, h in base) >= len(base) * 0.6:      # Geräte mit Dauerläufer-Kompressor machen nie Pause
        old, _ = _streaks([(at, not rests(h)) for at, h in base])
        _, run = _streaks([(at, not rests(h)) for at, h in tail])
        if run >= max(6, 2 * _typical(old) + 1):
            found = {"code": "running", "hours": run}
    old, _ = _streaks([(at, quiet(h)) for at, h in base])
    _, run = _streaks([(at, quiet(h)) for at, h in tail])
    if run >= max(5, 2 * _typical(old) + 1):
        found = {"code": "silent", "hours": run}
    return found


def _typical(streaks: list[int]) -> int:
    """Fast die längste übliche Serie. Eine einzelne Störung in der Lernzeit soll das Maß nicht verschieben."""
    s = sorted(streaks)
    return s[min(len(s) - 1, int(len(s) * 0.95))] if len(s) >= 5 else (ceil(median(s)) if s else 0)


ON_W = 15.0              # darunter ist ein Heizgerät aus (Uhr, Bereitschaft)
PAUSE = timedelta(minutes=20)          # so lange darf der Thermostat abschalten, ohne dass das Gerät als aus gilt


def running_since(points: list[tuple[datetime, float | None]], now: datetime) -> datetime | None:
    """Seit wann ein Heizgerät läuft, aus den Messwerten (Zeit, Watt). ``None``: aus, oder gerade kein Messwert."""
    pts = sorted((p for p in points if p[0] <= now), key=lambda p: p[0])
    if not pts or pts[-1][1] is None:
        return None
    start = low = None
    for at, w in pts:
        if w is not None and w >= ON_W:
            if start is None or low is not None and at - low > PAUSE:
                start = at
            low = None
        elif start is not None and low is None:
            low = at
    return None if start is None or low is not None and now - low > PAUSE else start


def judge(kind: str, hours: dict[datetime, Hour], now: datetime) -> dict[str, Any] | None:
    """Das Dringendste zuerst."""
    if kind == "cool" and (hit := cooling(hours, now)):
        return hit
    return more(days(hours), now.date()) if kind in ("cool", "always") else None
