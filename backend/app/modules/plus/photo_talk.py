"""Foto im Gespräch: Erika sagt, was sie gelesen hat, schlägt Einträge vor und fragt nach.

Der Vorschlag wartet nur im Arbeitsspeicher. Im Verlauf steht er als Meldung an die eine Person (``chat_feed``, Art ``photo``), nicht im
Gesprächsgedächtnis: Sonst ginge der Inhalt eines Briefes mit der nächsten Frage an ein fremdes Sprachmodell. Antworten versteht fester Code."""
from __future__ import annotations

import re
import threading
import time
from datetime import date, timedelta
from typing import Any

TTL_S = 20 * 60
ALL, NONE, NOTE = "Trag alles vom Foto ein", "Nein, nichts vom Foto eintragen", "Speichere das Foto als Notiz"
ASK_ALL, ASK_ONE, ASK_NOTE = "Soll ich alles eintragen?", "Soll ich das eintragen?", "Soll ich das als Notiz speichern?"
_I = re.IGNORECASE
_open: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()

_YES = {"ja", "jo", "jap", "jep", "klar", "gern", "gerne", "ok", "okay", "passt", "genau", "richtig", "mach", "trag", "trage", "eintragen", "übernimm", "übernehmen", "stimmt",
        "perfekt", "alles", "alle", "beide", "beides"}
_SMALL = _YES | {"bitte", "das", "so", "ein", "es", "sie", "mal", "erika", "sehr", "gut", "super", "danke", "die", "den", "der", "dem", "termine", "termin", "fristen", "vom", "foto", "in",
                 "meinen", "unseren", "kalender", "speichern", "und", "zwei", "drei", "vier", "auch", "doch", "dann", "aber", "erst", "schon", "nur", "ist", "sind", "beginnt", "geht", "los",
                 "um", "am", "statt", "nicht", "nein", "nee", "draus", "daraus", "eintrag", "änder", "ändere", "auf", "soll", "sein", "falsch", "von", "bis", "uhr"}
_CLEAR = {"trag", "trage", "eintragen", "foto", "übernimm", "übernehmen"}
_NO = re.compile(r"^\W*(?:erika\W+)?(?:nein|nee|nö|ne|nichts|lass|abbrechen|vergiss|brauchst\s+du\s+nicht)\b(?:\W+(?:danke|bitte|nichts|vom|foto|eintragen|lass|es|das|mal|sein|gut|nicht|nötig|brauchst\s+du|doch|erstmal))*\W*$", _I)
_NOTE = re.compile(r"\b(?:als|eine|ne|zur)\s+notiz\b|\bnotier\w*\s+(?:dir\s+|mir\s+)?(?:das|es)\b", _I)
_WHAT = re.compile(r"\b(?:steht|stand)\b.*\b(?:drauf|drin|darauf|darin|foto|brief|zettel|blatt)\b|\blies\b.*\b(?:foto|brief|zettel|blatt)\b", _I)
_NAME = re.compile(r"^\W*(?:nein\W+)?(?:nenn\w*\s+(?P<e>es|ihn|sie|das|den\s+\w+)\s+(?:bitte\s+)?(?P<x>.+?)|(?:der|das|es|er)\s+(?:termin\s+)?(?:soll\s+(?P<y>.+?)\s+heißen|heißt\s+(?P<z>.+?)))\W*$", _I)
# „Gibt es dafür einen Eintrag im Kalender? Wenn nicht, erstelle einen für das Spiel“
_ABOUT = re.compile(r"\b(?:eintr[aä]g\w*|termine?|kalender|eingetragen|(?:trag|erstell|leg|schreib|setz|pack|speicher)\w*)\b", _I)
_POINTS = re.compile(r"\b(?:dafür|dazu|davon|daraus|foto|bild|zettel|brief|blatt|screenshot)\b", _I)
_ORDER = re.compile(r"\b(?:trag|erstell|leg|schreib|setz|pack|speicher|mach)\w*\b|\beintragen\b", _I)
_AGAIN = re.compile(r"\b(?:trotzdem|nochmal|noch\s+(?:ein)?mal|zusätzlich|zweiten)\b", _I)
_ORDINAL = (r"erste\w*", r"zweite\w*", r"dritte\w*", r"vierte\w*", r"fünfte\w*", r"sechste\w*")
_WHICH = "Welchen Eintrag meinst du? Sag zum Beispiel: nur den ersten."
_GONE = "Dieses Foto habe ich nicht mehr im Kopf. Schick es mir bitte noch einmal."
RECIPE, ASK_RECIPE = "Speichere das Rezept aus der Datei", "Soll ich es zu euren Rezepten nehmen?"
ASK_KEEP = "Soll ich die Datei in die Mappe legen?"
STOP, ASK_MORE = "Lies die Datei nicht weiter", "Du kannst mich auch etwas dazu fragen."
_DOC = re.compile(r"\b(?:dokument\w*|pdf\w*|datei|unterlage\w*|vertrag\w*|brief|schreiben|zettel|blatt|foto|darin|drin|dadrin|da\s+drauf|darauf|seite\s+\d+|paragraf\w*)\b|§", _I)
_ASKS = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:und\s+|ab\s+|bis\s+|seit\s+|mit\s+|für\s+|an\s+|von\s+|in\s+)?(?:wer|wie|was|wann|wo|warum|wieso|welche\w*|wem|wen|muss|darf|kann|gilt|gibt|steht|ist|sind|hat|fass\w*|erklär\w*|nenn\w*|zähl\w*|worum|wofür|womit|woran)\b", _I)
# „Pack den Vertrag in die Mappe“, „Heb das Dokument auf“
_KEEP = re.compile(r"\b(?:leg|pack|tu|steck|nimm|speicher|heb|ablegen|aufnehmen)\w*\b.*\bmappe\b|\bin\s+die\s+(?:dokumenten)?mappe\b(?!.*\?)|\b(?:heb|bewahr)\w*\b.*\b(?:datei|dokument|vertrag|unterlage|anleitung|schreiben|brief|bescheid)\b.*\bauf\b"
                   r"|\bspeicher\w*\b.*\b(?:datei|dokument|vertrag|unterlage|anleitung|schreiben|brief|bescheid)\b", _I)
