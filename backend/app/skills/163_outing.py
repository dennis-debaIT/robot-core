"""„Vielleicht auf den Weihnachtsmarkt in Lübeck“: Erika bietet an, die Öffnungszeiten nachzusehen.

Die Modelle erfanden hier Öffnungszeiten, Abfahrtszeiten und sogar „Lübeck hat keinen echten Weihnachtsmarkt“ (26.12.2026).
Gesucht wird erst nach dem Ja (services/lookup_offer), vorher verlässt nichts das Haus."""
from __future__ import annotations

import random
import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
# Ziele mit Öffnungszeiten; das Geschlecht für „wann der/die/das … geöffnet hat“
_PLACES = (("der", r"(?:weihnachts|advents|floh|wochen|jahr|bau|trödel|hafen|fisch|mittelalter|kunsthandwerker)markt|zoo|\w*park|kletterwald|botanische\w*\s+garten"),
           ("das", r"\w*museum|(?:schwimm|hallen|frei|erlebnis|spaß|wellen|thermal)bad|[\wäöüß-]+\s+wattforum|wattforum|aquarium|planetarium|schloss|gartencenter|möbelhaus|einkaufszentrum"),
           ("die", r"therme|\w*ausstellung|bücherei|bibliothek|eishalle|eisbahn|kletterhalle|trampolinhalle|bowlingbahn|kirmes|dom"))
_ANY = "|".join(p for _, p in _PLACES)
_GO = re.compile(rf"\b(?:auf\s+(?:den|dem|die|das)|ins|in\s+(?:den|die|das|einen|eine|ein)|zum|zur|nach\s+dem)\s+(?P<x>(?!(?:park|rastpark|solarpark|windpark|fuhrpark)\b)(?:{_ANY}))(?:\s+(?:in|von|bei|auf)\s+(?P<ort>(?-i:[A-ZÄÖÜ])[\wäöüß-]+(?:\s+(?-i:[A-ZÄÖÜ])[\wäöüß-]+)?))?\b", _I)
_PLAN = re.compile(r"\b(?:vielleicht|überleg\w*|woll\w*|will|möcht\w*|würd\w*|könnt\w*|plan\w*|vorhab\w*|vor|geh\w*|fahr\w*|lust|eventuell|wahrscheinlich)\b", _I)
_NOT = re.compile(r"\?|\b(?:nicht|kein\w*|nie|war|waren|warst|gestern|gewesen|hat|hatte\w*|haben\s+wir|erinner\w*|termin\w*|kalender|trag\w*|liste|kauf\w*|erzähl\w*|geschlossen|parkplatz|arbeit\w*|um\s+\d+|\d{1,2}(?::\d\d)?\s*uhr|wie|was|wann|wo|wer|warum|navi\w*|weit|lang\w*)\b", _I)
_DAY = re.compile(r"\b(?:heute(?:\s+abend)?|morgen|übermorgen|am\s+(?:wochenende|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch))\b", _I)
_LEAD = ("Schöne Idee.", "Das klingt gut.", "Klingt nach einem guten Plan.", "Gute Idee.", "Das hört sich schön an.")


def offer(text: str) -> str | None:
    t = " ".join((text or "").split())
    m = _GO.search(t)
    if not m or len(t.split()) > 16 or _NOT.search(t) or not (_PLAN.search(t) or len(t.split()) <= 6):
        return None
    what = m["x"][:1].upper() + m["x"][1:]
    article = next(a for a, p in _PLACES if re.fullmatch(p, m["x"], _I))
    day = _DAY.search(t)
    return f"Soll ich nachsehen, wann {article} {what}{' in ' + m['ort'] if m['ort'] else ''} {day.group(0)[:1].lower() + day.group(0)[1:] + ' ' if day else ''}geöffnet hat?"


def _handle(ctx: SkillContext):
    question = offer(ctx.captured)
    if not question:
        return None, None
    from app.brain import no_llm
    from app.services import followup
    if no_llm.active() or ctx.core._local_only() or ctx.core._answers_followup(ctx.captured, ctx.person_name):
        return None, None                    # ohne Websuche kein Angebot, das sie nicht halten kann
    if any("geöffnet hat?" in r for r in followup._earlier(ctx.person_name)[1]):
        return None, None                    # nicht zweimal hintereinander fragen
    return f"{random.choice(_LEAD)} {question}", None


SKILL = Skill(name="outing", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
