"""Geburtstag merken und abfragen („Ich habe am 16.06.1989 Geburtstag“, „Wie alt bin ich?“).

Gespeichert wird das Datum (Profil-Eigenschaft ``birthday``, Format TT.MM.JJJJ
bzw. TT.MM. ohne Jahr) — das Alter rechnet Erika daraus jedes Mal neu aus.
Liegt vor Kalender und Notizen, damit „Geburtstag“ dort nicht hängen bleibt.
"""
from __future__ import annotations

import re
from datetime import date

from app.skills.base import Skill, SkillContext

_MONTHS = {
    "januar": 1, "jänner": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4, "mai": 5, "juni": 6,
    "juli": 7, "august": 8, "september": 9, "oktober": 10, "november": 11, "dezember": 12,
}
_MONTH_NAMES = ["", "Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
                "September", "Oktober", "November", "Dezember"]

_DATE = (r"(?P<d>\d{1,2})\.\s*(?:(?P<m>\d{1,2})\.?|(?P<mn>(?i:" + "|".join(_MONTHS) + r")))"
         r"(?:\s*(?P<y>(?:19|20)\d{2}))?")
_NAME = r"(?P<name>[A-ZÄÖÜ][\wäöüß\-]+)"

_SET_SELF = [
    re.compile(rf"\bich\s+(?:habe|hab)\s+(?:am\s+)?{_DATE}\s+geburtstag", re.I),
    re.compile(rf"\bmein\s+geburtstag\s+ist\s+(?:am\s+|der\s+)?{_DATE}", re.I),
    re.compile(rf"\bich\s+bin\s+(?:am\s+)?{_DATE}\s+geboren", re.I),
    re.compile(rf"\bgeboren\s+(?:bin\s+ich\s+)?am\s+{_DATE}", re.I),
    re.compile(rf"\bmein\s+geburtsdatum\s+ist\s+(?:der\s+)?{_DATE}", re.I),
]
_SET_OTHER = [
    re.compile(rf"\b{_NAME}\s+hat\s+(?:am\s+)?{_DATE}\s+geburtstag", re.I),
    re.compile(rf"\b{_NAME}\s+ist\s+am\s+{_DATE}\s+geboren", re.I),
    re.compile(rf"\b{_NAME}s\s+geburtstag\s+ist\s+(?:am\s+|der\s+)?{_DATE}", re.I),
]
_ASK_SELF = re.compile(
    r"\b(?:wann\s+(?:habe|hab)\s+ich\s+geburtstag|wann\s+ist\s+mein\s+geburtstag|wie\s+alt\s+bin\s+ich"
    r"|wann\s+bin\s+ich\s+geboren|kennst\s+du\s+meinen\s+geburtstag|weißt\s+du\s+(?:wann\s+ich\s+geburtstag\s+habe"
    r"|wie\s+alt\s+ich\s+bin|meinen\s+geburtstag))\b", re.I)
_ASK_OTHER = re.compile(
    rf"\b(?:wann\s+hat\s+{_NAME}\s+geburtstag|wie\s+alt\s+ist\s+{_NAME.replace('name', 'name2')}"
    rf"|wann\s+ist\s+{_NAME.replace('name', 'name3')}\s+geboren)\b", re.I)


def parse_date(m: re.Match) -> tuple[int, int, int | None] | None:
    d = int(m.group("d"))
    mo = int(m.group("m")) if m.group("m") else _MONTHS.get((m.group("mn") or "").lower(), 0)
    y = int(m.group("y")) if m.group("y") else None
    try:
        date(y or 2000, mo, d)          # 2000 = Schaltjahr, damit 29.02. ohne Jahr geht
    except ValueError:
        return None
    if y and y > date.today().year:
        return None
    return d, mo, y


def to_value(d: int, mo: int, y: int | None) -> str:
    return f"{d:02d}.{mo:02d}.{y}" if y else f"{d:02d}.{mo:02d}."


