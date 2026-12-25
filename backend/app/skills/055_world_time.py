"""„Wie spät ist es in New York?“ — bekam bisher die Uhrzeit von zu Hause."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from app.skills.base import Skill, SkillContext

_ASK = re.compile(r"\b(?i:wie\s+sp(?:ä|ae|a)t|wie\s*viel\s+uhr|welche\s+uhrzeit)\b.*?\b(?i:in|auf)\s+(?:(?i:den|der|dem)\s+)?(?P<x>[A-ZÄÖÜ][\w.äöüß-]+(?:\s+[A-ZÄÖÜ][\w.äöüß-]+)*)\W*$")
_NO_PLACE = re.compile(r"^(?:Minuten?|Stunden?|Sekunden?|Deutschland|Tagen?|Ein\w*)\b", re.I)
_zones: dict[str, tuple[str, str] | None] = {
    "usa": ("America/New_York", "New York"), "japan": ("Asia/Tokyo", "Tokio"), "china": ("Asia/Shanghai", "Peking"),
    "thailand": ("Asia/Bangkok", "Bangkok"), "australien": ("Australia/Sydney", "Sydney"), "england": ("Europe/London", "London"),
    "türkei": ("Europe/Istanbul", "Istanbul"), "indien": ("Asia/Kolkata", "Delhi"),
}


def _zone(place: str) -> tuple[str, str] | None:
    key = place.lower()
    if key not in _zones:
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": place, "count": 1, "language": "de", "format": "json"})
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "robot-core/0.2"}), timeout=5) as resp:  # noqa: S310
            hits = json.loads(resp.read().decode()).get("results") or []
        if len(_zones) > 200:
            _zones.pop(next(iter(_zones)))
        _zones[key] = (hits[0]["timezone"], hits[0].get("name") or place) if hits and hits[0].get("timezone") else None
    return _zones[key]


def answer(text: str, now: datetime | None = None) -> str | None:
    m = _ASK.search(" ".join((text or "").split()))
    if not m or _NO_PLACE.match(m["x"]):
        return None
    try:
        hit = _zone(m["x"])
        if not hit:
            return f"Einen Ort „{m['x']}“ kenne ich nicht."
        here = (now or datetime.now(ZoneInfo("Europe/Berlin"))).astimezone(ZoneInfo("Europe/Berlin"))
        there = here.astimezone(ZoneInfo(hit[0]))
    except (OSError, ValueError, KeyError):
        return "Die Zeitzone kann ich gerade nicht nachsehen."
    days = (there.date() - here.date()).days
    day = " am nächsten Tag" if days > 0 else " am Vortag" if days < 0 else ""
    return f"In {hit[1]} ist es {there:%H:%M} Uhr{day}."


_AND = re.compile(r"^\W*und\s+(?i:in|auf)\s+(?P<x>[A-ZÄÖÜ][\w.äöüß-]+(?:\s+[A-ZÄÖÜ][\w.äöüß-]+)*)\W*$")


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if m := _AND.match(" ".join(text.split())):              # „und in Tokio?“ nach der Uhrzeit: das Modell lag vier Stunden daneben
        from importlib import import_module
        if re.match(r"(?:Es ist \d\d:\d\d Uhr|In .+ ist es \d\d:\d\d Uhr)", import_module("app.skills.004_never_mind").last_reply(ctx.person_name)):
            text = f"Wie spät ist es in {m['x']}"
    return answer(text), None


SKILL = Skill(name="world_time", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
