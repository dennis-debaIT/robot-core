"""Timer setzen/auflisten/umbenennen/abbrechen/quittieren."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext


# „Wie lange läuft der noch?“, „wie lange noch?“ gleich nach dem Stellen: das Modell schätzte „etwa 8 Minuten“
_BARE = re.compile(r"^\W*(?:und\s+)?wie\s+lange\s+(?:(?:läuft|geht|dauert|braucht)\s+(?:der|er|das|es|die|sie)\s+)?(?:denn\s+)?noch\W*$|^\W*(?:und\s+)?wie\s*viel\s+(?:zeit|minuten)\s+(?:ist|bleibt|bleiben|habe?\s+ich|sind)\s+(?:(?:es|denn|da|jetzt)\s+)*(?:noch|übrig)(?:\s+übrig)?\W*$", re.IGNORECASE)


_LONGER = re.compile(r"^\W*(?:(?:und|bitte|gib\s+(?:ihm|mir)|mach|stell)\s+)*(?:noch\s+(?:mal\s+)?)?(?P<d>.{2,30}?\b(?:sekunden?|minuten?|stunden?|min))\s+(?:länger|dazu|mehr|drauf|obendrauf|extra)\W*$", re.IGNORECASE)
_TWO = re.compile(r"\s*(?:,|\bund\b)\s*(?=(?:(?:noch\s+)?einen?\s+)?\w*-?timer\b|(?:noch\s+)?einen?\s+(?:weiteren?\s+|zweiten\s+)?(?:für|auf|von|über)\b)", re.IGNORECASE)
_PAUSE = re.compile(r"\b(?:halt\w*\b.*\btimer\b.*\ban|pausier\w*\b.*\btimer|timer\b.*\b(?:pausieren|anhalten|pause))\b", re.IGNORECASE)


def longer(duration: str) -> str | None:
    """„noch fünf Minuten länger“ verlängert den zuletzt gestellten Timer, statt einen zweiten zu stellen."""
    from app.api.routers.timer import cancel_timer_by_id, set_timer
    from app.services import time_parse_de as T
    old, more = import_module("app.skills.004_never_mind")._newest_timer(), T.parse_duration_seconds(duration)
    if not old or not more:
        return None
    seconds, label = int(old["remaining_seconds"]) + more, str(old.get("label") or "Timer")
    if not 0 < seconds <= 86400 or not set_timer({"duration_seconds": seconds, "label": label}).get("ok"):
        return None
    cancel_timer_by_id(old["id"])
    return f"Okay, noch {T.format_duration_de(seconds)}."


def _handle(ctx: SkillContext):
    text = ctx.captured
    if (m := _LONGER.match(text or "")) and re.search(r"timer|wecker|\bnoch\b", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        if said := longer(m["d"]):
            return said, None
    if _PAUSE.search(text or ""):
        return "Anhalten kann ich einen Timer nicht, nur stoppen oder verlängern.", None
    # „und noch einen auf 5“
    if (m := re.match(r"^\W*(?:und\s+)?(?:stell\w*\s+)?noch\s+einen?\s+(?:timer\s+)?(?:auf|für|von|über)\s+(?P<d>[\wäöüß]+)(?P<u>\s+(?:sekunden?|minuten?|stunden?|min))?\W*$", text or "", re.IGNORECASE)) \
            and re.search(r"timer|minute|stunde", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        return ctx.core._try_timer_command(f"Stell einen Timer auf {m['d']}{m['u'] or ' Minuten'}"), None
    parts = _TWO.split(text or "")
    if 2 <= len(parts) <= 4 and all(ctx.core._parse_duration_seconds(p.lower()) for p in parts):
        said = [ctx.core._try_timer_command(p if re.search(r"timer", p, re.IGNORECASE) else f"Timer {p}") for p in parts]
        return " ".join(re.sub(r"\s*Ich melde mich.*$", "", s) for s in said if s) or None, None
    if _BARE.match(text or "") and re.search(r"\btimer\b|^Okay, noch \d", import_module("app.skills.004_never_mind").last_reply(ctx.person_name), re.IGNORECASE):
        text = "Timer Status"
    return ctx.core._try_timer_command(text), None


SKILL = Skill(name="timer", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
