"""Tagesrückblick: „Was war heute los?“, „Fass den Tag zusammen“.

Das Sprachmodell erfand dafür „Du hast viel Zeit mit der Familie verbracht“ (25.12.2026). Jetzt kommen alle Angaben aus den
Aufzeichnungen dieses Haushalts; das Modell formuliert höchstens."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta
from typing import Any

from . import week_review as W

_I = re.IGNORECASE
_ASK = re.compile(r"\btages(?:rückblick|bilanz)\b|\bfass\w*\b.*\b(?:den|unseren|meinen)\s+(?:heutigen\s+)?tag\b.*\bzusammen\b|\bwas\s+(?:war|ist|gab\s+es)\s+(?:(?:denn|so|hier|bei\s+uns|im\s+haus|zu\s*hause|alles)\s+)*heute\s+(?:(?:denn|so|hier|bei\s+uns|im\s+haus|zu\s*hause|alles)\s+)*(?:los|passiert)\b"
                  r"|\bwie\s+war\s+(?:der|unser|euer)\s+tag\s+(?:hier|bei\s+uns|im\s+haus|zu\s*hause)\b", _I)
_NOT = re.compile(r"\b(?:welt|nachrichten|politik|fußball|bundesliga|börse|gespräch|unterhaltung|in\s+(?:deutschland|der\s+stadt))\b", _I)


def wanted(text: str) -> bool:
    t = " ".join((text or "").split())
    return len(t) <= 90 and bool(_ASK.search(t)) and not _NOT.search(t)


def _power(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.modules.pv.today import today_energy
    from app.services import equipment
    e = today_energy(cfg) if equipment.meter(cfg) or equipment.solar(cfg) else None
    if not e:
        return []
    used, sun = float(e.get("house_kwh") or 0), float(e.get("pv_kwh") or 0) if equipment.solar(cfg) else 0.0
    out = [f"Bisher habt ihr {W._n(used, 1)} Kilowattstunden Strom verbraucht."] if used > 0.05 else []
    return out + ([f"Die Solaranlage hat {W._n(sun, 1)} Kilowattstunden geliefert."] if sun > 0.05 else [])


def _door(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    from app.services import door_events as D
    bells = [s for s in D.states() if D.is_bell(s)]
    if not bells:
        return []
    start = datetime(first.year, first.month, first.day, tzinfo=tz)
    clocks = list(dict.fromkeys(f"{h.astimezone(tz):%H:%M}" for h in D.between(bells, start, datetime.now(tz)) or []))
    return [f"Geklingelt hat es um {W._join(clocks[:4])} Uhr."] if clocks else []


def _dates(cfg: dict[str, Any], first: date, last: date, tz: Any) -> list[str]:
    if (cfg.get("calendar") or {}).get("enabled", True) is False:
        return []
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.summary_service import _parse_event_time, spoken_title
    names = []
    for ev in HomeAssistantProvider().get_events_upcoming(days=2, selected_calendars=(cfg.get("calendar") or {}).get("selected_calendars") or None) or []:
        raw = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
        try:
            at = _parse_event_time(raw, tz)
        except (TypeError, ValueError):
            continue
        if (title := spoken_title(ev.get("summary") or "")) and at.date() == first and title not in names:
            names.append(title)
    return [f"Im Kalender {'stand' if len(names) == 1 else 'standen'} {W._join([f'„{n}“' for n in names[:3]])}."] if names else []


SOURCES = (_dates, _power, W._robots, W._chores, W._machines, W._cars, _door)
_LEAD = ("Das war heute los.", "So war der Tag bei euch.", "Einmal der Tag im Überblick:")


def build(cfg: dict[str, Any] | None = None, now: datetime | None = None) -> str:
    from app.services import equipment
    from app.services.situation_service import now_local
    now = now or now_local()
    found = W.collect(SOURCES, cfg if cfg is not None else equipment.config(), now.date(), now.date(), now.tzinfo)
    if not found:
        return "Heute habe ich im Haus nichts Besonderes aufgezeichnet." if now.hour >= 11 else "Der Tag hat gerade erst angefangen, da gibt es noch nichts zu erzählen."
    return W.phrase(found, "den heutigen Tag", "plus:tag", random.choice(_LEAD), "")


def handle(text: str) -> str | None:
    if not wanted(text):
        return None
    from app.services import premium
    return build() if premium.has("week_review") else premium.refusal("week_review")
