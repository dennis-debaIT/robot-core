"""Reisen sofort erkennen („ich fahre vom 22.12 - 24.12 nach Oslo“).

Die Faden-Auswertung per Sprachmodell läuft nur alle paar Stunden — eine Reise
mit Datum soll Erika aber schon im selben Gespräch kennen und bestätigen. Daher
hier eine feste Erkennung: Ich-Form + Reise-Verb + Datum(sbereich) + Ziel. Der
Faden fragt am Tag nach der Rückkehr nach („Wie war es in Oslo?“).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

_VERB = re.compile(
    r"\b(?:ich|wir)\s+(?:fahre|fahren|fliege|fliegen|reise|reisen|bin|sind|gehe|gehen|mache|machen)\b"
    r"|\b(?:fahre|fliege|reise)\s+(?:ich|wir)\b"
    r"|\bmein(?:e|en)?\s+(?:reise|urlaub|trip|flug)\b", re.I)
_TRAVEL_WORD = re.compile(
    r"\b(?:fahre|fahren|fliege|fliegen|reise|reisen|urlaub|trip|flug|unterwegs|verreist|dort\s*hin|dahin|hin)\b", re.I)
_DATE = r"(\d{1,2})\.\s?(\d{1,2})\.?(?:\s?(\d{4}))?"
_RANGE = re.compile(rf"(?:vom\s+|von\s+)?{_DATE}\s*(?:-|–|bis(?:\s+zum)?)\s*{_DATE}", re.I)
_SINGLE = re.compile(rf"\bam\s+{_DATE}", re.I)
_DEST = re.compile(r"\b(?:nach|in|im|auf)\s+([A-ZÄÖÜ][\wäöüß\-]+(?:\s+[A-ZÄÖÜ][\wäöüß\-]+)?)")
_NOT_PLACE = {"Urlaub", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag",
              "Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
              "Oktober", "November", "Dezember", "Ordnung", "Zukunft", "Ruhe"}


def _mk(d: str, m: str, y: str, today: date) -> date | None:
    try:
        dd = date(int(y) if y else today.year, int(m), int(d))
    except ValueError:
        return None
    if not y and dd < today - timedelta(days=14):
        dd = dd.replace(year=today.year + 1)
    return dd


def detect(message: str, today: date) -> dict[str, Any] | None:
    """{"dest", "start", "end"} oder None."""
    text = message or ""
    if not _VERB.search(text) or not _TRAVEL_WORD.search(text):
        return None
    start = end = None
    m = _RANGE.search(text)
    if m:
        start, end = _mk(*m.group(1, 2, 3), today), _mk(*m.group(4, 5, 6), today)
        if start and end and end < start:
            end = end.replace(year=end.year + 1)
    else:
        m = _SINGLE.search(text)
        if m:
            start = end = _mk(*m.group(1, 2, 3), today)
    if not start or not end or end < today or (end - start).days > 60:
        return None
    dest = next((d for d in _DEST.findall(text) if d.split()[0] not in _NOT_PLACE), None)
    if not dest:
        return None
    return {"dest": dest, "start": start, "end": end}


def _fmt(a: date, b: date) -> str:
    if a == b:
        return f"am {a.day}.{a.month}."
    return f"vom {a.day}.{a.month}. bis {b.day}.{b.month}."


def remember(person: str | None, message: str, today: date | None = None) -> str | None:
    """Legt den Reise-Faden an; gibt einen kurzen Bestätigungssatz zurück (nur wenn neu)."""
    if not person:
        return None
    from . import service as ts
    if not ts.enabled() or not ts.person_enabled(person):
        return None
    if today is None:
        from datetime import datetime
        today = datetime.now(ts._tz()).date()
    trip = detect(message, today)
    if not trip:
        return None
    when = _fmt(trip["start"], trip["end"])
    dest_l = trip["dest"].lower()
    if any(dest_l in t["text"].lower() for t in ts.open_for(person)):
        return None                       # schon bekannt (z. B. von der Faden-Auswertung)
    res = ts.create(person, f"Reise nach {trip['dest']} {when}", question=f"Wie war es in {trip['dest']}?",
                    kind="termin", source="reise", ask_on=(trip["end"] + timedelta(days=1)).isoformat())
    if not res.get("created"):
        return None
    return f"Ich hab mir deine Reise nach {trip['dest']} {when} gemerkt."
