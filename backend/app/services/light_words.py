"""Umgangssprache beim Licht: „knips die Funzel aus“ → „schalte das Licht aus“."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_LAMP = re.compile(r"\b(?:die\s+|das\s+)?(?:funzeln?|leuchten?|birnen?|festbeleuchtung)\b", _I)
_SWITCH = re.compile(r"\b(?:knips|knipse|knipst|klick|klicke|zünde?)\b", _I)


def plain(text: str) -> str:
    """Nur wenn der Satz wirklich ein Schaltbefehl ist; „die Birnen sind reif“ bleibt, wie es ist."""
    t = text or ""
    if re.search(r"\b(?:licht\w*|lampe\w*|beleuchtung)\b", t, _I):
        t = re.sub(r"\b(?:auf\s+)?(?:etwas\s+|ganz\s+|schön\s+)?gemütlich\b", "auf 30 Prozent", t, flags=_I)      # „Licht auf gemütlich“
    if not re.search(r"\b(?:an|aus|ein|heller|dunkler|dimm\w*|\d+\s*(?:%|prozent))\b", t, _I):
        return t
    if not (_SWITCH.search(t) or re.search(r"\b(?:mach|schalt|dreh|dimm|stell)\w*\b", t, _I)):
        return t
    t = _LAMP.sub("das Licht", t)
    return _SWITCH.sub("schalte", t) if re.search(r"licht|lampe|beleuchtung", t, _I) else t
