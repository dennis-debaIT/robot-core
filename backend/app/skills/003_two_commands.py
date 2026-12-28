"""„Mach das Radio an und das Licht im Flur aus“ — zwei verschiedene Befehle in einem Satz.

Einzeln versteht Erika beide; zusammen suchte sie einen Sender „radio an und das licht“."""
from __future__ import annotations

import re
from dataclasses import replace
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_JOIN = re.compile(r"\s*(?:,\s*)?\b(?:und|sowie)\b\s*(?:(?:dann|danach|bitte|auch|noch)\s+)*", _I)
_LIGHT = re.compile(r"\b(?:licht\w*|lampe\w*)\b(?=.*\b(?:an|aus|ein|heller|dunkler|\d+\s*(?:%|prozent))\b)|\b(?:an|aus)\b.*\b(?:licht\w*|lampe\w*)\b", _I)
# Uhrzeit, Bedingung oder Verneinung gilt für den ganzen Satz → nicht zerlegen
_WHOLE = re.compile(r"\?\s*$|\b(?:wenn|sobald|falls|nachdem|nicht|kein\w*|erinner\w*|bescheid|sag|sage|schreib\w*|notier\w*|merk\w*)\b|\bum\s+(?:halb\s+|viertel\s+)?\w+(?:\s+uhr|:\d\d)|\bin\s+\w+\s+(?:minuten?|stunden?)\b", _I)


def kind(part: str, core) -> str | None:
    from app.brain import command_tool, tool_select
    from app.services import robot_speech
    if _LIGHT.search(part):
        return "licht"
    if re.search(r"\b(?:radio|musik)\b", part, _I) and (p := import_module("app.skills.035_radio").parse(part)) and p[0] in ("play", "stop"):
        return "radio"
    if tool_select._BUY.search(part) and not tool_select._NOT_BUY.search(part):
        return "einkauf"
    if re.search(r"\btimer\b", part, _I) and core._parse_duration_seconds(part.lower()):
        return "timer"
    if robot_speech.wants_cleaning(part):
        rooms = [r.lower() for _, rs in command_tool._house()[0] for r in rs]
        if any(core._room_in_text(r, part.lower()) for r in rooms) and robot_speech.intent(part, rooms, [], False) == "start":
            return "roboter"
    return None


def split(text: str, core) -> tuple[str, str] | None:
    if _WHOLE.search(text or "") or len(text) > 200:
        return None
    for m in _JOIN.finditer(text):
        a, b = text[:m.start()].strip(" ,"), text[m.end():].strip()
        if a and b and (ka := kind(a, core)) and (kb := kind(b, core)) and ka != kb:
            return a, b
    return None


_TALK = re.compile(r"^(?:erzähl|erklär|sag|nenn|lies|sing|wie|was|wer|wo|wann|warum|welch|gib\s+mir|kennst|weißt)\w*\b", _I)


def then_talk(text: str, core) -> tuple[str, str] | None:
    """„Mach das Licht aus und erzähl mir was über Sterne“ → Befehl und Gesprächsteil."""
    if len(text or "") > 200:
        return None
    for m in _JOIN.finditer(text or ""):
        a, b = text[:m.start()].strip(" ,"), text[m.end():].strip()
        if _TALK.match(b) and len(b.split()) >= 3 and not _WHOLE.search(a) and not re.search(r"\bbescheid\b", b, _I) and kind(a, core):
            return a, b
    return None


# „Setz Milch auf die Liste und erinnere mich um 18 Uhr ans Einkaufen“: Die Milch ging verloren
_LIST_AND_REMIND = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:setz|schreib|pack|tu|nimm|mach)\w*\s+(?:(?:bitte|mal|noch|uns|mir)\s+)*(?P<x>[^.?!]{2,80}?)\s+(?:mit\s+)?auf\s+(?:die|den)\s+(?:einkaufs)?(?:liste|zettel)\s*(?:,\s*)?und\s+(?P<r>erinner\w*\s+(?:mich|uns)\b.+)$", _I)
_FILLER = re.compile(r"^(?:die|der|das|den|ein\w*|noch|bitte|auch)\s+", _I)


def list_and_remind(ctx: SkillContext) -> str | None:
    m = _LIST_AND_REMIND.match(" ".join((ctx.message or "").split()))
    if not m or re.search(r"\b(?:nicht|kein\w*|das|alles|zutaten)\b", m["x"], _I) or re.search(r"\b(?:daran|dran)\b", m["r"], _I):
        return None
    items = [_FILLER.sub("", p.strip()) for p in re.split(r",\s*|\s+und\s+", m["x"]) if p.strip()]
    import json
    from app.brain import tools
    done = tools.execute({"function": {"name": "einkaufsliste_hinzufuegen", "arguments": json.dumps({"artikel": items}, ensure_ascii=False)}}, tools.ToolContext(person_name=ctx.person_name, core=ctx.core, user_message=ctx.message))
    if not done.startswith("OK"):
        return None
    said = ctx.core._dispatch_skills(replace(ctx, message=m["r"], captured=m["r"]))[0]
    return f"{done.partition(':')[2].strip()[:1].upper()}{done.partition(':')[2].strip()[1:]} " + (said or "An die Erinnerung denke ich, wenn du mir noch die Uhrzeit sagst.")


_ASKS = re.compile(r"^(?:erika\W+)?(?:wann|wie|was|wer|wo|welche\w*|ist|sind|hat|habe|haben|muss|müssen|brauche|brauchen|regnet|kommt|gibt|steht)\b", _I)
_WHEN = re.compile(r"\b(?:heute|(?:über)?morgen|gestern|(?:am\s+)?(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|wochenende)|(?:diese|nächste)\s+woche)\b", _I)


def two_questions(ctx: SkillContext) -> str | None:
    """„Was steht morgen an und wie wird das Wetter?“ beantwortete nur eine Hälfte. Kommt für eine Hälfte keine feste
    Antwort, bleibt der Satz ganz."""
    text = " ".join((ctx.message or "").split())
    if len(text) > 160 or not _ASKS.match(text) or re.search(r"\b(?:wenn|sobald|falls|dass|ob)\b", text, _I):
        return None
    for m in _JOIN.finditer(text):
        a, b = text[:m.start()].strip(" ,"), text[m.end():].strip(" ?!.")
        if len(a.split()) < 3 or len(b.split()) < 2 or not _ASKS.match(b) or re.search(r"\b(?:er|sie|das|dort|da|davon|dafür)\W*$", b, _I) or re.match(r"\w+\s+\w+\s+(?:er|sie|dort|da)\b", b, _I):
            continue
        if (day := _WHEN.search(a)) and not _WHEN.search(b):
            b = f"{b} {day[0]}"                  # „… und wie wird das Wetter?“ meint denselben Tag
        out = []
        for part in (f"{a}?", f"{b[:1].upper()}{b[1:]}?"):
            said = ctx.core._dispatch_skills(replace(ctx, message=part, captured=part))[0] or ctx.core._try_template_search(part, ctx.person_name)[0]
            if not said:
                return None
            out.append(said.strip())
        return out[0] if out[0] == out[1] else " ".join(out)
    return None


def _handle(ctx: SkillContext):
    if both := list_and_remind(ctx) or two_questions(ctx):
        return both, None
    parts = split(ctx.message, ctx.core)
    if not parts:
        return None, None
    replies = [ctx.core._dispatch_skills(replace(ctx, message=p, captured=p))[0] for p in parts]
    if not any(replies):
        return None, None
    return " ".join(r or f"„{p}“ habe ich nicht verstanden." for r, p in zip(replies, parts)), None


SKILL = Skill(name="two_commands", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
