"""Antworten auf Erikas Vorschlag zu einem Foto (modules/plus/photo_talk.py). Ohne offenen Vorschlag tut es nichts."""
from __future__ import annotations

from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    try:
        from app.modules.plus import photo_talk
        return photo_talk.handle(ctx.message or "", ctx.person_name), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        from app.audit.service import AuditService
        AuditService().log_warn(source="photo_talk", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="photo_offer", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
