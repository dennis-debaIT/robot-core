"""„Gib mir das Morgenbriefing“, „Tagesüberblick bitte“, „Wie sieht mein Tag morgen aus?“

Das Sprachmodell erfand darauf einen Zahnarzttermin und ein Treffen (26.12.2026). Der Überblick kommt jetzt immer aus den Daten."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ASK = re.compile(r"\b(?:(?:morgen|tages|abend)?-?briefing|(?:tages|morgen)(?:überblick|übersicht|vorschau|bericht|programm)|lagebericht)\b"
                  r"|\b(?:überblick|übersicht)\s+(?:über|für|zu)\s+(?:(?:den|meinen|unseren|heutigen|morgigen)\s+)*(?:tag|heute|morgen)\b"
                  r"|\bwie\s+sieht\s+(?:(?:mein|unser|der)\s+)?(?:(?:heutige|morgige)\s+)?tag\s+(?:heute\s+|morgen\s+)?aus\b|\bwas\s+(?:muss|sollte)\s+ich\s+(?:über\s+|für\s+)?(?:heute|morgen)\s+wissen\b"
                  r"|\bbereite?\s+mich\s+(?:bitte\s+)?auf\s+(?:heute|morgen|den\s+(?:morgigen\s+)?tag)\s+vor\b|\berzähl\w*\s+(?:mir\s+)?(?:von|über|was\s+über)\s+(?:mein\w*|unser\w*)\s+tag\b"
                  r"|\bwas\s+erwartet\s+(?:mich|uns)\s+(?:heute|morgen)\b|\bist\s+(?:heute|morgen)\s+ein\s+(?:voller|stressiger|ruhiger|entspannter|freier)\s+tag\b|\bmuss\s+ich\s+(?:morgen\s+)?(?:früh|zeitig)\s+raus\b", _I)
_NOT = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:schalt|stell)\w*\b|\b(?:wann|nicht|kein\w*|ein\s*schalt\w*|aus\s*schalt\w*|abschalt\w*|deaktivier\w*|aktivier\w*|einstell\w*|was\s+ist\s+(?:ein|das)|gestern|woche|erinner\w*|jeden|täglich|um\s+\d+)\b", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text.split()) > 14 or not _ASK.search(text) or _NOT.search(text):
        return None, None
    from app.services import summary_service
    from app.services.situation_service import now_local
    now, name = now_local(), (ctx.person_name or "").strip()
    # Abends ist der Tag gelaufen, dann zählt morgen
    ahead = bool(re.search(r"\b(?:morgen|morgigen?)\b", text, _I)) or now.hour >= 18 and not re.search(r"\bheut\w*\b", text, _I)
    facts = summary_service.tomorrow_facts() if ahead else summary_service.collect(name, summary_service._BRIEFING_TYPES)
    hello = "Guten Morgen" if now.hour < 11 else "Guten Tag" if now.hour < 18 else "Guten Abend"
    hello += f" {name}." if name else "."
    return f"{hello} " + (" ".join(facts) if facts else f"Für {'morgen' if ahead else 'heute'} habe ich keine Angaben zu Wetter oder Terminen."), None


SKILL = Skill(name="day_briefing", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
