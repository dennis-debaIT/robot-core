"""„Hatte der Sauger heute Störungen?“ — steht in der Fehlerliste, das Sprachmodell riet.

Heute ist frei, der Rückblick auf andere Tage gehört zu Erika Plus."""
from __future__ import annotations

import re
from datetime import datetime
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ASK = re.compile(r"\b(?:störung\w*|fehler\w*|probleme?|fehlermeldung\w*)\b", _I)
_PAST = re.compile(r"\b(?:hatten?|gab|gewesen|war|waren|gemeldet|heute|gestern|vorgestern|woche|monat|letzte\w*|zuletzt)\b", _I)
_GENERAL = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:welche\s+(?:störungen|fehlermeldungen)\b|(?:gab|gibt)\s+es\b.*\b(?:störung\w*|fehlermeldung\w*)\b)", _I)
_ROBOT = re.compile(r"\b(?:\w*roboter\w*|\w*sauger|\w*mäher)\b", _I)


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not _ASK.search(text) or not _PAST.search(text) or len(text.split()) > 12 or re.search(r"\b(?:ich|erinner\w*|warum|wieso)\b", text, _I):
        return None, None
    from app.brain.tools import local_tz
    from app.services import equipment, premium, robot_faults, robot_status
    from app.services.robot_service import RobotService
    try:
        cfg = equipment.config()
        robots = equipment.robots(cfg) + equipment.robots(cfg, "lawn_mower")
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    named = ctx.core._robots_named(text, robots)
    if not robots or not (named or _ROBOT.search(text) or _GENERAL.match(text)):
        return None, None
    if not named and re.search(r"mäher", text, _I):
        named = [r for r in robots if r.get("domain") == "lawn_mower"]
    elif not named and re.search(r"saug", text, _I):
        named = [r for r in robots if r.get("domain") == "vacuum"]
    hist = import_module("app.skills.135_robot_history")
    now = datetime.now(local_tz())
    start, end, word = hist._period(text, now) or hist._period("heute", now)
    if word != "heute" and not premium.has("robot_history"):
        return premium.refusal("robot_history"), None
    svc, out, quiet = RobotService(), [], []
    for r in named or robots:
        rows = [f for f in robot_faults.since(svc, r, (now - start).days + 1) if start <= f["at"].astimezone(local_tz()) < end]
        if not rows:
            quiet.append(str(r["name"]))
            continue
        counts: dict[str, int] = {}
        for f in rows:
            counts[f["text"]] = counts.get(f["text"], 0) + f["count"]
        said = [f"{t} ({hist._times(n)})" if n > 1 else f"{t} {hist._when(next(f['at'] for f in rows if f['text'] == t).astimezone(local_tz()), now)}" for t, n in counts.items()]
        said = [s.replace(f" {word} um ", " um ") for s in said]
        over = " Im Moment meldet er nichts mehr." if word == "heute" and not robot_status.cause(svc, r) else ""
        out.append(f"{r['name']} hat {word} gemeldet: {', '.join(said)}.{over}")
    if quiet:
        out.append(f"{hist._join(quiet)} {'hat' if len(quiet) == 1 else 'haben'} {word} keine Störung gemeldet.")
    return " ".join(out), None


SKILL = Skill(name="robot_faults", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
