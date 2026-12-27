"""Wiederkehrende Erinnerungen („jeden Montag um 19 Uhr“) und Erinnerungen vor einem Termin („eine Stunde vor dem Zahnarzt“)."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_REMIND = re.compile(r"\berinner\w*\s+(?:mich|uns)\b|\b(?:mich|uns)\b.{0,60}\berinner\w*\b|\berinnerung\b", _I)
_WHAT = re.compile(r"\b(?:daran,?\s*(?:dass\s+)?|ans|an|dass|zu[mr]?)\s+(?P<x>.+?)(?:\s+(?:zu\s+)?erinner\w*)?\W*$", _I)
_WAKE = re.compile(r"\b(?:weck\w*|wecker)\b", _I)
_BEFORE = re.compile(r"\b(?P<d>(?:\d{1,3}|\w+)\s+(?:minuten?|stunden?|tage?)|(?:eine\s+)?(?:halbe\s+stunde|viertelstunde))\s+(?:vor|bevor)\s+(?:(?:dem|der|den|meinem|meiner|unserem)\s+)?(?P<x>[\wäöüß -]{3,40}?)(?:\s+(?:an|erinnern)\b.*)?\W*$", _I)
ASK = "Um wie viel Uhr?"
_open: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()


def clock(text: str) -> tuple[int, int] | None:
    from app.services import time_parse_de as T
    when = T.parse_when(f"übermorgen {re.sub(r'(?i)[ ]*(?:über)?morgen(?!s)', ' ', text)}")          # Tagesregel: „um 8“ ist morgens, „um 3“ nachmittags
    return (when.at.hour, when.at.minute) if when.at is not None and not when.unsupported else None


def every(text: str, person: str | None) -> str | None:
    from app.database.db import get_connection
    from app.services import repeating, time_parse_de as T
    hit = repeating.parse(text)
    if not hit:
        return None
    rule, rest = hit
    if _WAKE.search(text) and not _REMIND.search(text):
        return "Einen Wecker kann ich nur einmal stellen, höchstens 24 Stunden im Voraus. Regelmäßig geht eine Erinnerung, zum Beispiel: Erinnere mich jeden Tag um 6 ans Aufstehen."
    if not _REMIND.search(text):
        return None
    what = _WHAT.search(re.sub(r"\bbitte\b", " ", T.strip_time_expressions(rest), flags=_I))
    topic = re.sub(r"^(?:den|die|das|der|dem|meine[nm]?|unsere?[nm]?)\s+", "", (what["x"] if what else "").strip(" ,.!?"), flags=_I)
    if not topic:
        return "Woran soll ich dich erinnern?"
    topic = import_module("app.services.reminder_words").tidy(topic)
    if rule.startswith("h"):
        now = T.now_local()
        at, topic = repeating.next_hourly(int(rule[1:-1]), now, now), topic[:1].upper() + topic[1:]
        with get_connection() as conn:
            conn.execute("INSERT INTO reminders(text, fire_at, person_name, repeat_rule, notified, dismissed, created_at) VALUES (?,?,?,?,0,0,?)",
                         (topic, at.astimezone(timezone.utc).isoformat(), person, rule, datetime.now(timezone.utc).isoformat()))
        return f"Okay, ich erinnere dich {repeating.spoken(rule)} an: {topic}. Das erste Mal {T.describe_when(at)}."
    at_clock = clock(rest)
    if not at_clock:
        with _lock:
            _open[(person or "").lower()] = (time.monotonic(), text)
        return ASK
    rule, at = repeating.first(rule, *at_clock, T.now_local())
    topic = topic[:1].upper() + topic[1:]
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text, fire_at, person_name, repeat_rule, notified, dismissed, created_at) VALUES (?,?,?,?,0,0,?)",
                     (topic, at.astimezone(timezone.utc).isoformat(), person, rule, datetime.now(timezone.utc).isoformat()))
    return f"Okay, ich erinnere dich {repeating.spoken(rule)} um {at:%H:%M} Uhr an: {topic}. Das erste Mal {T.describe_when(at).replace(f' um {at:%H:%M} Uhr', '').replace(f'um {at:%H:%M} Uhr', 'heute').rstrip('.')}."


def before(text: str, person: str | None) -> str | None:
    from app.database.db import get_connection
    from app.services import time_parse_de as T
    m = _BEFORE.search(text)
    if not m or not _REMIND.search(text):
        return None
    seconds = T.parse_duration_seconds(m["d"]) or (86400 * (T._int_from_word(m["d"].split()[0]) or 0) if re.search(r"tage?$", m["d"], _I) else 0)
    ask = import_module("app.skills.061_calendar_ask")
    now = T.now_local()
    if re.fullmatch(r"(?:nächsten?\s+)?termin", m["x"].strip(), _I):
        soon = f"{now + timedelta(seconds=seconds):%H:%M}"
        hit = next((r for r in ask.fetch(now.date(), now.date() + timedelta(days=60)) or [] if r["time"] and (r["day"], r["time"]) > (now.date(), soon)), None)
    else:
        hit = next((r for r in ask.find(m["x"], now.date()) if r["time"]), None)
    name = m["x"].strip()
    if not hit or not seconds:
        return f"Einen Termin mit Uhrzeit zu „{name}“ finde ich nicht im Kalender. Sag mir einfach, um wie viel Uhr ich dich erinnern soll."
    start = datetime.combine(hit["day"], datetime.strptime(hit["time"], "%H:%M").time(), tzinfo=now.tzinfo)
    at = start - timedelta(seconds=seconds)
    if at <= now:
        return f"Das ist schon zu knapp: {hit['title']} beginnt {T.describe_when(start)}."
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,0,0,?)",
                     (f"{hit['title']} um {hit['time']} Uhr", at.astimezone(timezone.utc).isoformat(), person, datetime.now(timezone.utc).isoformat()))
    return f"Okay, {hit['title']} ist {T.describe_when(start)}. Ich erinnere dich {T.describe_when(at)}."


_WEEKDAY = "montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
_NEXT_WEEK = re.compile(rf"\b(?:nächste|kommende)\s+woche\s+(?:am\s+)?(?P<a>{_WEEKDAY})\b|\b(?:am\s+)?(?P<b>{_WEEKDAY})\s+(?:nächste|kommende|in\s+der\s+nächsten)\s+woche\b", _I)


def dated(text: str, person: str | None) -> str | None:
    """„Erinnere mich am 3. Januar an die Versicherung“, „nächste Woche Mittwoch um 10“ — ging bisher nur mit Sprachmodell."""
    from app.database.db import get_connection
    from app.services import date_de, time_parse_de as T
    if not _REMIND.search(text):
        return None
    now = T.now_local()
    if m := _NEXT_WEEK.search(text):
        wd = _WEEKDAY.split("|").index((m["a"] or m["b"]).lower())
        day, rest = now.date() - timedelta(days=now.weekday()) + timedelta(days=7 + wd), f"{text[:m.start()]} {text[m.end():]}"
    elif (hit := date_de.find(text, now.date())) and hit[0] == hit[1]:
        day, rest = hit[0], f"{text[:hit[2][0]]} {text[hit[2][1]:]}"
    else:
        return None
    if T.parse_duration_seconds(rest):
        return None
    hour, minute = clock(rest) or (9, 0)
    what = _WHAT.search(re.sub(r"\bbitte\b", " ", T.strip_time_expressions(rest), flags=_I))
    topic = re.sub(r"^(?:den|die|das|der|dem|meine[nm]?|unsere?[nm]?)\s+", "", (what["x"] if what else "").strip(" ,.!?"), flags=_I)
    at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)
    if not topic or at <= now:
        return None
    topic = import_module("app.services.reminder_words").tidy(topic)
    topic = topic[:1].upper() + topic[1:]
    with get_connection() as conn:
        conn.execute("INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,0,0,?)", (topic, at.astimezone(timezone.utc).isoformat(), person, datetime.now(timezone.utc).isoformat()))
    return f"Ich erinnere dich {T.describe_when(at)} an: {topic}."


def _handle(ctx: SkillContext):
    text, who = " ".join((ctx.message or "").split()), (ctx.person_name or "").lower()
    with _lock:
        at, asked = _open.pop(who, (0.0, ""))
    if len(text) > 180:
        return None, None
    if asked and time.monotonic() - at < 120 and len(text.split()) <= 5 and "?" not in text and not re.search(r"\b(?:nein|nicht|egal|vergiss)\b", text, _I):
        said = text if re.search(r"\bum\b|uhr", text, _I) else f"um {text}"
        if clock(said):
            return every(f"{re.sub(r'(?i)^(.*?erinner[^ ]* (?:mich|uns))', lambda m: m.group(1) + ' ' + said, asked, count=1)}", ctx.person_name), None
    if text.endswith("?") and not re.match(r"\W*(?:erika\W+)?(?:kannst|könntest|würdest)\s+du\b", text, _I) or re.search(r"\b(?:lösch\w*|welche|nicht)\b", text, _I):
        return None, None
    return before(text, ctx.person_name) or every(text, ctx.person_name) or dated(text, ctx.person_name), None


SKILL = Skill(name="every", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
