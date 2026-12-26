"""Grobe Fahrzeit von zu Hause: Luftlinie zwischen zwei Orten, umgerechnet auf Straße und Tempo.

Für dieselbe Strecke von rund 35 km nannte Gemma zwei Stunden und Groq zwanzig Minuten. Mit dieser
Zeile im Prompt formulieren beide nur noch. Kein Routendienst, deshalb immer „geschätzt“."""
from __future__ import annotations

import math
import re

_PLACE = re.compile(r"\b(?i:nach|bis|in|bei)\s+(?!(?i:hause|urlaub|der|die|das|dem|den)\b)(?P<x>(?:(?:Bad|Sankt|St\.)\s+)?[A-ZÄÖÜ][\wäöüß-]{2,}(?:\s+(?:am|an\s+der)\s+[A-ZÄÖÜ]\w+)?)")
MAX_KM = 500        # weiter weg liegen oft Meer oder Fähre dazwischen
_FAR = {"münchen", "stuttgart", "augsburg", "nürnberg", "regensburg", "passau", "ulm", "konstanz", "karlsruhe", "saarbrücken", "freiburg", "kiel", "flensburg", "rostock"}  # quer durch Deutschland, ohne Wasser dazwischen


def _air_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def estimate(air_km: float) -> tuple[int, int]:
    """(Straßenkilometer, Minuten)"""
    road = air_km * 1.3
    speed = 50 if road < 30 else 62 if road < 80 else 82 if road < 200 else 95
    minutes = road / speed * 60
    return (max(1, round(road)) if road < 30 else round(road / 5) * 5), max(5, round(minutes / 5) * 5)


def _span(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    hours = f"{h} Stunde{'n' if h != 1 else ''}" if h else ""
    return " ".join(x for x in (hours, f"{m} Minuten" if m else "") if x)


def trip(message: str, home: str) -> tuple[str, int, int] | None:
    """(Ziel, Straßenkilometer, Minuten) von zu Hause, geschätzt."""
    m = _PLACE.search(message or "")
    if not m or not home or m["x"].lower() == home.lower():
        return None
    try:
        from app.search.providers.weather import WeatherProvider
        provider = WeatherProvider()
        a, b = provider._geocode(home), provider._geocode(m["x"])
    except Exception:  # noqa: BLE001 — ohne Netz schätzt das Modell
        return None
    if not a or not b:
        return None
    air = _air_km(a[:2], b[:2])
    if not 1 < air <= (900 if m["x"].lower() in _FAR else MAX_KM):
        return None
    return (m["x"], *estimate(air))


def line(message: str, home: str) -> str:
    hit = trip(message, home)
    if not hit:
        return ""
    place, km, minutes = hit
    return f"FAHRT: Von {home} nach {place} sind es mit dem Auto etwa {km} Kilometer, geschätzt {_span(minutes)}. Nenne genau diese Werte und dass es geschätzt ist."
