"""Fragen zu einem Foto oder einer Datei aus dem Gespräch („Wie lange ist die Kündigungsfrist?“), modules/plus/photo_talk.py.

Der eigene ``reason`` sagt dem Kern, dass Frage und Antwort nicht ins Gesprächsgedächtnis gehören: Sonst ginge der Inhalt mit der nächsten
Frage an ein fremdes Sprachmodell."""
from __future__ import annotations

from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    try:
        from app.modules.plus import long_read, photo_talk
        long_read.talked()
        return photo_talk.question(ctx.message or "", ctx.person_name), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        from app.audit.service import AuditService
        AuditService().log_warn(source="photo_talk", message=f"Frage zur Datei: {type(exc).__name__}: {str(exc)[:120]}")
        return None, None


SKILL = Skill(name="photo_ask", reason="document_answer", can_handle=lambda ctx: True, handle=_handle)
