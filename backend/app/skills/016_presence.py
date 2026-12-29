"""„Wer ist zu Hause?“, „Ist Lina schon da?“ — aus den Personen in Home Assistant.

Die Websuche lieferte auf „Wer ist zu Hause?“ ein Lied von Adel Tawil."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_HOME = r"(?:zu\s?hause|daheim|da|im\s+haus)"
_FILL = r"(?:(?:denn|gerade|eigentlich|noch|schon|jetzt|alles?|aktuell|momentan|wieder|nun|endlich)\s+)*"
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
_BACK = rf"(?:{_HOME}|zurück)"
_ME = re.compile(rf"^\W*(?:erika\W+)?(?:(?:weißt|siehst|merkst)\s+du\W+(?:{_FILL})ob\s+ich\s+{_FILL}(?P<p1>{_OUT}|{_BACK})\s+bin|bin\s+ich\s+{_FILL}(?P<p2>{_OUT}|{_BACK})(?:\s+oder\s+(?:nicht|{_OUT}|{_HOME}))?"
                 rf"|(?P<long>seit\s+wann|wie\s+lange)\s+bin\s+ich\s+{_FILL}(?P<p3>{_OUT}|{_BACK})|(?P<where>wo\s+bin\s+ich)(?:\s+(?:gerade|jetzt|eigentlich))*)\W*$", _I)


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
    start = f" seit {_stamp(got[1], datetime.now(local_tz()))}" if got else ""
    if got and not home and m["p3"] and not re.fullmatch(_OUT, m["p3"], _I):
        return _no_wifi(person, got[1])
    asked = m["p1"] or m["p2"]
    begin = "" if not asked else "Ja, d" if bool(re.fullmatch(_OUT, asked, _I)) != home else "Nein, d"
    said = f"{begin or 'D'}u bist{start} {'zu Hause' if home else 'unterwegs'}."
    if got and not home and asked and not re.fullmatch(_OUT, asked, _I):
        said = f"{said[:-1]}, zumindest ist dein Handy seitdem nicht im WLAN."
    if m["where"] and not home:
        said += " Wo genau, weiß ich nicht."
    return said


def _stamp(at: datetime, now: datetime) -> str:
    at = at.astimezone(now.tzinfo)
    days = (now.date() - at.date()).days
    return f"{'' if not days else 'gestern ' if days == 1 else f'dem {at.day}.{at.month}. '}{at:%H:%M} Uhr"


def _changes(person: str) -> list[tuple[bool, datetime]]:
    """Alle gemerkten Wechsel, der älteste zuerst."""
    from app.modules.presence import service as phones
    now = datetime.now(timezone.utc)
    rows = phones.history(person, now - timedelta(days=phones.KEEP_DAYS), now + timedelta(seconds=1))
    return [(r["state"] == "home", datetime.fromisoformat(r["last_changed"])) for r in rows]


def _no_wifi(person: str, since: datetime) -> str:
    """Wer fragt „seit wann bin ich wieder da?“, ist da. Ohne WLAN am Handy kann Erika das nicht merken (29.12.2026)."""
    from app.brain.tools import local_tz
    now = datetime.now(local_tz())
    came = next((at for home, at in reversed(_changes(person)) if home), None)
    before = f" Davor warst du ab {_stamp(came, now)} zu Hause." if came and came < since else ""
    return f"Dein Handy ist seit {_stamp(since, now)} nicht im WLAN, deshalb habe ich dich noch als unterwegs.{before} Schau mal, ob das WLAN am Handy an ist."


_DAY = r"(?:(?P<d>heute|gestern|vorgestern)\s+)?"
# „Wann bin ich wieder zu Hause?“ fragt nach der Zukunft und gehört nicht hierher
_CAME = re.compile(rf"^\W*(?:erika\W+)?(?:wann|um\s+wie\s?viel\s+uhr)\s+(?:(?P<b>bin)|war)\s+ich\s+{_FILL}{_DAY}{_FILL}"
                   rf"(?(b)(?:(?:nach\s+hause|zu\s?hause)\s+(?:zurück\s?|an)?gekommen|(?:heim|zurück)\s?gekommen)|(?:zurück|wieder\s+{_HOME}))\W*$", _I)
_LEFT = re.compile(rf"^\W*(?:erika\W+)?(?:wann|um\s+wie\s?viel\s+uhr)\s+bin\s+ich\s+{_FILL}{_DAY}{_FILL}(?:(?:von\s+zu\s?hause|aus\s+dem\s+haus)\s+)?(?:(?:los|weg)\s?(?:gegangen|gefahren)|los|weg|(?:aus\s+dem\s+haus)\s+gegangen)\W*$", _I)
_WAS = re.compile(rf"^\W*(?:erika\W+)?(?:(?P<how>wie\s+lange)\s+|(?P<when>wann)\s+|(?:weißt|merkst)\s+du\W+(?:{_FILL})(?:ob|dass)\s+ich\s+(?P<sub>))?(?(sub)|war\s+ich\s+){_FILL}{_DAY}{_FILL}(?P<o>{_OUT})(?(sub)\s+war)\W*$", _I)


def _span(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    parts = ([f"{h} Stunde{'' if h == 1 else 'n'}"] if h else []) + ([f"{m} Minute{'' if m == 1 else 'n'}"] if m or not h else [])
    return " und ".join(parts)


def _trips(person: str | None, text: str) -> str | None:
    """„Wann bin ich heimgekommen?“, „War ich heute unterwegs?“ aus den gemerkten Wechseln."""
    from app.brain.tools import local_tz
    from app.modules.presence import service as phones
    kind, m = next(((k, x) for k, rx in (("came", _CAME), ("left", _LEFT), ("was", _WAS)) if (x := rx.match(text))), (None, None))
    if not m:
        return None
    got = phones.current(person) if person else None
    if not got:
        return None if kind == "was" and m["d"] in ("gestern", "vorgestern") else "Das weiß ich nicht, von dir bekomme ich keinen Standort." if person else "Ich weiß gerade nicht, wer fragt. In der App mit deinem Handy kann ich es dir sagen."
    now = datetime.now(local_tz())
    word = (m["d"] or "").lower()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days={"gestern": 1, "vorgestern": 2}.get(word, 0))
    changes = _changes(person)
    first = changes[0][1] if changes else now
    if kind != "was":
        if kind == "came" and not got[0] and word in ("", "heute"):
            return _no_wifi(person, got[1])
        hits = [at for i, (home, at) in enumerate(changes) if i and home == (kind == "came") and (not word or day <= at.astimezone(day.tzinfo) < day + timedelta(days=1))]
        if not hits:
            return f"Dass du {word + ' ' if word else ''}{'nach Hause gekommen' if kind == 'came' else 'weggegangen'} bist, habe ich nicht mitbekommen."
        at = hits[-1].astimezone(day.tzinfo)
        ago = (now.date() - at.date()).days
        return f"Du bist {('heute', 'gestern', 'vorgestern')[ago] if ago < 3 else f'am {at.day}.{at.month}.'} um {at:%H:%M} Uhr {'nach Hause gekommen' if kind == 'came' else 'losgegangen'}."
    if not word and m["how"]:
        if not got[0]:
            return f"Du bist seit {_stamp(got[1], now)} unterwegs, das sind {_span(int((now - got[1]).total_seconds() // 60))}."
        left = next((at for home, at in reversed(changes[1:]) if not home), None)
        if left:
            return f"Zuletzt warst du {_span(int((got[1] - left).total_seconds() // 60))} unterwegs, bis {_stamp(got[1], now).removeprefix('dem ')}."
    word = word or "heute"
    begin, end = max(day, first.astimezone(day.tzinfo)), min(now, day + timedelta(days=1))
    if begin >= end:
        return f"Das weiß ich nicht, für {word} habe ich mir nichts gemerkt."
    out = _gaps(spans(phones.history(person, begin, end), begin, end), begin, end)
    if not out:
        return f"Nein, {word} warst du die ganze Zeit zu Hause."
    total = f" Zusammen sind das {_span(sum(int((b - a).total_seconds() // 60) for a, b in out))}." if m["how"] or len(out) > 1 else ""
    if out == [(begin, end)]:
        return f"{word.capitalize()} warst du die ganze Zeit unterwegs."
    return f"{'' if m['how'] or m['when'] else 'Ja, '}{word if not (m['how'] or m['when']) else word.capitalize()} warst du {_times(out, begin, end)} unterwegs.{total}"


def _gaps(home: list[tuple[datetime, datetime]], begin: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    points = [begin, *(t for pair in home for t in pair), end]
    return [(a, b) for a, b in zip(points[::2], points[1::2]) if b - a >= timedelta(minutes=2)]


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
    if said := _trips(getattr(ctx, "person_name", None), text):
        return said, None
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
