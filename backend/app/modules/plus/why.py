"""„Warum ging das Licht an?“ Nennt Gewohnheit, Auftrag, Person oder sagt ehrlich, dass der Anlass außerhalb von Erika lag."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

_I = re.IGNORECASE
_ASK = re.compile(r"^\W*(?:(?:erika|und|aber|sag\s+mal|weißt\s+du|kannst\s+du\s+(?:mir\s+)?sagen|sag\s+mir)\W+)*(?:warum|wieso|weshalb|wodurch|wer|von\s+wem)\b", _I)
_NOT = re.compile(r"\b(?:nicht|nichts|kein\w*|wenn|falls|soll\w*|kann|kannst|könn\w*|darf\w*|muss\w*|würde\w*|erfunden|wird)\b", _I)
_LIGHT = re.compile(r"\b(?:\w*licht\w*|\w*lampen?|beleuchtung)\b", _I)
_OFF = re.compile(r"\b(?:aus|ausge\w+|dunkel|abgeschaltet|abgedreht|erloschen)\b", _I)
_ON = re.compile(r"\b(?:an|ein|ange\w+|einge\w+|brenn\w*|gebrannt|leuchte\w*|hell)\b", _I)
_RUNS = re.compile(r"\b(?:saug\w*|wisch\w*|mäh\w*|fähr\w*|fuhr|reinig\w*|putz\w*|läuft|lief|gestartet|startet\w*|los|losge\w+|unterwegs|gesaugt|gewischt|gemäht|gefahren|gereinigt|geputzt|geschickt)\b", _I)
_STOPS = re.compile(r"\b(?:zurück\w*|gestoppt|angehalten|abgebrochen|stopp\w*|hält|steht)\b", _I)
_ROBOT = re.compile(r"\b(?:\w*roboter|\w*sauger|mäher|er|der)\b", _I)
_ROOM = re.compile(r"\b(?:im|in\s+der|in\s+dem|am)\s+([\wäöüß]{3,}(?:zimmer|bad|küche|raum)|bad|küche|flur|keller|garage|garten|büro|diele|treppenhaus|terrasse|balkon)\b", _I)
_CLOCK = re.compile(r"\b(?:um|gegen|kurz\s+(?:vor|nach))\s+(?P<h>[01]?\d|2[0-3])(?::(?P<m>[0-5]\d))?(?:\s*uhr(?:\s+(?P<m2>[0-5]?\d)\b)?)?", _I)
BACK_H = 48
OWN_BEFORE, OWN_AFTER = timedelta(seconds=30), timedelta(seconds=3)       # so lange vor bzw. nach dem Ereignis zählt ein eigener Befehl
ROBOT_BEFORE = timedelta(minutes=6)
SAME_JOB = timedelta(minutes=25)       # Nachfüllen und Moppwaschen zwischendurch
GONE = {"unavailable", "unknown", ""}


def _utc(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _logbook(entities: list[str], start: datetime, end: datetime) -> list[dict[str, Any]] | None:
    from app.search.providers.homeassistant import HomeAssistantProvider
    found = HomeAssistantProvider()._get(f"/logbook/{quote(start.isoformat())}?end_time={quote(end.isoformat())}&entity={quote(','.join(entities))}")
    if not isinstance(found, list):
        return None
    out = [{**e, "at": _utc(e.get("when"))} for e in found if isinstance(e, dict) and e.get("state") is not None]
    return sorted((e for e in out if e["at"]), key=lambda e: e["at"])


def _when(at: datetime, now: datetime) -> str:
    local = at.astimezone(now.tzinfo)
    days = (now.date() - local.date()).days
    return f"{ {0: '', 1: 'gestern '}.get(days, 'vorgestern ') }um {local:%H:%M} Uhr"


def window(text: str, now: datetime) -> tuple[datetime, datetime, datetime | None]:
    """(von, bis, genannte Uhrzeit)"""
    day, start, end = now.replace(hour=0, minute=0, second=0, microsecond=0), now - timedelta(hours=BACK_H), now
    if re.search(r"\b(?:heute|letzte)\s+nacht\b", text, _I):
        start, end = day - timedelta(hours=2), min(now, day + timedelta(hours=7))
    elif re.search(r"\bgestern\b", text, _I):
        start, end = day - timedelta(days=1), day
    elif re.search(r"\bheute\b", text, _I):
        start = day
    m = _CLOCK.search(text)
    if not m:
        return start, end, None
    at = day.replace(hour=int(m["h"]), minute=int(m["m"] or m["m2"] or 0))
    if start < day and end <= day:
        at -= timedelta(days=1)
    while at > now:
        at -= timedelta(hours=12) if at.hour >= 12 and int(m["h"]) < 12 else timedelta(days=1)
    if int(m["h"]) < 12 and at + timedelta(hours=12) <= now and re.search(r"\b(?:abends?|nachmittags?)\b", text, _I):
        at += timedelta(hours=12)
    return start, end, at


def _own(row: dict[str, Any], robot: bool = False) -> str:
    """Ein eigener Befehl als Nebensatz-freier Satz."""
    who, detail = row["who"], str(row["detail"]).strip().rstrip(".!")
    kind = row["kind"]
    if kind == "habit":
        return f"Das war ich, weil ihr mir diese Gewohnheit überlassen habt: {detail}." if detail else "Das war ich, es gehört zu euren Gewohnheiten."
    if kind == "holiday":
        return "Das war ich. Im Urlaubsmodus schalte ich Licht, damit das Haus bewohnt aussieht."
    if kind == "watch":
        return f"Das war ich, denn dafür habe ich einen Auftrag: {detail}." if detail else "Das war ich, dafür hatte ich einen Auftrag."
    if kind == "plan":
        return "Das war ich, es war für diese Uhrzeit geplant."
    if kind == "display":
        return "Das hat jemand am Display angetippt."
    if kind == "app":
        return f"Das hat {who} in der App {'gestartet' if robot else 'geschaltet'}." if who else f"Das hat jemand in der App {'gestartet' if robot else 'geschaltet'}."
    if kind == "chat":
        return f"Darum hat {who} mich gebeten." if who else "Darum hat mich jemand gebeten."
    return "Das war ich."


def _pattern(events: list[dict[str, Any]], entity: str) -> int | None:
    """Geht das Licht immer wieder nach derselben kürzesten Zeit aus? → Minuten. Das spricht für einen Bewegungsmelder oder Timer in einer anderen App.
    Neue Bewegung verlängert die Zeit, deshalb zählen nicht alle Male, sondern wie oft die kürzeste genau gleich wiederkehrt."""
    spans, on = [], None
    for e in events:
        if e["entity_id"] != entity:
            continue
        if e["state"] == "on":
            on = on or e["at"]
        elif e["state"] == "off" and on:
            spans.append((e["at"] - on).total_seconds())
            on = None
    last = spans[-12:]
    same = [s for s in last if s - min(last) <= 5]
    return max(1, round(min(last) / 60)) if len(same) >= 3 and len(same) * 3 >= len(last) and min(last) >= 50 else None


def _family(lamp: dict[str, Any], lights: list[dict[str, Any]]) -> set[str]:
    eid = lamp["entity_id"]
    mine = {eid, *(str(m) for m in lamp.get("members") or [])}
    return mine | {x["entity_id"] for x in lights if mine & {str(m) for m in x.get("members") or []} and (eid in (x.get("members") or []) or set(map(str, x["members"])) <= mine)}


def _reason(event: dict[str, Any], events: list[dict[str, Any]], family: set[str], on: bool) -> str:
    from app.services import switch_log
    from .habits import by_automation
    at, wanted = event["at"], ("turn_on", "toggle") if on else ("turn_off", "toggle")
    own = [r for r in switch_log.rows(family, at - OWN_BEFORE, at + OWN_AFTER) if r["service"] in wanted]
    if own:
        return _own(own[-1])
    # Eine Gruppe folgt ihrer Lampe: Der Anlass steht bei der Lampe
    root = event
    for _ in range(3):
        parent = next((e for e in reversed(events) if e["entity_id"] == root.get("context_entity_id") and e is not root and abs((e["at"] - root["at"]).total_seconds()) < 3), None)
        if parent is None:
            break
        root = parent
    if by_automation(root):
        name = str(root.get("context_name") or root.get("context_entity_id_name") or "").strip()
        return f"Das war die Automation „{name}“ in Home Assistant." if name else "Das war eine Automation in Home Assistant."
    if root.get("context_user_id"):
        return "Der Befehl kam über Home Assistant, aber nicht von mir."
    before = next((e for e in reversed(events) if e["entity_id"] == root["entity_id"] and e["at"] < root["at"]), None)
    if on and before is not None and str(before["state"]) in GONE:
        return "Die Lampe war kurz ohne Verbindung oder ohne Strom und meldet sich seitdem wieder als an. Geschaltet hat sie vermutlich niemand."
    minutes = _pattern(events, root["entity_id"])
    if minutes:
        return (f"Von mir oder Home Assistant kam kein Befehl. Es geht aber immer wieder nach etwa {'einer Minute' if minutes == 1 else f'{minutes} Minuten'} aus, "
                "das sieht nach einem Bewegungsmelder oder einem Timer in einer anderen App aus.")
    return "Von mir oder Home Assistant kam kein Befehl. Dann war es der Schalter an der Wand, eine Fernbedienung oder die App des Lampenherstellers."


def light(text: str, now: datetime) -> str | None:
    from app.modules.lights.service import LightService
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.integration_config_service import IntegrationConfigService
    lights = LightService().list_lights(IntegrationConfigService().get_config())
    plain = re.sub(_CLOCK, " ", _ASK.sub(" ", text))
    plain = re.sub(r"\b(?:gestern|heute|morgens?|abends?|abend|nacht|vorhin|gerade|eben|plötzlich|einfach|hast|hat|haben|ist|war|ging|geht|gegangen|denn|eigentlich|brenn\w*|leuchte\w*|angemacht|ausgemacht|angegangen|ausgegangen|hell|dunkel)\b", " ", plain, flags=_I)
    named = HomeAssistantProvider()._find_lights(plain, lights)
    if not named and not _LIGHT.search(text):
        return None
    if not lights:
        return None
    if not named and (room := _ROOM.search(plain)):
        return f"Für {room[1][0].upper()}{room[1][1:]} kenne ich kein Licht."
    members = {str(m) for x in lights for m in x.get("members") or []}
    pool = named[:3] or [x for x in lights if x["entity_id"] not in members]
    on = not _OFF.search(text)
    start, end, clock = window(text, now)
    families = {x["entity_id"]: _family(x, lights) for x in pool}
    events = _logbook(sorted(set().union(*families.values())), start, end)
    if events is None:
        return "Das kann ich gerade nicht nachsehen, Home Assistant antwortet nicht."
    want = "on" if on else "off"
    hits = [e for e in events if e["entity_id"] in families and e["state"] == want]
    # Nur echte Wechsel: „an“ nach „an“ ist bloß eine Meldung
    hits = [e for e in hits if next((p["state"] for p in reversed(events) if p["entity_id"] == e["entity_id"] and p["at"] < e["at"]), None) != want]
    if clock:
        hits = sorted((e for e in hits if abs(e["at"] - clock) <= timedelta(minutes=45)), key=lambda e: abs(e["at"] - clock))[:1]
    names = {x["entity_id"]: " ".join(str(x["name"]).split()) for x in pool}
    if not hits:
        label = f" ({names[named[0]['entity_id']]})" if named else ""
        if named and not clock and start <= now - timedelta(hours=BACK_H - 1) and str(named[0].get("state")) == want:
            return f"Das Licht{label} ist schon seit über zwei Tagen {'an' if on else 'aus'}, so weit schaue ich nicht zurück."
        return f"In dieser Zeit ist kein Licht {'an' if on else 'aus'}gegangen{label}."
    event = hits[-1]
    lamp = next(x for x in pool if x["entity_id"] == event["entity_id"])
    verb = f"ging {_when(event['at'], now)} {'an' if on else 'aus'}"
    return f"Das Licht {names[lamp['entity_id']]} {verb}. {_reason(event, events, families[lamp['entity_id']], on)}"


def robot(text: str, now: datetime) -> str | None:
    from app.services import switch_log
    from app.services.robot_service import RobotService
    from app.services.integration_config_service import IntegrationConfigService
    robots = [(str(r.get("entity_id")), " ".join(str(r.get("name") or "").split()), str(r.get("state") or "")) for r in RobotService().list_robots_with_config(IntegrationConfigService().get_config())]
    low = text.lower()
    named = [r for r in robots if r[1] and any(len(w) >= 3 and re.search(rf"\b{re.escape(w)}\b", low) for w in r[1].lower().split())]
    if not named and not _ROBOT.search(text):
        return None
    pool = named or [r for r in robots if r[0].startswith("lawn_mower.") == bool(re.search(r"mäh", low))] or robots
    if not pool:
        return None
    start, end, clock = window(text, now)
    events = _logbook([r[0] for r in pool], start, end)
    if events is None:
        return "Das kann ich gerade nicht nachsehen, Home Assistant antwortet nicht."
    starts: list[dict[str, Any]] = []
    for eid in {r[0] for r in pool}:
        idle: datetime | None = None
        running = False
        for e in (x for x in events if x["entity_id"] == eid):
            if e["state"] in ("cleaning", "mowing"):
                if not running and (idle is None or e["at"] - idle > SAME_JOB):
                    starts.append(e)
                running = True
            elif e["state"] in ("docked", "idle"):
                if running:
                    idle = e["at"]
                running = False
    if clock:
        starts = sorted((e for e in starts if abs(e["at"] - clock) <= timedelta(minutes=45)), key=lambda e: abs(e["at"] - clock))[:1]
    if not starts:
        return f"In dieser Zeit ist {pool[0][1] if len(pool) == 1 else 'kein Roboter'}{' nicht' if len(pool) == 1 else ''} losgefahren."
    event = max(starts, key=lambda e: e["at"])
    name = next(r[1] for r in pool if r[0] == event["entity_id"])
    own = [r for r in switch_log.rows({event["entity_id"]}, event["at"] - ROBOT_BEFORE, event["at"] + timedelta(seconds=20)) if r["service"] in ("start", "start_mowing", "vacuum_clean_segment")]
    from .habits import by_automation
    why = _own(own[-1], True) if own else "Das war eine Automation in Home Assistant." if by_automation(event) else "Der Befehl kam über Home Assistant, aber nicht von mir." if event.get("context_user_id") \
        else "Von mir kam kein Auftrag. Dann war es ein Zeitplan in der App des Herstellers, ein Start dort oder die Taste am Gerät."
    return f"{name} ist {_when(event['at'], now)} losgefahren. {why}"


def asks(text: str) -> str:
    """"light", "robot" oder leer"""
    t = " ".join((text or "").split())
    if not _ASK.search(t) or len(t.split()) > 16 or _NOT.search(t) or not (_ON.search(t) or _OFF.search(t) or _RUNS.search(t)):
        return ""
    if _LIGHT.search(t):
        return "light"
    if _RUNS.search(t) and not _STOPS.search(t):
        return "robot"
    return "name" if re.search(r"\b(?:an|aus|ein|(?:an|aus)ge(?:macht|gangen|schaltet)|eingeschaltet)\W*$", t, _I) else ""


def handle(text: str) -> str | None:
    from app.services import premium
    from app.services.situation_service import now_local
    kind = asks(text)
    if not kind:
        return None
    own = re.search(r"\bhast\s+du\b", text, _I)
    if not premium.has("why"):
        return None if own or kind == "name" else premium.refusal("why")
    return robot(text, now_local()) if kind == "robot" else light(text, now_local())
