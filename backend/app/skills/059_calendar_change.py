"""Termine per Sprache verschieben, löschen und mit Vorlauf versehen (modules/calendar/change.py).

Früher versprach das Sprachmodell es nur („Sobald du mir die Uhrzeit nennst, kümmere ich mich darum“)."""
from __future__ import annotations

from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.calendar import change, talk
    try:
        return change.handle(ctx.message, ctx.person_name) or talk.handle(ctx.message, ctx.person_name), None
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="skills.calendar_change", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="calendar_change", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
