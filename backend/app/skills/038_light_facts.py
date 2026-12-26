"""„Seit wann ist das Licht im Flur an?“, „Wie hell ist es?“, „Wie lange brannte es heute?“

Die Fragen wurden als Befehl verstanden und schalteten das Licht ein."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_LIGHT = re.compile(r"\b(?:licht\w*|lampe\w*|beleuchtung)\b", _I)
_LONG = re.compile(r"\bwie\s+(?:lange|viele\s+stunden)\b.*\b(?:war|waren|brannte\w*|gebrannt|an\s*gewesen)\b", _I)
_SINCE = re.compile(r"\bseit\s+wann\b|\bwie\s+lange\s+(?:ist|sind|brennt|brennen|leuchtet)\b|\bwann\b.*\b(?:an|aus|ein)\s*(?:ge\w+)?\W*$", _I)
_WHO = re.compile(r"\bwer\s+(?:hat|war|macht\w*)\b.*\b(?:an|aus|ein)\s*(?:ge\w+)?\W*$", _I)
_BRIGHT = re.compile(r"\bwie\s+(?:hell|dunkel|stark)\b|\b(?:auf\s+)?wie\s*viele?\s*(?:prozent|%)|\bwelche[rnm]?\s+(?:stufe|helligkeit)\b", _I)
_COLOR = re.compile(r"\bwelche\s+(?:licht)?farbe\b", _I)
_COUNT = re.compile(r"\bwie\s*viele?\s+(?:lichter|lampen)\b.*\b(?:an|ein\w*|brennen|leuchten)\W*$", _I)
_NOT = re.compile(r"\b(?:wenn|sobald|erinner\w*|kostet|kosten|strom\w*|verbrauch\w*|morgen|soll\w*|kann\w*|geht|gehen)\b", _I)
TTL_S = 90
_open: dict[str, tuple[float, str]] = {}          # Person → Frage, zu der noch der Raum fehlt
_lock = threading.Lock()


def _handle(ctx: SkillContext):
    text, who_asks = " ".join((ctx.message or "").split()), (ctx.person_name or "").lower()
    with _lock:
        at, question = _open.pop(who_asks, (0.0, ""))
    if question and time.monotonic() - at < TTL_S and len(text.split()) <= 4 and not _LIGHT.search(text):
        # „Welches Licht meinst du?“ — „Flur“: Das Sprachmodell erfand daraufhin eine Dauer
        from app.search.providers.homeassistant import HomeAssistantProvider as P
        ha = P()
        if ha._find_lights(text.lower(), ha.get_lights()):
            place = text.strip(" .!?")
            text = _LIGHT.sub(lambda m: f"{m[0]} {place}", question, count=1)
    long, since, who, bright, color = (rx.search(text) for rx in (_LONG, _SINCE, _WHO, _BRIGHT, _COLOR))
    if not _LIGHT.search(text) or not (long or since or who or bright or color or _COUNT.search(text)) or _NOT.search(text) or len(text.split()) > 14:
        return None, None
    from app.brain.tools import local_tz
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha = HomeAssistantProvider()
    lights = ha.get_lights()
    hits = ha._find_lights(text.lower(), lights)
    if _COUNT.search(text):
        from app.modules.floors import service as F
        lit = import_module("app.skills.039_which_light")._lit(lights)[0]
        if not lights or hits or F.pick(text) is not None:
            return (ctx.core._light_state(text) if lights else None), None
        names = [" ".join(str(x["name"]).split()) for x in lit]
        return ("Gerade ist kein Licht an." if not lit else f"Gerade ist nur {names[0]} an." if len(lit) == 1 else f"Gerade sind {len(lit)} Lichter an: {', '.join(names[:8])}."), None
    if not hits:
        hits = import_module("app.skills.039_which_light")._lit(lights)[0]
        if not lights or re.search(r"\b(?:im|in|bei)\b", text, _I):
            return ctx.core._light_elsewhere(text), None
        if len(hits) != 1:
            with _lock:
                _open[who_asks] = (time.monotonic(), text)
            return "Welches Licht meinst du? Sag mir bitte den Raum dazu.", None
    x = hits[0]
    name, on = " ".join(str(x["name"]).split()), str(x.get("state")).lower() == "on"
    if str(x.get("state")).lower() in ("unavailable", "unknown"):
        return f"Das Licht {name} ist gerade nicht erreichbar.", None
    if bright:
        if not on:
            return f"Das Licht {name} ist aus.", None
        return (f"Das Licht {name} steht auf {x['brightness_pct'] or 1} Prozent." if x.get("supports_brightness") else f"Das Licht {name} ist an, dimmen lässt es sich nicht."), None
    if color:
        if not on:
            return f"Das Licht {name} ist aus.", None
        if not (x.get("supports_color") or x.get("supports_color_temp")):
            return f"Das Licht {name} hat nur eine Lichtfarbe.", None
        k, rgb = x.get("color_temp_kelvin"), x.get("rgb_color")
        if x.get("color_mode") == "color_temp" and k:
            return f"Das Licht {name} leuchtet {'warmweiß' if k < 3300 else 'neutralweiß' if k < 5300 else 'kaltweiß'}.", None
        if not rgb:
            return f"Welche Farbe das Licht {name} hat, meldet es mir nicht.", None
        near = min(((sum((a - b) ** 2 for a, b in zip(v, rgb)), n) for n, v in ha._COLOR_MAP.items() if isinstance(v, tuple)))[1]
        return f"Das Licht {name} leuchtet {near}.", None
    now = datetime.now(local_tz())
    if long:
        if re.search(r"\b(?:gestern|vorgestern|woche|monat|jahr)\b", text, _I):
            return "Wie lange ein Licht an war, kann ich dir nur für heute sagen.", None
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = ha.get_history(x["entity_id"], start, now, chunk_hours=24)
        seen = sorted((max(start, datetime.fromisoformat(str(r["last_changed"]).replace("Z", "+00:00")).astimezone(local_tz())), str(r.get("state")).lower())
                      for r in rows or [] if r.get("last_changed"))
        if not seen:
            return f"Wie lange das Licht {name} heute an war, ist nicht aufgezeichnet.", None
        total = sum((b - a).total_seconds() for (a, s), b in zip(seen, [t for t, _ in seen[1:]] + [now]) if s == "on")
        if total < 30:
            return f"Das Licht {name} war heute noch nicht an.", None
        return f"Das Licht {name} war heute {import_module('app.skills.135_robot_history')._duration(total / 60)} an" + (" und brennt noch." if on else "."), None
    state = ha._get(f"/states/{x['entity_id']}") or {}
    try:
        at = datetime.fromisoformat(str(state["last_changed"]).replace("Z", "+00:00")).astimezone(local_tz())
    except (KeyError, ValueError):
        return f"Das Licht {name} ist {'an' if on else 'aus'}. Seit wann, weiß ich nicht.", None
    days = (now.date() - at.date()).days
    when = f"{at:%H:%M} Uhr" if not days else f"gestern um {at:%H:%M} Uhr" if days == 1 else f"dem {at.day}.{at.month}."
    said = f"Das Licht {name} ist seit {when} {'an' if on else 'aus'}."
    return (f"Wer es war, sehe ich nicht. {said}" if who else said), None


SKILL = Skill(name="light_facts", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
