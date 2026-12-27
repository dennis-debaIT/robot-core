"""Saugroboter/Mähroboter-Status und -Befehle (Fragen und Aktionen gebündelt,
wie im Original-Code: robot_reply = _try_robot_query(...) or _try_robot_command(...))."""
import re
from datetime import datetime

from app.skills.base import Skill, SkillContext

# "Wie lange braucht Krümel noch?", "Wann ist der Saugroboter fertig?"
_ETA_QUESTION = re.compile(
    r"\bwie\s+lange\s+(?:braucht|dauert|putzt|saugt|wischt|noch|ist|wird)\b"
    r"|\bwann\s+(?:ist|wird|sind)\s+.{0,40}\bfertig\b"
    r"|\bnoch\s+lange\b",
    re.IGNORECASE,
)
# „Wie lange saugt der noch?“ ergab eine Antwort über Zecken
_GENERIC_ROBOT = re.compile(r"roboter|sauger|staubsauger|\bwie\s+lange\s+(?:saugt|wischt|putzt|fährt)\s+(?:er|der|die|sie|das|es)\s+noch\b", re.IGNORECASE)
_QUIT = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?hör\w*\s+(?:bitte\s+|jetzt\s+|mal\s+)*auf\s+(?:zu\s+|mit\s+(?:dem\s+)?)(?P<v>saugen|staubsaugen|wischen|putzen|mähen|rasenmähen)\W*$", re.IGNORECASE)


def _eta_reply(query: str) -> str | None:
    """Restlaufzeit-Frage zu einem Saugroboter. None = nicht zuständig."""
    if not _ETA_QUESTION.search(query):
        return None
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    try:
        from app.modules.robots.eta import EtaService, remark
    except ImportError:
        return None
    robots = [r for r in RobotService().list_robots_with_config(IntegrationConfigService().get_config())
              if r.get("domain") == "vacuum"]
    q = query.lower()
    named = [r for r in robots
             if any(w in q for w in re.split(r"\s+", str(r.get("name", "")).lower()) if len(w) > 2)]
    if not named and not _GENERIC_ROBOT.search(query):
        return None   # z.B. "Wie lange dauert der Film?" — nicht unsere Frage
    svc = EtaService()
    parts = []
    for robot in named or robots:
        name = robot.get("name") or robot["entity_id"]
        eta = svc.eta(robot["entity_id"])
        if eta.get("available"):
            if eta.get("overdue") and not eta.get("almost_done") and eta.get("remaining_min") and eta.get("rough"):
                n = eta["remaining_min"]
                parts.append(f"{name} braucht heute länger als üblich (sonst etwa {eta.get('usual_min')} Minuten), "
                             f"grob geschätzt noch etwa {n} Minute{'n' if n != 1 else ''}.")
            elif eta.get("overdue"):
                parts.append(f"{name} braucht heute länger als üblich (sonst etwa {eta.get('usual_min')} Minuten), "
                             "sollte aber gleich fertig sein.")
            else:
                finish = datetime.fromisoformat(eta["finish_at"]).astimezone().strftime("%H:%M")
                rough = " grob geschätzt" if eta.get("rough") else ""
                n = eta["remaining_min"]
                parts.append(f"{name} braucht{rough} noch etwa {n} Minute{'n' if n != 1 else ''}, "
                             f"fertig gegen {finish} Uhr.{' ' + note if (note := remark(eta)) else ''}")
        elif eta.get("reason") == "not_running":
            if named:
                parts.append(f"{name} putzt gerade nicht.")
        elif eta.get("reason") in ("learning", "no_data"):
            parts.append(f"{name} putzt gerade, aber für diesen Auftrag habe ich noch keine Erfahrungswerte.")
    if not parts:
        return "Gerade putzt keiner der Saugroboter." if robots else None
    return " ".join(parts)


_WHO_CLEANS = re.compile(r"^\W*(?:erika\W+)?(?:wer|welcher\s+(?:saug)?roboter)\s+(?:ist\s+)?(?:saugt|wischt|putzt|mäht|fährt|arbeitet|unterwegs)\s*(?:gerade|jetzt|denn|noch|im\s+moment|\s)*\W*$", re.IGNORECASE)


def _who_cleans() -> str:
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    doing = {"cleaning": "saugt", "mowing": "mäht", "returning": "fährt zurück", "paused": "macht Pause"}
    out = [f"{r['name']} {doing[s]}" for r in RobotService().list_robots_with_config(IntegrationConfigService().get_config())
           if (s := str(r.get("state") or "").lower()) in doing]
    return " und ".join(out) + "." if out else "Gerade ist kein Roboter unterwegs."


# „Der Roboter soll aufhören“, „Lass den Mäher heute stehen“
_ENOUGH = re.compile(r"^\W*(?:erika\W+)?(?:(?:der|die|den)\s+)?(?P<w>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\s+soll(?:en)?\s+(?:bitte\s+|jetzt\s+|sofort\s+)*(?:aufhören|anhalten|stoppen|abbrechen|stehen\s*bleiben)\W*$"
                     r"|^\W*(?:erika\W+)?(?:bitte\s+)?lass\s+(?:(?:den|die|das)\s+)?(?P<w2>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\s+(?:(?:heute|mal|bitte|erstmal|erst|einfach|jetzt|morgen|lieber)\s+)*(?:stehen|drin|drinnen|in\s+ruhe|in\s+der\s+station)(?:\s+bleiben)?\W*$", re.IGNORECASE)


