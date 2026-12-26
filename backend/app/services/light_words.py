"""Umgangssprache beim Licht: „knips die Funzel aus“ → „schalte das Licht aus“."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_LAMP = re.compile(r"\b(?:die\s+|das\s+)?(?:funzeln?|leuchten?|birnen?|festbeleuchtung)\b", _I)
_SWITCH = re.compile(r"\b(?:knips|knipse|knipst|klick|klicke|zünde?)\b", _I)


_ABOUT = re.compile(r"\b(?:licht\w*|lampe\w*|beleuchtung|leuchte\w*|dimm\w*)\b", _I)
_TOLD = re.compile(r"\b(?:ist|war|waren|sind|wird|warum|wieso|wie\s+hell)\b|\?\s*$", _I)          # erzählt oder gefragt, nicht befohlen
_AMOUNTS = (
    (re.compile(r"\b(?:auf\s+)?(?:die\s+hälfte|halbe[rnm]?\s+(?:helligkeit|kraft|stärke|leistung))\b", _I), "auf 50 Prozent"),
    (re.compile(r"\b(?:auf\s+)?(?:(?:ganz|richtig|voll)\s+hell|volle[rnm]?\s+(?:helligkeit|pulle|stärke|leistung|kraft)|maximum|maximale?[rn]?(?:\s+(?:helligkeit|hell))?"
                r"|so\s+hell\s+wie\s+(?:möglich|es\s+geht))\b", _I), "auf 100 Prozent"),
    (re.compile(r"\b(?:auf\s+)?(?:(?:ganz|richtig)\s+dunkel|minimum|minimale?[rn]?(?:\s+helligkeit)?|so\s+dunkel\s+wie\s+(?:möglich|es\s+geht))\b", _I), "auf 5 Prozent"),
    (re.compile(r"\b(?:auf\s+)?(?:etwas\s+|ganz\s+|schön\s+|ein\s+bisschen\s+)?gemütlich(?:er)?\b", _I), "auf 30 Prozent"),
    (re.compile(r"\bauf\s+(\d{1,3})\b(?!\s*(?:%|prozent|uhr|grad|k\b|kelvin|[:.,]\d))", _I), r"auf \1 Prozent"),
)


def amounts(text: str) -> str:
    """„auf die Hälfte“, „ganz hell“, „auf 50“, „auf zwanzig Prozent“ → Prozentzahl. Bisher ging das Licht einfach nur an."""
    t = text or ""
    if not _ABOUT.search(t) or _TOLD.search(t):
        return t
    for rx, to in _AMOUNTS:
        t = rx.sub(to, t)

    def digits(m: re.Match) -> str:
        from app.services.time_parse_de import number_from_word
        n = number_from_word(m[1])
        return m[0] if n is None or n != int(n) else f"{int(n)} Prozent"
    return re.sub(r"\b([a-zäöüß]+)\s+prozent\b", digits, t, flags=_I)


def plain(text: str) -> str:
    """Nur wenn der Satz wirklich ein Schaltbefehl ist; „die Birnen sind reif“ bleibt, wie es ist."""
    t = amounts(text)
    if not re.search(r"\b(?:an|aus|ein|heller|dunkler|dimm\w*|\d+\s*(?:%|prozent))\b", t, _I):
        return t
    if not (_SWITCH.search(t) or re.search(r"\b(?:mach|schalt|dreh|dimm|stell)\w*\b", t, _I)):
        return t
    t = _LAMP.sub("das Licht", t)
    return _SWITCH.sub("schalte", t) if re.search(r"licht|lampe|beleuchtung", t, _I) else t
