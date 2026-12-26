"""„Wie viele Tage noch bis Silvester?“, „Wie lange ist das noch hin?“, „Wann geht die Sonne unter?“

Rechnen mit Tagen können Sprachmodelle nicht zuverlässig („63 Tage“ statt 72 bis zum 5. März)."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_MONTHS = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember")
_ASK = re.compile(r"\bwie\s+(?:viele?\s+(?:tage|wochen|nächte)|lange)\b.*\bbis\b\s*(?P<x>.+)$|\bwie\s+(?:viele?\s+tage|lange)\b.*\b(?P<that>das|dahin|hin)\b", _I)
_DATE = re.compile(rf"\b(\d{{1,2}})\.\s*(?:(\d{{1,2}})\.?|({'|'.join(_MONTHS)}))(?:\s*(20\d\d))?", _I)
_SUN = re.compile(r"\bwann\s+(?:geht|wird)\b.*\b(?:die\s+)?sonne\w*\b.*\b(?P<a>unter|auf)\b|\bwann\s+(?:ist\s+)?(?:der\s+)?sonnen(?P<b>unter|auf)gang\b|\bwann\s+wird\s+es\s+(?:heute\s+|morgen\s+)*(?P<c>dunkel|hell)\b", _I)


def easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    return date(year, (h + k - 7 * m + 114) // 31, (h + k - 7 * m + 114) % 31 + 1)


_FIXED = (("Heiligabend", r"heiligabend|heiliger\s+abend", (24, 12)), ("Weihnachten", r"weihnacht\w*", (24, 12)), ("Silvester", r"silvester", (31, 12)),
          ("Neujahr", r"neujahr|neuen?\s+jahr", (1, 1)), ("Nikolaus", r"nikolaus\w*", (6, 12)), ("Halloween", r"halloween", (31, 10)),
          ("zum Valentinstag", r"valentinstag", (14, 2)), ("zum Tag der Arbeit", r"tag\s+der\s+arbeit", (1, 5)))


def find_day(text: str, today: date, birthdays: dict[str, tuple[int, int]] | None = None, me: str | None = None) -> tuple[str, date] | None:
    """(Bezeichnung nach „bis“, nächster Tag)"""
    def upcoming(d: int, m: int) -> date | None:
        for year in range(today.year, today.year + 5):      # 29. Februar
            try:
                if (day := date(year, m, d)) >= today:
                    return day
            except ValueError:
                continue
        return None
    if re.search(r"geburtstag", text, _I):
        for name, (d, m) in (birthdays or {}).items():
            mine = name.lower() == (me or "").lower() and re.search(r"\bmein\w*\b", text, _I)
            if mine or re.search(rf"\b{re.escape(name)}s?\b", text, _I):
                day = upcoming(d, m)
                return ("zu deinem Geburtstag" if mine else f"zum Geburtstag von {name}", day) if day else None
    for label, rx, (d, m) in _FIXED:
        if re.search(rf"\b(?:{rx})\b", text, _I):
            return label, upcoming(d, m)
    if re.search(r"\boster\w*\b", text, _I):
        day = easter(today.year)
        return "Ostern", day if day >= today else easter(today.year + 1)
    for label, rx, off in (("Karfreitag", r"karfreitag", -2), ("Christi Himmelfahrt", r"(?:christi\s+)?himmelfahrt|vatertag", 39), ("Pfingsten", r"pfingst\w*", 49), ("Rosenmontag", r"rosenmontag", -48)):
        if re.search(rf"\b(?:{rx})\b", text, _I):          # das Modell verrechnete sich bei Pfingsten um sechs Tage
            day = easter(today.year) + timedelta(days=off)
            return label, day if day >= today else easter(today.year + 1) + timedelta(days=off)
    if m := _DATE.search(text):
        month = int(m[2]) if m[2] else _MONTHS.index(m[3].lower()) + 1
        try:
            day = date(int(m[4]), month, int(m[1])) if m[4] else upcoming(int(m[1]), month)
        except ValueError:
            day = None
        if day and day >= today:
            return f"zum {day.day}. {_MONTHS[day.month - 1].capitalize()}", day
    return None


def answer(label: str, day: date, today: date) -> str:
    n = (day - today).days
    if n == 0:
        return "Das ist heute!"
    if n == 1:
        return "Das ist schon morgen."
    weeks = f", also gut {n // 7} Wochen" if n >= 21 else ""
    return f"Bis {label} sind es noch {n} Tage{weeks}."


def _birthdays(core) -> dict[str, tuple[int, int]]:
    out = {}
    for name in core._person_names():
        for f in (core.profile.get_person(name) or {}).get("facts") or []:
            if f.get("trait_type") == "birthday" and (m := re.match(r"(\d\d)\.(\d\d)\.", str(f.get("value") or ""))):
                out[name] = (int(m[1]), int(m[2]))
    return out


def sun(text: str, state: dict | None, now: datetime) -> str | None:
    m = _SUN.search(text)
    if not m or not state:
        return None
    down = (m["a"] or m["b"] or "").lower() == "unter" or (m["c"] or "").lower() == "dunkel"
    try:
        at = datetime.fromisoformat(str((state.get("attributes") or {})["next_setting" if down else "next_rising"])).astimezone(now.tzinfo)
    except (KeyError, ValueError, TypeError):
        return None
    if re.search(r"\bmorgen\b", text, _I) and at.date() == now.date():
        at += timedelta(days=1)                         # ändert sich von Tag zu Tag um höchstens ein paar Minuten
    what = "unter" if down else "auf"
    if at.date() == now.date():
        return f"Heute geht die Sonne um {at:%H:%M} Uhr {what}."
    gone = "" if re.search(r"\bmorgen\b", text, _I) else f"Heute ist sie schon {what}gegangen. "
    return f"{gone}Morgen geht {'sie' if gone else 'die Sonne'} gegen {at:%H:%M} Uhr {what}."


_CLOCK = re.compile(r"\bwie\s+(?:lange|viele?\s+(?:stunden|minuten|zeit))\b.*\bbis\s+(?:(?:zu|zum)\s+)?(?P<x>mitternacht|mittag|(?:um\s+)?(?:halb\s+)?[\wäöüß]+(?:[:.]\d\d)?\s*uhr(?:\s+\d{1,2})?|halb\s+\w+)\W*$", _I)


_FEAST_ASK = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:(?:an\s+)?(?:wann|welchem\s+(?:tag|datum)|welcher\s+tag)\s+(?:ist|sind|war|feiern\s+wir)|weißt\s+du\s*,?\s*wann)\s+(?:(?:der|die|das|dieses\s+jahr|nächstes\s+jahr|eigentlich|denn|nächste\w*)\s+)*(?P<x>[\wäöüß. ]{4,40}?)(?:\s+(?:ist|(?P<y>20\d\d)|dieses\s+jahr|nächstes\s+jahr))*\W*$", _I)
# (Name, Muster, Abstand zu Ostersonntag)
_MOVING = (("Rosenmontag", r"rosenmontag|fasching|karneval", -48), ("Aschermittwoch", r"aschermittwoch", -46), ("Karfreitag", r"karfreitag", -2), ("Ostern", r"ostern|ostersonntag", 0), ("Ostermontag", r"ostermontag", 1),
           ("Christi Himmelfahrt", r"(?:christi\s+)?himmelfahrt|vatertag", 39), ("Pfingsten", r"pfingsten|pfingstsonntag", 49), ("Pfingstmontag", r"pfingstmontag", 50), ("Fronleichnam", r"fronleichnam", 60))


def feast(text: str, today: date) -> str | None:
    """„Wann ist Pfingsten?“ — Gemma nannte den 14. Juni statt des 16. Mai."""
    m = _FEAST_ASK.match(" ".join((text or "").split()))
    if not m:
        return None
    word, year = m["x"].strip(), int(m["y"]) if m["y"] else None
    makers = [(name, rx, lambda y, off=off: easter(y) + timedelta(days=off)) for name, rx, off in _MOVING]
    makers += [("Muttertag", r"muttertag", lambda y: (d := date(y, 5, 1)) + timedelta(days=(6 - d.weekday()) % 7 + 7)),
               ("Der erste Advent", r"(?:ersten?r?|1\.)\s+advent", lambda y: (d := date(y, 12, 24)) - timedelta(days=(d.weekday() + 1) % 7 + 21))]
    makers += [(name.removeprefix("zum "), rx, lambda y, d=d, mo=mo: date(y, mo, d)) for name, rx, (d, mo) in _FIXED]
    for name, rx, make in makers:
        if re.fullmatch(rf"(?:{rx})", word, _I):
            day = make(year or today.year)
            if not year and day < today:
                day = make(today.year + 1)
            near = {0: " Das ist heute.", 1: " Das ist morgen."}.get((day - today).days, "")
            return f"{name} ist am {('Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag')[day.weekday()]}, {day.day}. {_MONTHS[day.month - 1].capitalize()} {day.year}.{near}"
    return None


def until_clock(text: str, now: datetime) -> str | None:
    """„Wie lange noch bis Mitternacht?“ — um 10 Uhr morgens sagte das Modell zwei Stunden."""
    m = _CLOCK.search(" ".join((text or "").split()))
    if not m:
        return None
    from app.services import time_parse_de as T
    word = m["x"].lower()
    if word == "mitternacht":
        at = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif word == "mittag":
        at = now.replace(hour=12, minute=0, second=0, microsecond=0)
        at += timedelta(days=at <= now)
    else:
        when = T.parse_when(word if word.startswith("um") else f"um {word}", now)
        if when.at is None or when.unsupported:
            return None
        at = when.at
    minutes = round((at - now).total_seconds() / 60)
    return f"Noch {T.format_duration_de(max(1, minutes) * 60)}."


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    from app.services.time_parse_de import now_local
    now = now_local()
    if said := until_clock(text, now) or feast(text, now.date()):
        return said, None
    if _SUN.search(text):
        from app.services.homeassistant_service import HomeAssistantService
        return sun(text, HomeAssistantService().get_state("sun.sun"), now), None
    m = _ASK.search(text)
    if not m or m["that"] and re.search(r"\b(?:dauer\w*|brauch\w*|koch\w*|back\w*|reicht|hält)\b", text, _I):   # „wie lange dauert das?“ (Rezept)
        return None, None
    where = m["x"] or ""
    if not where:
        from app.database.db import get_connection
        with get_connection() as conn:
            rows = conn.execute("SELECT message FROM conversation_messages WHERE lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 2",
                                (ctx.person_name or "",)).fetchall()
        where = " ".join(str(r["message"]) for r in rows)
    hit = find_day(where, now.date(), _birthdays(ctx.core) if re.search("geburtstag", where, _I) else {}, ctx.person_name)
    return (answer(*hit, now.date()) if hit and hit[1] else None), None


SKILL = Skill(name="countdown", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
