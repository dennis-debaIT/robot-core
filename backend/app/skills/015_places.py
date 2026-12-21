"""Haus-Gedächtnis: wo liegt was?

- Merken: „Merk dir, der Reisepass liegt in der Schublade im Arbeitszimmer“,
  „Merk dir, dass die Weihnachtsdeko auf dem Dachboden steht“,
  „Ich habe den Ersatzschlüssel in die Dose im Flur gelegt“.
- Finden: „Wo ist der Reisepass?“, „Wo liegen die Batterien?“,
  „Wo habe ich den Ersatzschlüssel hingelegt?“

Gespeichert wird als normale Notiz für den ganzen Haushalt (Titel
„Ablageort: Reisepass“), also im selben Notiz-Bereich wie alles andere und
für alle Personen auffindbar. Merkt man sich denselben Gegenstand neu, wird
der alte Ort ersetzt. Weiß Erika nichts dazu, antwortet der Skill nicht
(„Wo ist der Dacia?“, „Wo ist Nela?“ laufen weiter wie bisher).

Steht vor ``020_…``, damit „merk dir …“ nicht als normale Notiz landet.
"""
from __future__ import annotations

import re
from datetime import datetime

from app.skills.base import Skill, SkillContext

PREFIX = "Ablageort: "

_PREP = (r"(?:in|im|ins|auf|aufm|unter|unterm|hinter|hinterm|neben|bei|beim|am|an|vor|vorm|zwischen|oben|unten"
         r"|ganz|links|rechts|über|überm)")
_VERB = r"(?:liegt|liegen|steht|stehen|hängt|hängen|ist|sind|befindet\s+sich|befinden\s+sich|steckt|stecken)"
_MERK = r"(?:merk(?:e)?\s+dir|notier(?:e)?(?:\s+dir)?|denk\s+dran|vergiss\s+nicht)"

# „merk dir(,) [jetzt] der Reisepass liegt in der Schublade“
_SAVE_MAIN = re.compile(rf"\b{_MERK}\s*[:,]?\s*(?!dass\b)(?P<item>.+?)\s+(?P<verb>{_VERB})\s+(?:jetzt\s+|ab\s+jetzt\s+|nun\s+)?"
                        rf"(?P<place>{_PREP}\b.+?)\s*[.!]*$", re.IGNORECASE)
# „merk dir, dass der Reisepass in der Schublade liegt“
_SAVE_DASS = re.compile(rf"\b{_MERK}\s*[:,]?\s*dass\s+(?P<item>.+?)\s+(?:jetzt\s+)?(?P<place>{_PREP}\b.+?)\s+(?P<verb>{_VERB})\s*[.!]*$",
                        re.IGNORECASE)
# „ich habe den Ersatzschlüssel in die Dose im Flur gelegt“
_SAVE_PUT = re.compile(rf"^\s*(?:ich\s+)?(?:habe|hab|wir\s+haben)\s+(?P<item>.+?)\s+(?P<place>{_PREP}\b.+?)\s+"
                       r"(?:gelegt|gestellt|gehängt|gepackt|getan|verstaut|geräumt|gesteckt)\s*[.!]*$", re.IGNORECASE)
# „wo ist / liegen / habe ich … (hingelegt)“
_QUERY = re.compile(r"^\s*(?:weißt\s+du[,]?\s+)?wo\s+(?:ist|sind|liegt|liegen|steht|stehen|hängt|hängen|steckt|stecken"
                    r"|finde\s+ich|find\s+ich|finden\s+wir|hab(?:e)?\s+ich|haben\s+wir|hat\s+\w+)\s+(?P<item>.+?)"
                    r"(?:\s+(?:hin)?(?:gelegt|gestellt|gehängt|gepackt|getan|verstaut|geräumt|gesteckt|hin))?\s*[?.!]*$",
                    re.IGNORECASE)
# Termine, Erinnerungen, Uhrzeiten gehören nicht hierher
_NOT_A_THING = re.compile(r"\b(termin\w*|kalender|erinner\w*|uhr|heute|morgen|übermorgen|montag|dienstag|mittwoch"
                          r"|donnerstag|freitag|samstag|sonntag|geburtstag\w*|gerade|wetter)\b", re.IGNORECASE)
