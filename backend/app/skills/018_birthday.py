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


_MONTH_ASK = re.compile(r"\bwer\s+hat\b.*\b(?:im\s+(?P<m>" + "|".join(_MONTHS) + r")|(?P<w>diesen\s+monat|nächsten\s+monat|demnächst|bald|als\s+nächste\w*))\b.*\bgeburtstag\b|\bwelche\s+geburtstage\b.*\b(?:im\s+(?P<m2>" + "|".join(_MONTHS) + r")|(?P<w2>diesen\s+monat|nächsten\s+monat|demnächst|bald|als\s+nächste\w*|an))\b", re.I)


def _calendar(first: date, last: date) -> list[tuple[date, str]]:
    """Geburtstage aus dem Kalender: „Oma Geburtstag“, „Geburtstag von Max“"""
    from importlib import import_module
    try:
        rows = import_module("app.skills.061_calendar_ask").fetch(first, last) or []
    except Exception:  # noqa: BLE001 — ohne Kalender zählen nur die gemerkten
        return []
    return [(r["day"], re.sub(r"\b(?:hat|geburtstag|von|der|die|🎂|🎉)\b|[🎂🎉()]", " ", r["title"], flags=re.I).strip(" -:,") or r["title"]) for r in rows if re.search(r"geburtstag|birthday", r["title"], re.I)]


def in_month(ctx: SkillContext, m: re.Match) -> str:
    from datetime import timedelta
    today, word = _today(), (m["m"] or m["m2"] or "").lower()
    when = (m["w"] or m["w2"] or "").lower()
    if word or "monat" in when:
        month = _MONTHS[word] if word else today.month + ("nächsten" in when)
        year = today.year + (month > 12 or month < today.month)
        month = (month - 1) % 12 + 1
        first, last = date(year, month, 1), date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        label = f"Im {_MONTH_NAMES[month]}"
    else:
        first, last, label = today, today + timedelta(days=60), "In den nächsten zwei Monaten"
    known = []
    for name in ctx.core._person_names():
        value = next((f.get("value") for f in (ctx.core.profile.get_person(name) or {}).get("facts") or [] if f.get("trait_type") == "birthday"), None)
        if p := from_value(value or ""):
            day = next((d for y in (first.year, last.year) if (d := _safe(y, p[1], p[0])) and first <= d <= last), None)
            if day:
                known.append((day, name))
    names = {n.lower() for _, n in known}
    known += [(d, n) for d, n in _calendar(first, last) if not any(x in n.lower() for x in names)]
    if not known:
        return f"{label} kenne ich keinen Geburtstag. Sag mir gern welche, zum Beispiel: Oma hat am 12. Februar Geburtstag."
    known.sort()
    if "nächste" in when and "monat" not in when:
        known = [k for k in known if k[0] == known[0][0]]
        return f"Als Nächstes hat {' und '.join(n for _, n in known)} Geburtstag, am {known[0][0].day}. {_MONTH_NAMES[known[0][0].month]}."
    return f"{label}: " + ", ".join(f"{n} am {d.day}. {_MONTH_NAMES[d.month]}" for d, n in known[:8]) + "."


def _safe(y: int, mo: int, d: int) -> date | None:
    try:
        return date(y, mo, d)
    except ValueError:
        return None


# „Ich bin 37 Jahre alt“ — „In welchem Jahr bin ich geboren?“: Gemma rechnete 1889
_YEAR_ASK = re.compile(r"\b(?:in\s+)?welche[ms]?\s+(?:geburts)?jahr\w*\b.*\bich\b.*\bgeboren\b|\bwelche[ms]?\s+(?:geburts)?jahrgang\b.*\bich\b|\bwann\b.*\bich\b.*\bgeboren\b.*\b\d{1,3}\b", re.I)
_AGE = re.compile(r"\bich\s+(?:bin|werde)\s+(?:(?:schon|jetzt|gerade|erst)\s+)*(?P<n>\d{1,3})(?=\s*(?:jahre?\b|[.,!?]|$|geworden))|\bich\s+(?P<n2>\d{1,3})\s+(?:jahre\s+(?:alt\s+)?)?bin\b", re.I)


def birth_year(ctx: SkillContext, text: str) -> str | None:
    facts = {f.get("trait_type"): f.get("value") for f in (ctx.core.profile.get_person(ctx.person_name or "") or {}).get("facts") or []}
    said = _AGE.search(text)
    if not said and (known := from_value(facts.get("birthday") or "")) and known[2]:
        return f"Du bist {known[2]} geboren."
    if not said:
        from app.database.db import get_connection
        with get_connection() as conn:
            rows = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 6", (ctx.person_name or "",)).fetchall()
        said = next((m for r in rows if (m := _AGE.search(str(r["message"])))), None)
    n = int(said["n"] or said["n2"]) if said else int(m[0]) if (m := re.search(r"\d+", str(facts.get("age") or ""))) else 0
    if not 0 < n < 120:
        return None
    year = _today().year - n
    return f"Wenn du dieses Jahr schon Geburtstag hattest, bist du {year} geboren, sonst {year - 1}."


def _handle(ctx: SkillContext):
    if _YEAR_ASK.search(ctx.message or "") and (year := birth_year(ctx, ctx.message)):
        return year, None
    if hit := _MONTH_ASK.search(ctx.message or ""):
        return in_month(ctx, hit), None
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
        from datetime import timedelta
        hit = next(((d, n) for d, n in _calendar(_today(), _today() + timedelta(days=366)) if person.lower() in n.lower()), None)
        if hit:
            return f"{person} hat am {hit[0].day}. {_MONTH_NAMES[hit[0].month]} Geburtstag."
        if re.search(r"\balt\b", ctx.message or "", re.I):
            return None                   # ein gemerktes Alter kennt das Modell
        return f"Den Geburtstag von {person} kenne ich noch nicht. Sag einfach zum Beispiel: {person} hat am 16. Juni Geburtstag."
    return ("Deinen Geburtstag kenne ich noch nicht. Sag einfach zum Beispiel: "
            "„Ich habe am 16. Juni 1989 Geburtstag.“")


SKILL = Skill(name="birthday", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
