"""„Stell die Stehlampe auf warmweiß“, „Merk dir die Stehlampe so als Warmweiß“ (modules/lights/warm.py).

Ohne das Wort „Licht“ landete der Satz beim Sprachmodell, und bei Lampen mit nur einer Lichtfarbe hieß es, das gehe nicht."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_WARM = r"warm(?:es|em|en|e)?[\s-]*wei(?:ß|ss)(?:es|em|en|e)?"
_HAS = re.compile(rf"\b{_WARM}\b", _I)
_KEEP = re.compile(r"\b(?:merk\w*|speicher\w*|sicher\w*)\b|\bso\s+soll\b|\bsoll\s+(?:ab\s+jetzt\s+|immer\s+)?(?:genau\s+)?so\s+(?:sein|bleiben|aussehen|leuchten)\b", _I)
_FORGET = re.compile(r"\b(?:vergiss|lösch\w*|entfern\w*)\b", _I)
# Hier entscheidet ein anderer Weg (Zeit, Bedingung, mehrere Wünsche) oder es ist gar kein Befehl
_NOT = re.compile(r"\b(?:nicht|kein\w*|wenn|sobald|falls|um\s+\d|uhr|morgens?|abends?|jeden|täglich|immer|später|minuten?|stunden?|ist|sind|war|leuchtet|warum|wieso|welche\w*|was|wie|kauf\w*|birnen?\s+(?:kaufen|bestellen)|und|außer|aus)\b", _I)


def _lights(text: str) -> tuple[list[dict], list[dict]]:
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha = HomeAssistantProvider()
    lights = ha.get_lights()
    rest = _KEEP.sub(" ", _HAS.sub(" ", text.lower()))
    rest = re.sub(r"\b(?:einstellung|farbe|kombination|lichtfarbe|helligkeit|möchte|hätte|will|soll|sein|diese\w*|aktuelle\w*|jetzige\w*|genau|wieder|als|bitte|dass?|erika)\b", " ", rest)
    return ha._find_lights(rest, lights), lights


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not _HAS.search(text) or len(text.split()) > 18:
        return None, None
    from app.modules.lights import warm
    keep, drop = bool(_KEEP.search(text)), bool(_FORGET.search(text))
    if not keep and not drop and (_NOT.search(text) or text.endswith("?") and not re.search(r"\b(?:kannst|könntest|würdest|machst|stellst)\s+du\b", text, _I)):
        return None, None
    hits, lights = _lights(text)
    if not hits:
        return ("Für welche Lampe soll ich mir das merken? Sag zum Beispiel: Merk dir die Stehlampe so als Warmweiß." if keep else None), None
    if keep or drop:
        if len(hits) > 1:
            return "Bitte eine Lampe nach der anderen. Welche soll ich nehmen?", None
        name = " ".join(str(hits[0]["name"]).split())
        if drop:
            return (f"Okay, bei {name} habe ich die eigene Einstellung für Warmweiß vergessen." if warm.forget(hits[0]["entity_id"], lights) else f"Für {name} habe ich mir kein eigenes Warmweiß gemerkt."), None
        try:
            got = warm.keep(hits[0]["entity_id"], lights)
        except warm.WarmError as exc:
            return str(exc), None
        return f"Gemerkt. Warmweiß heißt bei {name} ab jetzt: genau so wie gerade, mit {got['brightness_pct']} Prozent Helligkeit.", None
    from app.search.providers.homeassistant import HomeAssistantProvider
    level = re.search(r"\d{1,3}\s*(?:%|prozent)", text, _I)
    said = " und ".join(f"{' '.join(str(h['name']).split())} {level[0] + ' ' if level else ''}warmweiß an" for h in hits)
    reply = HomeAssistantProvider().execute_light_command(f"Licht {said}")
    if reply:
        ctx.core._set_lights_display_intent()
    return reply, None


SKILL = Skill(name="light_warm", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
