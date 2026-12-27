"""Vergangene Zeiträume aus einer Frage: „letzte Woche“, „im November“, „am Freitag“, „die letzten 14 Tage“."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

_I = re.IGNORECASE
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_NUM = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "zehn": 10, "vierzehn": 14, "dreißig": 30}
_OLD = r"(?:letzte|vorige|vergangene)[nmrs]?"
_MONTH = "|".join(MONTHS)


@dataclass(frozen=True)
class Period:
    first: date
    last: date
    label: str              # steht am Satzanfang: „Letzte Woche“, „Im November“
    before: str = ""        # „als in der Woche davor“, leer ohne sinnvollen Vergleich

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    def previous(self) -> tuple[date, date]:
        end = self.first - timedelta(days=1)
        return (end.replace(day=1), end) if "Monat" in self.before else (self.first - timedelta(days=self.days), end)


def _month(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def parse(text: str, today: date | None = None) -> Period | None:
    if today is None:
        from app.services.situation_service import now_local
        today = now_local().date()
    t, one = " ".join((text or "").split()), timedelta(days=1)
    has = lambda rx: re.search(rx, t, _I)  # noqa: E731
    if has(r"\bvorgestern\b"):
        return Period(today - 2 * one, today - 2 * one, "Vorgestern", "als am Tag davor")
    if has(r"\bgestern\b"):
        return Period(today - one, today - one, "Gestern", "als am Tag davor")
    if m := has(rf"\b{_OLD}\s+(\d{{1,3}}|{'|'.join(_NUM)})\s+(tage?n?|wochen?|monaten?|monate)\b"):
        n = int(m[1]) if m[1].isdigit() else _NUM[m[1].lower()]
        n *= 1 if m[2].lower().startswith("tag") else 7 if m[2].lower().startswith("woche") else 30
        n = max(1, min(n, 730))
        return Period(today - (n - 1) * one, today, f"In den letzten {n} Tagen")
    if m := has(rf"\b(?:vom|zwischen\s+dem|von)\s+(\d{{1,2}})\.\s?(?:(\d{{1,2}})\.|({_MONTH}))?\s*(?:bis|und)\s+(?:(?:zum|dem)\s+)?(\d{{1,2}})\.\s?(?:(\d{{1,2}})\.?|({_MONTH}))"):
        names = [x.lower() for x in MONTHS]
        end_month = int(m[5]) if m[5] else names.index(m[6].lower()) + 1
        start_month = int(m[2]) if m[2] else names.index(m[3].lower()) + 1 if m[3] else end_month
        try:
            last = date(today.year, end_month, int(m[4]))
            first = date(today.year, start_month, int(m[1]))
            if first > today:
                first, last = first.replace(year=first.year - 1), last.replace(year=last.year - 1)
            if last < first:                            # über den Jahreswechsel
                first = first.replace(year=first.year - 1)
        except ValueError:
            return None
        start_name = "" if start_month == end_month else f" {MONTHS[first.month - 1]}"
        return Period(first, min(last, today), f"Vom {first.day}.{start_name} bis {last.day}. {MONTHS[last.month - 1]}")
    if m := has(r"\bam\s+(\d{1,2})\.\s?(?:(\d{1,2})\.|(" + _MONTH + r"))\s?(20\d\d)?"):
        month = int(m[2]) if m[2] else [x.lower() for x in MONTHS].index(m[3].lower()) + 1
        try:
            day = date(int(m[4]) if m[4] else today.year, month, int(m[1]))
            if day > today and not m[4]:
                day = day.replace(year=day.year - 1)
        except ValueError:
            return None
        return Period(day, day, f"Am {day.day}. {MONTHS[day.month - 1]}", "als am Tag davor") if day <= today else None
    if m := has(rf"\b(?:im\s+|{_OLD}\s+|vom\s+|seit\s+)?({_MONTH})(?:\s+(20\d\d))?\b"):
        if m[1].lower() == "mai" or m[1][0].isupper() or has(rf"\bim\s+{m[1]}"):
            month = [x.lower() for x in MONTHS].index(m[1].lower()) + 1
            year = int(m[2]) if m[2] else today.year - (month > today.month)
            first, last = _month(year, month)
            if first > today:
                return None
            if m[0].lower().startswith("seit"):
                return Period(first, today, f"Seit {MONTHS[month - 1]}")
            return Period(first, min(last, today), f"Im {MONTHS[month - 1]}{f' {year}' if year != today.year else ''}", "als im Monat davor" if last < today else "")
    if m := has(rf"\bseit\s+(?:{_OLD}\s+)?({'|'.join(DAYS)})\b"):
        day = today - ((today.weekday() - [d.lower() for d in DAYS].index(m[1].lower())) % 7 or 7) * one
        return Period(day, today, f"Seit {DAYS[day.weekday()]}")
    if m := has(rf"\b(?:am|{_OLD}|vom)\s+(?:{_OLD}\s+)?({'|'.join(DAYS)})\b"):
        back = (today.weekday() - [d.lower() for d in DAYS].index(m[1].lower())) % 7 or 7
        day = today - back * one
        return Period(day, day, f"Am {DAYS[day.weekday()]}", "als am Tag davor")
    old = bool(has(rf"\b{_OLD}\s+(?:\w+\s+)?(?:woche|monats?|jahr\w*|wochenende)\b"))
    if has(r"\bwochenende\b"):
        saturday = today - timedelta(days=(today.weekday() - 5) % 7 or (0 if today.weekday() == 5 else 7))
        return Period(saturday, min(saturday + one, today), "Am Wochenende")
    if has(r"\bwoche\b|\bwochen(?:ertrag|verbrauch|kosten)\b"):
        monday = today - today.weekday() * one
        return Period(monday - 7 * one, monday - one, "Letzte Woche", "als in der Woche davor") if old else Period(monday, today, "Diese Woche")
    if has(r"\bmonats?\b|\bmonats(?:ertrag|verbrauch|kosten)\b"):
        first = today.replace(day=1)
        if old:
            end = first - one
            return Period(end.replace(day=1), end, "Letzten Monat", "als im Monat davor")
        return Period(first, today, "Diesen Monat")
    if has(r"\bjahre?s?\b|\bjahres(?:ertrag|verbrauch|kosten)\b") and not has(r"\b20\d\d\b"):
        first = today.replace(month=1, day=1)
        return Period(first.replace(year=first.year - 1), first - one, "Letztes Jahr") if old else Period(first, today, "Dieses Jahr")
    if m := has(r"\b(20\d\d)\b"):
        year = int(m[1])
        return Period(date(year, 1, 1), min(date(year, 12, 31), today), f"Im Jahr {year}") if year <= today.year else None
    if m := has(r"\b(?:im|letzte[nr]|vergangene[nr]|diese[nr]|den)\s+(sommer|frühling|frühjahr|herbst)\b"):
        start = {"sommer": 6, "frühling": 3, "frühjahr": 3, "herbst": 9}[m[1].lower()]
        year = today.year - (start > today.month)
        last = min(_month(year, start + 2)[1], today)
        return Period(date(year, start, 1), last, f"Im {m[1].capitalize()}")
    if has(r"\bheute\b"):
        return Period(today, today, "Heute")
    return None
