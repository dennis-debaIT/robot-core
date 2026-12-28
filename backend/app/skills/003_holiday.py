"""„Urlaubsmodus bis Sonntag“, „Pass auf das Haus auf“, „Wir sind wieder da“ (Erika Plus)."""
from __future__ import annotations

from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    try:
        from app.modules.plus import holiday
        return holiday.handle(ctx.message or "", ctx.person_name), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        from app.audit.service import AuditService
        AuditService().log_warn(source="plus.holiday", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="holiday", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
