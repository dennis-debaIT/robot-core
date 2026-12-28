"""Titel gesprochener Termine: aus einem Nebensatz einen Titel machen und Unfertiges erkennen.

28.12.2026: „Trag in den Kalender ein, dass um 14:11 Uhr für Lina vorbeikommt“ (die Spracherkennung hatte den Namen
verschluckt) stand als „Dass für Lina vorbeikommt“ im Kalender. Fehlt etwas, fragt Erika jetzt nach dem Titel."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_BASE = (r"(?:kommt|kommen|geht|gehen|fährt|fahren|fliegt|fliegen|holt|holen|bringt|bringen|reist|reisen|schaut|schauen|trifft|treffen|besucht|besuchen|spielt|spielen|beginnt|beginnen|"
         r"startet|starten|zieht|ziehen|liefert|liefern|repariert|reparieren|macht|machen|feiert|feiern|heiratet|heiraten|übernachtet|übernachten|schläft|schlafen|arbeitet|arbeiten|"
         r"fängt|fangen|hört|hören|braucht|brauchen|bekommt|bekommen|nimmt|nehmen|gibt|geben|singt|singen|turnt|turnen|schwimmt|schwimmen|tanzt|tanzen|isst|essen|grillt|grillen|"
         r"baut|bauen|liest|lesen|kauft|kaufen|lernt|lernen|schreibt|schreiben|probt|proben|steht|stehen|findet|finden|fällt|fallen)")
_PRE = r"(?:vorbei|herüber|rüber|zurück|heim|weg|mit|ab|an|auf|aus|rein|raus|hin|her|los|um|ein|vor|zu|nach|statt|teil)"
_AUX = r"(?:hat|habe|haben|ist|sind|bin|war|muss|müssen|soll|sollen|sollte|will|wollen|kann|können|möchte|möchten|darf|dürfen|wird|werden|stattfindet|stattfinden|ansteht|anstehen|los\s?ist)"
_PREP = r"(?:für|mit|bei|beim|zu|zum|zur|nach|von|vom|in|im|ins|am|an|auf|aus|vor|wegen)"
_ART = r"(?:der|die|das|den|dem|ein|eine|einen|einem|einer|mein\w*|unser\w*|dein\w*|sein\w*|ihr\w*)"
_KIN = r"(?:tante|onkel|oma|opa|frau|herr|herrn|familie|dr\.?|doktor|firma|cousin|cousine|nachbar|nachbarin)"
_NOUN = rf"(?:{_KIN}\s+(?!{_ART}\b|{_PREP}\b))?[\wäöüß.-]+"
_FIRST = rf"(?:{_PREP}\s+)?(?:{_ART}\s+)?{_NOUN}(?:\s+und\s+(?:{_ART}\s+)?{_NOUN})?"
_END = re.compile(rf"^(?P<x>.*?)\s*\b(?P<p>{_PRE})?(?P<v>{_BASE})$", _I)
_CLAUSE = re.compile(r"^\W*(?:ein\W+)?(?P<d>dass|das)\W+(?P<x>.+?)(?:\s+ein)?\W*$", _I)
_VERB_FIRST = re.compile(rf"^(?P<v>{_BASE}|{_AUX})\s+(?P<who>ich|wir|{_FIRST})(?:\s+(?P<r>.+))?$", _I)
_VERB_ONLY = re.compile(rf"^(?:{_PRE})?(?:{_BASE}|{_AUX})$", _I)
_NO_WHO = re.compile(rf"^{_PREP}\s+(?:{_ART}\s+)?{_NOUN}\s+(?:{_PRE})?(?:kommt|geht|fährt|fliegt|holt|bringt|reist|schaut|trifft|besucht|spielt|beginnt|startet|zieht|liefert|repariert|macht|feiert|fängt|braucht|nimmt)$", _I)
_JOINED = re.compile(r"\b(?:vorbei|zurück|heim|mit|ab|an)(?:kommt|geht|fährt|fliegt|holt|bringt|reist|schaut)$|\bausfällt$", _I)
_EMPTY = re.compile(r"^(?:(?:termin|termine|kalendereintrag|eintrag|kalender|etwas|irgend\s?(?:et)?was|was|das|dies|dieses|es|neu\w*|weiter\w*|noch|mal|bitte|titel|name|namen|uhr|ihn|ihm|ihr|sie|er|ich|wir|dass|da|dann)\W*)+$", _I)
_LOOSE = re.compile(r"\b(?:und|oder|für|von|mit|der|die|den|dem|dass|wegen|beim|zum|zur)$", _I)
KEEP_PREFIX = re.compile(rf"\b(?:kommt|kommen|geht|gehen|fährt|fahren|fliegt|fliegen|holt|holen|bringt|bringen|reist|reisen|schaut|schauen|zieht|ziehen|fängt|fangen|hört|hören|nimmt|nehmen|gibt|baut|fällt|fallen)\b.*\s{_PRE}$", _I)


def _tidy(t: str) -> str:
    t = " ".join(t.split()).strip(" ,.!?:;-–„“\"'")
    t = re.sub(r"^(?:der|die|das|den|dem|ein|eine|einen)\s+(?=\S)", "", t, flags=_I)
    return t[:1].upper() + t[1:]


def _infinitive(verb: str) -> str:
    return verb + "n" if verb.endswith("e") else verb


def _reorder(x: str) -> str:
    """„Kim für Lina vorbeikommt“ → „Kim kommt für Lina vorbei“; „ich Kim abhole“ → „Kim abholen“"""
    if m := re.match(r"^(?:ich|wir|man)\s+(?:(?:mich|uns)\s+)?(?P<r>.+)$", x, _I):
        r = re.sub(rf"(?:\s+{_AUX})+$", "", m["r"], flags=_I)
        if r != m["r"]:
            return _tidy(re.sub(r"^(?:zum|zur|beim)\s+", "", r, flags=_I))
        head, _, last = r.rpartition(" ")
        return _tidy(f"{head} {_infinitive(last)}")
    short = re.sub(rf"(?:\s+{_AUX})+$", "", x, flags=_I)
    if short != x:
        return _tidy(re.sub(r"\s+da$", "", short, flags=_I))
    m = _END.match(x)
    if not m or not m["x"]:
        return _tidy(x)
    first = re.match(rf"^{_FIRST}(?=\s|$)", m["x"], _I)
    if not first:
        return _tidy(x)
    return _tidy(f"{first[0]} {m['v'].lower()} {m['x'][first.end():]} {m['p'] or ''}")


def from_clause(t: str) -> str | None:
    """Titel aus „dass Kim für Lina vorbeikommt“ oder „kommt Kim vorbei“; None: kein solcher Satz.

    Fehlt, wer kommt, bleibt „dass“ stehen, und ``problem`` lässt nachfragen."""
    t = " ".join(re.sub(r"[,;]", " ", t).split())
    t = re.sub(r"^(?:\W*\b(?:bitte|mir|uns|mal|doch|noch|ein)\b)+\W*", "", t, flags=_I)
    whole = t
    t = re.sub(r"^(?:ich|wir)\s+(?:habe?|haben|muss|müssen|bin|sind)\s+(?:(?:da|dann|einen|noch)\s+)*(?=\S)", "", t, flags=_I)
    if m := _CLAUSE.match(t):
        x = m["x"]
        if m["d"].lower() == "das" and not (_END.match(x) and " " in x and not re.search(r"en$", x, _I)):
            return None                     # „das Treffen mit Kim“ ist kein Nebensatz
        if _VERB_ONLY.match(x) or _NO_WHO.match(x):
            return f"dass {x}"
        return _reorder(x)
    if " " in t and _JOINED.search(t):          # „Kim für Lina vorbeikommt“, das „dass“ ging verloren
        return f"dass {t}" if _NO_WHO.match(t) else _reorder(t)
    if m := _VERB_FIRST.match(t):
        who, rest = m["who"], m["r"] or ""
        if who.lower() in ("ich", "wir"):
            return _tidy(re.sub(r"^(?:zum|zur|beim)\s+", "", rest, flags=_I)) if re.fullmatch(_AUX, m["v"], _I) and rest else None
        if re.match(rf"^{_PREP}\b", who, _I) or m["v"].lower().endswith("en") and m["v"].lower() not in ("kommen", "haben", "müssen"):       # „Treffen Vorstand“, „Essen Firma“
            return None
        return _tidy(f"{who} {rest}") if re.fullmatch(_AUX, m["v"], _I) else _tidy(f"{who} {m['v'].lower()} {rest}")
    return _tidy(re.sub(r"^(?:zum|zur|beim)\s+", "", t, flags=_I)) if t != whole else None


def problem(title: str) -> bool:
    """Taugt das nicht als Titel? Lieber einmal nachfragen als Unsinn eintragen."""
    t = " ".join((title or "").split()).strip(" ,.!?:;-–„“\"'")
    return bool(not re.search(r"[a-zäöüß]{2}", t, _I) or _EMPTY.match(t) or re.match(r"dass\b", t, _I) or _VERB_ONLY.match(t) and t.lower().endswith("t")
                or _NO_WHO.match(t) or _LOOSE.search(t) and not KEEP_PREFIX.search(t))


def shown(title: str) -> str:
    """Der Rest, wie er verstanden wurde, für die Rückfrage; leer, wenn nichts Brauchbares da ist."""
    t = re.sub(r"^\W*dass\s+", "", title or "", flags=_I).strip(" ,.!?:;-–„“\"'")
    return "" if not t or _EMPTY.match(t) else t[:1].lower() + t[1:] if re.match(rf"{_PREP}\b", t, _I) else t


_LEAD = re.compile(r"^\W*(?:erika\W+)?(?:(?:ja|also|äh|ähm|na|dann|bitte|einfach)\W+)*(?:(?:der\s+)?(?:titel|name|termin)\s+(?:ist|lautet|heißt|soll)|(?:er|es|das)\s+(?:soll|heißt)|(?:nenn\w*|schreib\w*)(?:\s+(?:ihn|es|das|den\s+termin))?|mit\s+dem\s+titel|dass)\s+(?:einfach\s+)?", _I)
_OTHER = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:wer|was|wann|wo|wie|warum|wieso|welche\w*|hast|kannst|könntest|gibt|mach\w*|schalt\w*|stell\w*|spiel|spiele|sag\w*|zeig\w*|lösch\w*|starte?|stopp\w*|saug|sauge|wisch|wische|dimm\w*|"
                    r"erinner\w*|lies|erzähl\w*|such\w*|setz\w*|verschieb\w*|trage?|erstelle?|licht\s+(?:an|aus)|guten\s+\w+|danke|hallo)\b", _I)


def spoken_answer(text: str) -> str | None:
    """Antwort auf „Wie soll der Termin heißen?“ ohne Vorrede; None, wenn offenbar etwas anderes gemeint ist."""
    said = " ".join((text or "").split())
    if not said or said.endswith("?") or len(said.split()) > 14:
        return None
    lead = _LEAD.match(said)
    if not lead and _OTHER.match(said):
        return None
    rest = said[lead.end():] if lead else said
    return re.sub(r"\s+(?:heißen|lauten|sein|nennen)\W*$", "", rest, flags=_I) if lead else rest
