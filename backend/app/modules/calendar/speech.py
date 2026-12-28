"""Termine aus einem Satz eintragen, ohne Sprachmodell.

27.12.2026: „von 14 bis 16 Uhr“ begann um 16 Uhr und hieß „Von 14 Besprechung“, „für zwei Stunden“ wurde eine,
„gestern um 9“ heute 21 Uhr, „jeden Montag“ stillschweigend einmalig, und ohne Uhrzeit riet das Modell 12 Uhr."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any

_I = re.IGNORECASE
_LEAD = r"^\W*(?:erika\W+)?(?:(?:bitte|hey|ok(?:ay)?|und|dann|also|kannst\s+du|könntest\s+du|würdest\s+du|mir|uns|mal)\b[\s,]*)*"
_CAL = r"\b(?:in|im|auf)\s+(?:den\s+|meinen\s+|meinem\s+|unseren\s+|unserem\s+|die\s+)?(?:familien|termin)?kalender\b"
_VERB = re.compile(_LEAD + r"(?:trage?|schreibe?|setze?|packe?|erstelle?|lege?|mache?|notiere?|füge?|speichere?|merke?|plane?)\b", _I)
_ORDER = (
    re.compile(_LEAD + r"trage?\s+(?:(?:bitte|mir|uns|mal)\s+)*ein\b\s*:?\s*\S", _I),
    re.compile(_LEAD + r"trage?\b.*\bein\W*$", _I),
    re.compile(_LEAD + r"(?:trage?|schreibe?|setze?|packe?|füge?|notiere?|speichere?|erstelle?|lege?|merke?)\b.*(?:" + _CAL + r")", _I),
    re.compile(_LEAD + r"(?:erstelle?|lege?|mache?|trage?|setze?|notiere?|speichere?|plane?|merke?)\b.*\b(?:termin|kalendereintrag|eintrag|besprechung|verabredung)\b", _I),
    re.compile(r"^\W*(?:erika\W+)?(?:neuer\s+)?(?:termin|kalendereintrag)\b\s*:?\s*(?!(?:ist|war|wann|wo|absagen|löschen|verschieben)\b)(?=.*(?:\d|\bhalb\b)).+[^?]$", _I),
    re.compile(_LEAD + r".*\b(?:eintragen|in\s+den\s+kalender\s+(?:schreiben|setzen|tun))\W*$", _I),
)
_NOT = re.compile(r"\b(?:erinner\w*|einkaufs\w*|liste|notiz\w*|timer|wecker|aufgabe\w*|punkte?|kilometer\w*|zähler\w*|geputzt|gesaugt|erledigt)\b|^\W*(?:ich|wir|er|sie|wer|was|wann|wo|wie|warum|hast|habe)\b", _I)
_N = r"(?:\d{1,2}|ein|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf)"
_T = rf"(?:halb\s+{_N}|(?:viertel|dreiviertel)\s+(?:vor\s+|nach\s+)?{_N}|{_N}(?:[:.]\d{{2}})?)(?:\s*uhr(?:\s+\d{{2}})?)?"
_SPAN = re.compile(rf"\b(?:von|ab|zwischen)\s+(?P<a>{_T})\s*(?:bis|und|-|–)\s*(?:um\s+)?(?P<b>{_T})(?!\s*\.)(?=\W|$)|\b(?P<c>\d{{1,2}}(?:[:.]\d{{2}})?)\s*(?:bis|-|–)\s*(?P<d>\d{{1,2}}(?:[:.]\d{{2}})?\s*uhr)\b", _I)
_FOR = re.compile(r"\b(?:(?:für|über|dauer:?|dauert)\s+(?P<a>(?:etwa\s+|ca\.?\s+)?[\wäöüß,.]+(?:\s+[\wäöüß]+)?\s*(?:minuten?|min|stunden?|std))|(?P<b>[\wäöüß,.]+\s*(?:minuten?|stunden?))\s+lang|(?<!in )(?<!alle )(?P<e>(?:eine|zwei|drei|vier|fünf|\d{1,3}|anderthalb|eineinhalb)\s+(?:halbe\s+)?(?:minuten|stunden?))|(?P<c>(?:\d{1,3}|halb|ein|zwei|drei|vier)stündig\w*|\d{1,3}-?minütig\w*))\b", _I)
_ALL_DAY = re.compile(r"\b(?:ganztägig\w*|ganztags|den\s+ganzen\s+tag|ganzen\s+tag)\b", _I)
_TITLE = re.compile(r"\b(?:mit\s+(?:dem\s+)?(?:namen|titel|text|betreff)|namens|titel)\s*:?\s+[„\"']?(?P<t>.+?)[“\"']?\s*(?:\bein)?\s*[.!?]*$", _I)
_SMALL = r"(?:den|die|das|dem|der|einen|eine|einem|einer|ein|für|am|um|im|ab|beim|bei|zum|zur|zu|mir|uns|bitte|mal|noch|auch|neuen|neuer|neue)"
ASK_TIME, ASK_DAY, ASK_TITLE = "Um wie viel Uhr?", "Für welchen Tag?", "Wie soll der Termin heißen?"
_open: dict[str, tuple[float, str, str, str, tuple[int, int] | None]] = {}      # Zeitpunkt, Satz, Frage, Titel, Uhrzeit
_lock = threading.Lock()


_EVENING = re.compile(r"abend(?!mahl|schule)|\b(?:kino|theater|konzert|stammtisch|party|disco|oper|kneipe|spieleabend|chorprobe|nachtwächter\w*)\b", _I)


def wanted(text: str) -> bool:
    return bool(any(rx.search(text) for rx in _ORDER) and not _NOT.search(text))


def title_of(rest: str) -> str:
    """„Trag morgen um 9 beim Zahnarzt in Neustadt ein“ → „Zahnarzt in Neustadt“"""
    from app.services import time_parse_de as T
    from . import titles
    if m := _TITLE.search(rest):
        t = T.strip_time_expressions(m["t"])
        t = titles.from_clause(t) or t
    else:
        t = _VERB.sub(" ", rest, count=1)
        t = re.sub(_LEAD, "", t, flags=_I) if t == rest else t
        t = re.sub(r"^\W*(?:ein|an)\b\s*:?", " ", t, flags=_I)
        t = T.strip_time_expressions(t)
        t = re.sub(_CAL + r"(?:\s+ein\b\s*:?)?", " ", t, flags=_I)
        t = re.sub(r"\b(?:an|ein)\s*:", " : ", t, flags=_I)
        if clause := titles.from_clause(re.sub(r"\s+ein\W*$", "", " ".join(t.split()), flags=_I)):
            return clause
        t = re.sub(r"\s+ein\W*$", "", " ".join(t.split()), flags=_I)
        ends = bool(titles.KEEP_PREFIX.search(t.strip(" .!,")))         # „Kim holt Lina ab“: „ab“ gehört zum Titel
        if not ends:
            t = re.sub(r"\b(?:ein|an|hinzu|vor|rein)?(?:tragen|schreiben|setzen|fügen|legen)\W*$|\s+(?:ein|an|hinzu|vor|rein)\W*$", " ", t, flags=_I)
        t = re.sub(rf"\b(?:{_SMALL}\s+)*(?:termin|kalendereintrag|eintrag)\b(?!\s+mit\b)\s*:?", " ", t, flags=_I)
        t = re.sub(rf"^(?:\W*{_SMALL}\b)+(?!\s+mit\b)", " ", " ".join(t.split()), flags=_I)
        t = " ".join(t.split()) if ends else re.sub(rf"(?:\s+{_SMALL})+\W*$", "", " ".join(t.split()), flags=_I)
        t = titles.from_clause(t) or t
    t = re.sub(r"\s+([,.])", r"\1", " ".join(t.split())).strip(" ,.!?:;-–„“\"'")
    return t[:1].upper() + t[1:]


def _clock(text: str, daypart: str = "") -> tuple[int, int] | None:
    from app.services import time_parse_de as T
    said = text if re.search(r"\buhr\b|halb|viertel|:", text, _I) else f"um {text}"
    w = T.parse_when(f"übermorgen {daypart} {said}")
    return (w.at.hour, w.at.minute) if w.at is not None and not w.unsupported else None


def _fail() -> str:
    return "Home Assistant hat den Termin nicht angenommen."


def create(text: str, person: str | None, named: str = "", clock: tuple[int, int] | None = None) -> str | None:
    """Antwort nach dem Eintragen, eine Rückfrage, oder None, wenn es kein Terminauftrag ist bzw. das Modell genauer liest.

    ``named`` und ``clock`` stammen aus der Antwort auf „Wie soll der Termin heißen?“ und gelten vor dem Satz."""
    from app.services import date_de, repeating, time_parse_de as T
    from . import change, overlap, titles
    from .service import CalendarWriteService
    text = " ".join((text or "").split())
    if len(text) > 180 or not wanted(text):
        return None
    now = T.now_local()
    today = now.date()
    svc = CalendarWriteService()
    entity = svc.resolve_entity(person)
    if not entity:
        return None
    if date_de.past(text):
        return "Dieser Tag ist schon vorbei. Für welches Datum soll ich den Termin eintragen?"
    rule, asked = "", text
    if series := repeating.parse(text):
        rule, text = series
        if rule.startswith("h") or re.search(r"\b(?:bis\s+(?:zum|ende|anfang|mitte|januar|februar|märz|april|mai|ju[nl]i|august|september|oktober|november|dezember|\w*ferien)|mal\s+lang|außer)\b", text, _I):
            return "Eine Serie mit Ende, Ausnahmen oder stündlich kann ich per Sprache nicht eintragen. Auf dem Display und in der App geht eine einfache Serie im Kalender."
    if (m := date_de._ONE.search(text)) and (month := date_de._month(m, "a")) and not date_de.find(text, today):
        return f"Den {int(m['ad'])}. {date_de.MONTHS[month - 1].capitalize()} gibt es nicht. Welchen Tag meinst du?"
    rest = date_de.plain(text, today)
    first = last = None
    if hit := date_de.find(rest, today):
        first, last, (a, b) = hit
        rest = f"{rest[:a]} {rest[b:]}"
    all_day = bool(_ALL_DAY.search(rest))
    rest = _ALL_DAY.sub(" ", rest)
    span = _SPAN.search(rest)
    length = None
    if span:
        rest = f"{rest[:span.start()]} {rest[span.end():]}"
    elif m := _FOR.search(rest):
        word = m["a"] or m["b"] or m["e"]
        if word:
            length = T.parse_duration_seconds(word)
        else:
            n = re.match(r"\d+|[a-zäöüß]+?(?=stündig|minütig)", m["c"], _I)
            amount = 0.5 if n[0].lower() == "halb" else T.number_from_word(n[0]) or 0
            length = int(amount * (60 if "minütig" in m["c"].lower() else 3600))
        if not length:
            return None
        rest = f"{rest[:m.start()]} {rest[m.end():]}"
    when = T.parse_when(rest)
    if when.unsupported and when.reason == "Uhrzeit heute schon vorbei":
        return "Diese Uhrzeit ist heute schon vorbei. Für wann soll ich den Termin eintragen?"
    probe = T.parse_when(f"übermorgen {rest}") if first else when      # das Datum steht schon fest, hier zählt nur die Uhrzeit
    if when.unsupported or probe.unsupported:
        return None
    title = named or title_of(rest)
    if titles.problem(title) and not named:
        return _ask_title(person, asked, title, first, last, None if span or all_day else clock or probe.at and (probe.at.hour, probe.at.minute))
    if not title or len(title.split()) > 10 or not re.search(r"[a-zäöüß]", title, _I):
        return None
    if first is None and when.day_offset is not None:
        first = last = today + timedelta(days=when.day_offset)
        if when.at is None and when.day_offset == 0 and re.search(rf"\b(?:am\s+)?{T._WEEKDAYS[today.weekday()]}\b", rest, _I) and now.hour >= 18:
            first = last = today + timedelta(days=7)
    part = when.daypart or ""
    begin = end = None
    if span:
        begin, end = _clock(span["a"] or span["c"], part), _clock(span["b"] or span["d"], part)
        if not begin or not end:
            return None
        if end <= begin and end[0] < 12:
            end = (end[0] + 12, end[1])             # „von 10 bis 2“
        if end <= begin:
            return None
    elif clock and not all_day:
        begin = clock
    elif probe.at is not None and not all_day:
        begin = (probe.at.hour, probe.at.minute)
        if first is None:
            first = last = probe.at.date()
    if begin and not span and not part and 5 <= begin[0] <= 10 and _EVENING.search(title) and not re.search(r"\bfrüh\b|\bmorgens\b|\b0\d[:.]", rest, _I):
        begin = (begin[0] + 12, begin[1])           # „Elternabend um halb acht“ ist nie morgens
    if first is None and begin:
        first = last = today if datetime(today.year, today.month, today.day, *begin, tzinfo=now.tzinfo) > now else today + timedelta(days=1)
    if rule:
        return _series(rule, person, entity, title, first, begin, end, length, all_day, now) or _ask(person, asked, ASK_TIME, named)
    if first is None:
        return _ask(person, text, ASK_DAY, named, clock)
    if first < last and begin:
        return None
    if not begin and (part or length) and not all_day:
        return _ask(person, text, ASK_TIME, named)
    if not begin:
        if not all_day and 0 < change.carried(person) < 1440:       # „eine Stunde vorher“ braucht eine Uhrzeit
            return _ask(person, asked, ASK_TIME, named)
        if not svc.create_all_day(entity, title, first, last):
            return _fail()
        more = change.created(person, entity, title, first.isoformat())
        return f"Termin '{title}' wurde {'ganztägig für ' if first == last else 'vom '}{date_de.spoken(first, last)} eingetragen. {more}".strip()
    start = datetime(first.year, first.month, first.day, *begin)
    if begin == (0, 0) and re.search(r"\b24\s*uhr|\bmitternacht\b", text, _I) and re.search(r"\btag\b|tag\b|mittwoch|\d\.", text, _I):
        first += timedelta(days=1)                  # „Freitag um 24 Uhr“ ist die Nacht auf Samstag
        start += timedelta(days=1)
    if start <= now.replace(tzinfo=None):
        return "Dieser Zeitpunkt ist schon vorbei. Für wann soll ich den Termin eintragen?"
    stop = datetime(first.year, first.month, first.day, *end) if end else start + timedelta(seconds=length or 3600)
    hits = overlap.find({"summary": title, "dtstart": start.isoformat(), "dtend": stop.isoformat()}, entity, [])
    if not svc.create_event(entity, title, start, stop):
        return _fail()
    more = change.created(person, entity, title, start.isoformat())
    clock = f"von {start:%H:%M} bis {stop:%H:%M} Uhr" if end or length else f"um {start:%H:%M} Uhr"
    return (f"Termin '{title}' wurde für {date_de.spoken(first, first)} {clock} eingetragen. " + " ".join(x for x in (more, overlap.sentence(hits)) if x)).strip()


def _rrule(rule: str) -> str:
    """Kurzform aus ``repeating`` → Kalenderregel."""
    kind, _, arg = rule.partition(":")
    n, days = kind[1:], ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
    every = f";INTERVAL={n}" if n not in ("", "1") else ""
    if kind[0] == "d":
        return f"FREQ=DAILY{every}"
    if kind[0] == "w":
        return f"FREQ=WEEKLY{every};BYDAY={','.join(days[int(x)] for x in arg.split(','))}"
    if kind[0] == "o":
        return f"FREQ=MONTHLY;BYDAY={-1 if n == '5' else n}{days[int(arg)]}"
    if kind[0] == "m":
        return f"FREQ=MONTHLY{every};BYMONTHDAY={-1 if arg == '31' else arg}"
    return "FREQ=YEARLY"


def _series(rule: str, person: str | None, entity: str, title: str, first: Any, begin: Any, end: Any, length: int | None, all_day: bool, now: datetime) -> str | None:
    """Serie eintragen; None, wenn noch die Uhrzeit fehlt."""
    from app.services import date_de, repeating
    from . import change, events, overlap
    if not begin and not all_day:
        return None
    since = max(now, datetime(first.year, first.month, first.day, tzinfo=now.tzinfo)) if first else now
    rule, at = repeating.first(rule, *(begin or (23, 59)), since)
    start = at.replace(tzinfo=None)
    stop = start.replace(hour=end[0], minute=end[1]) if end else start + timedelta(seconds=length or 3600)
    data = {"entity_id": entity, "title": title, "all_day": not begin, "start": start.isoformat() if begin else start.date().isoformat(),
            "end": stop.isoformat() if begin else start.date().isoformat()}
    try:
        res = events.create(data, f"Sprache, {person or '?'}", _rrule(rule))
    except events.CalendarError as exc:
        return str(exc)
    threading.Thread(target=events.push_now, daemon=True).start()
    more = change.created(person, entity, title, data["start"], series=True)
    clock = f"von {start:%H:%M} bis {stop:%H:%M} Uhr" if begin and (end or length) else f"um {start:%H:%M} Uhr" if begin else "ganztägig"
    return " ".join(x for x in (f"Termin '{title}' wurde {repeating.spoken(rule)} {clock} eingetragen, zum ersten Mal am {date_de.spoken(at.date(), at.date())}.", more, overlap.sentence(res.get("conflicts") or [])) if x)


def _ask(person: str | None, text: str, question: str, title: str = "", clock: tuple[int, int] | None = None) -> str:
    with _lock:
        _open[(person or "").lower()] = (time.monotonic(), text, question, title, clock)
    return question


def _ask_title(person: str | None, text: str, heard: str, first: Any, last: Any, clock: Any) -> str:
    """Nichts eintragen, sondern sagen, was ankam. So fällt auch eine falsch verstandene Uhrzeit auf."""
    from app.services import date_de
    from . import titles
    _ask(person, text, ASK_TITLE, "", clock or None)
    when = " ".join(x for x in (date_de.spoken(first, last) if first else "", f"um {clock[0]:02d}:{clock[1]:02d} Uhr" if clock else "") if x)
    rest = titles.shown(heard)
    if not rest:
        return ASK_TITLE
    return f"Den Titel habe ich nicht richtig verstanden, nur „{rest}“{f', {when}' if when else ''}. {ASK_TITLE}"


def title_answer(text: str, person: str | None) -> str | None:
    """„Kim kommt vorbei“ auf „Wie soll der Termin heißen?“. Eine Uhrzeit oder ein Tag darin berichtigt den ersten Satz."""
    from app.services import date_de, time_parse_de as T
    from . import titles
    key = (person or "").lower()
    with _lock:
        if (_open.get(key) or (0, "", ""))[2] != ASK_TITLE:
            return None
        at, asked, _, _, clock = _open.pop(key)
    if time.monotonic() - at > 120:
        return None
    if re.match(r"^\W*(?:nein|nee|nö|nicht|egal|vergiss|abbrechen|stopp|lass|doch\s+nicht|gar\s+nicht)\b", text or "", _I):
        return "Okay, dann trage ich nichts ein."
    said = titles.spoken_answer(text)
    if said is None or wanted(text):
        return None                         # ein neuer Auftrag, kein Titel
    today = T.now_local().date()
    plain = date_de.plain(said, today)
    seen = T.parse_when(f"übermorgen {plain}")
    new = (seen.at.hour, seen.at.minute) if seen.at is not None and not seen.unsupported else None
    if date_de.find(plain, today) or T.parse_when(plain).day_offset is not None and T._find_days(plain, today.weekday())[0]:
        return create(f"Trag {said} ein", person, clock=None if new else clock)
    title = T.strip_time_expressions(plain)
    title = titles.from_clause(title) or title
    title = " ".join(title.split()).strip(" ,.!?:;-–„“\"'")
    if titles.problem(title):
        return _ask(person, asked, ASK_TITLE, "", new or clock)
    return create(asked, person, named=title[:1].upper() + title[1:120], clock=new)


def answer(text: str, person: str | None) -> str | None:
    """„um 8“ auf „Um wie viel Uhr?“, „am Freitag um 9“ auf „Für welchen Tag?“."""
    from app.services import date_de, time_parse_de as T
    with _lock:
        at, asked, question, title, clock = _open.pop((person or "").lower(), (0.0, "", "", "", None))
    said = " ".join((text or "").split()).strip(" .!")
    if not asked or time.monotonic() - at > 120 or not said or len(said.split()) > 7 or said.endswith("?"):
        return None
    if re.search(r"\b(?:nein|nicht|egal|vergiss|abbrechen|doch)\b", said, _I):
        return "Okay, dann trage ich nichts ein."
    if question == ASK_TIME and re.search(r"\bganztägig|ganzen\s+tag\b", said, _I):
        said = "ganztägig"
    elif question == ASK_TIME and not re.search(r"\bum\b|\buhr\b|\bvon\b|\d\s*(?:bis|-)", said, _I):
        said = f"um {said}"
    from app.services.reminder_words import only_time
    if not only_time(said):
        return None
    found = T.parse_when(said)
    if said != "ganztägig" and not (found.found or date_de.find(date_de.plain(said, T.now_local().date()), T.now_local().date()) or _SPAN.search(said)):
        return None
    m = _VERB.match(asked)
    joined = f"{asked[:m.end()]} {said} {asked[m.end():]}" if m else f"{asked.rstrip(' .!')} {said}"
    return create(joined, person, named=title, clock=clock)