def _enough(core, text: str, who: str) -> str | None:
    from app.services import equipment
    from app.services.robot_service import RobotService
    cfg = equipment.config()
    vacuums, mowers = equipment.robots(cfg), equipment.robots(cfg, "lawn_mower")
    pick = core._robots_named(who, vacuums + mowers)
    if not pick:
        if re.search(r"\bmäh|\brasen", who, re.IGNORECASE):
            pick = mowers
        elif re.search(r"saug|wisch", who, re.IGNORECASE):
            pick = vacuums
        elif re.search(r"\broboter\b", who, re.IGNORECASE):
            pick = vacuums + mowers
        else:
            return None
    if not pick:
        return None
    busy = [r for r in pick if str(r.get("base_state") or r.get("state") or "").lower() in ("cleaning", "mowing", "returning", "paused")]
    for r in busy:
        RobotService().command(r["entity_id"], "dock" if r.get("domain") == "lawn_mower" else "return_to_base")
    if busy:
        return f"Okay, {' und '.join(r['name'] for r in busy)} {'fährt' if len(busy) == 1 else 'fahren'} zurück zur Station."
    names = " und ".join(x for x in (", ".join(r["name"] for r in pick[:-1]), pick[-1]["name"]) if x)
    return f"Okay, {names} {'bleibt' if len(pick) == 1 else 'bleiben'} stehen. Ich schicke {'ihn' if len(pick) == 1 else 'sie'} nur los, wenn du es sagst."


def _quit(core, verb: str) -> str | None:
    """„Hör auf zu saugen“: Das Modell behauptete, es habe das Saugen beendet."""
    from app.services import equipment
    from app.services.robot_service import RobotService
    kind = "lawn_mower" if "mähen" in verb.lower() else "vacuum"
    robots = equipment.robots(equipment.config(), kind)
    if not robots:
        return None
    busy = [r for r in robots if str(r.get("base_state") or r.get("state") or "").lower() in ("cleaning", "mowing", "returning", "paused")]
    if not busy:
        return f"Gerade ist kein {'Mähroboter' if kind == 'lawn_mower' else 'Saugroboter'} unterwegs."
    for r in busy:
        RobotService().command(r["entity_id"], "dock" if kind == "lawn_mower" else "return_to_base")
    return f"Okay, {' und '.join(r['name'] for r in busy)} {'hört auf und fährt' if len(busy) == 1 else 'hören auf und fahren'} zur Station."


# „Willi soll weitermachen“: nur wer Pause macht, fährt weiter. Losgeschickt wird hier niemand.
_GO_ON = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:lass|der|die|den|das)\s+)*(?P<w>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\s+(?:(?:soll|kann|darf|wieder|bitte|jetzt)\s+)*weiter\s*(?:machen|fahren|saugen|wischen|mähen|putzen|arbeiten)(?:\s+(?:lassen|bitte))?\W*$"
                    r"|^\W*(?:erika\W+)?(?P<w2>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\W+(?:mach|fahr|saug|mäh)\w*\s+(?:bitte\s+)?weiter\W*$", re.IGNORECASE)


def _go_on(core, who: str) -> str | None:
    from app.services import equipment
    from app.services.robot_service import RobotService
    cfg = equipment.config()
    vacuums, mowers = equipment.robots(cfg), equipment.robots(cfg, "lawn_mower")
    pick = core._robots_named(who, vacuums + mowers) or (mowers if re.search(r"\bmäh|\brasen", who, re.IGNORECASE) else vacuums if re.search(r"saug|wisch", who, re.IGNORECASE)
                                                         else vacuums + mowers if re.search(r"\broboter\b", who, re.IGNORECASE) else [])
    if not pick:
        return None
    waiting = [r for r in pick if str(r.get("base_state") or r.get("state") or "").lower() == "paused"]
    if not waiting:
        return f"{' und '.join(r['name'] for r in pick)} {'macht' if len(pick) == 1 else 'machen'} gerade keine Pause."
    for r in waiting:
        RobotService().command(r["entity_id"], "start_mowing" if r.get("domain") == "lawn_mower" else "start")
    return f"Okay, {' und '.join(r['name'] for r in waiting)} {'macht' if len(waiting) == 1 else 'machen'} weiter."


def _handle(ctx: SkillContext):
    if (m := _ENOUGH.match(ctx.message or "")) and (said := _enough(ctx.core, ctx.message, m["w"] or m["w2"])):
        return said, None
    if (m := _GO_ON.match(ctx.message or "")) and (said := _go_on(ctx.core, m["w"] or m["w2"])):
        return said, None
    if m := _QUIT.match(ctx.message or ""):
        return _quit(ctx.core, m["v"]), None
    if _WHO_CLEANS.match(ctx.message or ""):
        return _who_cleans(), None
    try:
        eta = _eta_reply(ctx.captured)
    except Exception:  # noqa: BLE001 — dann normale Roboter-Antwort
        eta = None
    reply = eta or ctx.core._try_robot_query(ctx.captured) or ctx.core._try_robot_command(ctx.captured, ctx.person_name)
    if reply and re.search(r"\bmach(?:t|en) Pause\b|\bpausiert\b", reply) and re.search(r"\bfür\s+(?:\d+|ein\w*|zwei|drei|zehn|zwanzig|dreißig)\b.*\b(?:minuten?|stunden?)\b", ctx.message or "", re.I):
        reply += " Von allein geht es danach nicht weiter, sag mir dann Bescheid."
    return reply, None


SKILL = Skill(name="robot", reason="robot_command", can_handle=lambda ctx: True, handle=_handle)
