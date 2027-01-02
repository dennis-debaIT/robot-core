"""Dokumentenmappe: „Was steht im Mietvertrag zur Kündigung?“, „Welche Verträge kann ich bald kündigen?“, „Vergleich die beiden Fassungen“ (modules/plus/documents.py).

Wie bei ``photo_ask`` sagt der eigene ``reason`` dem Kern, dass Frage und Antwort nicht ins Gesprächsgedächtnis gehören."""
from __future__ import annotations

from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    try:
        from app.modules.plus import documents
        return documents.talk(ctx.message or "", ctx.person_name), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        from app.audit.service import AuditService
        AuditService().log_warn(source="documents", message=f"{type(exc).__name__}: {str(exc)[:120]}")
        return None, None


SKILL = Skill(name="documents", reason="document_answer", can_handle=lambda ctx: True, handle=_handle)
