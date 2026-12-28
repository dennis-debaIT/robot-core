"""Antwort auf „Wie soll der Termin heißen?“ (modules/calendar/speech.py).

Steht vorn, weil ein Titel wie „Licht im Keller reparieren“ sonst als Befehl gelesen würde. Ohne offene Frage tut es nichts."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext


_I = re.IGNORECASE
# „Kim kommt morgen um 15 Uhr vorbei, trag das bitte ein“
_THAT = re.compile(r"^\W*(?:erika\W+)?(?P<x>.{8,120}?)\W+(?:und\s+)?(?:kannst\s+du\s+(?:mir\s+)?(?:das|es)\s+(?:bitte\s+)?(?:in\s+(?:den|meinen|unseren)\s+kalender\s+)?eintragen"
                   r"|(?:trag|schreib|setz)\w*\s+(?:mir\s+|uns\s+|bitte\s+)*(?:das|es)\s+(?:bitte\s+|mal\s+|mir\s+|uns\s+)*(?:in\s+(?:den|meinen|unseren)\s+kalender(?:\s+ein)?|ein))\W*$", _I)


def _handle(ctx: SkillContext):
    from app.modules.calendar import speech
    text = " ".join((ctx.message or "").split())
    if said := speech.title_answer(text, ctx.person_name):
        return said, None
    if import_module("app.skills.011_straight_answers")._BARE_ENTRY.match(text):
        return speech.create("Trag einen Termin ein", ctx.person_name), None       # fragt nach Titel, Tag und Uhrzeit
    if (m := _THAT.match(text)) and re.search(r"\d|\bhalb\b|\bmorgen\b|\w+tag\b", m["x"], _I):
        return speech.create(f"Trag {m['x']} ein", ctx.person_name), None
    return None, None


SKILL = Skill(name="calendar_title", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
