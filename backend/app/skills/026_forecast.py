"""„Wann soll ich das Auto laden?“, „Wann soll ich tanken?“, „Wie wird die Solaranlage morgen?“ (Erika Plus)."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import forecast
    try:
        return forecast.handle(ctx.message), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="forecast", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="forecast", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
