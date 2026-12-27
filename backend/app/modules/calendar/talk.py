"""Auskunft zu Terminen ohne Sprachmodell: „Wann muss ich zum Zahnarzt los?“, „Was hat Lina nächste Woche vor?“,
„An welche Termine erinnerst du mich?“, „Trag … ein und erinnere mich eine Stunde vorher“."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from importlib import import_module
from typing import Any

from . import change, departure, extras, overlap

_I = re.IGNORECASE
_LEAVE = re.compile(r"^\W*(?:erika\W+)?wann\s+(?:muss|müssen|soll|sollte|sollten)\s+(?:ich|wir)\s+(?P<x>.*?)\s*(?:los|losfahren|aufbrechen|abfahren|loslaufen|losgehen)(?P<y>\s+.*?)?\W*$", _I)
_TRIP = re.compile(r"^\W*(?:erika\W+)?wie\s+(?:lange|weit)\s+(?:brauch\w*|fahr\w*|ist\s+es|dauert\s+(?:die\s+fahrt|es))\s+(?:ich\s+|wir\s+|denn\s+)*(?:zum|zur|zu|bis\s+zum|bis\s+zur)\s+(?P<x>.+?)\W*$", _I)
_WITH = re.compile(r"^(?P<a>.+?)\s*,?\s+(?:und\s+)?(?:erinner\w*\s+(?P<who>\w+)\s+(?:bitte\s+)?(?:daran\s+)?|mit\s+erinnerung\s+)(?P<n>.+?)\s+(?:vorher|davor)\W*$", _I)
_WHICH = re.compile(r"^\W*(?:erika\W+)?(?:(?:welche|bei\s+welchen)\s+termine\w*\s+.*\berinner\w*|an\s+welche\s+termine\s+erinnerst\s+du\b.*)\W*$", _I)
_STOP = re.compile(r"^\W*(?:erika\W+)?(?:erinner\w*\s+(?P<w1>mich|uns)\s+(?:bitte\s+)?nicht\s+(?:mehr\s+|länger\s+)?(?:an|vor)\s+(?P<a>.+?)"
                   r"|(?:lösch|streich|entfern)\w*\s+(?:bitte\s+)?die\s+erinnerung\s+(?:an|für|zum|zur|vor)\s+(?P<b>.+?))\W*$", _I)


def _range(text: str, today: date) -> tuple[str, date, date]:
    """(Zeitraum in Worten, erster, letzter Tag); ohne Angabe die nächsten zwei Wochen."""
    ask = import_module("app.skills.061_calendar_ask")
    monday = today - timedelta(days=today.weekday())
    if re.search(r"\bnächste\w*\s+woche\b", text, _I):
        return "nächste Woche", monday + timedelta(days=7), monday + timedelta(days=13)
    if re.search(r"\bwochenende\b", text, _I):
        return "am Wochenende", max(today, monday + timedelta(days=5)), monday + timedelta(days=6)
    if re.search(r"\bwoche\b", text, _I) and not re.search(r"\bwochen\b|\bin\s+einer\s+woche\b", text, _I):
        return "diese Woche", today, monday + timedelta(days=6)
    if p := ask.period(text, today):
        return p[0][:1].lower() + p[0][1:], p[1], p[2]
    if day := change._when(text, today)[0]:
        return ask._day(day, today) if (day - today).days in (0, 1, 2) else f"am {ask._day(day, today)}".rstrip("."), day, day
    return "in den nächsten zwei Wochen", today, today + timedelta(days=14)


def _person_ask(text: str, now: datetime) -> str | None:
    names = extras.people_names()
    m = re.match(r"^\W*(?:erika\W+)?(?:(?:was|welche\s+termine|welchen\s+termin)\s+(?:hat|haben)\s+(?P<a>[\wäöüß-]+)\b(?P<r>.*)|(?:hat)\s+(?P<b>[\wäöüß-]+)\b(?P<s>.*\b(?:termin\w*|(?:et)?was\s+vor|zeit)\b.*))$", text, _I)
    who = m and next((n for n in names if n.split()[0].lower() == (m["a"] or m["b"]).lower()), None)
    if not who:
        return None
    rest = m["r"] or m["s"] or ""
    if m["a"] and not re.search(r"\b(?:vor|geplant|termin\w*|los)\b", rest, _I) and not re.match(r"^\W*(?:erika\W+)?welche", text, _I) or re.search(r"\b(?:gestern|letzte\w*|gemacht|gesagt)\b", text, _I):
        return None
    ask = import_module("app.skills.061_calendar_ask")
    from app.modules.threads.calendar_followup import person_calendars
    label, first, last = _range(re.sub(r"\b(?:vor|geplant)\b", " ", rest), now.date())
    rows = ask.fetch(first, last)
    if rows is None:
        return "Der Kalender antwortet gerade nicht vollständig. Versuch es gleich noch einmal."
    own, all_names = person_calendars()
    short = who.split()[0]
    mine = [r for r in rows if who in overlap._who(r["ev"], r["ev"]["_entity_id"], own, all_names) or re.search(rf"\b{re.escape(short)}s?\b", r["title"], _I)]
    mine = [r for r in mine if not r["end"] or r["end"] > now.replace(tzinfo=None)]
    return f"Bei {short} steht {label} an: {ask.spoken(mine, now.date(), one_day=first == last)}" if mine else f"Für {short} steht {label} nichts im Kalender."


def _leave(text: str, now: datetime) -> str | None:
    m, trip = _LEAVE.match(text), _TRIP.match(text)
    if not m and not trip:
        return None
    term = " ".join(f"{m['x']} {m['y'] or ''}".split()) if m else trip["x"]
    term = re.sub(r"\b(?:denn|dann|eigentlich|spätestens|heute\s+noch)\b", " ", term, flags=_I)
    day, _, rest = change._when(term, now.date())
    words = change._words(rest)
    if words or day:
        found, _ = change.search(term, now)
    else:
        found = overlap.between(now.date(), now.date() + timedelta(days=7))
    if found is None:
        return "Der Kalender antwortet gerade nicht."
    from app.modules.threads.worth import _MEDIA
    found = [e for e in found if (s := overlap.local(e)) and s > now and not _MEDIA.search(str(e.get("summary") or ""))]
    if not found:
        return None if words else "Da steht kein Termin, zu dem du losmüsstest."
    if not words:                       # der erste mit Ort zählt, Radiosendungen und Anrufe haben keinen
        found = [e for e in found if str(e.get("location") or "").strip()] or found
    ev, start = found[0], overlap.local(found[0])
    place, when = str(ev.get("location") or "").strip(), change.spoken(found[0], now.date())
    if not place:
        return f"{change._title(ev)} ist {when}. Ein Ort steht nicht dabei. Trag ihn am Termin ein, dann rechne ich dir die Abfahrt aus."
    from app.services.integration_config_service import IntegrationConfigService
    if not departure.enabled(IntegrationConfigService().get_config().get("attention") or {}):
        return f"{change._title(ev)} ist {when}. Für die Fahrzeit muss „Rechtzeitig los“ in den Einstellungen eingeschaltet sein."
    info = departure.plan(place)
    if not info:
        return f"{change._title(ev)} ist {when}. Zu „{departure.short_place(place)}“ kann ich keine Fahrzeit schätzen, oder es ist gleich um die Ecke."
    if (start - now) > timedelta(hours=12):
        info = {**info, "frost": False}         # das Wetter von jetzt sagt nichts über den Tag des Termins
    lead = departure.lead_minutes(info["travel_min"], info["frost"], 0)
    go = start - timedelta(minutes=lead)
    if trip:
        return f"Zu {change._title(ev)} ({departure.short_place(place)}) sind es etwa {info['travel_min']} Minuten Fahrt, ohne Verkehr."
    late = " Das wird knapp, du solltest sofort los." if go <= now else ""
    return f"{change._title(ev)} ist {when}. Es sind etwa {info['travel_min']} Minuten Fahrt, fahr also spätestens um {go:%H:%M} Uhr los.{late}"


def reminded(person: str | None, now: datetime) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Kommende Termine mit eigener Erinnerung für diese Person (von einer Serie der nächste)."""
    known = [r for r in extras.rows() if r["remind"] is not None and (not r["people"] or person in r["people"])]
    if not known:
        return []
    out, seen = [], set()
    for ev in overlap.between(now.date(), now.date() + timedelta(days=365)) or []:
        row = extras.lookup(ev, ev["_entity_id"], known)
        start = overlap.local(ev)
        if not row or row["id"] in seen or start and start <= now:
            continue
        if extras.lookup(ev, ev["_entity_id"]) is not row and (extras.lookup(ev, ev["_entity_id"]) or {}).get("id") != row["id"]:
            continue                    # für diesen einen Termin der Serie gilt etwas anderes
        seen.add(row["id"])
        out.append((ev, row))
    return out


