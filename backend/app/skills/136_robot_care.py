"""„Ich habe den Filter beim Saugroboter gereinigt“, „Der Saugroboter ist komplett gewartet“ → Zähler zurücksetzen."""
from __future__ import annotations

import re
import threading
import time
from importlib import import_module
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_DONE = r"(?:gereinigt|sauber\s*gemacht|geputzt|gesäubert|ausgewaschen|ausgespült|gewaschen|gewechselt|ausgewechselt|getauscht|ausgetauscht|ersetzt|erneuert|gewartet|ausgeklopft|zurückgesetzt|eingesetzt|gemacht)"
_CARED = re.compile(rf"\b(?:hab|habe|haben|hat|ist|sind|wurde|wurden)\b.*\b{_DONE}\b|^\W*(?:(?:ein\s+)?neue[rsn]?\s+)?[\wäöüß]+(?:\s+(?:bei|beim|von|vom)\b.{{0,30}})?\s+(?:ist\s+)?{_DONE}\W*$", _I)
_RESET = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:setz\w*|stell\w*)?\b.*\b(?:zurücksetzen|zurück\s*stellen|zurück)\W*(?:bitte\W*)?$|\b(?:setz|stell)\w*\b.*\bzurück\b", _I)
_ALL = re.compile(r"\b(?:komplett\w*|vollständig|ganz|alles|gesamt\w*|rundum)\b|\bwartung\s+(?:ist\s+)?(?:gemacht|erledigt|fertig)\b|\bgewartet\b", _I)
_NOT = re.compile(r"\b(?:nicht|kein\w*|muss|müsste|soll\w*|noch|wann|wer|wie|warum|wenn|sobald|erinner\w*|gestern|letzte\w*|hause|station|basis)\b|\?\s*$", _I)
_ROBOT = re.compile(r"\b(?:\w*roboter\w*|\w*sauger|mäher)\b", _I)
_YES = re.compile(r"^\W*(?:ja|jo|jep|genau|richtig|stimmt|ok|okay|klar|bitte)\b[\w\s,]{0,20}\W*$", _I)
TTL_S = 90
_open: dict[str, tuple[float, list[str], list[str] | None]] = {}      # Person → (Zeit, Roboter, Teile)
_lock = threading.Lock()


def _names(rows: list[str]) -> str:
    return rows[0] if len(rows) == 1 else f"{', '.join(rows[:-1])} und {rows[-1]}"


def _do(robot: dict[str, Any], keys: list[str] | None, care: list[dict[str, Any]]) -> str:
    from app.services import robot_care
    done, failed = robot_care.reset(robot, keys, care)
    if not done and not failed:
        what = "einen Wartungszähler" if keys is None else _names([label for k, label, *_ in robot_care.PARTS if k in keys] or ["den Hinweis"])
        return f"Bei {robot['name']} kann ich {what} nicht zurücksetzen, dafür bietet er keine Taste an."
    out = f"Alles klar, bei {robot['name']} zurückgesetzt: {_names(done)}." if done else ""
    if failed:
        out += f" Nicht geklappt hat: {_names(failed)}."
    if keys is not None and done:
        due = [p["label"] for p in care if p["due"] and p["button"] and p["label"] not in done]
        if due:
            out += f" Offen {'ist' if len(due) == 1 else 'sind'} noch: {_names(due)}."
    return out.strip()


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    who = (ctx.person_name or "").lower()
    with _lock:
        at, choice, wanted = _open.pop(who, (0.0, [], None))
    waiting = bool(choice) and time.monotonic() - at < TTL_S and len(text.split()) <= 6
    cared = not _NOT.search(text) and len(text.split()) <= 18 and bool(_CARED.search(text) or _RESET.search(text))
    if not waiting and not cared:
        return None, None
    from app.services import robot_care
    keys = robot_care.said(text)
    everything = bool(_ALL.search(text)) and not keys
    if not waiting and not keys and not everything:
        return None, None
    try:
        from app.services.homeassistant_service import HomeAssistantService
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.robot_service import RobotService
        svc = RobotService()
        robots = svc.list_robots_with_config(IntegrationConfigService().get_config() or {})
        if not robots:
            return None, None
        states = HomeAssistantService().get_states() or []
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    care = {r["entity_id"]: robot_care.of_robot(svc, r, states) for r in robots}
    named = ctx.core._robots_named(text, robots)
    if waiting and not cared:
        pick = [r for r in robots if r["entity_id"] in choice]
        hit = named or (pick if len(pick) == 1 and _YES.match(text) or re.search(r"\b(?:beide\w*|alle\w*)\b", text, _I) else [])
        hit = [r for r in hit if r["entity_id"] in choice]
        return (" ".join(_do(r, wanted, care[r["entity_id"]]) for r in hit) or None), None
    want = None if everything else keys
    if named:
        return " ".join(_do(r, want, care[r["entity_id"]]) for r in named), None
    about = bool(_ROBOT.search(text))
    reply = import_module("app.skills.004_never_mind").last_reply(ctx.person_name)
    if not about:
        # „Ich habe den Filter gereinigt“ kann auch die Dunstabzugshaube sein: nur nach einem Gespräch über Roboter
        mentioned = [r for r in robots if r["name"].lower() in reply.lower()]
        if len(mentioned) == 1 and re.search(r"fällig|filter|bürste|sensor|wartung|waschbrett|wischpad", reply, _I):
            return _do(mentioned[0], want, care[mentioned[0]["entity_id"]]), None
        if everything:
            return None, None
    if re.search(r"\bmäh\w*|\brasen", text, _I):
        robots = [r for r in robots if r.get("domain") == "lawn_mower"]
    elif re.search(r"saug", text, _I):
        robots = [r for r in robots if r.get("domain") == "vacuum"]
    has = [r for r in robots if any(p["button"] and (want is None or p["key"] in want) for p in care[r["entity_id"]])]
    due = [r for r in has if any(p["button"] and p["due"] and (want is None or p["key"] in want) for p in care[r["entity_id"]])]
    if not has:
        return (_do(robots[0], want, care[robots[0]["entity_id"]]) if about and robots else None), None
    if about and len(has) == 1:
        return _do(has[0], want, care[has[0]["entity_id"]]), None
    if len(due) == 1 and reply.startswith("Zu warten ist"):
        return _do(due[0], want, care[due[0]["entity_id"]]), None
    ask = due if len(due) == 1 or not about else has
    if about and len(due) == 1:
        return _do(due[0], want, care[due[0]["entity_id"]]), None
    if not ask:
        return None, None
    with _lock:
        _open[who] = (time.monotonic(), [r["entity_id"] for r in ask], want)
    names = [r["name"] for r in ask]
    if len(names) == 1:
        return f"Meinst du bei {names[0]}? Dann setze ich das zurück.", None
    return f"Bei welchem: {', '.join(names[:-1])} oder {names[-1]}?", None


SKILL = Skill(name="robot_care", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
