"""„Wir haben zwei Kilo Hack eingefroren“, „Was ist noch in der TK?“, „Ich habe die Pizza aus dem Gefrierschrank genommen“.

Fester Code ohne Sprachmodell. Spricht nur mit, wenn es erkennbar ums Gefrieren geht."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from . import core, service
from .freezer import DEVICE, add, age, amount_text, find, label, months, parse, place_for, places, rows, state_of, take, until_for

_I = re.IGNORECASE
_HI = r"^\W*(?:(?:erika|hey|hallo|okay|ok|also|ja|so|bitte|super|du|und)\b\W*)*"
_ART = r"(?:der|die|das|den|dem|unser\w*|mein\w*|eine?[rnm]?)"
_ROOM = r"(?:\s+(?:im|in\s+der|in\s+dem|auf\s+dem|aus\s+dem|aus\s+der)\s+(?:keller|garage|küche|abstellraum|hauswirtschaftsraum|schuppen|flur|waschküche|dachboden|vorratsraum))?"
_DEV = rf"(?:(?P<adj>\w+(?:e|en|er|em))\s+)?(?:{DEVICE})\b(?:\s+(?:unten|oben))?{_ROOM}"
_DEV2 = _DEV.replace("(?P<adj>", "(?:")
_IN = rf"(?:im|ins|in\s+{_ART}|in)\s+(?P<place>{_DEV2})"
_FROM = rf"(?:vom|aus\s+{_ART}|aus|von\s+{_ART})\s+(?P<place>{_DEV2})"
_NOW = r"(?:(?:gerade|eben|heute|jetzt|noch|schon|auch|nochmal|wieder|mal|bitte|frisch|(?P<back>gestern|vorgestern))\s+)*"
_ANY = re.compile(rf"\b(?:gefrier|tk|tiefkühl)[\s-]?liste\b|\b(?:{DEVICE})\b|\b(?:ein|auf)?(?:gefroren\w*|gefrier\w*|gefrost\w*|frier\w*|taut?|getaut)\b", _I)

_ADD = (
    re.compile(rf"{_HI}(?:ich|wir)\s+hab\w*\s+{_NOW}(?P<x>.+?)\s+(?:{_IN}\s+)?(?:eingefroren|eingefrostet)\W*$", _I),
    re.compile(rf"{_HI}(?:ich|wir)\s+hab\w*\s+{_NOW}{_IN}\s+(?P<x>.+?)\s+(?:eingefroren|eingefrostet|gelegt|gepackt|getan|reingelegt|gesteckt)\W*$", _I),
    re.compile(rf"{_HI}(?:ich|wir)\s+hab\w*\s+{_NOW}(?P<x>.+?)\s+{_IN}\s+(?:gelegt|gepackt|getan|reingelegt|reingetan|gesteckt|geräumt)\W*$", _I),
    re.compile(rf"{_HI}(?:leg|pack|tu|trag|schreib|notier|setz|nimm)\w*\s+{_NOW}(?P<x>.+?)\s+(?:{_IN}|(?:auf|in)\s+die\s+(?:gefrier|tk-?|tiefkühl)\s?-?liste)(?:\s+(?:ein|rein|auf))?\W*$", _I),
    re.compile(rf"{_HI}(?:{_IN})\s+(?:sind|ist|liegt|liegen)\s+(?:jetzt|nun|ab\s+jetzt)\s+(?:auch\s+)?(?P<x>.+?)\W*$", _I),
    re.compile(rf"{_HI}(?P<x>.+?)\s+(?:ist|sind|liegt|liegen)\s+(?:jetzt|nun|ab\s+jetzt)\s+{_IN}\W*$", _I),
    re.compile(rf"{_HI}(?P<x>(?!wie|was|wann|wo|ist|sind|haben|hast|kann|soll|darf).{{3,80}}?)\s+eingefroren\W*$", _I),
)
_TAKE = (
    re.compile(rf"{_HI}(?:ich|wir)\s+hab\w*\s+{_NOW}(?P<x>.+?)\s+{_FROM}\s+(?:\w*genommen|\w*geholt|verbraucht|gegessen|aufgetaut|aufgebraucht)\W*$", _I),
    re.compile(rf"{_HI}(?:ich|wir)\s+hab\w*\s+{_NOW}{_FROM}\s+(?P<x>.+?)\s+(?:\w*genommen|\w*geholt|verbraucht|gegessen|aufgetaut|aufgebraucht)\W*$", _I),
    re.compile(rf"{_HI}(?:nimm|streich\w*|lösch\w*|entfern\w*|hol)\s+{_NOW}(?P<x>.+?)\s+(?:{_FROM}|(?:von|aus)\s+der\s+(?:gefrier|tk-?|tiefkühl)\s?-?liste)(?:\s+(?:raus|heraus|runter))?\W*$", _I),
    re.compile(rf"{_HI}(?P<x>.+?)\s+{_FROM}\s+(?:ist|sind)\s+(?:leer|alle|weg|aufgebraucht|verbraucht|aufgegessen)\W*$", _I),
    re.compile(rf"{_HI}(?P<x>(?:das|die|der)\s+.+?)\s+{_IN}\s+(?:ist|sind)\s+(?:leer|alle|weg|aufgebraucht|verbraucht|aufgegessen)\W*$", _I),
    re.compile(rf"{_HI}(?:ich|wir)\s+hab\w*\s+{_NOW}(?P<x>.+?)\s+aufgetaut\W*$", _I),
)
_ALL = re.compile(rf"\bwas\s+(?:(?:ist|sind|liegt|haben\s+wir|habe\s+ich|hab\s+ich|gibt\s+es|gibt['’]?s|steckt)\s+)(?:(?:noch|alles|denn|so|eigentlich|gerade|da|bei\s+uns)\s+)*(?:{_IN}|eingefroren)\W*$"
                  rf"|\b(?:zeig|lies|sag|nenn)\w*\b.*\b(?:(?:inhalt\s+)?(?:vom|{_ART})\s+(?:{DEVICE})|(?:gefrier|tk-?|tiefkühl)\s?-?liste|(?:{DEVICE})(?:-?inventar)?)\W*$", _I)
_HAVE = re.compile(rf"^\W*(?:erika\W+)?(?:und\s+)?(?:haben\s+wir|hab\w*\s+ich|ist|sind|liegt|liegen|gibt\s+es)\s+(?:(?:noch|denn|eigentlich|irgendwo|da)\s+)*(?P<x>.+?)\s+(?:(?:noch|da)\s+)*(?:{_IN}(?:\s+(?:übrig|drin|da))?|eingefroren)\W*$", _I)
_MUCH = re.compile(rf"\bwie\s*viele?\s+(?P<x>.+?)\s+(?:haben\s+wir|hab\w*\s+ich|ist|sind|liegt|liegen|gibt\s+es)\s+(?:(?:noch|denn|eigentlich|da)\s+)*(?:{_IN}(?:\s+(?:übrig|drin))?|eingefroren)\W*$", _I)
_SINCE = re.compile(rf"\b(?:seit\s+wann|wie\s+lange|wie\s+alt)\s+(?:ist|sind|liegt|liegen|haben\s+wir)\s+(?:(?:denn|schon|eigentlich)\s+)*(?P<x>.+?)\s+(?:(?:schon|denn)\s+)*(?:{_IN}|eingefroren)\W*$", _I)
_KEEP = re.compile(r"\bwie\s+lange\b.*?(?:hält|halten|haltbar|kann|darf|können)\b.*\b(?:einfrieren|eingefroren\w*|gefroren\w*|tiefgekühlt\w*|im\s+gefrier\w*|in\s+der\s+(?:tk|tiefkühl\w*|gefrier\w*))\b", _I)
_SOON = re.compile(rf"\bwas\s+(?:muss|müsste|sollte|soll|müssen|sollten)\b.*\b(?:{_IN}|{_FROM.replace('(?P<place>', '(?P<place2>')})\b.*\b(?:weg|verbraucht?\w*|gegessen|aufgebraucht)\b|\bwas\s+(?:muss|sollte|soll)\b.*\b(?:weg|verbraucht?\w*|raus|aufgebraucht)\b.*\b(?:{DEVICE}|eingefroren\w*)\b|\bwas\b.*\b(?:{DEVICE})\b.*\b(?:am\s+ältesten|zu\s+alt|abgelaufen|bald\s+weg)\b", _I)
_COOK = re.compile(rf"\bwas\s+(?:können|könnten|kann|könnte|soll\w*)\s+(?:wir|ich)\b.*\b(?:{DEVICE}|eingefroren\w*)\b.*\b(?:kochen|essen|machen|zubereiten)\b|\b(?:koch\w*|rezept\w*|vorschl\w*|idee\w*)\b.*\b(?:mit\s+(?:dem|den)?\s*(?:was|sachen|resten)?|aus)\b.*\b(?:{DEVICE}|eingefroren\w*)\b", _I)
_WHERE = re.compile(r"^\W*(?:erika\W+)?(?:wo|in\s+welche[rmn]\s+(?:tk|truhe|gefrier\w*|schrank))\s+(?:ist|sind|liegt|liegen|haben\s+wir)\s+(?:denn\s+|noch\s+)*(?P<x>.+?)(?:\s+eingefroren)?\W*$", _I)
_LESS = re.compile(r"\b(?:etwas|ein\s+bisschen|einen\s+teil|ein\s+wenig)\s+(?:von\s+(?:der|dem|den)\s+|vom\s+)?", _I)


def _with(place: str, case: str = "in") -> str:
    """„in der alten TK“, „im Gefrierschrank“, „aus der TK“"""
    from app.modules.plugs.find import article
    art = article(place) or "der"
    place = re.sub(r"^([A-ZÄÖÜ]\w+?)e[rs]?(?=\s)", lambda m: m[1].lower() + "en", place)
    if case == "in":
        return f"{'in der' if art == 'die' else 'im'} {place}"
    return f"{'aus der' if art == 'die' else 'aus dem'} {place}"


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]


def _place(m: re.Match[str], known: list[str], new: bool = False) -> str | None:
    """Genannter Ort. Beim Eintragen darf es ein neuer sein („alte TK“)."""
    said = (m.groupdict().get("place") or "").strip()
    if not said:
        return None
    if hit := place_for(said, known):
        return hit
    words = said.split()
    bare = bool(re.fullmatch(DEVICE, said, _I))
    if not new or bare and len(known) > 0 and rows():
        return None
    if not bare:
        words[0] = re.sub(r"e[nrm]$", "e", words[0]) if not re.fullmatch(DEVICE, words[0], _I) else words[0]
        if re.search(r"schrank|fach|kühler$|gefrierer", said, _I):
            words[0] = re.sub(r"e$", "er", words[0]) if not re.search(r"fach", said, _I) else re.sub(r"e$", "es", words[0])
    name = " ".join(w.upper() if w.lower() == "tk" else w for w in words)
    return name[:1].upper() + name[1:]


def _parts(text: str) -> list[dict[str, Any]]:
    bits = [b for b in re.split(r"\s*,\s*|\s+(?:und|sowie)\s+(?:noch\s+)?", text) if b.strip()]
    return [p for b in bits[:12] if (p := parse(b))]


_NOT_FOOD = re.compile(r"\b(?:ich|du|wir|es|mir|dich|konto|display|bildschirm|handy|computer|rechner|app|programm|leitung\w*|rohr\w*|scheibe\b.*\bauto|temperatur\w*|grad|strom|steckdose|notiz\w*|termin\w*|nichts|alles|was|wasserhahn|schloss|see|teich|pool)\b", _I)


def _add(m: re.Match[str], person: str | None, known: list[str]) -> str | None:
    if _NOT_FOOD.search(m["x"]):
        return None
    parts = _parts(m["x"])
    if not parts:
        return None
    place = _place(m, known, new=True) or known[0]
    back = {"gestern": 1, "vorgestern": 2}.get((m.groupdict().get("back") or "").lower(), 0)
    day = service.today() - timedelta(days=back)
    done = [add(p["name"], p["amount"], p["unit"], place, day.isoformat(), None, person) for p in parts]
    first = min(date.fromisoformat(i["until"]) for i in done)
    plural = len(done) > 1 or (done[0]["amount"] or 0) > 1 and not done[0]["unit"]
    when = f"{core_month(first)}"
    guess = " Am besten bis" if any(months(i["name"]) for i in done) else " Ich rechne mit etwa einem halben Jahr, also bis"
    return f"Notiert, {_list([label(i) for i in done])} {'liegen' if plural else 'liegt'} {_with(place)}.{guess} {when} verbrauchen."


_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")


def core_month(d: date) -> str:
    return f"{'Anfang' if d.day <= 10 else 'Mitte' if d.day <= 20 else 'Ende'} {_MONTHS[d.month - 1]}" + (f" {d.year}" if d.year != service.today().year else "")


def _take(m: re.Match[str], items: list[dict[str, Any]], known: list[str]) -> str | None:
    some = bool(_LESS.search(m["x"]))
    out, sure = [], bool(m.groupdict().get("place")) or "liste" in m[0].lower()
    place = _place(m, known)
    for want in _parts(_LESS.sub("", m["x"])):
        hits = find(want["name"], items)
        if place and (near := [h for h in hits if h["place"] == place]):
            hits = near
        if not hits:
            if sure:
                out.append(f"{want['name']} steht nicht auf der Gefrierliste.")
            continue
        if some and want["amount"] is None:
            out.append(f"Alles klar. Wie viel {want['name']} ist noch da? Notiert habe ich {label(hits[0])}.")
            continue
        names = {h["name"].lower() for h in hits}
        if len(names) > 1:
            out.append(f"Was davon: {_list([label(h) for h in hits[:5]]).replace(' und ', ' oder ')}?")
            continue
        old = min(hits, key=lambda h: h["frozen"])       # das Älteste zuerst
        try:
            rest = take(old["id"], want["amount"], want["unit"] or (old["unit"] if want["amount"] and old["unit"] not in ("g", "kg", "l", "ml") else ""))
        except service.KitchenError as exc:
            out.append(str(exc))
            continue
        left = [h for h in hits if h["id"] != old["id"]]
        if rest:
            out.append(f"Ausgetragen. Es bleiben noch {label(rest)}.")
        elif left:
            out.append(f"{label(old)} ist ausgetragen. Es liegt noch {_list([label(h) for h in left[:3]])} da.")
        else:
            out.append(f"{old['name']} ist ausgetragen.")
    return " ".join(out) or None


def _all(place: str | None, items: list[dict[str, Any]], known: list[str]) -> str:
    mine = [i for i in items if not place or i["place"] == place]
    if not mine:
        return f"{_with(place)[:1].upper()}{_with(place)[1:]} ist nichts eingetragen." if place and items else EMPTY
    spots = [p for p in known if any(i["place"] == p for i in mine)]
    say = []
    for p in spots:
        here = [label(i) for i in mine if i["place"] == p]
        more = len(here) - 12
        w = _with(p)
        say.append(f"{w[:1].upper()}{w[1:]} {'liegt' if len(here) == 1 else 'liegen'} {_list(here) if more <= 0 else ', '.join(here[:12]) + f' und {more} weitere'}.")
    old = [i for i in mine if state_of(i) != "ok"]
    return " ".join(say) + (f" Bald weg sollte {_list([i['name'] for i in old[:3]])}." if old else "")


EMPTY = "Auf der Gefrierliste steht noch nichts. Sag einfach: Wir haben zwei Kilo Hack eingefroren."


def talk(message: str, person: str | None = None) -> str | None:
    text = " ".join((message or "").split())
    if not text or len(text) > 220 or not _ANY.search(text):
        return None
    from .talk import _on
    if not _on():
        return None
    try:
        said = _talk(text, person)
        if said and _ALL.search(text) and rows():
            from .talk import _show
            _show("freezer")
        return said
    except service.KitchenError as exc:
        return str(exc)


def _talk(text: str, person: str | None) -> str | None:
    items = rows()
    known = places(items)
    asks = text.endswith("?") or re.match(_HI + r"(?:was|wie|wo|wann|haben\s+wir|hab\s+ich|habe\s+ich|ist|sind|liegt|gibt|seit)\b", text, _I)
    if re.search(r"\b(?:erinner\w*|termin\w*|einkauf\w*|kaufen|wenn|sobald|morgen|strom\w*|verbrauch(?:t)?\s+(?:der|die|das)|watt|temperatur|defekt|kaputt|piept|offen|tür|nicht)\b", text, _I):
        return None
    if _COOK.search(text):
        if not items:
            return EMPTY
        from .talk import _use_up
        names = [re.sub(r"[^\w\säöüß-]", "", i["name"]) for i in items[:12]]
        return _use_up(" ".join(names), person) or f"Zu {_list(names[:4])} habe ich kein passendes Rezept."
    if _SOON.search(text):
        if not items:
            return EMPTY
        old = [i for i in items if state_of(i) != "ok"]
        if old:
            return f"Bald weg sollte: {_list([f'{label(i)} ({age(i_frozen(i))})' for i in old[:5]])}."
        return f"Gerade nichts. Als Nächstes ist {items[0]['name']} dran, am besten bis {core_month(date.fromisoformat(items[0]['until']))}."
    if (m := _SINCE.search(text)) and (hits := find(_bare(m["x"]), items)):
        return ". ".join(f"{label(i)} {'liegen' if (i['amount'] or 0) > 1 and not i['unit'] else 'liegt'} {age(i['frozen'])} {_with(i['place'])}, am besten bis {core_month(date.fromisoformat(i['until']))} verbrauchen" for i in hits[:3]) + "."
    if m := _KEEP.search(text):
        return _keeps(text)
    if m := _ALL.search(text):
        said = next((v for k, v in m.groupdict().items() if k.startswith("place") and v), "")
        return _all(place_for(said, known) if said and len(known) > 1 else None, items, known)
    if (m := _MUCH.search(text)) or (m := _HAVE.search(text)):
        what = _bare(m["x"])
        if not what or re.fullmatch(r"(?:was|etwas|sachen|alles|genug|platz|licht|strom|ware)(?:\s.*)?", what, _I) or _NOT_FOOD.search(what):
            return _all(None, items, known) if re.fullmatch(r"(?:was|etwas)", what or "", _I) else None
        hits = find(what, items)
        if not hits:
            return f"{what[:1].upper()}{what[1:]} steht nicht auf der Gefrierliste." if items else EMPTY
        return f"Ja, {_list([f'''{label(i)} {_with(i['place'])}''' for i in hits[:4]])}, {age(hits[0]['frozen'])}." if len(hits) == 1 else f"Ja: {_list([f'''{label(i)} {_with(i['place'])}''' for i in hits[:4]])}."
    if (m := _WHERE.match(text)) and (hits := find(_bare(m["x"]), items)):
        return f"{_list([f'''{label(i)} {_with(i['place'])}''' for i in hits[:4]])}."
    if asks:
        return None
    for rx in _TAKE:
        if m := rx.match(text):
            return _take(m, items, known)
    for rx in _ADD:
        if m := rx.match(text):
            return _add(m, person, known)
    return None


def i_frozen(i: dict[str, Any]) -> str:
    return str(i["frozen"])


def _bare(x: str) -> str:
    return re.sub(r"^(?:(?:noch|unser\w*|mein\w*|der|die|das|den|ein\w*|irgend\w*|etwas|genug|schon|denn|eigentlich|gefroren\w*)\s+)+", "", x.strip(), flags=_I).strip(" ?.!")


def _keeps(text: str) -> str | None:
    """Richtwert nur für Dinge, die in der Tabelle stehen; sonst antwortet das Sprachmodell."""
    low = re.sub(rf"\b(?:{DEVICE}|ein(?:ge)?fr\w+|gefroren\w*)\b", " ", text, flags=_I)
    n = months(low)
    return f"Etwa {n} Monate, danach lässt vor allem der Geschmack nach. Schlecht wird es bei minus 18 Grad nicht so schnell." if n else None