_ARTICLES = re.compile(r"^(?:der|die|das|den|dem|des|mein(?:e|en|em|er)?|unser(?:e|en|em|er)?|dein(?:e|en|em|er)?"
                       r"|sein(?:e|en|em|er)?|ihr(?:e|en|em|er)?|eure?n?)\s+", re.IGNORECASE)
_ACC_TO_NOM = {"den": "der", "meinen": "mein", "unseren": "unser", "deinen": "dein", "seinen": "sein", "ihren": "ihr"}


def _key(item: str) -> str:
    return _ARTICLES.sub("", item.strip().lower()).strip(" .,!?\"'")


def _subject(item: str) -> str:
    """„den Ersatzschlüssel“ → „Der Ersatzschlüssel“ (Satzanfang)."""
    words = item.strip().split()
    if words and words[0].lower() in _ACC_TO_NOM:
        words[0] = _ACC_TO_NOM[words[0].lower()]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def parse_save(text: str) -> tuple[str, str, str] | None:
    """→ (Gegenstand mit Artikel, Verb, Ort) oder None."""
    for pattern in (_SAVE_MAIN, _SAVE_DASS, _SAVE_PUT):
        m = pattern.search(text.strip())
        if not m:
            continue
        item, place = m.group("item").strip(" ,"), m.group("place").strip(" ,")
        verb = (m.groupdict().get("verb") or "liegt").lower()
        if pattern is _SAVE_PUT:
            verb = "liegt"
            # „in die Dose“ → „in der Dose“ (Wohin → Wo)
            place = re.sub(r"^(in|auf|unter|hinter|neben|vor|zwischen|über)\s+die\b", r"\1 der", place, flags=re.I)
            place = re.sub(r"^(in|auf|unter|hinter|neben|vor|zwischen|über)\s+den\b", r"\1 dem", place, flags=re.I)
            place = re.sub(r"^ins\b", "im", place, flags=re.I)
        if not _key(item) or len(_key(item)) > 40 or _NOT_A_THING.search(item + " " + place):
            return None
        if re.search(r"\b(?:nie|niemals|nicht|kein\w*|noch\s+nie)\b", item, re.IGNORECASE):
            return None   # „ich habe noch nie Pizza auf den Grill gepackt“ ist kein Ablageort
        return item, verb, place
    return None


def parse_query(text: str) -> str | None:
    m = _QUERY.search(text.strip())
    if not m or _NOT_A_THING.search(m.group("item")):
        return None
    return _key(m.group("item")) or None


def remember(item: str, verb: str, place: str) -> str:
    from app.services.note_service import NoteService
    svc = NoteService()
    key = _key(item)
    title = PREFIX + key[:1].upper() + key[1:]
    content = f"{_subject(item)} {verb} {place}"
    for note in svc.list_global():
        if str(note.get("title") or "").lower() == title.lower():
            svc.update(note["id"], title=title, content=content)
            return f"Alles klar, ich habe es mir neu gemerkt: {content}."
    svc.create(title=title, content=content, person_id=None)
    return f"Gemerkt: {content}."


def find(key: str) -> str | None:
    from app.services.note_service import NoteService
    hits = []
    for note in NoteService().list_global():
        title = str(note.get("title") or "")
        if not title.startswith(PREFIX):
            continue
        stored = title[len(PREFIX):].lower()
        if stored == key or key in stored or stored in key:
            hits.append(note)
    if not hits:
        return None
    note = min(hits, key=lambda n: abs(len(n["title"]) - len(PREFIX) - len(key)))   # genaueste zuerst
    when = ""
    try:
        when = f" (gemerkt am {datetime.fromisoformat(note['updated_at']).astimezone():%d.%m.%Y})"
    except (KeyError, TypeError, ValueError):
        pass
    return f"{note['content']}{when}."


def _handle(ctx: SkillContext):
    text = ctx.message or ctx.captured or ""
    saved = parse_save(text)
    if saved:
        return remember(*saved), None
    key = parse_query(text)
    if key:
        return find(key), None
    return None, None


SKILL = Skill(name="places", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
