"""Übers Essen reden: „Was können wir heute kochen?“, „Hast du was Schnelles mit Hähnchen?“, „Weiter“, „Plane die Woche“.

Alles fester Code: Vorschläge, Mengen und Schritte kommen aus den Rezepten, nie aus dem Sprachmodell. Findet sich nichts Passendes,
antwortet das Sprachmodell wie bisher aus seinem Wissen (``None``)."""
from __future__ import annotations

import random
import re
import time
from datetime import date, timedelta
from typing import Any

from . import core, service, store

_I = re.IGNORECASE
CONTEXT_S = 10 * 60
_HI = r"^\W*(?:(?:erika|hey|hallo|okay|ok|gut|also|ja|na|dann|und|so|bitte|super|prima)\b\W*)*"
_WD = r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonnabend|sonntag"
_DAY = re.compile(rf"\b(?:(?P<rel>heute|übermorgen|morgen)|(?:am\s+|für\s+|kommenden\s+|nächsten\s+)?(?P<wd>{_WD}))(?:\s*(?:abend|mittag))?\b", _I)
_NUM = {"eine": 1, "einen": 1, "ein": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "zwölf": 12}
_FOR = re.compile(r"\bfür\s+(?P<n>\d{1,2}|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|zwölf)(?:\s+(?:personen|leute|portionen|mann))?\b", _I)

_ASK_DAY = re.compile(r"\bwas\s+(?:gibt\s+es|gibt['’]?s|gibts|essen\s+wir|kochen\s+wir|kommt)\b(?!.*\b(?:neues|im\s+(?:tv|fernsehen|radio|kino))\b)(?=.*\b(?:essen|kochen|abendessen|abendbrot|mittagessen|auf\s+den\s+tisch|speiseplan)\b)", _I)
_ASK_WEEK = re.compile(r"\b(?:was\s+(?:gibt\s+es|gibt['’]?s|essen\s+wir|kochen\s+wir)\b.*\bwoche\b|(?:zeig|sag|lies|wie\s+(?:sieht|ist)|was\s+steht)\b.*\b(?:essens|speise|koch|wochen)plan\b.*)", _I)
_WHAT = re.compile(r"\bwas\s+(?:können|könnten|könnte|kann|soll|sollen|sollten|sollte)\s+(?:wir|ich)\b.*\b(?:kochen|essen|zum\s+(?:abend|mittag)essen\s+machen)\b"
                   r"|\b(?:was|etwas|irgendwas|idee\w*|vorschl[aä]g\w*|rezept\w*)\b.*\b(?:zum|fürs|für\s+das)\s+(?:essen|abendessen|mittagessen|kochen)\b"
                   r"|\b(?:hast|kennst|weißt|gibt\s+es|gibt's|habt|haben\s+wir|such\w*|zeig\w*|schlag\w*|nenn\w*|brauch\w*|möchte\w*|will)\b.*\b(?:rezept\w*|gericht\w*|zu\s+(?:essen|kochen))\b"
                   r"|\b(?:hast|hättest)\s+du\s+(?:(?:auch|noch|mal|da)\s+)*(?:was|etwas|eine\s+idee)\b.*\b(?:mit|ohne|schnelles|leckeres|vegetarisches|veganes)\b.*"
                   r"|\b(?:ich|wir)\s+(?:hab\w*|haben)\s+hunger\b|^\W*rezept\w*\s+(?:mit|für|ohne)\b", _I)
_SPECIAL = re.compile(r"\b(?:weihnacht\w*|silvester|ostern|karfreitag|heiligabend|advent\w*|geburtstag\w*|nikolaus|neujahr|muttertag|hund\w*|katze\w*|baby\w*|frühstück\w*|kuchen|backen|torte\w*|plätzchen|cocktail\w*|getränk\w*)\b", _I)
_FOOD_TALK = re.compile(r"\b(?:koch\w*|gekocht|ess\w*|gegessen|abendessen|mittagessen|rezept\w*|gericht\w*|hunger|zutat\w*|lecker\w*|schmeckt\w*|speiseplan|essensplan)\b", _I)
_START = re.compile(_HI + r"(?:(?:lass|lasst)\s+uns\s+|(?:wir|ich)\s+(?:wollen|möchten|will|möchte)\s+(?:jetzt\s+|heute\s+)?|(?:hilf|zeig)\s+(?:mir|uns)\s+(?:beim\s+|wie\s+(?:man|ich)\s+)?|(?:wir|ich)\s+)?"
                    r"(?:koch\w*\s+(?:(?:wir|jetzt|heute|mal|bitte|mit\s+(?:mir|uns))\s+)*(?P<a>.+?)|(?:jetzt\s+|heute\s+|mal\s+)?(?P<b>.+?)\s+(?:kochen|machen|zubereiten|kocht|macht))\W*$", _I)
