"""Vorlieben, die jemand klar ausspricht: „Wir mögen Alarm für Cobra 11“, „Ich esse gern Lasagne“, „Unsere Lieblingsserie ist …“.

Erika kannte nur „ich mag …“ und legte selbst das nur als Vorschlag ab, den jemand bestätigen musste. Was jemand über sich selbst
klar sagt, merkt sie sich jetzt sofort; ansehen und löschen kann man es in der App unter „Erika merkt sich“."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_SELF = r"(?:ich|wir)"
_FILL = r"(?:(?:auch|sehr|total|wirklich|besonders|echt|eigentlich|ja|immer|am\s+liebsten|sowieso|alle|beide|beiden|schon|noch|halt|richtig)\s+)*"
_LIKE = re.compile(rf"(?:^|[.!;,]\s*|\b(?:und|aber|denn|also|ja|na|naja|doch|erika)\W+)(?P<who>{_SELF})\s+{_FILL}(?P<verb>mag|mögen|liebe|lieben)\s+{_FILL}(?P<what>[^.!?;]+)", _I)
_GERN = re.compile(rf"(?:^|[.!;,]\s*|\b(?:und|aber|denn|also|ja|na|naja|doch|erika)\W+)(?P<who>{_SELF})\s+(?P<verb>schaue?n?|gucke?n?|höre?n?|esse?n?|trinke?n?|spiele?n?|lese?n?|koche?n?|backe?n?)\s+"
                   rf"(?:(?P<f1>am\s+liebsten|(?:sehr\s+|total\s+|immer\s+)?gerne?)\s+(?P<w1>[^.!?;]+)|(?P<w2>[^.!?;]+?)\s+(?:am\s+liebsten|(?:sehr\s+|total\s+|immer\s+)?gerne?))\s*(?:[.!;]|$)", _I)
_FAV = re.compile(r"\b(?:mein|unser)e?\s+(?P<kind>lieblings\w+)\s+(?:ist|sind|heißt)\s+(?P<what>[^.!?;]+)", _I)
_OWN_TRAIT = re.compile(r"^lieblings(?:essen|getränk|farbe)$", _I)           # dafür gibt es eigene Merkmale
_BAD_START = re.compile(r"^(?:(?:dich|dir|euch|dies\w*|ihn|ihm|ihr|uns|mich|dem|dass|wenn|weil|wie|was|nicht|nichts|lieber|gerade|heute|jetzt|gerne?|so|nur|kein\w*|mehr|zu|nach|es)\b|(?:das|die|den|der|sie)\b(?!\s+\S))", _I)
_BAD = re.compile(r"\b(?:wenn|weil|dass|ob|falls|heute|gerade|jetzt|morgen|nicht|nie|niemals|könnte|würde|hätte|möchte|bitte|eigentlich\s+nicht|aber)\b", _I)
_STYLE = re.compile(r"\b(?:antworten?|sachlich\w*|locker\w*|nüchtern\w*|direkt|die\s+farbe)\b", _I)
_TAIL = re.compile(r"\s+(?:sehr|total|wirklich|gern|gerne|besonders|ja|auch|echt|unheimlich|über\s+alles|am\s+liebsten|zu\s+hause|übrigens|einfach)$", _I)


def _clean(what: str) -> str | None:
    quoted = re.search(r"[„“\"»]([^„“”\"«»]{2,60})[“”\"«]", what)
    value = quoted[1] if quoted else re.split(r",|\s+und\s+(?:ich|wir|du|es|das)\b", what)[0]
    value = " ".join(value.strip(" \t\"„“”»«'-:").split())
    while (shorter := _TAIL.sub("", value)) != value:
        value = shorter
    if quoted:
        return value
    if not 2 <= len(value) <= 60 or len(value.split()) > 6 or _BAD_START.match(value) or _BAD.search(value) or _STYLE.search(value):
        return None
    # „Wir mögen tanzen“ ja, „ich mag aufstehen müssen“ nein: ein Hauptwort oder ein einzelnes Tätigkeitswort
    return value if re.search(r"\b[A-ZÄÖÜ\d]", value) or len(value.split()) <= 2 else None


def statement(text: str) -> str | None:
    """Das, was die Person nach eigener Aussage mag; ``None`` bei Fragen, Verneinungen und allem Unklaren."""
    t = " ".join((text or "").split())
    if not t or len(t) > 200 or t.endswith("?") or re.match(r"^\W*(?:erika\W+)?(?:magst|mögt|mag\s+ich|weißt|was|wer|wie|erinner|setz|schreib|sag|spiel|wenn|falls)\b", t, _I):
        return None
    if m := _FAV.search(t):
        return None if _OWN_TRAIT.match(m["kind"]) else _clean(m["what"])
    if m := _LIKE.search(t):
        return _clean(m["what"])
    if m := _GERN.search(t):
        return _clean(m["w1"] or m["w2"])
    return None