_SHARE = re.compile(r"\bfür\s+(?:alle|uns|die\s+(?:ganze\s+)?familie)\b", _I)
_FAR = re.compile(r"\bwie\s+weit\s+(?:bist|hast)\b|\bwie\s+lange\s+(?:brauchst|dauert\s+(?:es|das))\b|\b(?:bist|hast)\s+du\b.*\b(?:fertig|durch|(?:ganz|alles|schon)\s+gelesen)\b", _I)
_HOUSE = re.compile(r"\b(?:lichts?|lampen?|radio|musik|timer|wetter|einkaufsliste|liste|kalender\w*|eintr[aä]g\w*|uhr\s+ist\s+es|wie\s+spät|roboter|sauger|erinner\w*)\b", _I)


def _key(person: str | None) -> str:
    from app.services.person_resolve import resolve_person_name
    return (resolve_person_name(person) or "").strip().lower()


def line(e: dict[str, Any]) -> str:
    from app.services import date_de
    day = date.fromisoformat(e["date"])
    clock = f", {e['start']} bis {e['end']} Uhr" if e["start"] and e["end"] else f", {e['start']} Uhr" if e["start"] else ""
    return f"{e['title']}, {date_de.spoken(day, day)}{clock}" + (f", {e['location']}" if e["location"] else "")


def _lookup(entries: list[dict[str, Any]], entity: str) -> None:
    """Was schon im Kalender steht (``known``) und was sich überschneidet (``clash``). Ohne Antwort von Home Assistant fehlt nur der Hinweis."""
    from app.modules.calendar import extras, overlap
    for e in entries:
        try:
            day = date.fromisoformat(e["date"])
            words = {w for w in re.findall(r"[a-zäöüß]{4,}", e["title"].lower())} - {"frist"}
            for ev in overlap.between(day, day) or []:
                have = {w for w in re.findall(r"[a-zäöüß]{4,}", str(ev.get("summary") or "").lower())} - {"frist"}
                begin = overlap.local(ev)
                if extras.start_of(ev)[:10] == e["date"] and have and words and len(have & words) * 2 >= min(len(have), len(words)) and (not e["start"] or not begin or f"{begin:%H:%M}" == e["start"]):
                    clock = f" um {begin:%H:%M} Uhr" if begin else ""
                    e["known"] = f"„{' '.join(str(ev.get('summary') or '').split())}“{clock}"
            if e["start"] and not e.get("known"):
                hits = overlap.find({"summary": e["title"], "dtstart": _iso(e), "dtend": _iso(e, True)}, entity, [])
                e["clash"] = ", ".join(f"{h['title']} von {h['when']}" for h in hits[:2])
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="photo_talk", message=f"Kalender nicht geprüft: {type(exc).__name__}: {str(exc)[:120]}")
            return


def _iso(e: dict[str, Any], end: bool = False) -> str:
    from datetime import datetime
    begin = datetime.fromisoformat(f"{e['date']}T{e['start']}")
    if not end:
        return begin.isoformat()
    return f"{e['date']}T{e['end']}:00" if e["end"] else (begin + timedelta(hours=1)).isoformat()


def _old(o: dict[str, Any]) -> bool:
    return time.monotonic() - o["at"] > o.get("ttl", TTL_S)


def current(person: str | None) -> dict[str, Any] | None:
    """Die Datei oder das Foto, um das es gerade geht."""
    with _lock:
        o = _open.get(_key(person))
    return o if o and not _old(o) else None


