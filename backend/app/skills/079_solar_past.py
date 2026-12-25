"""„Was hat die Solaranlage im November gebracht?“, „Wie viel Strom haben wir letzte Woche verbraucht?“"""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.pv import past
    try:
        return past.answer(ctx.message), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet das Sprachmodell mit seinem Werkzeug
        from app.audit.service import AuditService
        AuditService().log_warn(source="pv_past", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="solar_past", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
