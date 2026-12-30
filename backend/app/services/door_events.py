"""Klingel und Bewegung aus Home Assistant: wann zuletzt, an welcher Stelle."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

_BELL = re.compile(r"(?:^|_)(?:ding|klingel\w*|doorbell)(?:_|$)")
_MOTION = re.compile(r"(?:^|_)(?:motion|bewegung\w*)(?:_|$)")


def states() -> list[dict[str, Any]]:
    from app.services.homeassistant_service import HomeAssistantService
    return HomeAssistantService().get_states() or []


def _split(s: dict[str, Any]) -> tuple[str, str]:
    domain, _, obj = str(s.get("entity_id") or "").partition(".")
    return domain, obj


def is_bell(s: dict[str, Any]) -> bool:
    domain, obj = _split(s)
    return domain in ("binary_sensor", "event") and ((s.get("attributes") or {}).get("device_class") == "doorbell" or bool(_BELL.search(obj)))


def is_motion(s: dict[str, Any]) -> bool:
    domain, obj = _split(s)
    return domain in ("binary_sensor", "event") and not is_bell(s) and ((s.get("attributes") or {}).get("device_class") == "motion" or bool(_MOTION.search(obj)))


def is_shop(s: dict[str, Any]) -> bool:
    """Tankstellen melden „geöffnet“ mit derselben Geräteklasse wie eine Haustür."""
    a = s.get("attributes") or {}
    return str(s.get("entity_id") or "").endswith("_status") or any(k in a for k in ("brand", "station_name", "opening_times", "house_number"))


_CAR_FACT = re.compile(r"^(?P<car>\w{2,}?)_(?:kilometerstand|gesamtkilometer|odometer|mileage|adblue\w*|tankfullstand|tankinhalt|fuel_level)$")
_CAR_PART = re.compile(r"\b(?:bei)?fahrert(?:ü|ue)r|\bmotorhaube|\bheckklappe|\bkofferraum|\btank(?:klappe|deckel)|\bschiebedach|\b(?:driver|passenger)s?\s+door|\b(?:bonnet|hood|trunk|tailgate|sunroof)\b"
                       r"|\b(?:tür|tuer|door)\s+(?:vorne|hinten|front|rear)\s+(?:links|rechts|left|right)\b|\b(?:front|rear)\s+(?:left|right)\s+door\b", re.IGNORECASE)
_OPENING = {"door", "window", "opening", "garage_door", "garage", "gate", "lock"}


def car_prefix(entity: str) -> str:
    """„garage_kombi_“ aus „sensor.garage_kombi_kilometerstand“, sonst leer."""
    domain, _, obj = entity.partition(".")
    m = _CAR_FACT.match(obj) if domain == "sensor" else None
    return f"{m['car']}_" if m else ""


def without_cars(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Alles außer Türen, Fenstern und Schlössern von Autos.

    Autos melden sie über die Cloud des Herstellers: Beim Aussteigen geht „Fahrertür offen“ hinaus, dann schläft der Wagen, und die Tür
    gilt noch Stunden später als offen, auch bei „verriegelt“ und frischem Zeitstempel (30.12.2026). Darum kümmert sich ``vehicles/doors.py``."""
    cars = tuple({p for s in rows if (p := car_prefix(str(s.get("entity_id") or "")))})

    def of_car(s: dict[str, Any]) -> bool:
        domain, obj = _split(s)
        a = s.get("attributes") or {}
        if domain != "lock" and not (domain in ("binary_sensor", "cover") and a.get("device_class") in _OPENING):
            return False
        return bool(cars) and obj.startswith(cars) or bool(_CAR_PART.search(f"{a.get('friendly_name') or ''} {obj.replace('_', ' ')}"))

    return [s for s in rows if not of_car(s)]


def _time(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def last(rows: list[dict[str, Any]]) -> tuple[datetime | None, bool]:
    """(letztes Ereignis, für die letzten 24 Stunden bekannt?).

    ``last_changed`` allein taugt nicht: Nach einem Neustart von Home Assistant steht dort die Startzeit."""
    from app.services.homeassistant_service import HomeAssistantService
    now, hits, covered = datetime.now(timezone.utc), [], False
    for s in rows:
        if _split(s)[0] == "event":
            hits.append(_time(s.get("state")))
        elif str(s.get("state")) == "on":
            hits.append(now)
            covered = True
        else:
            history = HomeAssistantService().provider.get_history(s["entity_id"], now - timedelta(hours=24), now, chunk_hours=24) or []
            covered = covered or bool(history)
            hits += [_time(h.get("last_changed")) for h in history if str(h.get("state")) == "on"]
    known = [h for h in hits if h]
    return (max(known) if known else None), covered


def between(rows: list[dict[str, Any]], start: datetime, end: datetime) -> list[datetime] | None:
    """Zeitpunkte zwischen ``start`` und ``end``; None, wenn Home Assistant dafür nichts aufgezeichnet hat."""
    from app.services.homeassistant_service import HomeAssistantService
    out, known = [], False
    for s in rows:
        history = HomeAssistantService().provider.get_history(s["entity_id"], start, end, chunk_hours=24) or []
        known = known or bool(history)
        event = _split(s)[0] == "event"
        out += [t for h in history if (t := _time(h.get("state") if event else h.get("last_changed"))) and start <= t < end and (event or str(h.get("state")) == "on")]
    return sorted(set(out)) if known else None


def when(at: datetime) -> str:
    """„gerade eben“, „vor 12 Minuten“, „heute um 14:05 Uhr“, „am 28.10. um 17:07 Uhr“"""
    from app.brain.tools import local_tz
    now = datetime.now(timezone.utc)
    minutes = int((now - at).total_seconds() // 60)
    if minutes < 2:
        return "gerade eben"
    if minutes < 60:
        return f"vor {minutes} Minuten"
    here, today = at.astimezone(local_tz()), now.astimezone(local_tz()).date()
    day = {0: "heute", 1: "gestern"}.get((today - here.date()).days) or f"am {here.day}.{here.month}."
    return f"{day} um {here:%H:%M} Uhr"