def put(person: str | None, o: dict[str, Any]) -> None:
    """Ein Dokument aus der Mappe (documents.py) wieder in die Hand nehmen."""
    with _lock:
        _open[_key(person)] = o


def forget(number: int) -> None:
    """In der Mappe gelöscht: auch hier nichts mehr davon."""
    with _lock:
        for k in [k for k, v in _open.items() if v.get("kept") == number]:
            _open.pop(k)
        for v in _open.values():
            if (v.get("prev") or {}).get("kept") == number:
                v["prev"] = None


def before(o: dict[str, Any] | None) -> dict[str, Any] | None:
    """Die Datei davor, damit man zwei Fassungen vergleichen kann, ohne sie erst abzulegen."""
    if not o or _old(o) or not o.get("pieces"):
        return None
    return {**o, "prev": None, "image": None}


def _rest(o: dict[str, Any]) -> str:
    """Was Erika nach dem Eintragen noch anbietet."""
    return "" if o.get("kept") else ASK_KEEP if o.get("folder") else ASK_NOTE


def _proposal(o: dict[str, Any], again: bool = False) -> str:
    out, entries = [], o["entries"]
    if not again:
        out.append(f"Gelesen: {o['title']}." if o["title"] else "Ich habe das Blatt gelesen.")
        if o["note"]:
            out.append(o["note"])
        if o["amount"] and o["amount"] not in o["note"] and not any(o["amount"] in e["title"] for e in entries):
            out.append(f"Betrag: {o['amount']}.")
        many = len(o["left"]) > 6
        for e in o["left"] if not many else [e for e in o["left"] if e.get("known")]:
            out.append(f"{line(e)}: {'steht schon im Kalender, als ' + e['known'] if e.get('known') else 'ist schon vorbei'}.")
        if many and (n := sum(1 for e in o["left"] if not e.get("known"))):
            out.append(f"{n} {'Datum ist' if n == 1 else 'Daten sind'} schon vorbei.")
    if not entries:
        return "\n".join([*out, *([] if o["left"] else ["Einen Termin habe ich darauf nicht gefunden."]), _rest(o)])
    if len(entries) > 1:
        out.append("Ich würde eintragen:")
    for n, e in enumerate(entries, 1):
        more = "".join(f" ⚠️ {x}" for x in (e.get("hint"), f"Da steht schon {e['clash']}." if e.get("clash") else "") if x)
        out.append((f"{n}. {line(e)}" if len(entries) > 1 else f"Mein Vorschlag: {line(e)}") + more)
    if any(_remind(e) for e in entries):
        out.append("An die Frist erinnere ich dich am Tag vorher." if sum(1 for e in entries if _remind(e)) == 1 else "An die Fristen erinnere ich dich jeweils am Tag vorher.")
    return "\n".join([*out, ASK_ALL if len(entries) > 1 else ASK_ONE])


def _remind(e: dict[str, Any]) -> bool:
    from app.services.situation_service import now_local
    return bool(e["deadline"]) and date.fromisoformat(e["date"]) > now_local().date() + timedelta(days=1)


