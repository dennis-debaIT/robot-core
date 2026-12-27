"""„Ich muss morgen früh raus“ → Erika bietet an, zu wecken, und stellt den Wecker auch wirklich."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_EARLY = re.compile(r"\b(?:ich|wir)\s+(?:muss|müssen|soll|sollte)\b.*\b(?:raus|aufstehen|hoch)\b\W*$|\bmorgen\b.*\b(?:früh|um\s+\w+)\b.*\b(?:muss|müssen)\s+(?:ich|wir)\b.*\b(?:raus|aufstehen|hoch)\b\W*$", _I)
_TOMORROW = re.compile(r"\bmorgen\b|\bfrüh\b", _I)
ASK = "Um wie viel Uhr soll ich dich wecken?"
_OFFER = re.compile(r"^Soll ich dich morgen um (\d\d:\d\d) Uhr wecken\?$")


_ALARM = re.compile(r"^\W*(?:erika\W+)?(?:wann\s+(?:muss|müssen|soll)\s+(?:ich|wir)\s+(?:morgen\s+)?aufstehen|wann\s+(?:klingelt|geht)\s+(?:morgen\s+)?(?:der|mein)\s+wecker(?:\s+(?:morgen|los))*|welche[r]?\s+wecker\s+(?:ist|sind)\s+(?:gerade\s+)?(?:gestellt|an|aktiv)|(?:auf\s+)?(?:wann|wie\s+viel\s+uhr)\s+(?:ist|steht)\s+(?:der|mein)\s+wecker(?:\s+gestellt)?|(?:ist|hab\w*\s+ich)\s+(?:(?:morgen|schon|noch|ein|einen|der|mein)\s+)*wecker\s+(?:gestellt|an|aktiv))\W*$", _I)


def alarms() -> str:
    from app.api.routers.timer import get_timer_status
    from app.services.time_parse_de import describe_when, now_local
    from datetime import timedelta
    rows = [t for t in get_timer_status().get("timers") or [] if not t.get("finished") and "wecker" in str(t.get("label") or "").lower()]
    if not rows:
        return "Es ist kein Wecker gestellt."
    return "Der Wecker klingelt " + " und ".join(describe_when(now_local() + timedelta(seconds=int(t["remaining_seconds"]) + 30)) for t in rows) + "."


def _handle(ctx: SkillContext):
    if _ALARM.match(ctx.message or ""):
        return alarms(), None
    from app.services import robot_speech, time_parse_de
    text = ctx.message or ""
    if m := re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:vergiss\s+nicht|denk\s+(?:bitte\s+)?daran)\W+(?:mich|uns)\s+(.+?)\s+zu\s+wecken\W*$", text, _I):
        return ctx.core._try_timer_command(f"Weck mich {m[1]}"), None
    if _EARLY.search(text) and _TOMORROW.search(text) and not re.search(r"\b(?:nicht|kein\w*|müll|hund)\b|\?", text, _I):
        when = time_parse_de.parse_when(text if re.search(r"\bmorgen\b", text, _I) else f"morgen {text}")
        if when.at is not None and when.has_time and not when.unsupported:
            return f"Soll ich dich morgen um {when.at:%H:%M} Uhr wecken?", None
        return ASK, None
    if re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:(?:stell|mach|setz)\w*\s+)?(?:(?:mir|uns|bitte|mal)\s+)*(?:einen\s+|den\s+)?wecker(?:\s+(?:für|auf))?(?:\s+(?:morgen|früh))*(?:\s+stellen)?\W*$|^\W*(?:erika\W+)?weck\w*\s+mich(?:\s+(?:bitte|morgen|früh))*\W*$", text, _I):
        return ASK, None                     # das Modell fragte selbst nach und versprach dann einen Wecker, den es nicht gab
    if len(text.split()) > 6:
        return None, None
    said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip()
    if said == ASK and re.search(r"\d|halb|viertel|\b(?:ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf)\b", text, _I):
        clock = text if re.search(r"\bum\b", text, _I) else f"um {text}"
        return ctx.core._set_alarm_at_clock(f"morgen früh {clock}"), None
    if (m := _OFFER.match(said)) and robot_speech.is_yes(text):
        return ctx.core._set_alarm_at_clock(f"morgen um {m.group(1)} Uhr"), None
    return None, None


SKILL = Skill(name="wake_up", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
