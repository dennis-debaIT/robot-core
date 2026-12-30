"""„Wenn Willi fertig ist, soll er danach den Flur saugen.“

Ein Auftrag, der wartet, bis ein Roboter seine laufende Reinigung beendet hat, und dann ihn oder einen anderen losschickt.
Fertig heißt: Auftrag abgeschlossen, zurück an der Station, Wischpads gewaschen und Staub abgesaugt. Eine Ladepause mitten in der
Reinigung zählt nicht. ``params``: entity_id und name (auf wen gewartet wird), action (robot_clean), until (danach wird aufgegeben)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

KIND = "robot_after"
PATIENCE = timedelta(hours=12)
HOLD_S = 50                       # so lange muss er fertig sein: Zwischen zwei Schritten steht er manchmal kurz still
TRIES = 3

_I = re.IGNORECASE
_DONE = frozenset({"docked", "charging", "charging_completed", "idle"})
_NOTHING = ("", "unavailable", "unknown", "none")
_STATION = frozenset({"washing", "clean_add_water", "auto_emptying", "emptying", "returning", "returning_to_wash", "washing_paused", "paused"})
_COND = re.compile(r"\b(?:wenn|sobald|nachdem|falls)\s+(?P<c>[^,.!?]{2,60}?)\s+(?P<d>fertig|durch|zurück|ge(?:saugt|wischt|putzt|reinigt))\b(?:\s+(?:ist|sind|hat|haben|wird|wurde))*", _I)
_NEXT = re.compile(r"\b(?:danach|anschließend|hinterher|im\s+anschluss|als\s+nächstes)\b", _I)
_HIM = re.compile(r"\b(?:ihn|er)\b", _I)
_ONLY_HIM = re.compile(r"^(?:er|der)(?:\s+(?:da|hier|damit|dort|jetzt|gerade|mit\s+.+))?$", _I)
_GENERIC = re.compile(r"\b(?:\w*roboter|\w*sauger)\b", _I)


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def describe(p: dict[str, Any]) -> str:
    return f"{p.get('name')} fertig ist"


_slugs: dict[str, str] = {}


def _slug(entity: str, ha: Any) -> str:
    """„vacuum.berta_berta“ hat Sensoren, die mit „berta“ beginnen."""
    if entity not in _slugs:
        from app.services.robot_service import RobotService
        ids = {str(s.get("entity_id")) for s in ha.get_states() or []}
        if not ids:
            return entity.partition(".")[2]
        _slugs[entity] = RobotService._resolve_robot_slug(entity.partition(".")[2], ids) if any(i.endswith("_task_status") for i in ids) else ""
    return _slugs[entity]


def busy(entity: str, ha: Any = None) -> bool | None:
    """Arbeitet er noch? None, wenn er gerade nicht erreichbar ist."""
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService()
    st = ha.get_state(entity) or {}
    state, a = str(st.get("state") or "").lower(), st.get("attributes") or {}
    if state in _NOTHING:
        return None
    if state not in _DONE or any(a.get(k) for k in ("cleaning_paused", "washing", "returning_to_wash", "returning_to_empty")):
        return True
    if not (slug := _slug(entity, ha)):
        return False                              # andere Marke: dort zählt nur der Zustand des Roboters
    more = {k: str((ha.get_state(f"sensor.{slug}_{k}") or {}).get("state") or "").lower() for k in ("task_status", "state")}
    return more["task_status"].endswith("cleaning") or "paused" in more["task_status"] or more["state"] in _STATION


def at_station(entity: str, ha: Any = None) -> bool:
    """Die Räume sind fertig, er fährt nur noch heim, wäscht die Wischpads oder saugt den Staub ab. Das dauert einige Minuten."""
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService()
    if not (slug := _slug(entity, ha)):
        return False
    return str((ha.get_state(f"sensor.{slug}_task_status") or {}).get("state") or "").lower() == "completed" and bool(busy(entity, ha))


def _working(robots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in robots if busy(r["entity_id"])]


def parse(text: str, vacuums: list[dict[str, Any]], core: Any, configs: dict[str, Any] | None = None) -> tuple[dict[str, Any], str] | str | None:
    """→ (Roboter, auf den gewartet wird; der restliche Auftrag), eine Rückfrage oder None, wenn der Satz etwas anderes meint."""
    q = " ".join((text or "").split())

    def has_room(r: dict[str, Any], words: str) -> bool:
        return any(core._room_in_text(str(x.get("name") or ""), words.lower()) for x in ((configs or {}).get(r["entity_id"]) or {}).get("rooms") or [])

    if m := _COND.search(q):
        c = m["c"].strip()
        rest = f"{q[:m.start()].strip(' ,.')} {q[m.end():].strip(' ,.')}".strip()
        pick = core._robots_named(c, vacuums)
        if not pick:
            pronoun = _ONLY_HIM.match(c) and m["d"].lower() != "zurück"
            if not pronoun and not _GENERIC.search(c) and not any(has_room(r, c) for r in vacuums):
                return None                       # „wenn die Waschmaschine fertig ist“
            pick = _working(vacuums) if pronoun or _GENERIC.search(c) else [r for r in _working(vacuums) if has_room(r, c)]
            if not pick and len(vacuums) == 1:
                pick = vacuums
            if not pick:
                return "Gerade ist kein Saugroboter unterwegs, auf den ich warten könnte. Sag mir einfach, welchen Raum ich reinigen lassen soll."
        if len(pick) > 1:
            names = [r["name"] for r in pick]
            return f"Auf wen soll ich warten, {' oder '.join(names)}? Sag zum Beispiel: Wenn {names[0]} fertig ist, saug die Küche."
    else:
        from app.services import robot_speech
        if not _NEXT.search(q) or all(robot_speech.mode_words(q)) or core._robot_later(q.lower()) or re.search(r"\b(?:bevor|bis|wer|was|wann|warum|wie)\b", q, _I):
            return None                           # „saug und wisch danach“ ist die Reinigungsart
        named, out = core._robots_named(q, vacuums), _working(vacuums)
        pick = [r for r in named if r in out] if named else [r for r in out if _HIM.search(q) or has_room(r, q)]
        if len(pick) != 1:
            return None
        rest = q
    from app.services import robot_speech
    rest = " ".join(re.sub(r"\bnoch\b|(?<!und )" + _NEXT.pattern, " ", rest, flags=_I).split())
    if not rest or robot_speech.steer(rest.lower()):
        return None
    rest = _HIM.sub(pick[0]["name"], rest, count=1)
    # „…, soll er den Flur saugen“ und „kannst du … ?“ sind hier Aufträge, keine Fragen
    rest = re.sub(r"^\W*(?:erika\W+)?(?:(?:bitte|dann)\s+)*(?:kannst|könntest|würdest|magst)\s+du\s+(?:bitte\s+)?", "", rest, flags=_I).rstrip(" ?")
    for r in core._robots_named(rest, vacuums):
        rest = re.sub(rf"^(?:dann\s+)?(soll\w*|kann|darf|muss)\s+({'|'.join(map(re.escape, sorted([r['name'], *r['name'].split()], key=len, reverse=True)))})\b", r"\2 \1", rest, flags=_I)
    return pick[0], rest


def plan(waits_for: dict[str, Any], action: dict[str, Any], what: str, person: str | None) -> None:
    from .service import create
    create(KIND, {"entity_id": waits_for["entity_id"], "name": waits_for["name"], "until": (_utc() + PATIENCE).isoformat(), "action": action},
           f"{action['name']}: {what}", person, days=1)


def drop(entity: str) -> int:
    """Wer angehalten oder heimgeschickt wird, soll danach nicht von allein wieder losfahren."""
    from .service import active, cancel_id
    return sum(cancel_id(w["id"]) for w in active() if w["kind"] == KIND and entity in (w["params"].get("entity_id"), w["params"]["action"].get("entity_id")))


def take_back(person: str | None) -> bool:
    """„Doch nicht“ gleich nach dem Auftrag."""
    from .service import active, cancel_id
    mine = [w for w in active() if w["kind"] == KIND and str(w.get("person_name") or "").lower() == (person or "").lower()
            and _utc() - datetime.fromisoformat(w["created_at"]) < timedelta(minutes=4)]
    return bool(mine) and cancel_id(mine[-1]["id"])


def check(w: dict[str, Any], earlier: set[str]) -> int:
    """``earlier``: Roboter, für die in dieser Runde schon ein älterer Auftrag ansteht. Mehrere laufen nacheinander."""
    from .service import _fire, _note, run_robot_clean
    p, st, now = w["params"], dict(w.get("state") or {}), _utc()
    action, first = p["action"], p["entity_id"]
    who = {first, action["entity_id"]}
    plain = {**w, "params": {k: v for k, v in p.items() if k != "action"}}
    if now >= datetime.fromisoformat(p["until"]):
        return _fire(plain, f"{p['name']} ist in zwölf Stunden nicht fertig geworden, ich habe {'ihn' if action['entity_id'] == first else action['name']} nicht losgeschickt")
    waiting = bool(who & earlier)
    earlier |= who
    if waiting:
        if st:
            _note(w, None, state={})
        return 0
    works = [busy(e) for e in who]
    if any(x is None for x in works):
        _note(w, "gerade nicht erreichbar", state={k: v for k, v in st.items() if k == "tries"})
        return 0
    if any(works):
        if st.get("tries") and busy(action["entity_id"]):       # der letzte Versuch kam verspätet an
            return _fire(plain, _said(p, action))
        _note(w, f"{p['name']} macht sich an der Station noch sauber" if at_station(first) else f"{p['name']} arbeitet noch", state={})
        return 0
    if not st.get("done"):
        _note(w, f"{p['name']} ist fertig", state={**st, "done": now.isoformat()})
        return 0
    if (now - datetime.fromisoformat(st["done"])).total_seconds() < HOLD_S:
        return 0
    tries = int(st.get("tries") or 0) + 1
    _note(w, f"Versuch {tries}", state={"tries": tries, "done": now.isoformat()})     # erst merken, dann losschicken
    from app.services import switch_log
    with switch_log.because("watch", str(w["text"])):
        text, started = run_robot_clean(action)
    if started:
        return _fire(plain, _said(p, action))
    return _fire(plain, f"{text}. Bitte schau nach") if tries >= TRIES else 0


def _said(p: dict[str, Any], action: dict[str, Any]) -> str:
    return f"{p['name']} war fertig und ist wieder losgefahren" if action["entity_id"] == p["entity_id"] else f"{p['name']} ist fertig, {action['name']} ist losgefahren"
