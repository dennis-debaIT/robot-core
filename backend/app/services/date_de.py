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


_DAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag", "sonnabend")
_WD = rf"(?P<wd>{'|'.join(_DAYS)})(?P<part>morgen|vormittag|mittag|nachmittag|abend|nacht)?"
_COUNT = {"einer": 1, "einem": 1, "eine": 1, "ein": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "zwölf": 12}
_NR = rf"(?P<n>\d{{1,2}}|{'|'.join(_COUNT)})"
_ORD = {"ersten": 1, "1.": 1, "zweiten": 2, "2.": 2, "dritten": 3, "3.": 3, "vierten": 4, "4.": 4, "letzten": 5}
_WD_IN_WEEKS = re.compile(rf"\b(?:am\s+)?{_WD}\s+in\s+{_NR}\s+wochen?\b", re.IGNORECASE)
_IN_WEEKS_WD = re.compile(rf"\bin\s+{_NR}\s+wochen?\s+(?:am\s+)?{_WD}\b", re.IGNORECASE)
_NEXT_WEEK_WD = re.compile(rf"\b(?:in\s+der\s+)?(?P<w>über)?(?:nächste|kommende)n?\s+woche\s+(?:am\s+)?{_WD}\b", re.IGNORECASE)
_WD_NEXT_WEEK = re.compile(rf"\b(?:am\s+)?{_WD}\s+(?:in\s+der\s+|der\s+)?(?P<w>über)?(?:nächste|kommende)n?\s+woche\b", re.IGNORECASE)
_IN_SPAN = re.compile(rf"\b(?:heute\s+)?in\s+{_NR}\s+(?P<u>wochen?|monat(?:en)?|jahr(?:en)?)\b", re.IGNORECASE)
_NTH_IN = re.compile(rf"\bam\s+(?P<o>{'|'.join(re.escape(o) for o in _ORD)})\s+{_WD}\s+(?:im|in)\s+(?:(?P<mon>{'|'.join(MONTHS)})|(?P<rel>diesem|nächsten|kommenden)\s+monat)\b", re.IGNORECASE)
_FEAST = {r"silvester(?:abend)?": (12, 31), r"neujahr(?:stag)?": (1, 1), r"heilig\s?abend": (12, 24), r"(?:ersten|1\.)\s+(?:weihnachts)?feiertag|(?:ersten|1\.)\s+weihnachtstag": (12, 25),
          r"(?:zweiten|2\.)\s+(?:weihnachts)?feiertag|(?:zweiten|2\.)\s+weihnachtstag": (12, 26), r"nikolaus(?:tag)?": (12, 6), r"halloween": (10, 31)}
_WORDS = ("ersten", "zweiten", "dritten", "vierten", "fünften", "sechsten", "siebten", "achten", "neunten", "zehnten", "elften", "zwölften")
_WORD_DATE = re.compile(rf"\bam\s+(?P<o>{'|'.join(_WORDS)})\s+(?P<mon>{'|'.join(MONTHS)})\b", re.IGNORECASE)
_ANY_DAY = re.compile(rf"\b(?:heute|(?:über)?morgen|(?:{'|'.join(_DAYS)})(?:s|morgen|vormittag|mittag|nachmittag|abend|nacht)?|jede[nmrs]?|täglich)\b", re.IGNORECASE)
_PAST = re.compile(rf"\b(?:vor)?gestern\b|\b(?:letzte[nrs]?|vergangene[nrs]?|vorige[nrs]?)\s+(?:{'|'.join(_DAYS)}|woche|monat|jahr)\b(?!\s+(?:im|des|in)\b)", re.IGNORECASE)


def _weekday(name: str) -> int:
    return 5 if name.lower() == "sonnabend" else _DAYS.index(name.lower())


def nth_weekday(year: int, month: int, nth: int, weekday: int) -> date | None:
    """Der wievielte Wochentag im Monat; 5 steht für den letzten."""
    first = date(year, month, 1)
    d = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))
    while nth == 5 and d.month != month:
        d -= timedelta(days=7)
    return d if d.month == month else None


def add_months(day: date, months: int) -> date:
    total = day.year * 12 + day.month - 1 + months
    year, month = total // 12, total % 12 + 1
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(day.day, last))