_SHOW = re.compile(_HI + r"(?:zeig\w*|öffne|such\w*|wie\s+(?:geht|macht\s+man|mache\s+ich|koche\s+ich|kocht\s+man))\s+(?:(?:mir|uns|bitte|mal|das|die|den|ein)\s+)*(?:rezept\s+(?:für|von|zu)\s+)?(?:(?:die|den|das|eine?n?)\s+)?(?P<x>.+?)(?:\s+an)?\W*$", _I)
_GO = re.compile(_HI + r"(?:(?:los|leg)\s*(?:geht['’]?s|geht\s+es|los)?|(?:lass|lasst)\s+uns\s+(?:anfangen|loslegen|das\s+(?:kochen|machen))|(?:wir\s+)?(?:fangen|fang)\w*\s+(?:wir\s+)?an|(?:das\s+)?(?:kochen|machen|nehmen)\s+wir|starte?(?:\s+(?:das\s+)?(?:rezept|kochen))?|kochen\s+starten)\W*$", _I)
_ORD = (("erste", 0), ("1", 0), ("zweite", 1), ("2", 1), ("dritte", 2), ("3", 2), ("letzte", -1))
_OTHER = re.compile(_HI + r"(?:nein\W+|nee\W+|ach\W+)?(?:(?:lieber|hast\s+du|gibt\s+es|zeig\w*(?:\s+(?:mir|uns))?|sag|noch|doch)\s+)*(?:(?:et)?was\s+(?:anderes|andres)|andere\s+(?:vorschläge|ideen)|weitere\s+(?:vorschläge|ideen)|(?:noch\s+)?(?:mehr|andere)\s+(?:vorschläge|ideen)|(?:gefällt|passt)\s+(?:mir|uns)\s+(?:alles\s+)?nicht)\W*$", _I)

_NEXT = re.compile(_HI + r"(?:weiter|(?:der\s+|den\s+|zum\s+)?nächste[rn]?(?:\s+schritt)?|(?:geh|mach)\w*\s+(?:bitte\s+)?weiter|wie\s+geht\s*(?:es|['’]s)\s+weiter|was\s+(?:kommt|mach\w*\s+(?:ich|wir)|jetzt|nun)(?:\s+(?:jetzt|nun|als\s+nächstes|danach|dann))*|(?:das\s+)?(?:hab|habe|haben)\s+(?:ich|wir)|erledigt|fertig)(?:\s+bitte)?\W*$", _I)
_BACK = re.compile(_HI + r"(?:(?:einen\s+schritt\s+)?zurück|(?:der\s+|den\s+)?(?:vorige|letzte|vorherige)[rn]?\s+schritt|(?:geh|mach)\w*\s+(?:bitte\s+)?(?:einen\s+schritt\s+)?zurück)(?:\s+bitte)?\W*$", _I)
_AGAIN = re.compile(_HI + r"(?:noch\s*mal|nochmals|wiederhol\w*(?:\s+(?:das|den\s+schritt))?|(?:sag|lies)\w*\s+(?:(?:das|es|mir|den\s+schritt|bitte)\s+)*(?:noch\s*mal|vor)|welche[rn]?\s+schritt.*|wo\s+(?:waren|sind)\s+wir(?:\s+(?:gerade|stehen\s*geblieben))?|was\s+war\s+(?:das|der\s+schritt)(?:\s+nochmal)?)(?:\s+bitte)?\W*$", _I)
_AMOUNT = re.compile(r"\bwie\s*viele?\s+(?P<x>[\wäöüß -]+?)(?:\s+(?:brauch\w*|kommt|kommen|muss|müssen|nehm\w*|war|waren|sind|gehört|gehören|soll|sollen|denn|noch|da|rein|hinein|ich|wir|es)\b.*)?\W*$", _I)
_TIMER = re.compile(_HI + r"(?:(?:stell|starte?|mach|setz)\w*\s+)(?:(?:mir|uns|bitte|mal|den|einen|dafür|dazu)\s+)*timer(?:\s+(?:dafür|dazu|für\s+(?:den|diesen)\s+schritt|bitte|an))*\W*$|" + _HI + r"timer\s+(?:starten|stellen|an)\W*$", _I)
_END = re.compile(_HI + r"(?:(?:das\s+)?kochen\s+(?:beenden|abbrechen|stoppen)|(?:hör|brich)\w*\s+(?:das\s+kochen\s+)?(?:auf|ab)|wir\s+kochen\s+(?:doch\s+)?nicht(?:\s+(?:mehr|weiter))?|rezept\s+(?:schließen|beenden))\W*$", _I)
_DONE = re.compile(_HI + r"(?:(?:das\s+)?essen\s+ist\s+fertig|(?:wir|ich)\s+(?:sind|bin)\s+fertig(?:\s+(?:mit\s+(?:dem\s+)?kochen|gekocht))?|fertig\s+gekocht)\W*$", _I)

_WISH = re.compile(_HI + r"(?:ich\s+)?(?:(?:hab\w*|hätte)\s+)?(?:ich\s+)?(?:(?:mal|wieder|so|richtig|voll|total|jetzt|heute|große?|auch)\s+)*(?:lust|appetit)\s+auf\s+(?:(?:die|den|das|eine?n?|mal|wieder)\s+)*(?P<x>[\wäöüß -]{3,40}?)\W*$"
                   r"|" + _HI + r"ich\s+wünsche?\s+mir\s+(?:(?:mal|wieder|die|den|das|eine?n?)\s+)*(?P<y>[\wäöüß -]{3,40}?)(?:\s+zum\s+(?:abend|mittag)?essen)?\W*$", _I)
_WISHES = re.compile(r"\bworauf\s+(?:haben|hat|hätten)\s+(?:alle|die\s+(?:anderen|kinder)|wir|jeder|jemand|ihr)\b.*\b(?:lust|appetit)\b|\b(?:wer|was)\s+(?:hat|haben)\b.*\b(?:essen\w*\s+gewünscht|zum\s+essen\s+gewünscht)\b", _I)
_USE_UP = re.compile(_HI + r"(?:(?:der|die|das|den|unser\w*|noch)\s+)*(?P<x>[\wäöüß ,-]+?)\s+(?:muss|müssen|müsste\w*|soll\w*)\s+(?:(?:bald|heute|noch|dringend|unbedingt|mal|auch|jetzt)\s+)*(?:weg|verbraucht\s+werden|aufgebraucht\s+werden|verwertet\s+werden)\b"
                     r"|\b(?:wir|ich)\s+(?:haben?|hab)\s+noch\s+(?P<y>[\wäöüß ,-]+?)\s+(?:übrig|im\s+kühlschrank|da)\b(?=.*\b(?:kochen|machen|essen)\b)", _I)