def offer(result: dict[str, Any], person: str, image: bytes | None = None, pieces: list[Any] | None = None, file: bool = False, recipe: dict[str, Any] | None = None,
          long: dict[str, Any] | None = None) -> dict[str, Any]:
    """Vorschlag merken, in den Verlauf der Person schreiben und an die App geben. ``pieces``: das Gelesene selbst, für Fragen dazu. ``long``: im Hintergrund gelesen (long_read.py)."""
    from app.database.db import get_connection
    from app.modules.calendar.service import CalendarWriteService
    from app.services import chat_feed_service, premium
    from app.services.person_resolve import resolve_person_name

    from . import documents, receipts
    name = resolve_person_name(person) or person
    entity = CalendarWriteService().resolve_entity(name) or ""
    entries = [dict(e) for e in result["entries"]]
    _lookup([e for e in entries if not e["past"]], entity)
    o = {"at": time.monotonic(), "title": result["title"].rstrip(" ."), "note": result["note"], "amount": result["amount"], "all": entries, "entity": entity, "aside": False,
         "folder": bool(file and pieces and premium.has(documents.FEATURE)), **({k: long[k] for k in ("ttl", "qa", "parts", "words", "pages", "prev", "kept") if k in long} if long else {}),
         "entries": [e for e in entries if not e["past"] and not e.get("known")] if entity else [], "left": [e for e in entries if e["past"] or e.get("known")]}
    text = _proposal(o)
    if not entity and any(not e["past"] for e in entries):
        text = "\n".join([f"Gelesen: {o['title']}.", *(line(e) for e in entries if not e["past"]), "Eintragen kann ich das nicht, es ist kein Kalender eingerichtet.", _rest(o)])
    actions = [{"type": "say", "label": "Eintragen" if len(o["entries"]) == 1 else "Alles eintragen", "say": ALL}] if o["entries"] else []
    if pieces and not o.get("kept") and premium.has(documents.FEATURE):
        actions.append({"type": "say", "label": "In die Mappe", "say": documents.KEEP})
    actions += [{"type": "say", "label": "Als Notiz", "say": NOTE}, {"type": "say", "label": "Nein", "say": NONE}]
    o.update(pieces=pieces, file=file)
    o.setdefault("qa", [])
    if image and not long:
        o["pages"] = [image]
    if recipe:
        o["recipe"] = recipe
        n = len(recipe.get("ingredients") or [])
        text = f"Das ist ein Rezept: {recipe.get('title')}, mit {n} Zutaten. {ASK_RECIPE}"
        actions = [{"type": "say", "label": "Zu den Rezepten", "say": RECIPE}, {"type": "say", "label": "Als Notiz", "say": NOTE}, {"type": "say", "label": "Nein", "say": NONE}]
    elif pieces and file:
        head, _, last = text.rpartition("\n")
        scan = " Die Seiten sind nur Bilder, vergleiche wichtige Zahlen bitte mit dem Original." if len(pieces) > 1 and isinstance(pieces[0], list) else ""
        text = f"{head}\n{ASK_MORE}{scan} {last}".strip()
    if image and premium.has(receipts.FEATURE) and result.get("kind") in ("beleg", "rechnung"):
        o["image"] = image                              # bleibt mit dem Vorschlag im Arbeitsspeicher, höchstens 20 Minuten
        o["folder"] = False
        if result["kind"] == "beleg":
            o.update(receipt=receipts.extract(image), receipt_asked=True)
            text, actions = receipts.proposal(o["receipt"]), [*receipts.buttons(True, o["receipt"]), {"type": "say", "label": "Nein", "say": NONE}]
        else:
            actions[-1:-1] = receipts.buttons(False)
    with _lock:
        for k in [k for k, v in _open.items() if _old(v)]:
            _open.pop(k)
        if not long:
            o["prev"] = before(_open.get(_key(name)))
        _open[_key(name)] = o
    if long:
        documents.read_to_end(o)
    with get_connection() as conn:
        if not long:
            chat_feed_service.add(conn, "📄 Datei" if file else "📷 Foto", kind="photo_sent", person=name)
        chat_feed_service.add(conn, text, title="Deine Datei" if file else "Dein Foto", kind="photo", actions=actions, person=name)
    return {**result, "reply": text, "actions": actions}


def _known(person: str | None) -> str:
    from . import photo_note
    if not (person or "").strip():
        raise photo_note.PhotoError("Dafür muss ich wissen, wer du bist. Ordne dein Konto in der Verwaltung einer Person zu.")
    return person or ""


def read(data: Any, person: str | None, file: bool = False) -> dict[str, Any]:
    from . import document, photo_note, share
    name = _known(person)
    if why := photo_note.available():
        raise photo_note.PhotoError(why)
    image = photo_note.decode(data)[0]
    pieces = document.image_pieces(image)
    try:
        result = photo_note.read(data, pieces=pieces)
    except photo_note.PhotoError:
        result = None
        if not (recipe := _recipe_photo(data, image, share)):
            raise
    else:
        recipe = _recipe_photo(data, image, share) if result.get("kind") in ("zettel", "anderes") and not result["entries"] else None
    return offer(result or {"kind": "zettel", "title": str((recipe or {}).get("title") or ""), "amount": "", "note": "", "entries": []}, name, image, pieces, file, recipe)


def _recipe_photo(data: Any, image: bytes, share: Any) -> dict[str, Any] | None:
    from app.modules.kitchen import ideas
    from . import photo_note
    try:
        return ideas.from_photo(data) if share.kind_of(image) == "recipe" else None
    except photo_note.PhotoError:
        return None


def read_text(text: Any, person: str | None, pictures: bool = False) -> dict[str, Any]:
    """PDF mit Text oder Textdatei. ``pictures``: Die App kann die Seiten auch als Bild schicken, das braucht ein Kaufbeleg zum Aufheben."""
    from app.services import premium
    from . import document, long_read, photo_note, receipts, share
    name, body = _known(person), str(text or "").strip()
    if len(body) > long_read.SHORT_TEXT:
        if len(body.encode()) > document.MAX_BYTES:
            raise photo_note.PhotoError(long_read.TOO_BIG)
        return long_read.start(document.text_pieces(body), name)
    got = share.read_text(text)
    if pictures and got.get("kind") == "beleg" and premium.has(receipts.FEATURE):
        return {"need": "image"}
    recipe = got.get("recipe")
    if recipe:
        got = {"kind": "zettel", "title": str(recipe.get("title") or ""), "amount": "", "note": "", "entries": []}
    if got.get("whole") and len(body) > 600:                    # im Gespräch nicht das ganze Blatt wiederholen
        got["note"] = f"{body[:300].rsplit(' ', 1)[0]} …"
    return offer({k: v for k, v in got.items() if k not in ("type", "whole")}, name, None, document.text_pieces(body) if not photo_note.available() else None, True, recipe)