def reminders_spoken(person: str | None, now: datetime | None = None) -> str:
    now = now or change._now()
    parts = [f"{change._title(e)} {change.spoken(e, now.date())}, {change.how_long(r['remind'])}" for e, r in reminded(person, now)]
    more = f" und {len(parts) - 5} weitere" if len(parts) > 5 else ""
    return "; ".join(parts[:5]) + more


def _stop(text: str, person: str | None, now: datetime) -> str | None:
    m = _STOP.match(text)
    if not m:
        return None
    words = change._words(change._when(m["a"] or m["b"], now.date())[2])
    ask = import_module("app.skills.061_calendar_ask")
    hits = [(e, r) for e, r in reminded(person, now) if words and all(any(ask._same(w, t) for t in re.findall(r"[\wäöüß]+", change._title(e).lower())) for w in words)]
    if len(hits) != 1:
        return None if not hits else "Welchen Termin meinst du: " + "; ".join(f"{change._title(e)} {change.spoken(e, now.date())}" for e, _ in hits[:4]) + "?"
    ev, row = hits[0]
    others = [p for p in row["people"] if p != person]
    from app.database.db import get_connection
    import json
    with get_connection() as conn:
        if others and person in row["people"]:
            conn.execute("UPDATE calendar_extras SET people=? WHERE id=?", (json.dumps(others, ensure_ascii=False), row["id"]))
        else:
            conn.execute("UPDATE calendar_extras SET remind=NULL WHERE id=?", (row["id"],))
    extras._forget_cache()
    change._push()
    return f"Okay, ich erinnere dich nicht mehr an {change._title(ev)}, {change.spoken(ev, now.date())}."


def _create_with(text: str, person: str | None) -> str | None:
    from . import speech
    m = _WITH.match(text)
    if not m or not speech.wanted(m["a"]):
        return None
    who = change.people_for(m["who"] or "mich", person)
    minutes = change.minutes_of(m["n"])
    if who is None or not minutes:
        return None
    change.carry(person, minutes, who)
    said = speech.create(m["a"], person)
    if said is None:
        change.carry(person, None, [])
    return said


def handle(text: str, person: str | None) -> str | None:
    text, now = " ".join((text or "").split()), change._now()
    if len(text) > 180:
        return None
    from . import speech
    if speech.wanted(text) and not _WITH.match(text):
        change.carry(person, None, [])          # ein neuer Termin erbt keine Erinnerung vom letzten
    if said := _create_with(text, person) or _leave(text, now) or _person_ask(text, now) or _stop(text, person, now):
        return said
    if _WHICH.match(text):
        said = reminders_spoken(person, now)
        return f"An diese Termine erinnere ich dich: {said}." if said else "An keinem Termin ist eine eigene Erinnerung eingestellt."
    return None
