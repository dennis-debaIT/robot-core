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
_GENERIC_ROBOT = re.compile(r"roboter|sauger|staubsauger", re.IGNORECASE)


def _eta_reply(query: str) -> str | None:
    """Restlaufzeit-Frage zu einem Saugroboter. None = nicht zuständig."""
    if not _ETA_QUESTION.search(query):
        return None
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    try:
        from app.modules.robots.eta import EtaService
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
                             f"fertig gegen {finish} Uhr.")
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


def _handle(ctx: SkillContext):
    if _WHO_CLEANS.match(ctx.message or ""):
        return _who_cleans(), None
    try:
        eta = _eta_reply(ctx.captured)
    except Exception:  # noqa: BLE001 — dann normale Roboter-Antwort
        eta = None
    reply = eta or ctx.core._try_robot_query(ctx.captured) or ctx.core._try_robot_command(ctx.captured, ctx.person_name)
    return reply, None


SKILL = Skill(name="robot", reason="robot_command", can_handle=lambda ctx: True, handle=_handle)