def question(text: str, person: str | None, doc: dict[str, Any] | None = None) -> str | None:
    """Frage zum zuletzt geschickten Foto oder Dokument; None, wenn sie etwas anderes meint. ``doc``: genau dieses ist gemeint (documents.py)."""
    from app.brain import home_llm
    from . import document, photo_note
    said, key = " ".join((text or "").split()), _key(person)
    with _lock:
        o = doc or _open.get(key)
    if not o or not o.get("pieces") or _old(o) or not 6 <= len(said) <= 300 or not _ASKS.search(said):
        return None
    if o.get("reading") and _FAR.search(said):
        return None                                             # sagt handle()
    clear = bool(doc or _DOC.search(said))
    if _HOUSE.search(said) and not clear or not doc and _refers(said, o) is not None or _NOTE.search(said) or photo_note.available():
        return None
    if not clear and o["aside"] and not o["qa"]:                # es ging schon um etwas anderes
        return None
    if not home_llm.status()[0]:
        return "Dafür brauche ich das Sprachmodell auf eurem PC, und der antwortet gerade nicht." if clear else None
    if not clear and not document.mentions(said, o["pieces"], o.get("words")) and not document.about(said, o["title"], o["note"] or " ".join(e["title"] for e in o["all"])):
        return None
    o["asking"] = o.get("asking", 0) + 1                        # das Lesen im Hintergrund wartet so lange
    try:
        got = document.answer(said, o["pieces"], o["qa"], o.get("words"), [p["note"] for p in o.get("parts") or [] if p and p["note"]])
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="photo_talk", message=f"Frage zur Datei ging nicht: {type(exc).__name__}: {str(exc)[:120]}")
        return "Das Nachlesen hat nicht geklappt. Frag mich bitte gleich noch einmal." if clear else None
    finally:
        o["asking"] -= 1
    o["at"] = time.monotonic()
    if got and got != document.NOT_YET:
        o["qa"] = [*o["qa"], (said, got)][-3:]
        return got
    if got:
        return got
    return f"Dazu finde ich {'in der Datei' if o['file'] else 'auf dem Foto'} nichts."


def remember(asked: str, reply: str, person: str | None) -> None:
    """Frage und Antwort nur in den Verlauf dieser Person, nicht ins Gesprächsgedächtnis (siehe oben)."""
    from app.database.db import get_connection
    from app.services import chat_feed_service
    from app.services.person_resolve import resolve_person_name
    name = resolve_person_name(person) or person
    with get_connection() as conn:
        chat_feed_service.add(conn, asked, kind="photo_sent", person=name)
        chat_feed_service.add(conn, reply, kind="photo_answer", person=name)


def _pick(text: str, entries: list[dict[str, Any]]) -> set[int]:
    got: set[int] = set()
    for i, e in enumerate(entries):
        if re.search(rf"\b(?:{_ORDINAL[i]}|(?:nummer\s+)?{i + 1}(?:\.|\b)(?!\s*uhr))" if i < len(_ORDINAL) else r"(?!)", text, _I) or i == len(entries) - 1 and re.search(r"\bletzte\w*", text, _I):
            got.add(i)
        if re.search(r"\bfrist(?:en)?\b", text, _I) and e["deadline"] or re.search(r"\btermine?\b", text, _I) and not e["deadline"]:
            got.add(i)
    if not got:
        got = {i for i, e in enumerate(entries) if _title_words(e) & set(re.findall(r"[a-zäöüß]{4,}", text.lower()))}
    return got


def _title_words(e: dict[str, Any]) -> set[str]:
    return set(re.findall(r"[a-zäöüß]{4,}", e["title"].lower())) - {"frist", "eine", "einen", "nicht", "oder"}


def _chosen(text: str, entries: list[dict[str, Any]]) -> set[int] | None:
    """„nur den ersten“, „alles außer der Frist“, „trag den Elternabend ein“; None, wenn es keine Auswahl ist."""
    if re.search(r"\buhr\b|\bum\s+\d|\d:\d\d", text, _I) or not re.match(r"^\W*(?:ja\b|nur\b|bloß\b|bitte\b|alles?\b|trag\w*\b|nimm\b|d(?:en|ie|as)\b)", text, _I):
        return None
    parts = re.split(r"\b(?:außer|ohne|bis\s+auf|aber\s+nicht|nur\s+nicht|nicht)\b", text, maxsplit=1, flags=_I)
    if len(parts) == 2:
        out = _pick(parts[1], entries)
        return (_pick(parts[0], entries) or set(range(len(entries)))) - out if out else set()
    got = _pick(text, entries)
    known = _SMALL | {"nimm", "bloß", "nummer", "letzten", "letzte"} | {w for e in entries for w in re.findall(r"[a-zäöüß]+", e["title"].lower())}
    rest = [w for w in re.findall(r"[a-zäöüß]+", text.lower()) if w not in known and not any(re.fullmatch(o, w) for o in _ORDINAL)]
    return got if got and not rest else None


