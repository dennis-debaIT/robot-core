"""„Habe ich in den letzten 2 Stunden weniger Strom verbraucht als davor?“ — auch „und in den letzten 4?“ und „die Daten hast du aber“."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_BUT = re.compile(r"^\W*(?:erika\W+)?(?:(?:aber|doch|nein|natürlich)\W+)*(?:(?:die|diese)\s+(?:daten|werte|zahlen)\s+(?:hast|kennst|siehst)\s+du|du\s+hast\s+(?:die|diese|doch)\b.*\b(?:daten|werte|zahlen)|(?:schau|guck|sieh)\s+(?:(?:doch|bitte|noch|mal|nochmal|einmal)\s+)*nach)\b[^,]{0,25}$", _I)
_AND = re.compile(r"^\W*(?:und|oder)\b", _I)


def _before(ctx: SkillContext) -> str:
    """Die letzte Frage dieser Person aus den vergangenen zehn Minuten."""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 3", (ctx.person_name or "", since)).fetchall()
    return next((str(r["message"]) for r in rows if str(r["message"]).strip() != (ctx.message or "").strip()), "")


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    try:
        from app.modules.pv import hours
        from app.services import equipment
        from app.services.situation_service import now_local
        cfg, now = equipment.config(), now_local()
        if said := hours.answer(text, cfg, now):
            return said, None
        if len(text) > 70:
            return None, None
        if _BUT.search(text):
            return hours.answer(_before(ctx), cfg, now), None
        if _AND.match(text) and hours.window(text, now) and (last := _before(ctx)) and hours.window(last, now):
            kind = "Was hat der Strom gekostet" if hours._COST.search(last) else "Was hat die Solaranlage geliefert" if hours._SUN.search(last) else "Strom verbraucht" if hours._USE.search(last) else ""
            return (hours.answer(f"{kind} {text}", cfg, now) if kind else None), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="power_hours", message=f"{type(exc).__name__}: {exc}")
    return None, None


SKILL = Skill(name="power_hours", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
