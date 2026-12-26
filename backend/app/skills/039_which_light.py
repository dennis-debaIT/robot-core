"""„Mach das Licht aus“ ohne Raum.

Das Sprachmodell schaltete dann mal eine Lampe, mal alle im Haus. Jetzt: Brennen höchstens zwei,
sind diese gemeint; sonst fragt Erika nach dem Raum und versteht „im Flur“ oder „alle“."""
from __future__ import annotations

import re
import threading
import time

from app.services import light_memory
from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_CMD = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest|würdest)\s+du\s+)?(?:(?:mach|schalt|knips|dreh)\w*\s+)?(?:(?:bitte|mal|doch|jetzt|wieder)\s+)*(?:das\s+)?licht\s+"
                  r"(?:(?:bitte|mal|doch|jetzt|wieder)\s+)*(?P<act>aus|an|ein)(?:schalten|machen|knipsen)?(?:\s+bitte)?\W*$", _I)
_ALL = re.compile(r"^\W*(?:(?:ja|na)\W+)?(?:bitte\s+)?(?:alle\w*|überall|im\s+ganzen\s+haus)(?:\s+(?:lichter|lampen|bitte|aus|an))*\W*$", _I)
# „Es ist so dunkel hier“: Gemma schaltete daraufhin alle Lichter im Haus ein
_DARK = re.compile(r"^\W*(?:(?:puh|oh|man|mensch|boah|erika|bei\s+uns)\W+)*(?:(?:hier|es)\s+(?:ist|wird)(?:\s+es)?|(?:ist|wird)\s+(?:es\s+)?hier|(?:im|in\s+der|in\s+dem)\s+(?P<r1>[\wäöüß-]+)\s+ist\s+es)\s+"
                   r"(?:(?:hier|aber|so|ganz|viel|zu|echt|ziemlich|sehr|mir|mal|wieder|schon|doch)\s+)*(?:dunkel|duster|finster)(?:\s+(?:hier|im\s+(?P<r2>[\wäöüß-]+)|in\s+der\s+(?P<r3>[\wäöüß-]+)))?\W*$"
                   r"|^\W*ich\s+(?:seh|sehe|kann)\s+(?:hier\s+)?(?:gar\s+)?nichts(?:\s+(?:sehen|mehr))?\W*$", _I)
_WHY = re.compile(r"^\W*(?:erika\W+)?(?:warum|wieso)\s+kannst\s+du\b.*\blicht\w*\b.*\bnicht\b.*\b(?:an|ein)(?:machen|schalten)\W*$", _I)
# nach „Eingeschaltet: Flur, Küche.“
_THOSE_OFF = re.compile(r"^\W*(?:(?:ok|okay|gut|ja|dann|bitte)\W+)*(?:mach|schalt)\w*\s+(?:(?:die|das|es|sie|alle\w*|bitte|mal|doch|wieder)\s+)+aus(?:\s+bitte)?\W*$", _I)
# „Mach das Licht heller“: Groq stellte fünf Lampen auf 100 Prozent, darunter ausgeschaltete
_STEP = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:(?:mach|stell|dreh|dimm)\w*\s+)?(?:(?:bitte|mal|doch|jetzt)\s+)*(?:das\s+)?licht\s+(?:(?:bitte|mal|etwas|ein\s+bisschen|bisschen|viel)\s+)*(?P<x>heller|dunkler)(?:\s+(?:machen|stellen|drehen|bitte))*\W*$", _I)
TTL_S = 90
_open: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()


def _lit(lights: list[dict]) -> tuple[list[dict], list[dict]]:
    """(brennende Räume, einzelne Lampen außerhalb). Ohne Räume zählen die Lampen selbst."""
    on = [x for x in lights if str(x.get("state")).lower() == "on"]
    groups = [x for x in on if x.get("is_group")]
    members = {str(m) for g in groups for m in (g.get("members") or [])}
    names = [str(g["name"]).strip().lower() for g in groups]
    rest = [x for x in on if not x.get("is_group") and x["entity_id"] not in members
            and not any(str(x["name"]).strip().lower().startswith(n) for n in names)]
    return (groups, rest) if any(x.get("is_group") for x in lights) else (rest, [])