def _corrected(text: str, o: dict[str, Any]) -> str | None:
    """„Der Elternabend ist um 18 Uhr“, „am 22. Januar“, „nenn ihn Elternabend“ ändert den Vorschlag, nicht den Kalender."""
    from app.modules.calendar import speech
    from app.services import date_de, time_parse_de as T
    entries = o["entries"]
    if m := _NAME.match(text):
        at = _pick(m["e"] or "", entries) or (set(range(len(entries))) if len(entries) == 1 else set())
        if len(at) != 1:
            return _WHICH
        new = (m["x"] or m["y"] or m["z"]).strip(" „“\"'")
        entries[at.pop()]["title"] = new[:1].upper() + new[1:100]
        return _proposal(o, again=True)
    today = T.now_local().date()
    plain = date_de.plain(text, today)
    day = None
    if hit := date_de.find(plain, today):
        day, plain = hit[0], f"{plain[:hit[2][0]]} {plain[hit[2][1]:]}"
    span = speech._SPAN.search(plain)
    begin = end = None
    if span:
        begin, end = speech._clock(span["a"] or span["c"]), speech._clock(span["b"] or span["d"])
        plain = f"{plain[:span.start()]} {plain[span.end():]}"
    else:
        when = T.parse_when(f"übermorgen {plain}")
        if when.at is not None and not when.unsupported:
            begin = (when.at.hour, when.at.minute)
    if not day and not begin:
        return None
    said = set(re.findall(r"[a-zäöüß]+", T.strip_time_expressions(plain).lower()))
    names = {w for e in entries for w in re.findall(r"[a-zäöüß]+", e["title"].lower())}
    if [w for w in said - _SMALL - names if not any(re.fullmatch(x, w) for x in _ORDINAL)]:
        return None                                     # „Trag morgen um 9 Zahnarzt ein“ ist ein neuer Auftrag
    at = _pick(" ".join(said), entries) if said - _SMALL or len(entries) > 1 else {0}
    if len(at) != 1:
        return _WHICH
    e = entries[at.pop()]
    if day:
        e.update(date=day.isoformat(), hint="")
    if begin:
        from datetime import datetime
        length = None if not e["start"] or not e["end"] else datetime.fromisoformat(f"2000-01-01T{e['end']}") - datetime.fromisoformat(f"2000-01-01T{e['start']}")
        e["start"], e["end"] = f"{begin[0]:02}:{begin[1]:02}", f"{end[0]:02}:{end[1]:02}" if end and end > begin else ""
        if length and not end:
            stop = datetime(2000, 1, 1, *begin) + length
            e["end"] = f"{stop:%H:%M}" if stop.day == 1 else ""
    e.pop("clash", None)
    _lookup([e], o["entity"])
    e.pop("known", None)
    return _proposal(o, again=True)


def _enter(o: dict[str, Any], which: set[int], person: str | None) -> str:
    from app.modules.calendar import change, events
    from app.modules.calendar.service import CalendarWriteService
    entity, done, failed = o["entity"], [], []
    own = CalendarWriteService().write_entity_for_person(person)
    for i in sorted(which):
        e = o["entries"][i]
        data: dict[str, Any] = {"entity_id": entity, "title": e["title"], "all_day": not e["start"], "start": _iso(e) if e["start"] else e["date"],
                                "end": _iso(e, True) if e["start"] else e["date"], "location": e["location"]}
        if _remind(e):
            data["remind"] = 1440
        if person and own and own != entity:
            data["people"] = [person]                   # steht im gemeinsamen Kalender, gehört aber dieser Person
        try:
            events.create(data, f"Foto, {person or '?'}")
            done.append((e, data["start"]))
            e["known"] = f"„{e['title']}“" + (f" um {e['start']} Uhr" if e["start"] else "")
            change.note(person, entity, e["title"], data["start"], False)
        except events.CalendarError as exc:
            failed.append(f"{e['title']}: {exc}")
    if done:
        threading.Thread(target=events.push_now, daemon=True).start()
        change._remember(person, lambda: _undo(entity, done, person))
        o["entries"] = [e for e in o["entries"] if not any(e is x for x, _ in done)]
    said = f"Eingetragen: {'; '.join(line(e) for e, _ in done)}." if done else ""
    return " ".join(x for x in (said, f"Nicht geklappt hat {'; '.join(failed)}" if failed else "") if x)