_NOTE = re.compile(_HI + r"(?:(?:schreib|mach|setz)\w*\s+(?:(?:mir|bitte|eine|die|mal|als)\s+)*)?notiz\s+(?:zum|ans|zu\s+(?:dem|diesem))\s+(?:rezept|gericht|essen)\W+(?P<x>.{3,300})$", _I)
_PREP = re.compile(r"\b(?:was|etwas|irgendwas)\b.*\bfür\s+(?:morgen|das\s+essen\s+morgen)\b.*\b(?:auftauen|vorbereiten|ansetzen|rausholen|rausnehmen|herausnehmen)\b|\bfür\s+(?:das\s+)?(?:essen\s+)?morgen\b.*\b(?:auftauen|ansetzen)\b", _I)

_LIST = r"(?:einkaufsliste|einkaufszettel|liste)"
_BUY = re.compile(rf"\bzutaten\b.*\b{_LIST}\b|\b{_LIST}\b.*\bzutaten\b|\bzutaten\b.*\b(?:einkaufen|aufschreiben|notieren|kaufen)\b", _I)
_WEEK = re.compile(r"\b(?:woche|wochenplan|essensplan|speiseplan|alle\s+gerichte)\b", _I)
_PLAN = re.compile(r"\b(?:plan\w*|mach\w*|erstell\w*|füll\w*)\b.*\b(?:essens|speise|koch|wochen)plan\b|\bplan\w*\b.*\b(?:essen|abendessen|gerichte|mahlzeiten|kochen)\b.*\bwoche\b|\bplan\w*\b.*\bwoche\b.*\b(?:essen|kochen|abendessen)\b|\b(?:essens|speise|koch)plan\s+(?:machen|erstellen|für)\b", _I)
_SWAP = re.compile(rf"\b(?:{_WD}|heute|morgen|übermorgen)\b.*\b(?:(?:et)?was\s+anderes|anderes\s+(?:essen|gericht)|tausch\w*)\b|\b(?:tausch\w*|(?:et)?was\s+anderes)\b.*\b(?:{_WD}|heute|morgen|übermorgen)\b", _I)
_SET = re.compile(rf"^\W*(?:erika\W+)?(?:(?:trag|plan|setz|schreib)\w*\s+(?:bitte\s+)?)?(?P<d1>(?:für\s+|am\s+)?(?:heute|morgen|übermorgen|{_WD})(?:\s*abend)?)\s+(?:(?:gibt\s+es|gibt['’]?s|gibts|essen\s+wir|kochen\s+wir|machen\s+wir|lieber|bitte|soll\s+es|wollen\s+wir)\s+)+(?P<x>.+?)(?:\s+(?:geben|essen|kochen|ein|auf\s+den\s+(?:essens|speise)plan))*\W*$"
                  rf"|^\W*(?:erika\W+)?(?:trag|plan|setz|schreib)\w*\s+(?:bitte\s+)?(?:für\s+)?(?P<d2>(?:am\s+)?(?:heute|morgen|übermorgen|{_WD})(?:\s*abend)?)\s+(?P<y>.+?)\s+(?:zum\s+essen\s+)?(?:ein|auf\s+den\s+(?:essens|speise)plan)\W*$", _I)
_AVOID = re.compile(r"^\W*(?:erika\W+)?(?:merk\s+dir\W+)?(?P<who>[A-ZÄÖÜ][\wäöüß-]+|ich)\s+(?:(?:isst|esse)\s+(?:kein(?:e|en)?|nicht\s+gern)|(?:verträgt|vertrage)\s+(?:kein(?:e|en)?)|ist\s+allergisch\s+(?:gegen|auf)|bin\s+allergisch\s+(?:gegen|auf))\s+(?P<x>[\wäöüß-]+)\W*$")
_DIET = re.compile(r"^\W*(?:erika\W+)?(?:merk\s+dir\W+)?(?P<who>[A-ZÄÖÜ][\wäöüß-]+|ich)\s+(?:isst|esse|ernährt\s+sich|ernähre\s+mich|ist|bin)\s+(?:jetzt\s+|nur\s+)?(?P<x>vegetarisch|vegan|Vegetarier(?:in)?|Veganer(?:in)?)\W*$")
_GOOD = re.compile(_HI + r"(?:das|es)\s+(?:essen\s+)?(?:war|schmeckt\w*|hat)\s+(?:(?:uns|mir|allen|richtig|sehr|echt|total|super|wirklich|so)\s+)*(?:lecker|gut|super|toll|prima|geschmeckt|köstlich)(?:\s+geschmeckt)?\W*$", _I)
_BAD = re.compile(r"\b(?:das|es)\b.*\b(?:kochen|machen)\s+wir\s+nicht\s+(?:noch\s*mal|wieder|mehr)\b|\b(?:das|es)\s+(?:war|hat)\b.*\b(?:nicht\s+(?:so\s+)?(?:lecker|gut|geschmeckt)|(?:uns|mir)\s+nicht\s+geschmeckt|eklig|furchtbar)\b", _I)