def plain(text: str, today: date) -> str:
    """„in zwei Wochen am Montag“, „übernächste Woche Freitag“, „an Silvester“ → „am 11.1.2027“.

    Ohne diese Umrechnung nahm Erika den Rest des Satzes: „an Silvester um 20 Uhr“ wurde heute 20 Uhr."""
    t = " ".join((text or "").split())
    if find(t, today):
        return t
    monday = today - timedelta(days=today.weekday())

    def put(m: re.Match[str], d: date, rest: str = "") -> str:
        part = (m.groupdict().get("part") or "").lower()
        word = {"morgen": " morgens", "": ""}.get(part, f" {part}s")
        return " ".join(f"{t[:m.start()]}am {d.day}.{d.month}.{d.year}{word}{rest}{t[m.end():]}".split())

    def number(m: re.Match[str]) -> int:
        return int(m["n"]) if m["n"].isdigit() else _COUNT[m["n"].lower()]
    if m := _IN_WEEKS_WD.search(t):
        return put(m, monday + timedelta(days=7 * number(m) + _weekday(m["wd"])))
    if m := _WD_IN_WEEKS.search(t):
        return put(m, today + timedelta(days=((_weekday(m["wd"]) - today.weekday()) % 7 or 7) + 7 * number(m)))
    if m := _NEXT_WEEK_WD.search(t) or _WD_NEXT_WEEK.search(t):
        return put(m, monday + timedelta(days=(14 if m["w"] else 7) + _weekday(m["wd"])))
    if m := _NTH_IN.search(t):
        nth, wd = _ORD[m["o"].lower()], _weekday(m["wd"])
        base = add_months(today.replace(day=1), 0 if (m["rel"] or "").lower() == "diesem" else 1) if m["rel"] else None
        if base:
            d = nth_weekday(base.year, base.month, nth, wd)
        else:
            month = MONTHS.index(m["mon"].lower()) + 1
            d = nth_weekday(today.year, month, nth, wd)
            d = d if d and d >= today else nth_weekday(today.year + 1, month, nth, wd)
        return put(m, d) if d else t
    if m := _WORD_DATE.search(t):
        d = _next(_WORDS.index(m["o"].lower()) + 1, MONTHS.index(m["mon"].lower()) + 1, None, today)
        return put(m, d) if d else t
    if _ANY_DAY.search(t):
        return t
    if m := re.search(r"\bin\s+(?:einem\s+)?halben\s+jahr\b", t, re.IGNORECASE):
        return put(m, add_months(today, 6))
    if m := _IN_SPAN.search(t):
        n, unit = number(m), m["u"].lower()[0]
        return put(m, today + timedelta(days=7 * n) if unit == "w" else add_months(today, n * (12 if unit == "j" else 1)))
    for name, (month, day) in _FEAST.items():
        # „Erinnere mich um 18 Uhr an Silvester“: dort ist Silvester der Anlass, nicht der Tag
        if (m := re.search(rf"\b(?:(?P<pre>an|am|zu)\s+)?(?:{name})\b(?=\s+\S)", t, re.IGNORECASE)) and (d := _next(day, month, None, today)):
            if not re.fullmatch(r"\W*(?:ein|eintragen|an|erinnern|in\s+(?:den|meinen|unseren)\s+kalender(?:\s+ein(?:tragen)?)?)\W*", t[m.end():], re.IGNORECASE):
                return put(m, d)
    return t


def roughly(text: str, today: date) -> str:
    """„Ende Januar“, „Anfang März“, „Ende des Monats“ → ein fester Tag. Nur für Erinnerungen, ein Termin braucht den genauen Tag."""
    m = re.search(rf"\b(?P<w>anfang|mitte|ende)\s+(?:(?P<mon>{'|'.join(MONTHS)})|(?P<rel>des|diesen|nächsten)\s+monats?)\b", text, re.IGNORECASE)
    if not m:
        return text
    if m["mon"]:
        month = MONTHS.index(m["mon"].lower()) + 1
        first = date(today.year + (month < today.month), month, 1)
    else:
        first = add_months(today.replace(day=1), 1 if m["rel"].lower() == "nächsten" else 0)

    def day(first: date) -> date:
        return {"anfang": first, "mitte": first.replace(day=15), "ende": add_months(first, 1) - timedelta(days=1)}[m["w"].lower()]
    d = day(first)
    if d < today:
        d = day(add_months(first, 12 if m["mon"] else 1))
    return f"{text[:m.start()]}am {d.day}.{d.month}.{d.year}{text[m.end():]}"


def past(text: str) -> bool:
    """Liegt der genannte Tag schon zurück („gestern um 8“, „letzten Freitag“)?"""
    return bool(_PAST.search(text or "")) and not re.search(r"\b(?:heute|(?:über)?morgen|nächste\w*|kommende\w*)\b", text or "", re.IGNORECASE)
