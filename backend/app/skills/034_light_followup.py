"""Folgesätze zum Licht: „etwas dunkler“, „wieder aus“, „und im Esszimmer auch“, „jetzt blau“.

Das Sprachmodell sagte darauf „die Helligkeit kann ich nicht regeln“ oder fragte nach."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any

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
    from app.modules.lights.warm import saved
    warm = color.lower() == "warmweiß" and any(x["entity_id"] in saved() for x in hits)
    if not warm and not any(x.get("supports_color") or white and x.get("supports_color_temp") for x in hits):
        return f"Das Licht {' und '.join(str(x['name']).strip() for x in hits)} kann {'nur eine Lichtfarbe' if white else 'keine Farben'}."
    return ha.execute_light_command(f"Licht {where} {color} an")


# „zu hell“ nach einem Lichtbefehl schaltete die Lampe aus
_TOO = re.compile(r"^\W*(?:(?:das|es|oh|ist|nein|puh|jetzt|mir)\W+)*(?:zu|viel\s+zu|etwas\s+zu)\s+(?P<x>hell|grell|dunkel)(?:\s+(?:jetzt|so))*\W*$", _I)


_STILL = re.compile(r"^\W*(?:(?:nein|nee|aber|hey|du|erika|hm|doch)\W+)*(?P<n>(?:(?:das|die|der|im|in|licht|lampe)\s+)*[\wäöüß -]{3,40}?)\s+(?:ist|sind|brennt|brennen|leuchtet)\s+"
                    r"(?P<how>(?:(?:aber|doch|ja|leider|immer|noch|jetzt|gar|nicht)\s+)+)(?P<x>an|aus|hell|dunkel)(?:gegangen)?\W*$", _I)
_STUCK = re.compile(r"^\W*(?:(?:nein|nee|aber|erika)\W+)*(?P<n>[\wäöüß -]{3,40}?)\s+(?:geht|ging)\s+(?:(?:aber|immer|noch|leider|gar|doch)\s+)*nicht\s+(?P<x>an|aus)\W*$", _I)
_MAL = r"(?:(?:mir|uns|mal|bitte|jetzt|doch|auch|noch|wieder|gleich|sofort|endlich|nun|schnell)\s+)*"
_SORRY = r"(?:(?:nein|nee|ne|sorry|entschuldigung|entschuldige|quatsch|ach|oh|also|hey|erika|doch|moment|äh|ich\s+(?:meinte|meine|wollte\s+sagen))\W+)*"
# „kannst du das Spielzimmer bitte ausschalten“: ohne das Wort Licht, aber eine Lampe heißt genau so
_BY_NAME = re.compile(rf"^\W*{_SORRY}(?:(?:kannst|könntest|würdest)\s+du\s+|(?:mach|schalt|knips)\w*\s+)?{_MAL}(?:(?:das|den|die|im|in\s+der|in\s+dem)\s+)?(?P<n>[\wäöüß -]{{3,60}}?)\s+{_MAL}(?P<x>aus|an|ein)(?:schalten|machen|knipsen)?(?:\s+bitte)?\W*$", _I)
# „und Wohnzimmer auf 33%. Danke“: ging ans Sprachmodell, das die Lampe ausschaltete
_LEVEL = re.compile(rf"^\W*(?:(?:und|dann|bitte|danke)\W+)*{_SORRY}(?:(?:mach|stell|schalt|dimm|dreh|setz)\w*\s+)?{_MAL}(?:(?:das|den|die|im|in\s+der|in\s+dem)\s+)?(?P<n>[\wäöüß -]{{3,60}}?)\s+{_MAL}auf\s+(?P<x>\d{{1,3}})\s*(?:%|prozent\b)(?:\s+(?:stellen|dimmen|setzen|machen))?(?:\W+(?:bitte|danke))*\W*$", _I)
_NOT_LIGHT = re.compile(r"\b(?:lautstärke|lauter|leiser|radio|musik|rollladen|rollo\w*|jalousie\w*|vorh[aä]ng\w*|heizung|thermostat)\b", _I)
# „du hast es im Spielzimmer aber noch nicht ausgeschaltet“
_NOT_DONE = re.compile(r"^\W*(?:(?:nein|nee|aber|erika|hey|hm)\W+)*(?:du\s+hast|hast\s+du)\b(?P<r>.*\bnicht\s+(?:\w+\s+)?)(?P<x>aus|an|ein)ge(?:schaltet|macht|knipst)\W*$", _I)
_PAST = re.compile(r"\b(?:gestern|vorgestern|letzte\w*|heute\s+(?:nacht|früh|morgen)|damals|immer|wieso|warum|wenn)\b", _I)
_YES = re.compile(r"^\W*(?:ja|jo|jep|gerne?|ok|okay|klar|bitte|mach)\b(?:[\s,]+(?:ja|bitte|gerne?|mach|schalt\w*|es|das|licht|mal|doch|aus|an|ein|ausschalten|einschalten|ausmachen|anmachen|danke))*\W*$", _I)
_OFFER = re.compile(r"Soll ich das Licht (?:(?P<n>.+) (?P<act>aus|ein)schalten|schalten)\?$")


def _last_wish(person: str | None) -> str:
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    with get_connection() as conn:
        row = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? "
                           "ORDER BY id DESC LIMIT 1", (person or "", (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat())).fetchone()
    return str(row["message"]) if row else ""


def _still(ctx: SkillContext, text: str) -> str | None:
    """„Der Flur ist aber noch an“ gleich nach „Flur aus“: noch einmal schalten statt nachzufragen, sonst fragen und das Ja verstehen."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    m, yes = _STILL.match(text) or _STUCK.match(text), _YES.match(text)
    if not m and not yes:
        return None
    last = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip()
    offer = _OFFER.search(last)
    ha = HomeAssistantProvider()
    if yes:
        if not offer:
            return None
        name, act = offer["n"], offer["act"]
        if not name:
            before = _last_wish(ctx.person_name)
            hits = ha._find_lights(before.lower(), ha.get_lights())
            word = re.search(r"\b(aus|an|ein)(?:schalten|machen)?\b", text, _I)
            if len(hits) != 1 or not word:
                return None
            name, act = " ".join(str(hits[0]["name"]).split()), "aus" if word[1].lower() == "aus" else "ein"
        return ha.execute_light_command(f"Licht {name} {'aus' if act == 'aus' else 'an'}")
    how = m["how"].lower().split() if "how" in m.re.groupindex else ["nicht"]
    x = {"hell": "an", "dunkel": "aus"}.get(m["x"].lower(), m["x"].lower())
    if "nicht" not in how and "noch" not in how:
        return None
    hits = ha._find_lights(m["n"].lower(), ha.get_lights())
    if len(hits) != 1:
        return None
    want = x if "nicht" in how else "aus" if x == "an" else "an"
    name = " ".join(str(hits[0]["name"]).split())
    if re.search(rf"\b{re.escape(name)} {want}\b|^Alle Lichter {want}\b", last, _I):
        done = ha.execute_light_command(f"Licht {name} {want}")
        return f"Entschuldige, ich schalte noch einmal. {done}" if done else None
    return f"Soll ich das Licht {name} {'aus' if want == 'aus' else 'ein'}schalten?"


