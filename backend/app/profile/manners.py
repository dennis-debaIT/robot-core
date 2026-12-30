"""Wer beim Schalten „bitte“ und „danke“ sagt, soll merken, dass es ankommt."""
from __future__ import annotations

import re
import time

_THANKS = re.compile(r"\b(?:danke\w*|vielen\s+dank)\b", re.I)
_PLEASE = re.compile(r"\bbitte\b", re.I)
_REFUSED = re.compile(r"\?\W*$|\b(?:nicht|kein\w*|leider|konnte|fehler|gern\w*|danke|welche\w*)\b", re.I)
_NICE = ["So nett gefragt, das mache ich doch gern.", "Mit Bitte geht es gleich viel lieber.", "Bei so viel Höflichkeit immer gern."]
_EVERY_S = 6 * 3600
_last: dict[str, float] = {}


def touch(message: str, reply: str, person: str | None) -> str:
    """„Licht aus, danke“ → „Licht Flur aus. Gern geschehen!“; auf „bitte“ nur ab und zu, sonst nervt es."""
    if not reply or len(reply) > 110 or _REFUSED.search(reply) or re.search(r"\b(?:nein|nee)\b", message or "", re.I):
        return reply
    from app.brain import no_llm
    from app.modules.plus import character
    who = (person or "").lower()
    if _THANKS.search(message or "") and len((message or "").split()) > 2:
        extra = no_llm.pick(f"danke:{who}", character.smalltalk("danke") or ["Gern geschehen!", "Immer gern.", "Gern."])
    elif _PLEASE.search(message or "") and time.monotonic() - _last.get(who, -1e9) > _EVERY_S:
        _last[who] = time.monotonic()
        extra = no_llm.pick(f"bitte:{who}", _NICE)
    else:
        return reply
    return f"{reply.rstrip()}{'' if re.search(r'[.!][“”]?$', reply.rstrip()) else '.'} {extra}"
