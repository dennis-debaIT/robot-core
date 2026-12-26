"""„Reicht mein Abschlag?“, „Wie hoch ist unsere Grundlast?“, „Was wird der Strom diesen Monat kosten?“ (Erika Plus)."""
from app.skills.base import Skill, SkillContext


def _handle(ctx: SkillContext):
    from app.modules.plus import power_check
    try:
        hit = power_check.handle(ctx.message)
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="power_check", message=f"{type(exc).__name__}: {exc}")
        return None, None
    if not hit:
        return None, None
    if hit[1]:
        open_view()
    return hit[0], None


def open_view() -> None:
    """Öffnet die Auswertung am Display."""
    import json
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, "display_intent", json.dumps({"mode": "power_check", "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat()}))


SKILL = Skill(name="power_check", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