def _names(ha: Any) -> dict[str, str]:
    return {" ".join(str(l["name"]).lower().split()): " ".join(str(l["name"]).split()) for l in ha.get_lights()}


def _each(text: str, ha: Any) -> str | None:
    """„und das Wohnzimmer auf 40% und den Flur aus“: jeder Teil nennt genau eine Lampe und was sie tun soll, sonst nichts."""
    parts = [p for p in re.split(r"\s*,\s*(?:und\s+)?|\s+und\s+", re.sub(r"^\W*(?:und|dann)\s+", "", text, flags=_I)) if p.strip()]
    if len(parts) < 2:
        return None
    known, said = _names(ha), []
    for part in parts:
        m = _LEVEL.match(part) or _BY_NAME.match(part)
        name = known.get(re.sub(r"^(?:(?:das|den|die|im|in\s+der|auch)\s+)+", "", " ".join(m["n"].lower().split()))) if m else None
        if not name or m["x"].isdigit() and int(m["x"]) > 100:
            return None
        said.append(f"{name} {'auf ' + m['x'] + '%' if m['x'].isdigit() and int(m['x']) else 'an' if m['x'].lower() in ('an', 'ein') else 'aus'}")
    return ha.execute_light_command("Licht " + " und ".join(said))


def _by_name(ctx: SkillContext, text: str) -> str | None:
    from app.search.providers.homeassistant import HomeAssistantProvider
    if re.search(r"\d\s*(?:%|prozent\b)", text, _I) and not _NOT_LIGHT.search(import_module("app.skills.004_never_mind").last_reply(ctx.person_name)) \
            and (done := _each(text, HomeAssistantProvider())):
        return done
    if m := _BY_NAME.match(text):
        ha = HomeAssistantProvider()
        known, found = _names(ha), []
        for part in re.split(r"\s*,\s*|\s+und\s+", " ".join(m["n"].lower().split())):
            part = re.sub(r"^(?:(?:das|den|die|im|in\s+der|auch)\s+)+", "", part)
            name = known.get(part) or known.get(re.sub(r"^licht\s*(?:(?:im|in\s+der)\s+)?", "", part))
            if not name:
                return None
            found.append(name)
        return ha.execute_light_command(f"Licht {' und '.join(found)} {'aus' if m['x'].lower() == 'aus' else 'an'}")
    if (m := _LEVEL.match(text)) and int(m["x"]) <= 100:
        if _NOT_LIGHT.search(import_module("app.skills.004_never_mind").last_reply(ctx.person_name)):
            return None                             # „Rollladen Küche auf 50%“ – „und Wohnzimmer auf 33%“
        ha = HomeAssistantProvider()
        name = _names(ha).get(" ".join(m["n"].lower().split()))
        return ha.execute_light_command(f"Licht {name} {'auf ' + m['x'] + '%' if int(m['x']) else 'aus'}") if name else None
    m = _NOT_DONE.match(text)
    if not m or text.endswith("?") or _PAST.search(text):
        return None
    ha, want = HomeAssistantProvider(), "aus" if m["x"].lower() == "aus" else "an"
    known = _names(ha)
    found = [n for low, n in known.items() if re.search(rf"\b{re.escape(low)}\b", m["r"].lower())]
    if not found and not re.search(r"\b(?:im|in|am|bei)\b", m["r"], _I):      # „du hast es nicht ausgeschaltet“ meint den Wunsch davor
        before = _last_wish(ctx.person_name)
        if re.search(rf"\b{want}(?:schalten|machen)?\W*$", before, _I):
            found = [n for low, n in known.items() if re.search(rf"\b{re.escape(low)}\b", before.lower())]
    done = ha.execute_light_command(f"Licht {found[0]} {want}") if len(found) == 1 else None
    return f"Stimmt, entschuldige. {done}" if done else None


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


