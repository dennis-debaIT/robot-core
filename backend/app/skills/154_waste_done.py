"""„Müll ist draußen“ – beendet die Müll-Erinnerung für heute Abend.

Die zweite Erinnerung (modules/waste/push.py, 20:30) entfällt dann. Gibt es
im Aufgaben-Modul eine passende Aufgabe („Müll rausbringen“), trägt der
Aufgaben-Skill sie wie bisher ein; dessen Antwort hat Vorrang.
"""
from __future__ import annotations

import importlib
import re

from app.skills.base import Skill, SkillContext

_WASTE = re.compile(r"\b(müll\w*|\w*tonnen?|abfall)\b")
_OUT = re.compile(r"\b(draußen|draussen|rausgestellt|rausgebracht|rausgeschoben|an\s+der\s+straße|vorne\s+an\s+der\s+straße"
                  r"|steht\s+(?:schon\s+)?(?:vorne|draußen)|stehen\s+(?:schon\s+)?(?:vorne|draußen)|erledigt)\b")
_QUESTION = re.compile(r"^\s*(wer|wann|wie|was|welche\w*|hat|hast|habt|ist|sind|steht|stehen|wurde|soll|muss)\b|\?\s*$")
_NEGATION = re.compile(r"\b(nicht|noch\s+nicht|kein|keine|muss\s+noch|vergessen)\b")


def is_waste_done(text: str) -> bool:
    t = (text or "").lower()
    return bool(_WASTE.search(t) and _OUT.search(t) and not _QUESTION.search(t) and not _NEGATION.search(t))


_BACK = re.compile(r"\b(?:tonnen?|\w*tonne)\b.*\b(?:steht|stehen)\s+(?:immer\s+)?noch\b.*\b(?:straße|draußen|vorne)\b", re.IGNORECASE)


def _handle(ctx: SkillContext):
    if _BACK.search(ctx.message or "") and not _QUESTION.search((ctx.message or "").lower()):
        return "Dann hol sie am besten bald rein. Soll ich dich später daran erinnern? Sag mir einfach, um wie viel Uhr.", None
    if not is_waste_done(ctx.message or ctx.captured):
        return None, None
    from app.modules.waste.push import mark_done
    mark_done()
    try:
        chores = importlib.import_module("app.skills.155_chores").SKILL
        if chores.can_handle(ctx):
            reply, extra = chores.handle(ctx)
            if reply:
                return reply, extra
    except Exception:
        pass
    from app.services import equipment
    return ("Danke! Dann erinnere ich heute nicht mehr an den Müll." if equipment.waste(equipment.config()) else "Danke dir!"), None


SKILL = Skill(name="waste_done", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
