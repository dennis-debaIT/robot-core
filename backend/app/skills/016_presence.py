"""„Wer ist zu Hause?“, „Ist Lina schon da?“ — aus den Personen in Home Assistant.

Die Websuche lieferte auf „Wer ist zu Hause?“ ein Lied von Adel Tawil."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_HOME = r"(?:zu\s?hause|daheim|da|im\s+haus)"
_FILL = r"(?:(?:denn|gerade|eigentlich|noch|schon|jetzt|alles?|aktuell|momentan)\s+)*"
_WHO = re.compile(rf"^\W*(?:erika\W+)?wer\s+ist\s+{_FILL}{_HOME}\W*$|^\W*(?:erika\W+)?ist\s+{_FILL}(?:jemand|wer|keiner|niemand)\s+{_FILL}{_HOME}\W*$", _I)
_ONE = re.compile(rf"^\W*(?:erika\W+)?ist\s+(?P<n>[\wäöüß-]+)\s+{_FILL}{_HOME}\W*$", _I)


def people() -> dict[str, bool | None]:
    """Home Assistant, ergänzt um die Handys im Heimnetz (Erika Plus). Das Handy weiß es besser: Der Standort in
    Home Assistant blieb stundenlang auf „zu Hause“ stehen."""
    from app.modules.presence import service as phones
    try:
        out = ha_people()
    except Exception:  # noqa: BLE001 — ohne Home Assistant zählen die Handys allein
        out = {}
    return {**out, **{k.split()[0]: at for k, at in phones.people().items() if at is not None}}


def ha_people() -> dict[str, bool | None]:
    """{Vorname klein: zu Hause?} — nur was Home Assistant als Person führt. None = unbekannt."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    out: dict[str, bool | None] = {}
    for s in HomeAssistantProvider()._get("/states") or []:
        if str(s.get("entity_id", "")).startswith("person."):
            name = str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"].split(".")[1].replace("_", " ")).split()[0]
            state = str(s.get("state") or "").lower()
            out[name.lower()] = None if state in ("unknown", "unavailable", "") else state == "home"
    return out


_OUT = r"(?:unterwegs|weg|außer\s+haus|draußen|nicht\s+(?:zu\s?hause|daheim|da))"
_ME = re.compile(rf"^\W*(?:erika\W+)?(?:(?:weißt|siehst|merkst)\s+du\W+(?:{_FILL})ob\s+ich\s+{_FILL}(?P<p1>{_OUT}|{_HOME})\s+bin|bin\s+ich\s+{_FILL}(?P<p2>{_OUT}|{_HOME})(?:\s+oder\s+(?:nicht|{_OUT}|{_HOME}))?"
                 rf"|(?P<long>seit\s+wann|wie\s+lange)\s+bin\s+ich\s+{_FILL}(?P<p3>{_OUT}|{_HOME})|(?P<where>wo\s+bin\s+ich)(?:\s+(?:gerade|jetzt|eigentlich))*)\W*$", _I)


def _me(person: str | None, m: re.Match[str]) -> str:
    """Das Modell antwortete „ich habe keine Augen“, obwohl das Handy seit einer halben Stunde nicht im Heimnetz war (29.12.2026)."""
    from app.brain.tools import local_tz
    from app.modules.presence import service as phones
    if not person:
        return "Ich weiß gerade nicht, wer fragt. In der App mit deinem Handy kann ich es dir sagen."
    got = phones.current(person)
    home = got[0] if got else people().get(person.split()[0].lower())
    if home is None:
        return "Das weiß ich nicht, von dir bekomme ich keinen Standort." + (" Du kannst mir das in der App erlauben, unter Einstellungen, Für dich." if phones.available() and not got else "")
    start = ""
    if got:
        at, now = got[1].astimezone(local_tz()), datetime.now(local_tz())
        days = (now.date() - at.date()).days
        start = f" seit {'' if not days else 'gestern ' if days == 1 else f'dem {at.day}.{at.month}. '}{at:%H:%M} Uhr"
    asked = m["p1"] or m["p2"]
    begin = "" if not asked else "Ja, d" if bool(re.fullmatch(_OUT, asked, _I)) != home else "Nein, d"
    said = f"{begin or 'D'}u bist{start} {'zu Hause' if home else 'unterwegs'}."
    if m["where"] and not home:
        said += " Wo genau, weiß ich nicht."
    return said


_WHEN_ME = re.compile(rf"^\W*(?:erika\W+)?(?:wann|von\s+wann\s+bis\s+wann)\s+war\s+ich\s+(?P<d>heute|gestern|vorgestern)\s+{_HOME}\W*$", _I)


