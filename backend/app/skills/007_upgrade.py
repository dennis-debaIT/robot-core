"""Fragen nach Dingen, die zu Erika Plus gehören: ehrliche Absage statt halber Werte.

Steht vor allen Daten-Antworten, damit keine davon versehentlich antwortet. Was gesperrt ist: app/services/premium.py."""
from __future__ import annotations

from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.services import premium
    try:
        missing = premium.blocked(ctx.message)
    except Exception:  # noqa: BLE001 — die Datenquellen sind zusätzlich gesperrt
        return None, None
    return (premium.refusal(missing) if missing else None), None


SKILL = Skill(name="upgrade", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
