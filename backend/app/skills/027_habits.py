"""„Übernimm das“, „Welche Gewohnheiten hast du bemerkt?“ (Erika Plus) und die Frage, ob Erika Briefe lesen kann."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_PHOTO = re.compile(r"^\W*(?:erika\W+)?(?:kannst|könntest)\s+du\s+(?:mir\s+)?(?:auch\s+)?(?:(?:ein|einen|den|diesen|das|dieses|meine|eine|die|diese|fotos?\s+von|briefe?|fotos?|zettel|rechnung(?:en)?|einladung(?:en)?|mal|und|oder|von)\s*)+(?:lesen|vorlesen|auswerten|eintragen|erkennen)\W*$"
                    r"|^\W*(?:erika\W+)?lies\s+(?:mir\s+)?(?:bitte\s+)?(?:mal\s+)?(?:den|diesen|die|diese)\s+(?:brief|zettel|rechnung|einladung)(?:\s+vor)?\W*$", re.IGNORECASE)


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    try:
        if _PHOTO.match(text):
            from app.modules.plus import photo_note
            return photo_note.available() or "Ja. Tippe in der App im Gespräch auf das Symbol links neben dem Textfeld und schick mir ein Foto oder ein PDF davon. Ich sage dir, was ich gelesen habe, und schlage dir vor, was ich eintragen würde.", None
        from app.modules.plus import habits
        return habits.handle(text, ctx.person_name, import_module("app.skills.004_never_mind").last_reply(ctx.person_name)), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        from app.audit.service import AuditService
        AuditService().log_warn(source="plus.habits", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="habits", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
