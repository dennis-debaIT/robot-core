"""Gutenachtgeschichten ohne Sprachmodell (Erika Plus); mit Modell erzählt der Gesprächsweg."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import stories
    try:
        return stories.handle(ctx.message, ctx.person_name), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plus.stories", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="stories", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
