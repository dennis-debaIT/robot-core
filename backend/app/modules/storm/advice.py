"""Was ist bei euch zu tun? Nur, was Erika wirklich sieht; dazu höchstens ein allgemeiner Rat."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from .alerts import Alert

WET = ("storm", "thunder", "rain", "snow")
_AWNING = re.compile(r"markise|awning|sonnensegel", re.I)
_LID = re.compile(r"fenster|window|dachluke|\bluke|klappe", re.I)
GENERAL = {"storm": "Sichert, was draußen wegfliegen kann.", "thunder": "Bleibt dann am besten drinnen.", "rain": "Schaut nach Kellerfenstern und Abläufen.",
           "snow": "Plant mehr Zeit für den Weg ein.", "ice": "Plant mehr Zeit für den Weg ein und denkt ans Streuen.", "frost": "Denkt an Wasserleitungen und Pflanzen draußen.",
           "heat": "Haltet tagsüber Fenster und Rollläden zu und trinkt genug."}


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]


def open_now(states: list[dict[str, Any]]) -> list[str]:
    """Offene Fenster, Türen, Tore und ausgefahrene Markisen, mit ihren Namen. Autotüren zählen nicht."""
    from app.services.door_events import without_cars
    from app.services.insight_service import InsightService
    out = []
    for s in without_cars(states):
        eid, a = str(s.get("entity_id") or ""), s.get("attributes") or {}
        name, dc, state = str(a.get("friendly_name") or eid), str(a.get("device_class") or ""), str(s.get("state") or "")
        domain = eid.split(".", 1)[0]
        if domain == "binary_sensor" and state == "on" and (dc in ("window", "door", "garage_door") or dc == "opening" and InsightService._OPENING_RE.search(f"{eid} {name}".lower())) \
                or domain == "cover" and state == "open" and (dc in ("garage", "door", "gate", "window", "awning") or _AWNING.search(f"{eid} {name}")):
            if name not in out:
                out.append(name)
    return out


def _still_open(states: list[dict[str, Any]], kind: str) -> str:
    names = open_now(states)
    if kind not in ("storm", "thunder"):
        names = [n for n in names if not _AWNING.search(n)] if kind == "ice" else names
    if not names:
        return ""
    more = f" und {len(names) - 4} weitere" if len(names) > 4 else ""
    return f"Noch offen: {', '.join(names[:4])}{more}." if more else f"Noch offen: {_and(names)}."


def _mower(cfg: dict[str, Any]) -> str:
    from app.services import equipment
    busy = [str(r.get("name") or "") for r in equipment.robots(cfg, "lawn_mower") if {str(r.get(k) or "").lower() for k in ("state", "base_state")} & {"mowing", "cutting", "edgecut"}]
    return f"{_and(busy)} {'mäht' if len(busy) == 1 else 'mähen'} gerade noch." if busy else ""


def _bins(cfg: dict[str, Any], a: Alert, tz: Any) -> str:
    """Nur bei Wind: Leere Tonnen fliegen um. Ohne Plus liefert der Abfallkalender nichts."""
    if a.kind not in ("storm", "thunder") or not (cfg.get("waste") or {}).get("enabled"):
        return ""
    from app.modules.waste.service import WasteService
    first = a.start.astimezone(tz).date()
    last = (a.end or a.start + timedelta(hours=12)).astimezone(tz).date()
    hit = [b for b in WasteService().get_display_data(cfg).get("bins") or [] if first.isoformat() <= str(b.get("date"))[:10] <= last.isoformat()]
    if not hit:
        return ""
    return f"In der Zeit wird abgeholt: {_and(list(dict.fromkeys(str(b.get('label') or 'Tonne') for b in hit)))}. Stellt die Tonnen windgeschützt."


def _date(a: Alert, now: datetime, tz: Any) -> str:
    """Der nächste Termin in dieser Zeit, wie er auch am Display steht."""
    if a.kind not in ("ice", "snow") and not (a.kind in ("storm", "thunder") and a.rank >= 2):
        return ""
    from app.modules.calendar.router import get_calendar
    end = a.end or a.start + timedelta(hours=12)
    for day in (get_calendar() or {}).get("days") or []:
        for e in day.get("events") or []:
            if e.get("is_allday") or not e.get("time") or not e.get("title"):
                continue
            try:
                at = datetime.fromisoformat(f"{day['date_key']}T{e['time']}").replace(tzinfo=tz)
            except (KeyError, ValueError):
                continue
            if max(a.start, now) <= at <= end:
                return f"In die Zeit fällt „{str(e['title'])[:60]}“ um {e['time']} Uhr."
    return ""


def _try(fn: Any, *args: Any) -> str:
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 — die Warnung selbst ist wichtiger
        return ""


def tips(a: Alert, cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime, tz: Any) -> list[str]:
    near = a.start - now <= timedelta(hours=6)
    own = [x for x in ((_try(_still_open, states, a.kind) if a.kind in WET and near else ""), _try(_bins, cfg, a, tz), _try(_date, a, now, tz)) if x]
    return [*own, *([g] if (g := GENERAL.get(a.kind)) else [])]


def last_call(kinds: set[str], cfg: dict[str, Any], states: list[dict[str, Any]]) -> str:
    """Kurz bevor es losgeht: nur, wenn wirklich noch etwas offen steht oder draußen fährt."""
    wet = [k for k in WET if k in kinds]
    return " ".join(x for x in (_try(_still_open, states, wet[0]), _try(_mower, cfg)) if x) if wet else ""