def spans(rows: list[dict[str, Any]], start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Zeiten zu Hause aus dem Standortverlauf. „Unbekannt“ ändert nichts am letzten Stand."""
    out: list[tuple[datetime, datetime]] = []
    since = None
    points = sorted((datetime.fromisoformat(str(r["last_changed"]).replace("Z", "+00:00")), str(r.get("state")).lower()) for r in rows if r.get("last_changed"))
    for at, state in points:
        at = max(at.astimezone(start.tzinfo), start)
        if state in ("unknown", "unavailable", "none", "") or at >= end:
            continue
        if state == "home":
            since = since or at
        elif since:
            out.append((since, at))
            since = None
    if since:
        out.append((since, end))
    return [(a, b) for a, b in out if b - a >= timedelta(minutes=2)]


def _my_day(word: str, person: str | None) -> str:
    """Das Modell nannte bei jeder Nachfrage andere Uhrzeiten."""
    from app.brain.tools import local_tz
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.modules.presence import service as phones
    ha, first = HomeAssistantProvider(), (person or "").split()[0].lower() if person else ""
    entity = next((s["entity_id"] for s in ha._get("/states") or [] if str(s.get("entity_id", "")).startswith("person.")
                   and str((s.get("attributes") or {}).get("friendly_name") or "").split()[:1] and str(s["attributes"]["friendly_name"]).split()[0].lower() == first), None) if first else None
    now = datetime.now(local_tz())
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = day - timedelta(days={"heute": 0, "gestern": 1, "vorgestern": 2}[word])
    end = min(now, start + timedelta(days=1))
    known_since = phones.since(person) if person and phones.available() else None
    if known_since and known_since < end and (own := phones.history(person, start, end)):
        begin = max(start, known_since.astimezone(start.tzinfo))
        home = spans(own, begin, end)
        late = f" Ich merke es mir aber erst seit {begin:%H:%M} Uhr an dem Tag." if begin > start else ""
        if home and home == [(begin, end)]:
            return f"{word.capitalize()} warst du {'seitdem ' if late else ''}die ganze Zeit zu Hause.{late}"
        return (f"{word.capitalize()} warst du {_times(home, begin, end)} zu Hause." if home else f"{word.capitalize()} warst du nicht zu Hause.") + late
    if not entity:
        return "Das weiß ich nicht, von dir bekomme ich keinen Standort."
    rows = ha.get_history(entity, start, end, chunk_hours=24) or []
    if not any(str(r.get("state")).lower() not in ("unknown", "unavailable") for r in rows):
        return f"Das weiß ich nicht, für {word} liegt kein Standortverlauf vor."
    home = spans(rows, start, end)
    if not home:
        return f"{word.capitalize()} warst du laut deinem Standort nicht zu Hause."
    if home == [(start, end)]:
        # Ein hängender Standort meldet tagelang „zu Hause“, das ist kein Beleg
        return f"Das kann ich nicht sicher sagen. Home Assistant meldet dich für {word} durchgehend als zu Hause, aber so ein Standort bleibt manchmal hängen."
    return f"{word.capitalize()} warst du laut deinem Standort {_times(home, start, end)} zu Hause."


def _times(home: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> str:
    return _join([f"ab {a:%H:%M} Uhr" if b == end else f"bis {b:%H:%M} Uhr" if a == start else f"von {a:%H:%M} bis {b:%H:%M} Uhr" for a, b in home])


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " und " + names[-1]


_WHERE = re.compile(r"^\W*(?:erika\W+)?wo\s+(?:ist|steckt|bleibt)\s+(?:denn\s+)?(?P<n>[\wäöüß-]+)\W*$", _I)


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    names = ctx.core._person_names()
    if m := _WHEN_ME.match(text):
        return _my_day(m["d"].lower(), ctx.person_name), None
    if m := _ME.match(text):
        return _me(ctx.person_name, m), None
    where = _WHERE.match(text)
    one = where or _ONE.match(text)
    name = next((n for n in names if one and n.lower() == one["n"].lower()), None)
    if not _WHO.match(text) and not name:
        return None, None
    known = people()
    if name:
        at = known.get(name.lower())
        if at is None:
            return f"Das weiß ich nicht, von {name} bekomme ich keinen Standort.", None
        if where:
            return f"{name} ist zu Hause." if at else f"{name} ist gerade unterwegs. Wo genau, weiß ich nicht.", None
        return f"Ja, {name} ist zu Hause." if at else f"Nein, {name} ist gerade unterwegs.", None
    home = [n for n in names if known.get(n.lower()) is True]
    away = [n for n in names if known.get(n.lower()) is False]
    rest = [n for n in names if known.get(n.lower()) is None]
    if not home and not away:
        return "Das weiß ich nicht, ich bekomme von niemandem den Standort.", None
    parts = []
    if home:
        parts.append(f"Zu Hause {'ist' if len(home) == 1 else 'sind'} {_join(home)}.")
    if away:
        parts.append(f"Unterwegs {'ist' if len(away) == 1 else 'sind'} {_join(away)}.")
    if rest:
        parts.append(f"Von {_join(rest)} weiß ich es nicht.")
    return " ".join(parts), None


SKILL = Skill(name="presence", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