_NO = re.compile(_HI + r"(?:nein|nee|nicht|doch\s+nicht|stopp?|rückgängig|lass\s+(?:das|es)|nimm\s+(?:die|das|sie)\s+wieder\s+(?:runter|weg)|abbrechen)(?:\W+(?:doch\s+nicht|nicht|danke|bitte|lieber\s+nicht|lass\s+(?:das|es)))*\W*$", _I)

_ctx: dict[str, dict[str, Any]] = {}


def _key(person: str | None) -> str:
    return (person or "").lower()


def _remember(person: str | None, **what: Any) -> None:
    _ctx[_key(person)] = {**_ctx.get(_key(person), {}), **what, "at": time.monotonic()}


def _context(person: str | None) -> dict[str, Any]:
    c = _ctx.get(_key(person)) or {}
    return c if c and time.monotonic() - c["at"] < CONTEXT_S else {}


def _join(items: list[str], word: str = "und") -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {word} {items[-1]}"


def _day(text: str) -> date | None:
    m = _DAY.search(text)
    if not m:
        return None
    today = service.today()
    if m["rel"]:
        return today + timedelta(days={"heute": 0, "morgen": 1, "übermorgen": 2}[m["rel"].lower()])
    wd = {"sonnabend": "samstag"}.get(m["wd"].lower(), m["wd"].lower())
    return today + timedelta(days=([d.lower() for d in service.DAYS].index(wd) - today.weekday()) % 7)


def _when(d: date) -> str:
    n = service.day_name(d)
    return n if n in ("heute", "morgen") else f"am {n}"


def _servings(text: str) -> int | None:
    m = _FOR.search(text)
    return (int(m["n"]) if m["n"].isdigit() else _NUM.get(m["n"].lower())) if m else None


_SKIP = frozenset("mit was etwas irgendwas ein eine einen einem das die der den dem mal bitte heute morgen abend abends mittag jetzt noch auch schönes leckeres gutes tolles neues einfaches gesundes rezept rezepte gericht gerichte essen kochen "
                  "kochst gekocht machen idee ideen vorschlag vorschläge abendessen mittagessen für fürs mir uns wir ich du hast habt hättest kennst weißt gibt es zum zu dem nach sport lust hunger haben hab habe können könnten könnte kann soll "
                  "sollen sollten sollte zeig zeige such suche sag nenn schlag vor brauche möchte will kinder familie alle erika hey hallo na denn so da drin drinnen wo rein kommt minuten unter höchstens maximal weniger als in portionen "
                  "personen leute wäre wie über paar steht stehen lecker schnelle warmes warm und oder im haus kühlschrank rest reste resten übrig".split())


def _filters(text: str) -> tuple[list[str], list[str], int | None]:
    """(mit, ohne, höchstens Minuten) aus einem Satz."""
    low = " " + re.sub(r"[^\wäöüß ]", " ", text.lower()) + " "
    minutes = None
    if m := re.search(r"\b(?:unter|höchstens|maximal|in|weniger\s+als)\s+(\d{1,3}|einer\s+halben\s+stunde)", low):
        minutes = int(m[1]) if m[1].isdigit() else 30
        low = low.replace(m[0], " ")
    low = _FOR.sub(" ", low)
    without: list[str] = []
    for m in re.finditer(r"\b(?:ohne|kein\w*|nicht\s+mit)\s+([\wäöüß]+)(?:\s+(?:und|oder)\s+([\wäöüß]+))?", low):
        without += [x for x in m.groups() if x and x not in _SKIP]
        low = low.replace(m[0], " ")
    words = []
    if re.search(r"\bschnell\w*|\bfix\b|\bwenig\s+zeit\b|\bflott\w*", low):
        words.append("schnell")
    if re.search(r"\bnach\s+dem\s+(?:sport|training)\b|\beiwei(?:ß|ss)reich\w*|\bprotein\w*", low):
        words.append("eiweißreich")
    for tag, rx in (("vegetarisch", r"\bvegetari\w*|\bfleischlos\w*"), ("vegan", r"\bvegan\w*"), ("kinder", r"\bfür\s+(?:die\s+)?kinder\b|\bkindgerecht\w*"), ("süß", r"\bsü(?:ß|ss)es\b"), ("gäste", r"\bgäste\b|\bbesuch\b")):
        if re.search(rx, low):
            words.append(tag)
    low = re.sub(r"\bschnell\w*|\bvegetari\w*|\bvegan\w*|\bfleischlos\w*|\bkinder\w*|\bkindgerecht\w*|\bsü(?:ß|ss)es\b|\beiwei\w+|\bprotein\w*|\bgäste\b|\bbesuch\b|\btraining\b|\bfix\b|\bflott\w*|\bwenig\s+zeit\b|\bleicht\w*|\bdeftig\w*", " ", low)
    words += [w for w in re.findall(r"[a-zäöüß]{2,}", low) if w not in _SKIP]
    return words, without, minutes


def _find(name: str) -> dict[str, Any] | None:
    """Ein Rezept beim Namen: „die Linsensuppe“, „Lasagne für sechs“."""
    name = _FOR.sub(" ", name)
    words = [w for w in re.findall(r"[a-zäöüß]+", name.lower()) if w not in _SKIP and len(w) > 2]
    if not words:
        return None
    hits = []
    for r in store.recipes():
        title = r["title"].lower()
        if all(w in title or core._word(w) in title or w.rstrip("n") in title for w in words):
            hits.append((title != " ".join(words), not r["own"], len(title), r["id"], r))
    return min(hits)[4] if hits else None


