"""Eigenstatus-Fragen (Akku, Update, Display, Gerätezustand)."""
import re
from importlib import import_module

from app.skills.base import Skill, SkillContext


_OWN = re.compile(r"\b(?:dein\w*|dir|du|erika|system|gerät\w*)\b", re.IGNORECASE)
_STATE = re.compile(r"\b(?:status|lage|zustand)\b", re.IGNORECASE)


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if _STATE.search(text) and not _OWN.search(text) and import_module("app.skills.009_robot_followup").open_notices(ctx.person_name):
        return None, None       # „Wie ist der Status?“ nach einer Meldung meint die Meldung
    return ctx.core._try_answer_runtime_question(ctx.captured), None


SKILL = Skill(name="runtime_question", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
