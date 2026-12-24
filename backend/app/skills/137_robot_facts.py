"""„Wann war Carsten zuletzt unterwegs?“, „Welcher Roboter macht die Küche?“, „Sind alle in der Station?“,
„Muss bei den Robotern was gewartet werden?“ — steht alles in Home Assistant, das Sprachmodell wusste es nicht."""
from __future__ import annotations

import re
from datetime import datetime

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ROBOT = re.compile(r"\b(?:\w*roboter\w*|\w*sauger|sauger\w*)\b", _I)
_LAST = re.compile(r"\bwann\b.*\b(?:zuletzt|letzte[sn]?\s+mal|das\s+letzte\s+mal)\b|\bwann\s+(?:ist|war|hat)\b.*\b(?:gefahren|unterwegs|gesaugt|gewischt|gelaufen)\b"
                   r"|\bwie\s+(?:groß|viel\w*)\b.*\b(?:fläche|quadratmeter|m²)\b.*\b(?:gereinigt|gesaugt|geschafft|gewischt|gemacht)\b", _I)
_CLEANED = re.compile(r"^\W*wann\s+(?:wurde|ist)\s+(?:(?:hier|denn|eigentlich|das\s+letzte\s+mal|zuletzt)\s+)*(?:gesaugt|gewischt|geputzt|gereinigt)(?:\s+worden)?\W*$"
                      r"|^\W*(?:hat|wurde)\s+(?:(?:heute|hier|schon|denn|eigentlich)\s+)+(?:jemand\s+)?(?:gesaugt|gewischt)(?:\s+worden)?\W*$", _I)
_WHO = re.compile(r"\b(?:welcher|wer)\b.*\b(?:zuständig|macht|saugt|wischt|reinigt|putzt|fährt|kann)\b", _I)
_HOME = re.compile(r"\b(?:sind|stehen|steht|ist)\b.*\b(?:station|basis|zu\s*hause|ladestation|daheim|zurück)\b", _I)
_CARE = re.compile(r"\b(?:gewartet|wartung\w*|verschleiß\w*|filter|bürste\w*|austauschen|ausgetauscht|wechseln|gewechselt|sauber\s*gemacht)\b", _I)


def when(at: datetime, now: datetime) -> str:
    days = (now.date() - at.date()).days
    day = {0: "heute", 1: "gestern", 2: "vorgestern"}.get(days) or f"am {at.day}.{at.month}."
    return f"{day} um {at:%H:%M} Uhr"


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    last, who, home, care = _LAST.search(text) or _CLEANED.match(text), _WHO.search(text), _HOME.search(text), _CARE.search(text)
    if not (last or who or home or care) or len(text.split()) > 14 or re.search(r"\b(?:ich|wir|erinner\w*|auto)\b", text, _I):
        return None, None
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.robot_service import RobotService
        cfg = IntegrationConfigService().get_config() or {}
        svc = RobotService()
        robots = [r for r in svc.list_robots_with_config(cfg) if r.get("domain") == "vacuum"]
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    named = ctx.core._robots_named(text, robots)
    about = bool(named or _ROBOT.search(text))
    if not robots or not (about or _CLEANED.match(text) or who):
        return None, None
    from app.brain.tools import local_tz
    from app.services import robot_speech, robot_status
    if last:
        now, out = datetime.now(local_tz()), []
        for r in named or robots:
            if hit := robot_status.last_run(r):
                out.append(f"{r['name']} ist zuletzt {when(hit[0], now)} losgefahren und hat {hit[1]} geschafft.")
        return (" ".join(out) or None), None
    if who and not named:
        conf = (cfg.get("robots") or {}).get("vacuum_configs") or {}
        hits = [(r["name"], str(x["name"])) for r in robots for x in (conf.get(r["entity_id"]) or {}).get("rooms") or []
                if x.get("name") and ctx.core._room_in_text(str(x["name"]), text.lower())]
        if about and not hits and (mop := robot_speech.mode_words(text)[1] or re.search(r"\bsaugen\b", text, _I)):
            wet = robot_speech.mode_words(text)[1]
            can = [r["name"] for r in robots if any(("mop" if wet else "sweep") in str(m.get("key")) for m in (conf.get(r["entity_id"]) or {}).get("modes") or [])]
            what = "wischen" if wet else "saugen"
            return (f"{' und '.join(can)} {'kann' if len(can) == 1 else 'können'} {what}." if can and mop else None), None
        if not hits or not (about or re.search(r"\bzuständig\b", text, _I)):
            return None, None
        names = list(dict.fromkeys(n for n, _ in hits))
        from app.integrations.robot_core import _room_accusative
        return f"Für {_room_accusative(hits[0][1])} {'ist' if len(names) == 1 else 'sind'} {' und '.join(names)} zuständig.", None
    if home:
        away = [r for r in named or robots if str(r.get("base_state")) != "docked"]
        if not away:
            return (f"Ja, {(named or robots)[0]['name']} steht in der Station." if len(named or robots) == 1
                    else f"Ja, {' und '.join(r['name'] for r in named or robots)} stehen in der Station."), None
        return "Nein. " + ". ".join(robot_status.line(svc, r) for r in away) + ".", None
    if care:
        parts = [f"{r['name']}: {', '.join(due)}" for r in named or robots if (due := robot_status.upkeep(r))]
        return (f"Fällig oder bald fällig ist bei {'; bei '.join(parts)}." if parts else "Im Moment meldet keiner etwas Fälliges."), None
    return None, None


SKILL = Skill(name="robot_facts", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
