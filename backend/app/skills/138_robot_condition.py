"""„Fahr den Saugroboter erst los, wenn wir weg sind“ — das kann Erika noch nicht.

Groq antwortete „Ich setze ihn auf 15 Uhr an, gut?“, Gemma schlug vor, sofort zu saugen."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_COND = re.compile(r"\b(?:wenn|sobald|falls|nachdem|bevor)\b", _I)
_ORDER = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?.{0,30}\b(?:fahr\w*|schick\w*|start\w*|lass\w*|saug\w*|wisch\w*|putz\w*|reinig\w*)\b", _I)
_ROBOT = re.compile(r"\b(?:\w*sauger|\w*saugroboter|roboter|losschicken|saug\w*|wisch\w*)\b", _I)
_NOT = re.compile(r"\b(?:bescheid|meld\w*|erinner\w*|sag|frag\w*|licht\w*|lampe\w*|radio|musik|auto|warum|wieso|was|wie|ich|er|sie)\b|\?\s*$", _I)


def _handle(ctx: SkillContext):
    t = " ".join((ctx.message or "").split())
    m = _COND.search(t)
    if not m:
        return None, None
    order = (t[:m.start()] if m.start() > 8 else t[m.end():].partition(",")[2]).strip(" ,") or ""
    named = ctx.core._robots_named(order, [{"name": n} for n in _names()]) if order else []
    if not order or _NOT.search(order) or not _ORDER.search(order) or not (named or _ROBOT.search(order)):
        return None, None
    return "Auf so eine Bedingung kann ich Saugroboter noch nicht losschicken. Sag mir einfach Bescheid, wenn es losgehen soll, zum Beispiel: Saug die Küche. Was geht: Wenn ein Saugroboter fertig ist, danach den nächsten Raum.", None


def _names() -> list[str]:
    from app.brain.command_tool import _robot_names
    return _robot_names()


SKILL = Skill(name="robot_condition", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