def _undo(entity: str, done: list[tuple[dict[str, Any], str]], person: str | None) -> str:
    from app.modules.calendar import change, events
    gone = []
    for e, start in done:
        ev = change._later({"_entity_id": entity}, {"start": start, "title": e["title"]})
        if ev and ev.get("uid"):
            events.delete({**change._ref(ev), "scope": "one"}, f"Foto, {person or '?'}, zurück")
            change._track(ev, None)
            gone.append(e["title"])
    change._push()
    return f"Okay, wieder aus dem Kalender genommen: {'; '.join(gone)}." if gone else "Ich finde die Einträge nicht mehr im Kalender."


def _save_recipe(o: dict[str, Any], person: str | None) -> str:
    from app.modules.kitchen import loop, service
    r = o.pop("recipe")
    try:
        service.save_recipe({**r, "id": ""}, person)
    except service.KitchenError as exc:
        return str(exc)
    loop.nudge()
    o.update(aside=True, at=time.monotonic())
    return f"{r.get('title') or 'Das Rezept'} steht jetzt bei euren Rezepten."


def _save_note(o: dict[str, Any], person: str | None) -> str:
    from app.database.db import get_connection
    from app.services.note_service import NoteService
    if r := o.get("recipe"):
        o = {**o, "note": "\n".join([*(r.get("ingredients") or []), "", *(r.get("steps") or [])])}
    text = "\n".join([*([o["note"]] if o["note"] else []), *([f"Betrag: {o['amount']}"] if o["amount"] and o["amount"] not in o["note"] else []), *(f"• {line(e)}" for e in o["all"])])
    title = o["title"] or "Notiz vom Foto"
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM persons WHERE lower(name)=?", (_key(person),)).fetchone()
    NoteService().create(title, text or title, row["id"] if row else None)
    return f"Als Notiz gespeichert: {title}."


