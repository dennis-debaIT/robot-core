"""„Wie warm ist es im Wohnzimmer?“, „Ist die Haustür zu?“, „Sind noch Fenster offen?“

Antwortet aus Home Assistant. Gibt es keinen passenden Sensor, sagt Erika das — das Sprachmodell
suchte sonst im Internet nach der richtigen Wohnzimmertemperatur."""
from __future__ import annotations

import re
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_CLIMATE = re.compile(r"\bwie\s+(?:warm|kalt)\s+ist\s+es\b|\bwie\s*viele?\s+grad\b|\bwelche\s+temperatur\b|\bwie\s+(?:ist|hoch\s+ist)\s+die\s+(?:raum)?(?:temperatur|luftfeuchtigkeit|luftfeuchte)\b"
                      r"|\bwie\s+feucht\b", _I)
_WHERE = re.compile(r"\b(?P<prep>im|in\s+(?:der|dem|unserem|unserer|meinem)|auf\s+dem|bei)\s+(?P<room>[\wäöüß-]+)", _I)
_ROOM = re.compile(r"^(?:\w*zimmer|\w*küche|\w*bad|\w*klo|wc|flur|diele|keller\w*|büro|dachboden|garage|schuppen|hwr|\w*raum|werkstatt|wintergarten|gewächshaus|gartenhaus|haus|stall)$", _I)
_ODD = re.compile(r"batterie|akku|kühl|gefrier|ofen|wasser|vorlauf|rücklauf|soll|target|hotbed|nozzle|prozessor|cpu|gerät|außen|aussen", _I)
_NOUN = r"(?P<what>[\wäöüß-]*(?:tür|tor|garage|fenster)[a-zäöüß]*)"
_CLOSED = re.compile(rf"\b(?:ist|sind|steht|stehen)\s+(?P<det>der|die|das|unser\w*|noch|alle|irgendwelche|irgendein\w*|eigentlich|\s)*{_NOUN}\b.*\b(?:zu|auf|offen|geschlossen|geöffnet|abgeschlossen|verriegelt)\W*$"
                     rf"|\b(?:welche|sind\s+noch|ist\s+noch\s+ein)\s+(?P<what2>fenster|türen?|tore?)\b.*\b(?:offen|auf|zu|geöffnet)\b", _I)
_OPEN_CLASS = {"door", "window", "opening", "garage_door", "garage", "gate"}
_GONE = {"unavailable", "unknown", "", "none"}


def _norm(text: str) -> str:
    t = (text or "").lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss"), ("ae", "a"), ("oe", "o"), ("ue", "u")):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]+", " ", t)


def _name(s: dict[str, Any]) -> str:
    return str((s.get("attributes") or {}).get("friendly_name") or s.get("entity_id") or "")


def climate(text: str, states: list[dict[str, Any]]) -> str | None:
    if not _CLIMATE.search(text) or not (w := _WHERE.search(text)):
        return None
    room = w["room"]
    wet = bool(re.search(r"feucht", text, _I))
    key = _norm(room).strip()
    values = []
    for s in states:
        a, eid = s.get("attributes") or {}, str(s.get("entity_id") or "")
        if key not in _norm(f"{_name(s)} {eid}") or _ODD.search(_name(s)):
            continue
        if eid.startswith("climate."):
            value = a.get("current_humidity" if wet else "current_temperature")
        elif eid.startswith("sensor.") and a.get("device_class") == ("humidity" if wet else "temperature"):
            value = s.get("state")
        else:
            continue
        try:
            values.append((not eid.startswith("sensor."), len(_name(s)), float(value)))
        except (TypeError, ValueError):
            continue
    place = f"{w['prep'][:1].upper()}{w['prep'][1:]} {room[:1].upper()}{room[1:]}"
    if values:
        value = f"{min(values)[2]:.0f}" if wet else f"{min(values)[2]:.1f}".removesuffix(".0").replace(".", ",")
        return f"{place} liegt die Luftfeuchtigkeit bei {value} Prozent." if wet else f"{place} sind es gerade {value} Grad."
    if not _ROOM.match(room):
        return None                             # „in Hamburg“ → Wetter
    return f"{place} habe ich keinen Sensor für die {'Luftfeuchtigkeit' if wet else 'Temperatur'}, das kann ich dir leider nicht sagen."


def _open(s: dict[str, Any]) -> bool | None:
    state, eid = str(s.get("state") or "").lower(), str(s.get("entity_id") or "")
    if state in _GONE:
        return None
    if eid.startswith("binary_sensor."):
        return state == "on"
    if eid.startswith("lock."):
        return state in ("unlocked", "open", "opening", "unlocking")
    return state != "closed"


def doors(text: str, states: list[dict[str, Any]]) -> str | None:
    m = _CLOSED.search(text)
    if not m or re.search(r"\b(?:auto\w*|wagen|laden|geschäft|supermarkt)\b", text, _I):
        return None
    what = (m["what"] or m["what2"]).lower()
    many = bool(m["what2"]) or bool(re.search(r"\b(?:sind|stehen|alle|irgend\w*)\b", text, _I))
    kind = "fenster" if "fenster" in what else "tor" if re.search(r"tor|garage", what) else "tür"
    classes = {"fenster": {"window", "opening"}, "tor": {"garage_door", "garage", "gate", "opening", "door"}, "tür": {"door", "opening"}}[kind]
    found = []
    from app.services.door_events import is_shop
    for s in states:
        if is_shop(s):
            continue
        eid, cls, name = str(s.get("entity_id") or ""), (s.get("attributes") or {}).get("device_class"), _norm(_name(s))
        if eid.startswith("binary_sensor.") and cls in _OPEN_CLASS & classes or eid.startswith("lock.") and kind == "tür" \
                or eid.startswith("cover.") and kind == "tor" and cls in _OPEN_CLASS:
            if cls == "opening" and _norm(kind).strip() not in name:
                continue
            if many or _norm(what).strip() in name or what in ("tür", "tor", "fenster"):
                found.append(s)
    if not found:
        label = {"fenster": "die Fenster", "tür": "die Türen", "tor": "die Tore"}[kind] if many else \
            f"{'das' if kind != 'tür' and 'garage' != what else 'die'} {what.capitalize()}"
        return f"Für {label} habe ich keinen Sensor, da musst du leider selbst nachsehen."
    known = [(s, o) for s in found if (o := _open(s)) is not None]
    if not known:
        return "Der Sensor dafür meldet sich gerade nicht, ich kann es dir nicht sicher sagen."
    opened = [_name(s) for s, o in known if o]
    silent = len(found) - len(known)
    rest = f" {silent} {'Sensor meldet' if silent == 1 else 'Sensoren melden'} sich gerade nicht." if silent else ""
    if opened:
        return (f"Offen: {', '.join(opened[:6])}." if len(known) > 1 else f"{opened[0]} ist offen.") + rest
    return ("Alles zu." if len(known) > 1 else f"{_name(known[0][0])} ist zu.") + rest


def _handle(ctx: SkillContext):
    text = ctx.message
    if not (_CLIMATE.search(text) and _WHERE.search(text) or _CLOSED.search(text)):
        return None, None
    from app.services.homeassistant_service import HomeAssistantService
    states = HomeAssistantService().get_states()
    if not states:
        from app.services import equipment
        if equipment.home_assistant() == "weg":
            return "Home Assistant antwortet gerade nicht, deshalb kann ich das nicht sagen.", None
        states = []
    return climate(text, states) or doors(text, states), None


SKILL = Skill(name="house_sensors", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
