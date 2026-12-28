"""„Welchen Raum macht er gerade?“, „Warum steht er?“, „Muss ich Wasser nachfüllen?“, „Wie lange halten die Bürsten noch?“

Das alles meldet der Saugroboter selbst; ohne Sprachmodell blieb die Frage unbeantwortet."""
from __future__ import annotations

import re
from datetime import datetime
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ROBOT = re.compile(r"\b(?:\w*roboter\w*|\w*sauger)\b", _I)
_ROOM = re.compile(r"\b(?:welche[nmrs]\s+(?:raum|zimmer)|wo)\b.*\b(?:macht|saugt|wischt|putzt|reinigt|ist|fährt|steckt|arbeitet)\b", _I)
_THEN = re.compile(r"\b(?:heute|gestern|zuletzt|morgen|nächste[nrs]?|nachher|danach|immer|normalerweise|war|zuständig)\b", _I)
_STUCK = re.compile(r"\b(?:warum|wieso|weshalb)\b.*\b(?:steh\w*|hängt|fest|angehalten|gestoppt|nichts|nicht|pause|abgebrochen)\b", _I)
_WATER = re.compile(r"\b(?:\w*wassertank\w*|frischwasser|schmutzwasser|abwasser)\b|\bwasser\b.*\b(?:nachfüllen|auffüllen|leer|voll|genug|nachgefüllt|aufgefüllt)\b|\bgenug\s+wasser\b", _I)
_NO_WATER = re.compile(r"\b(?:blume\w*|pflanze\w*|pool|kaffee\w*|hund\w*|katze\w*|auto|scheiben\w*|teich|garten|heizung|spül\w*|trink\w*|zisterne|regen\w*|baum\w*)\b", _I)
_PART = re.compile(r"\b(?:(?:haupt|seiten|roll)?bürsten?|bürstchen|staubbeutel|wischpads?|wischmopps?)\b", _I)
_WEAR = re.compile(r"\b(?:wann|wie\s+(?:lange|viel|gut|sehen)|noch|fällig|neue?|zustand)\b", _I)
_TODO = re.compile(r"\bwas\s+(?:muss|müsste|soll\w*|kann|gibt\s+es|ist)\b.*\b(?:bei|am|an)\b.*\b(?:machen|tun|erledigen|warten|zu\s+tun)\W*$", _I)


def _water(robot: dict) -> str:
    """Satzteil zum Wasser, „“ wenn alles gut ist, None gibt es nicht: „?“ heißt, er meldet nichts."""
    from app.services import robot_status
    low, clean, dirty = (str(robot_status._sensor(robot, k).get("state") or "").lower() for k in ("low_water_warning", "clean_water_tank_status", "dirty_water_tank_status"))
    if "no_water" in low or "no_water" in clean:
        return "hat kein Wasser mehr"
    if "low_water" in low or "low_water" in clean:
        return "hat nur noch wenig Wasser"
    if "full" in dirty:
        return "meldet, dass der Schmutzwassertank voll ist oder fehlt"
    if "not_installed" in clean + low:
        return "meldet, dass der Frischwassertank fehlt"
    return "" if any(x not in ("", "unknown", "unavailable") for x in (low, clean, dirty)) else "?"


