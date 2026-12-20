"""Fahrzeug-Befehle: Laden starten/stoppen, Klimaanlage ('lade das Auto')."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    return ctx.core._try_vehicle_command(ctx.captured, ctx.person_name), None


SKILL = Skill(name="vehicle_command", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