def _refers(text: str, o: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Einträge vom Foto, um die es in einem freien Satz geht. Nennt er selbst Tag oder Uhrzeit, ist es ein eigener Auftrag."""
    from app.services import date_de, time_parse_de as T
    if not _ABOUT.search(text) or not o["all"] or re.search(r"\w*liste\b|\berinner\w*|\btimer\b|\blösch\w*|\bverschieb\w*|\bsag\w*\b.*\bab\b", text, _I):
        return None
    today = T.now_local().date()
    plain = date_de.plain(text, today)
    when = T.parse_when(plain)
    if date_de.find(plain, today) or when.at is not None or when.day_offset is not None:
        return None
    said = set(re.findall(r"[a-zäöüß]{4,}", text.lower())) - {"eintrag", "einträge", "eintragen", "termin", "termine", "kalender", "einen", "eine"}
    named = [e for e in o["all"] if any(w in t or t in w for w in said for t in _title_words(e))]
    return named or (list(o["all"]) if _POINTS.search(text) else None)


def _about(text: str, o: dict[str, Any], person: str | None) -> str | None:
    if (about := _refers(text, o)) is None:
        return None
    known = [e for e in about if e.get("known")]
    fresh = [i for i, e in enumerate(o["entries"]) if any(e is x for x in about)]
    if known and _AGAIN.search(text) and _ORDER.search(text):
        o["entries"] += [e for e in known if not any(e is x for x in o["entries"])]
        fresh = [i for i, e in enumerate(o["entries"]) if any(e is x for x in about)]
        known = []
    there = f"Im Kalender steht schon {', '.join(e['known'] + ' am ' + _day(e) for e in known)}." if known else ""
    if fresh and _ORDER.search(text):
        return f"{there} {_enter(o, set(fresh), person)}".strip()
    if fresh:
        return f"{there} {'Noch nicht' if not known else 'Noch nicht drin'}: {'; '.join(line(o['entries'][i]) for i in fresh)}. {ASK_ALL if len(o['entries']) > 1 else ASK_ONE}".strip()
    return f"{there} Einen zweiten lege ich nicht an." if known else None


def _day(e: dict[str, Any]) -> str:
    from app.services import date_de
    day = date.fromisoformat(e["date"])
    return date_de.spoken(day, day)


def handle(text: str, person: str | None) -> str | None:
    """Antwort auf den Vorschlag; None, wenn der Satz nichts damit zu tun hat."""
    from . import documents
    said, key = " ".join((text or "").split()), _key(person)
    with _lock:
        o = _open.get(key)
        if o and _old(o):
            _open.pop(key, None)
            o = None
    if not o:
        return _GONE if said.rstrip(" .!") in (ALL, NOTE, RECIPE, STOP, documents.KEEP, "Beleg aufheben") else None
    if len(said) <= 120 and o.get("pieces") and not said.endswith("?") and (_KEEP.search(said) or _SHARE.search(said) and o.get("fresh_kept")) and not _NOTE.search(said):
        reply = documents.keep(o, person, bool(_SHARE.search(said)))
        o.update(at=time.monotonic(), fresh_kept=bool(o.get("kept")), aside=not o["entries"])
        return f"{reply} {ASK_ALL if len(o['entries']) > 1 else ASK_ONE}" if o["entries"] and o.get("kept") else reply
    if said.rstrip(" .!") == STOP or o.get("reading") and re.match(r"^\W*(?:hör\s+auf|stopp?|abbrechen|brich\s+ab)\b(?:\s+(?:zu\s+lesen|bitte|das|lesen|mit|dem))*\W*$", said, _I):
        if not o.get("reading"):
            return "Ich lese gerade keine Datei."
        o["reading"] = False
        return "Okay, ich lese nicht weiter. Fragen zur Datei kannst du mir trotzdem stellen."
    if o.get("reading"):                                        # noch gibt es nichts einzutragen
        if _NOTE.search(said) and re.search(r"\b(?:datei|dokument|foto|das)\b", said, _I):
            return f"Ich lese die Datei noch, {o['done'] * 100 // len(o['pieces'])} Prozent habe ich. Ich melde mich, wenn ich fertig bin."
        if _FAR.search(said):
            return f"{o['done'] * 100 // len(o['pieces'])} Prozent der Datei habe ich gelesen."
        o["aside"] = True
        return None
    from . import receipts
    if o.get("recipe") and (said.rstrip(" .!") == RECIPE or not o["aside"] and {*re.findall(r"[a-zäöüß]+", said.lower())} <= _SMALL - {"nicht", "nein", "nee", "falsch"} and _YES & {*re.findall(r"[a-zäöüß]+", said.lower())}):
        return _save_recipe(o, person)
    if len(said) <= 160 and not said.endswith("?") and (reply := receipts.answer(said, o, person, not o["aside"])):
        o.update(at=time.monotonic(), aside=False)
        if not o.get("image") and o["entries"]:
            return f"{reply} {ASK_ALL if len(o['entries']) > 1 else ASK_ONE}"
        o["aside"] = not o.get("image")
        return reply
    if len(said) <= 200 and not (said.rstrip(" .!") in (ALL, NOTE, NONE) and o["entries"]) and not _NOTE.search(said) and _chosen(said, o["entries"]) is None and (reply := _about(said, o, person)):
        o.update(at=time.monotonic(), aside=not reply.endswith("?"))
        return reply
    if len(said) > 160 or said.endswith("?") and not _WHAT.search(said):
        o["aside"] = True
        return None

    def close(reply: str, forget: bool = False) -> str:
        """Erledigt. Das Gelesene bleibt noch bekannt, damit „Gibt es dafür schon einen Eintrag?“ eine Antwort hat."""
        o.update(entries=[], aside=True, at=time.monotonic(), image=None, receipt_asked=False)
        if forget:
            with _lock:
                _open.pop(key, None)
        return reply
    words = re.findall(r"[a-zäöüß]+", said.lower())
    clear = bool(_CLEAR & set(words))
    fresh = clear or not o["aside"]                     # nach einem anderen Thema zählt ein bloßes „Ja“ nicht mehr
    if fresh and _NO.match(said):
        return close("Okay, dann trage ich nichts ein." if o["entries"] else "Okay.", forget=bool(o["entries"]))
    if _NOTE.search(said) and (fresh or "foto" in words):
        reply = _save_note(o, person)
        if not o["entries"]:
            return close(reply)
        o.update(note="", amount="", at=time.monotonic(), aside=False)
        return f"{reply} {ASK_ALL if len(o['entries']) > 1 else ASK_ONE}"
    if _WHAT.search(said):
        o["at"] = time.monotonic()
        return f"Das steht oben in meiner Nachricht zum Foto. {'' if o['entries'] else _rest(o)}".strip()
    if fresh and words and set(words) <= _SMALL - {"nur", "nicht", "nein", "nee", "falsch", "statt"} and _YES & set(words) and not re.search(r"\d", said):
        if not o["entries"]:
            return close(documents.keep(o, person) if _rest(o) == ASK_KEEP else _save_note(o, person)) if not o["aside"] else "Auf dem Foto ist nichts mehr offen, was ich eintragen könnte."
        which: set[int] | None = set(range(len(o["entries"])))
    else:
        which = _chosen(said, o["entries"]) if fresh and o["entries"] else None
    if which is not None:
        if not which:
            return _WHICH
        reply = _enter(o, which, person)
        if o["note"] and reply.startswith("Eingetragen"):
            o.update(entries=[], at=time.monotonic(), aside=False)
            return f"{reply} {ASK_KEEP if _rest(o) == ASK_KEEP else 'Soll ich den Rest vom Blatt als Notiz speichern?'}" if _rest(o) else reply
        return close(reply)
    if o["entries"] and fresh and (new := _corrected(said, o)):
        o["at"] = time.monotonic()
        return new
    o["aside"] = True
    return None