def _wear(svc, robot: dict, keys: list[str] | None) -> list[str]:
    from app.services import robot_care
    return [f"{p['label']} {n}" for p in robot_care.of_robot(svc, robot) if (keys is None or p["key"] in keys) and (n := robot_care.note(p) or ("fällig" if p["due"] else ""))]


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    room = _ROOM.search(text) and not _THEN.search(text)
    stuck, todo = _STUCK.search(text), _TODO.search(text)
    water = _WATER.search(text) and not _NO_WATER.search(text) and (text.endswith("?") or re.match(r"^\W*(?:muss|müssen|ist|hat|haben|sind|wie)\b", text, _I))
    part = _PART.search(text) and _WEAR.search(text) and not re.search(r"\b(?:hab|habe|haben|kauf\w*|liste|erinner\w*|zahn\w*|haar\w*)\b", text, _I)
    if not (room or stuck or todo or water or part) or len(text.split()) > 14 or re.search(r"\berinner\w*\b", text, _I):
        return None, None
    try:
        from app.services import equipment
        from app.services.robot_service import RobotService
        svc = RobotService()
        robots = [r for r in svc.list_robots_with_config(equipment.config()) if r.get("domain") == "vacuum"]
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    named = ctx.core._robots_named(text, robots)
    if not robots or not (named or _ROBOT.search(text) or water or part):
        return None, None
    from app.brain.tools import local_tz
    from app.integrations.robot_core import _room_accusative
    from app.services import robot_care, robot_faults, robot_status
    rows, now, out = named or robots, datetime.now(local_tz()), []
    if water:
        said = {r["name"]: _water(r) for r in rows}
        out = [f"{n} {s}." for n, s in said.items() if s and s != "?"]
        if out:
            return " ".join(out), None
        fine = [n for n, s in said.items() if s == ""]
        names = " und ".join(fine or said)
        one = len(fine or said) == 1
        return (f"Nein, {names} {'meldet' if one else 'melden'} beim Wasser kein Problem. Einen genauen Füllstand kenne ich nicht." if fine and re.search(r"\b(?:muss|müssen|leer)\b", text, _I)
                else f"{names} {'meldet' if one else 'melden'} beim Wasser kein Problem. Einen genauen Füllstand kenne ich nicht." if fine
                else f"Den Wasserstand {'meldet' if one else 'melden'} {names} mir nicht."), None
    if part:
        if re.search(r"\bstaubbeutel\b", text, _I):
            return import_module("app.skills.137_robot_facts").dust_bin(svc, rows), None
        out = [f"{r['name']}: {', '.join(w)}" for r in rows if (w := _wear(svc, r, robot_care.said(text)))]
        return (". ".join(out) + "." if out else f"Den Zustand {'meldet' if len(rows) == 1 else 'melden'} {' und '.join(r['name'] for r in rows)} mir nicht."), None
    if todo:
        for r in rows:
            jobs = [f"{p['label']} ({robot_care.note(p) or 'fällig'})" for p in robot_care.of_robot(svc, r) if p["due"]]
            why, wet = robot_status.cause(svc, r), _water(r)
            if why and not why["care"]:
                jobs.insert(0, why["text"])
            line = f"Bei {r['name']} steht an: {', '.join(jobs)}." if jobs else ""
            if wet not in ("", "?"):
                line = f"{line} {r['name']} {wet}.".strip()
            out.append(line or f"Bei {r['name']} ist gerade nichts zu tun.")
        return " ".join(out), None
    if stuck:
        for r in rows:
            line = robot_status.line(svc, r) + "."
            if not robot_status.cause(svc, r) and str(r.get("base_state") or "").lower() != "cleaning":
                last = next(iter(robot_faults.since(svc, r, 1)), None)
                line += (f" Gemeldet hat er {import_module('app.skills.135_robot_history')._when(last['at'].astimezone(local_tz()), now)}: {last['text']}." if last else " Eine Störung meldet er nicht.")
            out.append(line)
        return " ".join(out), None
    busy = [r for r in rows if str(r.get("base_state") or "").lower() == "cleaning"]
    if not busy:
        return ". ".join(robot_status.line(svc, r) for r in rows) + ".", None
    for r in busy:
        where, eta = robot_status.progress(r)
        n = eta.get("remaining_min") if not eta.get("overdue") else None
        out.append(f"{r['name']} macht gerade {_room_accusative(where)}." + (f" Insgesamt braucht er noch etwa {n} Minute{'n' if n != 1 else ''}." if n else "") if where else f"{r['name']} ist unterwegs, den Raum meldet er mir nicht.")
    return " ".join(out), None


SKILL = Skill(name="robot_now", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
