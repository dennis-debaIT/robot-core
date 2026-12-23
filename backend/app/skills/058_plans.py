"""„Was machen wir an Weihnachten?“, „Wann sind wir zurück?“ — aus Kalender und gemerkten Reisen."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.services import household_plans as plans
    kind = plans.asks_about_plans(ctx.captured)
    if not kind:
        return None, None
    if kind == "what":
        from app.search.providers.homeassistant import HomeAssistantProvider
        today = plans._today()
        when = plans.period(ctx.captured, today)
        if when is None:
            return None, None
        # „Was steht morgen an?“ beantwortet die Kalendervorlage (mit Karte) — außer sie kennt den
        # Zeitraum nicht („an Weihnachten“) oder eine Reise fällt hinein
        first, last, _label, special = when
        trip = any(t["start"] <= last.isoformat() and plans._last_day(t) >= first
                   for t in plans.visible_trips(ctx.person_name, today))
        if not special and not trip and HomeAssistantProvider().can_handle(ctx.captured):
            return None, None
    return plans.answer(ctx.person_name, ctx.captured), None


SKILL = Skill(name="plans", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
