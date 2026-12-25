"""Kalenderdaten in Worten: „am 3. Mai“, „vom 1. bis 14. Juli“, „vom 28.12. bis 3.1.“.

Ohne Jahr gilt immer das nächste Vorkommen. Das Modell trug „1. bis 14. Juli“ im Dezember als einzelne
Stunde im vergangenen Juli ein."""
from __future__ import annotations

import re
from datetime import date, timedelta

MONTHS = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember")
_M = r"(?:" + "|".join(MONTHS) + r"|jänner|maerz)"
_D = r"(?P<{0}d>0?[1-9]|[12]\d|3[01])\.\s*(?:(?P<{0}n>{1})|(?P<{0}m>0?[1-9]|1[0-2])\.(?!\s*uhr))?(?:\s*(?P<{0}y>20\d\d))?"
_RANGE = re.compile(r"\b(?:(?:vom|von|am|ab)\s+)?(?:dem\s+)?" + _D.format("a", _M) + r"\s*(?:bis(?:\s+(?:zum|einschließlich))?|-|–)\s*(?:dem\s+)?" + _D.format("b", _M), re.IGNORECASE)
_ONE = re.compile(r"\b(?:(?:für\s+den|am|den|für)\s+)?" + _D.format("a", _M), re.IGNORECASE)


def _month(m: re.Match[str], k: str) -> int | None:
    if m[k + "n"]:
        name = m[k + "n"].lower().replace("jänner", "januar").replace("maerz", "märz")
        return MONTHS.index(name) + 1
    return int(m[k + "m"]) if m[k + "m"] else None


def _next(day: int, month: int, year: str | None, floor: date) -> date | None:
    try:
        if year:
            return date(int(year), month, day)
        for y in range(floor.year, floor.year + 5):           # 29. Februar
            try:
                if (d := date(y, month, day)) >= floor:
                    return d
            except ValueError:
                continue
    except ValueError:
        pass
    return None


def find(text: str, today: date) -> tuple[date, date, tuple[int, int]] | None:
    """(erster Tag, letzter Tag, Fundstelle). Ein einzelnes Datum hat denselben ersten und letzten Tag."""
    if m := _RANGE.search(text or ""):
        end_month = _month(m, "b")
        if end_month:
            start_month = _month(m, "a") or end_month
            last_year = m["by"]
            first = _next(int(m["ad"]), start_month, m["ay"] or (last_year if start_month <= end_month else None), today)
            last = _next(int(m["bd"]), end_month, last_year, first) if first else None
            if first and last and first <= last <= first + timedelta(days=366):
                return first, last, m.span()
        return None
    if (m := _ONE.search(text or "")) and (month := _month(m, "a")):
        if d := _next(int(m["ad"]), month, m["ay"], today):
            return d, d, m.span()
    return None


def spoken(first: date, last: date) -> str:
    names = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
    if first == last:
        return f"{names[first.weekday()]}, {first:%d.%m.%Y}"
    return f"{first.day}.{first.month}.{'' if first.year == last.year else first.year} bis {last.day}.{last.month}.{last.year}"
