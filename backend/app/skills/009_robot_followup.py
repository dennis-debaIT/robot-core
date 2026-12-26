"""„Was für einen Fehler? Wie ist der Status?“ nach einer Roboter-Meldung meint den Roboter, nicht Erika.

Auch „Was hat Krümel Knecht?“ und „Was macht Carsten?“ mit Namen statt „Saugroboter“."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
WITHIN = timedelta(hours=3)
# Nur Sätze ohne eigenes Thema: „Status der Waschmaschine“ enthält ein fremdes Wort und fällt heraus
_WORDS = set("""was für ein eine einen einem welche welchen welcher welches fehler problem störung status zustand stand lage wie ist der die das
den dem denn los jetzt gerade nun passiert hat hatte er ihm ihn es macht macht's wo steht geht geht's warum wieso weshalb braucht pause kleine
fertig schon wieder noch immer akku voll läuft fährt saugt wischt mäht lädt hängt steckt fest kaputt defekt roboter saugroboter und aktuell
aktuelle aktueller momentan im moment von vom mit bei muss müssen ich wir da etwas tun machen soll kann genau bedeutet heißt gemeldet
meldet meldung fehlt erika bitte mal sag mir zeig ok okay oh hm aha kommt weiter behoben schlimm sein seinem ihr nicht nichts sorgen mir mich schlimmes""".split())
_CLEAR = re.compile(r"\b(?:fehler|problem|störung|status|zustand|stand|lage|akku|kaputt|defekt|behoben|er|ihm|ihn|fehlt|sorgen)\b", _I)
_WEAK = re.compile(r"\b(?:los|passiert|warum|wieso|weshalb|tun|machen|bedeutet|heißt|schlimm)\b", _I)   # nur, wenn ihm wirklich etwas fehlt
_FAULT = re.compile(r"\b(?:fehler|problem|störung|kaputt|defekt|fehlt|sorgen)\b", _I)
_TODO = re.compile(r"\b(?:tun|machen|bedeutet|heißt|genau)\b", _I)
# „Kannst du ihn wieder losschicken?“ → derselbe Auftrag mit Namen; „Und Carsten?“ → derselbe Status für den anderen
_ORDER_HIM = re.compile(r"^\W*(?:(?:erika|bitte|dann|und|ok|okay)\W+)*(?:(?:schick\w*|start\w*|stopp?\w*|pausier\w*)\b"
                        r"|(?:(?:kannst|könntest)\s+du|lass\w*|halt\w*)\s.*\b(?:schicken|losschicken|starten|losfahren|fahren|stoppen|pausieren|anhalten|an|saugen|wischen|mähen|weitermachen)\b)", _I)
_HIM = re.compile(r"\bihn\b", _I)
_AND = re.compile(r"^\W*(?:und|was\s+ist\s+mit)\s+(?:(?:der|den|dem|bei)\s+)?(?P<n>[\wäöüß -]{3,30}?)\W*$", _I)
_NAMED = re.compile(r"\b(?:status|zustand|fehler|problem|störung|kaputt|defekt)\b|\bwas\s+(?:ist|war)\s+(?:denn\s+)?(?:los\s+)?mit\b|\bwas\s+(?:macht|hat|fehlt)\s+(?!man\b|ich\b|du\b)"
                    r"|\bwie\s+geht(?:'s|\s+es)\b|\bwo\s+(?:ist|steckt)\b", _I)
_NOT_NAMED = re.compile(r"\b(?:wenn|sobald|falls|erinner\w*|bescheid|gestern|letzte\w*|gegen|wie\s+oft|wann"
                        r"|hatten?|gab|vorgestern|woche|monat|heute\s+(?:\w+\s+)?(?:fehler|problem|störung))\b", _I)   # Rückblick: 134_robot_faults


def _robots() -> tuple:
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    svc = RobotService()
    return svc, svc.list_robots_with_config(IntegrationConfigService().get_config() or {})


def open_notices(person: str | None) -> list[dict]:
    """Erikas Meldungen, auf die noch keine Antwort von ihr folgte, neueste zuerst."""
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - WITHIN).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT MAX(created_at) AS t FROM conversation_messages WHERE role='assistant' AND lower(coalesce(person_name,''))=lower(?)",
                           (person or "",)).fetchone()
        rows = conn.execute("SELECT f.title, f.message, n.entity_id FROM chat_feed f LEFT JOIN notifications n ON n.id=f.notification_id "
                            "WHERE f.created_at>? ORDER BY f.id DESC LIMIT 5", (max(since, str(row["t"] or "")),)).fetchall()
    return [dict(r) for r in rows]


def _of_notice(notice: dict, robots: list[dict]) -> dict | None:
    slug = str(notice.get("entity_id") or "").partition(".")[2]
    for r in robots:
        for own in (r["entity_id"].partition(".")[2], r.get("sensor_slug") or ""):
            if own and (slug == own or slug.startswith(own + "_")):
                return r
    return None


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    words = re.findall(r"[\wäöüß']+", text.lower())
    if not words or len(words) > 14:
        return None, None
    if re.search(r"\b(?:gemacht|gereinigt|gesaugt|gewischt|geschafft|geputzt)\W*$", text, _I):
        return None, None                       # „Was hat er heute gemacht?“ meint die letzte Fahrt (137_robot_facts)
    named_q = bool(_NAMED.search(text)) and not _NOT_NAMED.search(text)
    clear, weak = _CLEAR.search(text), _WEAK.search(text)
    bare = bool(clear or weak) and all(w in _WORDS for w in words)
    order = not bare and _HIM.search(text) and _ORDER_HIM.search(text) and not _NOT_NAMED.search(text)
    other = _AND.match(text) if not (bare or named_q) else None
    if not (named_q or bare or order or other):
        return None, None
    try:
        svc, robots = _robots()
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    robot = None
    if other:
        said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).lower()
        if not any(r["name"].lower() in said for r in robots) or not re.search(r"% akku|fehler|erreichbar", said):
            return None, None
    if bare or order:
        notices = open_notices(ctx.person_name)
        for n in notices if _FAULT.search(text) else notices[:1]:
            if robot := _of_notice(n, robots):
                break
        if not robot and not notices:
            said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name)
            hits = [r for r in robots if r["name"].lower() in said.lower()]
            robot = hits[0] if len(hits) == 1 else None
    else:
        hits = [r for r in robots if re.search(rf"\b{re.escape(r['name'])}\b", text, _I)]
        hits = hits or [r for r in ctx.core._robots_named(text, robots) if not re.search(r"\bkrümel\b(?!\s*knecht)", text, _I)]
        robot = hits[0] if len(hits) == 1 else None
    if not robot:
        return None, None
    if order:
        said = ctx.core._try_robot_command(_HIM.sub(robot["name"], text), ctx.person_name)
        if not said and re.search(r"\b(?:los\w*|starten)\b", text, _I):
            said = ctx.core._try_robot_command(f"Schick {robot['name']} los", ctx.person_name)
        return said, None
    from app.services import robot_status
    why = robot_status.cause(svc, robot)
    if bare and not clear and not why:
        return None, None
    if why and _TODO.search(text) and not re.search(r"\b(?:status|zustand|sorgen)\b", text, _I):
        return f"{robot['name']}: {(why['advice'] or why['text']).rstrip('.')}.", None
    out = robot_status.line(svc, robot) + "."
    if why and why["care"] and _FAULT.search(text):
        out = f"Kein Fehler, nur eine Statusmeldung. {out}"
    elif not why and _FAULT.search(text):
        out = f"Im Moment meldet er keinen Fehler mehr. {out}" if bare and notices else f"{robot['name']} meldet gerade keinen Fehler. {out}"
    return out, None


SKILL = Skill(name="robot_followup", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