def from_value(value: str) -> tuple[int, int, int | None] | None:
    m = re.match(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})?\s*$", str(value or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None


def age_on(d: int, mo: int, y: int, today: date) -> int:
    return today.year - y - ((today.month, today.day) < (mo, d))


def days_until(d: int, mo: int, today: date) -> int:
    for year in (today.year, today.year + 1, today.year + 2):
        try:
            nxt = date(year, mo, d)
        except ValueError:                 # 29.02. in einem Nicht-Schaltjahr
            continue
        if nxt >= today:
            return (nxt - today).days
    return 0


def describe(value: str, today: date, *, you: bool, name: str = "") -> str | None:
    """Ein Satz zum Geburtstag inkl. Alter und Abstand — für Antworten und den Prompt."""
    p = from_value(value)
    if not p:
        return None
    d, mo, y = p
    who_has = "Du hast" if you else f"{name} hat"
    s = f"{who_has} am {d}. {_MONTH_NAMES[mo]} Geburtstag"
    if y:
        s += f" (geboren {d:02d}.{mo:02d}.{y}, " + ("du bist" if you else "ist") + f" {age_on(d, mo, y, today)})"
    left = days_until(d, mo, today)
    if left == 0:
        s += " — das ist heute! Alles Gute!" if you else " — das ist heute!"
    elif left == 1:
        s += " — das ist morgen."
    else:
        s += f" — noch {left} Tage."
    return s


def _today() -> date:
    from datetime import datetime
    from app.services.situation_service import local_tz
    return datetime.now(local_tz()).date()


def _store(ctx: SkillContext, person: str, parsed: tuple[int, int, int | None], you: bool) -> str:
    value = to_value(*parsed)
    ctx.core.profile.upsert_fact_resolved(person_name=person, trait_type="birthday", value=value,
                                          source_memory_id=None, confidence=1.0)
    # Ein früher genanntes Alter ist damit überholt — es ergibt sich jetzt aus dem Datum
    if parsed[2]:
        ctx.core.profile.clear_trait(person, "age")
    text = describe(value, _today(), you=you, name=person) or ""
    return "Gemerkt. " + text


def _handle(ctx: SkillContext):
    text = ctx.message or ctx.captured or ""
    me = ctx.person_name
    for rx in _SET_SELF:
        m = rx.search(text)
        if m and me:
            parsed = parse_date(m)
            if parsed:
                return _store(ctx, me, parsed, True), None
    for rx in _SET_OTHER:
        m = rx.search(text)
        if m and m.group("name").lower() not in ("ich", "er", "sie", "es", "man", "wer"):
            person = ctx.core.profile.get_person(m.group("name"))
            parsed = parse_date(m)
            if person and parsed:
                you = bool(me) and person["name"].lower() == me.lower()
                return _store(ctx, person["name"], parsed, you), None
    if _ASK_SELF.search(text) and me:
        return _answer(ctx, me, True), None
    m = _ASK_OTHER.search(text)
    if m:
        name = m.group("name") or m.group("name2") or m.group("name3")
        person = ctx.core.profile.get_person(name)
        if person:
            return _answer(ctx, person["name"], bool(me) and person["name"].lower() == me.lower(), quiet=True), None
    return None, None


def _answer(ctx: SkillContext, person: str, you: bool, quiet: bool = False) -> str | None:
    p = ctx.core.profile.get_person(person) or {}
    value = next((f.get("value") for f in p.get("facts") or [] if f.get("trait_type") == "birthday"), None)
    if value:
        return describe(value, _today(), you=you, name=person)
    if quiet:
        return None                       # vielleicht steht es im Kalender → normal weiter
    return ("Deinen Geburtstag kenne ich noch nicht. Sag einfach zum Beispiel: "
            "„Ich habe am 16. Juni 1989 Geburtstag.“")


SKILL = Skill(name="birthday", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