_TIMES = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:mach|stell|dreh|dimm)\w*\b(?P<r>.*?)\b(?P<x>doppelt|halb)\s+so\s+(?P<h>hell|dunkel)(?:\s+bitte)?\W*$", _I)


def _times(ctx: SkillContext, text: str) -> str | None:
    """„Mach das Licht im Wohnzimmer doppelt so hell“ schaltete nur ein."""
    m = _TIMES.match(text)
    if not m:
        return None
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha = HomeAssistantProvider()
    said = _SAID.match(import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip())
    lights = ha.get_lights()
    hits = ha._find_lights(m["r"].lower(), lights) or (ha._find_lights(said["n"].lower(), lights) if said else [])
    if len(hits) != 1:
        return "Welches Licht meinst du? Sag mir bitte den Raum dazu."
    x, name = hits[0], " ".join(str(hits[0]["name"]).split())
    if str(x.get("state")).lower() != "on":
        return f"Das ist gerade aus. Soll ich das Licht {name} einschalten?"
    if not x.get("supports_brightness"):
        return f"Das Licht {name} lässt sich nicht dimmen."
    now, up = int(x.get("brightness_pct") or 1), (m["x"].lower() == "doppelt") == (m["h"].lower() == "hell")
    if up and now >= 100:
        return f"Heller geht es nicht, das Licht {name} steht schon auf 100 Prozent."
    return ha.execute_light_command(f"Licht {name} auf {min(100, now * 2) if up else max(1, round(now / 2))}%")


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if said := _times(ctx, text):
        return said, None
    if said := _back(ctx, text):
        return said, None
    if said := _still(ctx, text) or _by_name(ctx, text):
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