def _handle(ctx: SkillContext):
    from app.search.providers.homeassistant import HomeAssistantProvider
    text, who = ctx.message or "", (ctx.person_name or "").lower()
    with _lock:
        at, act = _open.pop(who, (0.0, ""))
    if act and time.monotonic() - at < TTL_S and len(text.split()) <= 5 and "?" not in text:
        if _ALL.match(text):
            return HomeAssistantProvider().execute_light_command(f"alle Lichter {act}"), None
        if not re.search(r"\b(?:nein|nee|nicht|egal|vergiss)\b", text, _I):
            from app.modules.floors import service as F
            ha = HomeAssistantProvider()
            lights = ha.get_lights()
            if ha._find_lights(text.lower(), lights) or F.pick(text, names=[x["name"] for x in lights]):
                return ha.execute_light_command(f"Licht {re.sub(r'[.!,]', '', text)} {act}"), None
    if _WHY.search(text) and HomeAssistantProvider().get_lights():
        with _lock:
            _open[who] = (time.monotonic(), "an")
        return "Doch, das kann ich. In welchem Raum soll ich das Licht einschalten?", None
    if (dark := _DARK.match(text)) and "?" not in text:
        ha = HomeAssistantProvider()
        lights = ha.get_lights()
        room = dark["r1"] or dark["r2"] or dark["r3"] or ""
        if room and ha._find_lights(room.lower(), lights):
            return ha.execute_light_command(f"Licht {room} an"), None
        if lights and room.lower() not in ("garten", "wald", "winter", "keller"):
            with _lock:
                _open[who] = (time.monotonic(), "an")
            return "In welchem Raum soll ich das Licht einschalten?", None
        return (None if lights else "Licht kann ich hier leider nicht einschalten, bei mir ist keins eingerichtet."), None
    if _THOSE_OFF.match(text):
        from importlib import import_module
        if re.match(r"Eingeschaltet\b", import_module("app.skills.004_never_mind").last_reply(ctx.person_name)):
            ha = HomeAssistantProvider()
            lit = _lit(ha.get_lights())[0]
            light_memory.remember(lit, lit)
            for x in lit:
                ha.call_service(x["entity_id"].split(".")[0], "turn_off", {"entity_id": x["entity_id"]})
            return (f"Licht {' und '.join(str(x['name']).strip() for x in lit)} aus." if lit else "Es brennt gerade nirgends Licht."), None
    if step := _STEP.match(text):
        ha = HomeAssistantProvider()
        lights = ha.get_lights()
        if not lights:
            return None, None
        want, lit = f"{step['x'].lower()} an", _lit(lights)[0]
        if lit and len(lit) <= 2:
            said = [ha.execute_light_command(f"Licht {str(x['name']).strip()} {want}") for x in lit]
            return " ".join(x for x in said if x) or None, None
        with _lock:
            _open[who] = (time.monotonic(), want if lit else "an")
        if not lit:
            return "Gerade brennt kein Licht. In welchem Raum soll ich es einschalten?", None
        return f"In welchem Raum? Gerade brennt es hier: {', '.join(str(x['name']).strip() for x in lit[:5])}. Oder alle?", None
    m = _CMD.match(text)
    if not m:
        return None, None
    ha = HomeAssistantProvider()
    lights = ha.get_lights()
    if not lights:
        return None, None
    act = "aus" if m["act"].lower() == "aus" else "an"
    ask = "In welchem Raum soll ich das Licht einschalten?"
    if act == "aus":
        lit, single = _lit(lights)
        if not lit:         # etwa das Licht im 3D-Drucker: nennen, aber nicht ungefragt ausschalten
            left = ", ".join(str(x["name"]).strip() for x in single[:3])
            return f"In den Räumen ist alles aus. An ist nur noch: {left}." if left else "Es brennt gerade nirgends Licht.", None
        if len(lit) <= 2:
            light_memory.remember(lit, lit)
            for x in lit:
                ha.call_service(x["entity_id"].split(".")[0], "turn_off", {"entity_id": x["entity_id"]})
            return f"Licht {' und '.join(str(x['name']).strip() for x in lit)} aus.", None
        names = [str(x["name"]).strip() for x in lit]
        ask = f"Welches denn? Gerade brennt es hier: {', '.join(names[:5])}{' und noch mehr' if len(names) > 5 else ''}. Oder alle?"
    with _lock:
        _open[who] = (time.monotonic(), act)
    return ask, None


SKILL = Skill(name="which_light", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