def _show(view: str, rid: str = "") -> None:
    """Am Display öffnen (``web/display.js``)."""
    import json
    from datetime import datetime, timezone
    from app.database.db import write_state
    try:
        with store._conn() as conn:
            write_state(conn, "display_intent", json.dumps({"mode": "kitchen", "view": view, "recipe": rid, "nonce": store.now_ms(),
                                                           "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=12)).isoformat()}))
    except Exception:  # noqa: BLE001 — die Antwort zählt, nicht das Bild
        pass


def _minutes(r: dict[str, Any]) -> str:
    m = r["minutes"]
    if not m:
        return ""
    return f"{m} Minuten" if m < 90 else f"{m // 60} Stunde{'n' if m >= 120 else ''}" + (f" und {m % 60} Minuten" if m % 60 else "")


def _offer(found: list[dict[str, Any]], person: str | None, words: list[str], without: list[str], minutes: int | None, seen: list[str]) -> str:
    _remember(person, offered=[r["id"] for r in found], words=words, without=without, minutes=minutes, seen=seen + [r["id"] for r in found], recipe=found[0]["id"] if len(found) == 1 else "")
    _show("recipe" if len(found) == 1 else "list", found[0]["id"] if len(found) == 1 else "")
    names = [f"{r['title']}{f' in {_minutes(r)}' if r['minutes'] else ''}" for r in found]
    if len(found) == 1:
        return random.choice((f"Da hätte ich {names[0]}. Sollen wir das kochen?", f"Wie wäre es mit {names[0]}? Sag einfach „los geht’s“."))
    return random.choice(("Wie wäre es mit {}? Was davon soll ich zeigen?", "Ich hätte {}. Worauf habt ihr Lust?", "Zur Auswahl: {}. Was soll es sein?")).format(_join(names, "oder"))


def _tell(r: dict[str, Any], person: str | None, servings: int | None = None) -> str:
    _remember(person, recipe=r["id"], servings=servings, offered=[])
    _show("recipe", r["id"])
    n = service.servings_for(r, servings)
    warn = core.avoided(r, service.prefs())
    return (f"{r['title']}{f', {_minutes(r)}' if r['minutes'] else ''}, für {n} {'Person' if n == 1 else 'Personen'}. " + (f"Achtung, {_join(warn)}. " if warn else "") +
            "Sag „los geht’s“ zum Kochen oder „Zutaten auf die Einkaufsliste“.")


def _say_step(c: dict[str, Any], intro: str = "") -> str:
    s, last = c["steps"][c["step"]], c["step"] == len(c["steps"]) - 1
    uses = f" Dafür: {_join(s['uses'])}." if s["uses"] else ""
    timer = f" Soll ein Timer laufen, sag „Timer starten“." if s["minutes"] else ""
    return f"{intro}{'Letzter Schritt: ' if last and len(c['steps']) > 1 else ''}{s['text']}{uses}{timer}"


def _start(rid: str, servings: int | None, person: str | None) -> str:
    c = service.start(rid, servings)
    _remember(person, recipe=rid, offered=[])
    _show("cook", rid)
    n = c["servings"]
    note = f"Eure Notiz: {c['note'].rstrip('.')}. " if c["note"] else ""
    return _say_step(c, f"Los geht’s mit {c['title']} für {n} {'Person' if n == 1 else 'Personen'}. {note}") + " Mit „weiter“ kommt der nächste Schritt."


def _cooking(text: str, person: str | None) -> str | None:
    c = service.cooking()
    if not c:
        return None
    last = c["step"] == len(c["steps"]) - 1
    if _END.match(text):
        service.finish(False)
        _show("close")
        return "Okay, ich habe das Kochen beendet."
    if _DONE.match(text) or last and _NEXT.match(text):
        service.finish(True)
        _remember(person, cooked=c["id"], recipe="", offered=[])
        _show("close")
        return random.choice(("Dann guten Appetit!", "Fertig. Lasst es euch schmecken!", "Geschafft. Guten Appetit!"))
    fresh = store.now_ms() - int(c.get("touched") or 0) < 3 * 3600_000
    if not fresh:
        return None
    if _NEXT.match(text):
        _show("cook", c["id"])
        return _say_step(service.step(c["step"] + 1))
    if _BACK.match(text):
        _show("cook", c["id"])
        return _say_step(service.step(c["step"] - 1), "" if c["step"] else "Das ist schon der erste Schritt. ")
    if _AGAIN.match(text):
        _show("cook", c["id"])
        return _say_step(c, f"Schritt {c['step'] + 1} von {len(c['steps'])}. ")
    if _TIMER.match(text):
        if not c["steps"][c["step"]]["minutes"]:
            return None                         # „Wie lange soll der Timer laufen?“ fragt der Timer selbst
        if not service.open_times(c):
            left = min((int(t["end"]) - service.store.now_ms()) // 60_000 + 1 for t in c["timers"] if t.get("step") == c["step"] and int(t["end"]) > service.store.now_ms())
            return f"Der Timer läuft schon, noch {'eine Minute' if left <= 1 else f'{left} Minuten'}."
        mins = service.timer()
        left = service.open_times(service.cooking() or c)
        return f"Timer für {mins} {'Minute' if mins == 1 else 'Minuten'} läuft." + (f" Für die {left[0]} Minuten danach sag noch einmal „Timer starten“." if left else "")
    if m := _AMOUNT.search(text):
        r = service.cooking_recipe() or c
        key = m["x"].strip().lower()
        for i in r["ingredients"]:
            if key and (key in i["name"].lower() or core.singular(key) in i["name"].lower() or core._word(key) in i["name"].lower()):
                if not i.get("amount"):
                    return f"Bei {i['name']} steht keine Menge, nimm so viel, wie es dir schmeckt."
                return f"{core.line(i, c['servings'], r['servings'], note=False)}."
    return None


def _buy(text: str, person: str | None) -> str | None:
    if _WEEK.search(text):
        service.need_plus()
        parts = [{"id": d["recipe"], "servings": d["servings"]} for d in service.week()["days"] if d["recipe"]]
        if not parts:
            return "Für diese Woche ist noch nichts geplant. Sag „plane das Essen für die Woche“, dann mache ich einen Vorschlag."
        name = "die nächsten Tage"
    else:
        m = re.search(r"\bzutaten\s+(?:für|von)\s+(?:(?:die|den|das|eine?n?)\s+)?(.+?)(?:\s+(?:auf|zur|einkaufen|kaufen|aufschreiben)\b|\W*$)", text, _I)
        meal = service.next_meal() or {}
        r = _find(m[1]) if m and not _DAY.fullmatch(m[1].strip()) else None
        if m and not r and not _DAY.search(m[1]) and not _FOR.search(m[0]):
            return f"Ein Rezept für {m[1].strip()} habe ich nicht."
        if not r and (d := _day(text)) and service.plus():
            r = next((x for x in store.recipes() if x["id"] == (service.planned().get(d.isoformat()) or {}).get("recipe")), None)
        rid = r["id"] if r else _context(person).get("recipe") or (service.cooking() or {}).get("id") or meal.get("recipe")
        if not rid:
            return "Für welches Rezept? Sag zum Beispiel: Zutaten für Lasagne auf die Einkaufsliste."
        r = service.recipe(rid)
        parts, name = [{"id": rid, "servings": _servings(text) or _context(person).get("servings")}], r["title"]
    rows = service.shopping(parts)
    new = [x["text"] for x in rows if not x["staple"] and not x["there"] and not x["ask"]]
    ask = [x["text"] for x in rows if x["ask"] and not x["staple"]]
    basics = [x["text"] for x in rows if x["staple"]]
    before = _open_items()
    n = service.buy(new)
    _remember(person, bought=[i for i in _open_items() if i not in before])
    more = f" Ohne Menge steht schon da: Wir brauchen {_join(ask)}, schau bitte, ob das reicht." if ask else ""
    if not n:
        return f"Für {name} steht schon alles auf der Einkaufsliste.{more}"
    return (f"Für {name} {'steht 1 Zutat' if n == 1 else f'stehen {n} Zutaten'} auf der Einkaufsliste." +
            (" Gewürze, Öl und andere Vorräte habe ich weggelassen, schau kurz, ob davon alles da ist." if basics else "") + more)


def _open_items() -> dict[str, str]:
    from app.services.sync_service import list_items
    return {i["id"]: i.get("text") or "" for i in list_items() or [] if not i.get("checked")}


def _week_text() -> str:
    days = [d for d in service.week()["days"] if d["title"]]
    if not days:
        return "Für die nächsten Tage ist noch nichts geplant. Soll ich einen Essensplan machen? Sag dann „plane das Essen für die Woche“."
    return " ".join(f"{d['name'][:1].upper()}{d['name'][1:]}: {d['title']}." for d in days)


def _plan(text: str, person: str | None) -> str | None:
    if _PLAN.search(text) and not re.search(r"\b(?:zeig|lies|wie|was)\b", text, _I):
        service.need_plus()
        from app.modules.plus import discover
        n = service.fill()
        discover.note("meal_plan")
        _show("plan")
        return ("Die nächsten sieben Tage waren schon geplant. " if not n else "Das ist mein Vorschlag. ") + _week_text() + (" Passt ein Tag nicht, sag zum Beispiel „Freitag etwas anderes“." if n else "")
    if _ASK_WEEK.search(text):
        service.need_plus()
        _show("plan")
        return _week_text()
    if _SWAP.search(text) and (d := _day(text)) and (_FOOD_TALK.search(text) or service.plus() and d.isoformat() in service.planned()):
        service.need_plus()
        r = service.swap(d.isoformat())
        _show("plan")
        return f"Dann gibt es {_when(d)} {r['title']}."
    if m := _SET.match(text):
        d = _day(m["d1"] or m["d2"])
        what = re.sub(r"^(?:mal|dann|doch|einfach|wieder|die|den|das|eine?n?)\s+", "", (m["x"] or m["y"]).strip(), flags=_I)
        r = _find(what)
        named = re.search(r"\b(?:gibt\s+es|gibt['’]?s|gibts|essen\s+wir|kochen\s+wir)\b", text, _I)
        if d and (r or named and service.plus() and not text.rstrip().endswith("?") and len(what.split()) <= 5 and _eats(text)):
            service.need_plus()
            service.set_day(d.isoformat(), r["id"] if r else "", what)
            _show("plan")
            return f"Eingeplant: {_when(d)} {r['title'] if r else what[:1].upper() + what[1:]}."
    return None


def _eats(text: str) -> bool:
    """„Morgen gibt es Regen“ ist kein Essen: ohne bekanntes Rezept nur, wenn vom Essen oder Kochen die Rede ist."""
    return bool(re.search(r"\b(?:essen|kochen)\s+wir\b|\bzum\s+(?:abend|mittag)?essen\b|\bzu\s+essen\b", text, _I))


def tastes(text: str, person: str | None) -> str | None:
    """Nur für „merk dir“ (``memory/told.py``): Unverträglichkeiten und Ernährung, falls das Kochen eingerichtet ist."""
    return _tastes(text, person) if _AVOID.match(text) or _DIET.match(text) else None


def _tastes(text: str, person: str | None) -> str | None:
    if m := _AVOID.match(text) or _DIET.match(text):
        who = (person or "") if m["who"].lower() == "ich" else m["who"]
        what = {"vegetarier": "vegetarisch", "vegetarierin": "vegetarisch", "veganer": "vegan", "veganerin": "vegan"}.get(m["x"].lower(), m["x"])
        if who.lower() in ("er", "sie", "es", "der", "die", "das", "wer", "man", "niemand", "keiner"):
            return None
        rows = service.prefs()["avoid"]
        if {"who": who, "what": what} not in rows:
            service.set_prefs(avoid=[*rows, {"who": who, "what": what}])
        only = _word_is_diet(what)
        if only and m["who"].lower() == "ich":
            return f"Gemerkt, du isst {what}. Ich achte bei den Vorschlägen darauf."
        return (f"Gemerkt, {who or 'bei euch'} isst {what}. Ich achte bei den Vorschlägen darauf." if only else f"Gemerkt, {what} {'für ' + who if who else 'bei euch'} nicht. Ich lasse es bei den Vorschlägen weg.") + \
               ("" if only else " Bei einer Allergie schau bitte trotzdem selbst auf die Zutaten.")
    cooked = _context(person).get("cooked") or _just_cooked()
    if cooked and _BAD.search(text):
        service.rate(cooked, -1)
        return "Schade. Das schlage ich nicht mehr vor."
    if cooked and _GOOD.match(text):
        service.rate(cooked, 1)
        return random.choice(("Das freut mich! Das merke ich mir für die nächsten Vorschläge.", "Schön! Das gibt es dann bald mal wieder."))
    return None


def _extras(text: str, person: str | None) -> str | None:
    """Wünsche der Familie, Reste, Notizen und was für morgen vorzubereiten ist."""
    if m := _NOTE.match(text):
        rid = (service.cooking() or {}).get("id") or _context(person).get("recipe") or _context(person).get("cooked") or _just_cooked()
        if not rid:
            return "Zu welchem Rezept? Öffne es zuerst, dann schreibe ich die Notiz dazu."
        said = m["x"].strip().rstrip(".")
        service.note(rid, said[:1].upper() + said[1:])
        return f"Steht jetzt bei {service.recipe(rid)['title']}."
    if _WISHES.search(text):
        got, names = service.wishes(), {r["id"]: r["title"] for r in store.recipes()}
        rows = [f"{_join(who)} auf {names[rid]}" for rid, who in sorted(got.items(), key=lambda x: -len(x[1])) if rid in names][:5]
        return f"Lust haben {_join(rows)}." if rows else "Gerade hat sich niemand etwas gewünscht. Sag einfach „ich habe Lust auf Lasagne“ oder tippe es in der App an."
    if (m := _WISH.match(text)) and (r := _find(m["x"] or m["y"])):
        if not person:
            _remember(person, recipe=r["id"], offered=[r["id"]])
            _show("recipe", r["id"])
            return f"{r['title']} klingt gut. Sollen wir das kochen?"
        service.wish(person, r["id"])
        _remember(person, recipe=r["id"], offered=[r["id"]])
        return f"Notiert, du hast Lust auf {r['title']}. " + ("Beim nächsten Essensplan denke ich daran. " if service.plus() else "") + "Oder gleich kochen?"
    if m := _USE_UP.search(text):
        return _use_up(m["x"] or m["y"], person)
    if _PREP.search(text):
        service.need_plus()
        title, todo = service.prepare_for(service.today() + timedelta(days=1))
        return f"Morgen gibt es {title}. {todo or 'Dafür ist heute nichts vorzubereiten.'}" if title else "Für morgen ist noch nichts geplant."
    return None


def _use_up(what: str, person: str | None) -> str | None:
    marks, p = store.docs("mark"), service.prefs()
    rows = {r["id"]: r for r in store.recipes() if (marks.get(r["id"]) or {}).get("rating") != -1 and not core.avoided(r, p)}
    found = core.use_up(list(rows.values()), what)[:3]
    if not found:
        return None
    _remember(person, offered=[x["id"] for x in found], words=[], without=[], minutes=None, seen=[x["id"] for x in found], recipe=found[0]["id"] if len(found) == 1 else "")
    _show("recipe" if len(found) == 1 else "list", found[0]["id"] if len(found) == 1 else "")
    names = [f"{rows[x['id']]['title']} mit {_join(x['uses'])}" for x in found]
    return f"Dafür passt {names[0]}. Sollen wir das kochen?" if len(found) == 1 else f"Dafür passen {_join(names)}. Was soll ich zeigen?"


def _word_is_diet(what: str) -> bool:
    return what.lower() in ("vegetarisch", "vegan")


def _just_cooked() -> str:
    c = store.get("cook", service.COOK_ID) or {}
    return str(c.get("recipe") or "") if c.get("state") == "done" and store.now_ms() - int(c.get("touched") or 0) < 3 * 3600_000 else ""


def _pick(text: str, person: str | None) -> str | None:
    """Antwort auf einen Vorschlag: „das zweite“, „ja“, „die Lasagne“, „was anderes“."""
    c = _context(person)
    offered = c.get("offered") or []
    if c.get("bought") and _NO.match(text):
        from app.services.sync_service import delete_item
        here = [i for i in c["bought"] if i in _open_items()]
        for i in here:
            delete_item(i)
        _remember(person, bought=[])
        return "Okay, die Zutaten sind wieder von der Einkaufsliste runter."
    if c.get("recipe") and (n := _servings(text)) and re.match(_HI + r"(?:(?:lieber|doch|aber|nur|wir\s+sind|mach\w*(?:\s+es)?)\s+)*für\s+[\wäöüß]+(?:\s+\w+)?\W*$", text, _I):
        return _tell(service.recipe(c["recipe"]), person, n)
    if c.get("seen") and _OTHER.match(text):
        found = service.suggest(c.get("words"), c.get("without"), c.get("minutes"), c["seen"])
        return _offer(found, person, c.get("words") or [], c.get("without") or [], c.get("minutes"), c["seen"]) if found else "Mehr Passendes habe ich gerade nicht."
    if _GO.match(text) and c.get("recipe"):
        return _start(c["recipe"], c.get("servings"), person)
    if not offered:
        return None
    from app.services.robot_speech import is_yes
    if is_yes(text) and len(offered) == 1:
        return _start(offered[0], None, person)
    if is_yes(text):
        return f"Welches davon? {_join([service.recipe(i)['title'] for i in offered], 'oder')}?"
    if len(text.split()) <= 7:
        for word, i in _ORD:
            if re.search(rf"\b(?:das|die|den|der|nummer)\s+{word}[srn]?\b", text, _I) and -1 <= i < len(offered):
                return _tell(service.recipe(offered[i]), person)
        words = [w for w in re.findall(r"[a-zäöüß]+", text.lower()) if len(w) > 3 and w not in _SKIP]
        for rid in offered:
            title = service.recipe(rid)["title"].lower()
            if words and any(w in title for w in words) and not re.search(r"\b(?:nicht|kein\w*|licht|timer|termin)\b", text, _I):
                return _tell(service.recipe(rid), person)
    return None


def talk(message: str, person: str | None = None) -> str | None:
    text = " ".join((message or "").split())
    if not text or len(text) > 200 or not _on():
        return None
    try:
        before = store.version
        said = _talk(text, person)
        if store.version != before:
            from .loop import nudge
            nudge()
        return said
    except service.KitchenError as exc:
        return str(exc)


def _on() -> bool:
    from app.services.integration_config_service import IntegrationConfigService
    return bool((IntegrationConfigService().get_config().get("kitchen") or {}).get("enabled", True))


def without_model(text: str) -> str | None:
    """Frage nach einem Rezept, das es nicht gibt, in einem Haus ohne Sprachmodell (``brain/no_llm.py``)."""
    if not re.search(r"\brezept\w*\b|\bwas\b.*\bkoch\w*\b", text, _I) or re.search(r"\b(?:arzt|apotheke|tablette\w*|einlösen|abholen)\b", text, _I) or not _on():
        return None
    m = re.search(r"\brezept\w*\s+(?:für|von)\s+(?:(?:die|den|das|eine?n?)\s+)?([\wäöüß -]{2,40}?)\W*$", text, _I)
    return f"{f'Ein Rezept für {m[1]} habe ich nicht' if m else 'Dazu habe ich kein passendes Rezept'}. Am Display unter „Kochen“ könnt ihr eigene Rezepte anlegen."


def _talk(text: str, person: str | None) -> str | None:
    if said := _cooking(text, person) or _pick(text, person):
        return said
    if _BUY.search(text) and not re.search(r"\b(?:streich|lösch|entfern)\w*\b", text, _I):
        return _buy(text, person)
    if said := _tastes(text, person) or _plan(text, person) or _extras(text, person):
        return said
    if _SPECIAL.search(text) or re.search(r"\b(?:gestern|letzte[nrs]?|damals|erinner\w*|notier\w*|termin\w*)\b", text, _I):
        return None
    if _ASK_DAY.search(text) and not re.search(r"\b(?:rezept\w*|gericht\w*|idee\w*|vorschl\w*|mit|ohne)\b", text, _I):
        d = _day(text) or service.today()
        if service.plus() and (p := service.planned().get(d.isoformat())):
            if p.get("recipe"):
                _remember(person, recipe=p["recipe"], servings=p.get("servings"), offered=[])
                _show("recipe", p["recipe"])
            return f"{service.day_name(d)[:1].upper()}{service.day_name(d)[1:]} gibt es laut Plan: {p['title']}."
        if d != service.today() and service.plus():
            return f"{'Für morgen' if service.day_name(d) == 'morgen' else 'Für ' + service.DAYS[d.weekday()]} ist noch nichts geplant."
        found = service.suggest()
        return "Geplant ist noch nichts. " + _offer(found, person, [], [], None, []) if found else None
    if m := _START.match(text):
        r = _find(m["a"] or m["b"] or "") if not text.endswith("?") else None
        if r and (m["a"] or re.search(r"\b(?:kochen|zubereiten|kocht)\W*$", text, _I) or r["title"].lower() in text.lower()):
            return _start(r["id"], _servings(text), person)
    if (m := _SHOW.match(text)) and re.search(r"\b(?:rezept\w*|geht|macht\s+man|mache\s+ich|koch\w*)\b", text, _I) and (r := _find(m["x"])):
        return _tell(r, person, _servings(text))
    if _WHAT.search(text):
        words, without, minutes = _filters(text)
        if (m := re.search(r"\brezept\w*\s+für\s+(.+?)\W*$", text, _I)) and (r := _find(m[1])):
            return _tell(r, person, _servings(text))
        found = service.suggest(words, without, minutes)
        if found:
            return _offer(found, person, words, without, minutes, [])
        if words and len(words) > 1 and not without and not minutes and (said := _use_up(" ".join(words), person)):
            return "Alles zusammen habe ich nicht. " + said
        if words and len(words) > 1 and (near := service.suggest(words[:1], without, None)):
            return "Genau das habe ich nicht. " + _offer(near, person, words[:1], without, None, [])
    return None
