"""Folgesätze zum Licht: „etwas dunkler“, „wieder aus“, „und im Esszimmer auch“, „jetzt blau“.

Das Sprachmodell sagte darauf „die Helligkeit kann ich nicht regeln“ oder fragte nach."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_SAID = re.compile(r"^Licht (?P<n>.+?) (?P<act>an|aus|auf \d+\s?%|(?:an|auf)\b.*|(?:etwas|viel) (?:heller|dunkler))\.$")
_COLOR = r"(?:rot|grün|blau|gelb|orange|lila|violett|pink|magenta|türkis|weiß|warmweiß|kaltweiß)"
_FILL = r"(?:(?:und|bitte|jetzt|dann|mal|doch|noch|es|das|licht|etwas|bisschen|ein|mach\w*|stell\w*|wieder|nun|viel|lieber|auch)\s+)*"
_STEP = re.compile(rf"^\W*{_FILL}(?P<x>heller|dunkler)(?:\s+bitte)?\W*$", _I)
_SWITCH = re.compile(rf"^\W*{_FILL}(?P<x>aus|an)(?:\s+bitte)?\W*$", _I)
_SET = re.compile(rf"^\W*{_FILL}(?:auf\s+)?(?P<x>\d{{1,3}}\s*(?:%|prozent)|{_COLOR})(?:\s+bitte)?\W*$", _I)
_ALSO = re.compile(r"^\W*(?:(?:und|auch|bitte|dann)\s+)+(?:auch\s+)?(?P<r>(?:im|in\s+der|in|das|die|den)\s+[\wäöüß -]{3,30}?)(?:\s+(?:auch|bitte|genauso))*\W*$", _I)
_COLOR_CMD = re.compile(rf"^\W*(?:(?:mach|stell|schalt|färb)\w*\s+)?(?:(?:bitte|mal|das)\s+)*licht\b(?P<r>.{{0,40}}?)\b(?:auf\s+)?(?P<c>{_COLOR})\W*$", _I)


def _color(where: str, color: str) -> str | None:
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha = HomeAssistantProvider()
    hits = ha._find_lights(where.lower(), ha.get_lights())
    if not hits:
        return None
    white = color.lower() in ("weiß", "warmweiß", "kaltweiß")
    if not any(x.get("supports_color") or white and x.get("supports_color_temp") for x in hits):
        return f"Das Licht {' und '.join(str(x['name']).strip() for x in hits)} kann {'nur eine Lichtfarbe' if white else 'keine Farben'}."
    return ha.execute_light_command(f"Licht {where} {color} an")


# „zu hell“ nach einem Lichtbefehl schaltete die Lampe aus
_TOO = re.compile(r"^\W*(?:(?:das|es|oh|ist|nein|puh|jetzt|mir)\W+)*(?:zu|viel\s+zu|etwas\s+zu)\s+(?P<x>hell|grell|dunkel)(?:\s+(?:jetzt|so))*\W*$", _I)


def _back(ctx: SkillContext, text: str) -> str | None:
    """„und nun bitte wieder auf die Einstellung wie es vorher war“"""
    from app.services import light_memory
    asks = light_memory.asks_before(text)
    if not asks and not light_memory.wants_back(text):
        return None
    about = re.search(r"\blicht\w*|\blampe\w*|\bhelligkeit\b", text, _I) or re.match(r"(?:Licht(?:er)? |Alle Lichter )", import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip())
    if not about:
        return None
    if asks:
        return light_memory.describe(text) or "Wie das Licht vorher war, weiß ich leider nicht mehr. Ich merke mir das nur für zwei Stunden."
    return light_memory.restore(text) or "Wie das Licht vorher war, weiß ich leider nicht mehr. Sag mir einfach, wie hell es sein soll."


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if said := _back(ctx, text):
        return said, None
    if m := _TOO.match(text):
        text = "heller" if m["x"].lower() == "dunkel" else "dunkler"
    if len(text.split()) > 9 or text.endswith("?"):
        return None, None
    from app.search.providers.homeassistant import HomeAssistantProvider
    if (m := _COLOR_CMD.match(text)) and not re.search(r"\b(?:ist|war|leuchtet|blinkt|nicht|wenn)\b", text, _I):
        return _color(m["r"], m["c"]), None
    step, switch, setting, also = _STEP.match(text), _SWITCH.match(text), _SET.match(text), _ALSO.match(text)
    if not (step or switch or setting or also):
        return None, None
    said = _SAID.match(import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip())
    if not said:
        return None, None
    name = said["n"]
    if also:
        ha = HomeAssistantProvider()
        if not ha._find_lights(also["r"].lower(), ha.get_lights()):
            return None, None
        act = said["act"] if re.fullmatch(r"an|aus|auf \d+\s?%", said["act"]) else "an"
        return ha.execute_light_command(f"Licht {also['r']} {act}"), None
    want = (step or switch or setting)["x"]
    if re.fullmatch(_COLOR, want, _I):
        return _color(name, want), None
    return HomeAssistantProvider().execute_light_command(f"Licht {name} {want}" + (" an" if step else "")), None


SKILL = Skill(name="light_followup", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
