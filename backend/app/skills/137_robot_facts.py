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
_DID = re.compile(r"\bwas\s+(?:hat|haben)\b.*\b(?:gemacht|gereinigt|gesaugt|gewischt|geschafft|geputzt)\W*$", _I)
_OUT = re.compile(r"^\W*(?:erika\W+)?(?:ist|sind)\b.*\b(?:unterwegs|am\s+(?:saugen|wischen|putzen|arbeiten|fahren))(?:\s+(?:gerade|noch))?\W*$|^\W*(?:saugt|wischt|putzt|fährt|arbeitet)\b.*\b(?:gerade|noch|jetzt)\W*$", _I)
_LONG = re.compile(r"\bwie\s+lange\s+(?:hat|war)\b.*\b(?:gebraucht|gedauert|unterwegs|gefahren|gesaugt)\b", _I)
_CLEANED = re.compile(r"^\W*wann\s+(?:wurde|ist)\s+(?:(?:hier|denn|eigentlich|das\s+letzte\s+mal|zuletzt)\s+)*(?:gesaugt|gewischt|geputzt|gereinigt)(?:\s+worden)?\W*$"
                      r"|^\W*(?:hat|wurde)\s+(?:(?:heute|hier|schon|denn|eigentlich)\s+)+(?:jemand\s+)?(?:gesaugt|gewischt)(?:\s+worden)?\W*$", _I)
_WHO = re.compile(r"\b(?:welcher|wer)\b.*\b(?:zuständig|macht|saugt|wischt|reinigt|putzt|fährt|kann)\b", _I)
_CAN = re.compile(r"\b(?:kann|können)\b.*\b(?:wischen|saugen)\W*$", _I)
_HOME = re.compile(r"\b(?:sind|stehen|steht|ist)\b.*\b(?:station|basis|zu\s*hause|ladestation|daheim|zurück)\b", _I)
_CARE = re.compile(r"\b(?:gewartet|wartung\w*|verschleiß\w*|filter|bürste\w*|austauschen|ausgetauscht|wechseln|gewechselt|sauber\s*gemacht)\b", _I)


_MOWER = re.compile(r"\b(?:ge)?mäh\w*|\brasen\w*", _I)
_WHY = re.compile(r"\b(?:warum|wieso|weshalb)\b.*\bnicht\b|\b(?:problem|störung|fehler|defekt|kaputt)\b.*\?\s*$|\bwas\s+(?:ist|hat)\b.*\b(?:los|mäher|mähroboter|rasenmäher)\W*$", _I)
# Danach darf kein Roboter durchfahren, er verteilt es im ganzen Haus
_ACCIDENT = re.compile(r"\b(?:hund|hündin|katze|kater|kätzchen|welpe|kleine[nr]?|baby|kind)\b.*\b(?:hingemacht|reingemacht|gekackt|gepinkelt|gepullert|gekotzt|erbrochen|übergeben|gepieselt)\b|\b(?:hund|katze|kater|welpe)\b\s+hat\s+(?:(?:schon\s+)?wieder\s+)?(?:in|auf|unter|neben|vor)\s+(?:den|die|das|der|dem)?\s*\w+\s+gemacht\b", _I)
_BIN = re.compile(r"\b(?:staubbehälter|staubbeutel|staubkammer|auffangbehälter)\b.*\b(?:voll|leer\w*)\b", _I)


def mower(core, text: str) -> str | None:
    """„Warum mäht der Mäher nicht?“, „Wann hat er zuletzt gemäht?“"""
    from datetime import timedelta, timezone
    from app.services import equipment, robot_status
    from app.services.robot_service import RobotService
    why, last = _WHY.search(text), re.search(r"\bwann\b.*\b(?:zuletzt|letzte\w*\s+mal)\b|^\W*(?:erika\W+)?(?:hat|wurde|ist)\b.*\bgemäht\b", text, _I)
    ahead = re.search(r"\bwann\s+(?:mäht|fährt|startet)\b(?!.*\bzuletzt\b)", text, _I)      # die Websuche erklärte den Spindelmäher
    if not (why or last or ahead) or re.search(r"\bich\b", text, _I):
        return None
    robots = equipment.robots(equipment.config(), "lawn_mower")
    if not robots:
        return None
    svc, out = RobotService(), []
    for r in core._robots_named(text, robots) or robots:
        if why:
            busy = str(r.get("base_state") or "").lower() == "mowing"
            out.append(robot_status.line(svc, r) + ("." if busy or robot_status.cause(svc, r) else ". Warum er gerade nicht mäht, meldet er mir nicht." if re.search(r"\bnicht\b", text, _I) else ". Einen Fehler meldet er nicht."))
            continue
        from app.brain.tools import local_tz
        from app.services.homeassistant_service import HomeAssistantService
        now = datetime.now(timezone.utc)
        rows = HomeAssistantService().provider.get_history(r["entity_id"], now - timedelta(days=7), now, chunk_hours=24 * 7) or []
        runs = [datetime.fromisoformat(str(h["last_changed"]).replace("Z", "+00:00")) for h in rows if str(h.get("state")).lower() == "mowing" and h.get("last_changed")]
        out.append(f"{r['name']} ist zuletzt {when(max(runs).astimezone(local_tz()), now.astimezone(local_tz()))} losgefahren." if runs
                   else f"{r['name']} hat in den letzten sieben Tagen nicht gemäht." if rows else f"Wann {r['name']} zuletzt gemäht hat, habe ich nicht aufgezeichnet.")
    return ("Seinen Mähplan sehe ich nicht, der steht in seiner eigenen App. " if ahead and not why else "") + " ".join(out)


def dust_bin(svc, robots: list) -> str:
    from app.services import robot_status
    full = [r["name"] for r in robots if (c := robot_status.cause(svc, r)) and any(w in f"{c['code']} {c['text']}".lower() for w in ("dust", "bin", "staub", "beutel", "bag"))]
    if full:
        return f"{' und '.join(full)} {'meldet' if len(full) == 1 else 'melden'} etwas zum Staubbehälter: {robot_status.cause(svc, next(r for r in robots if r['name'] == full[0]))['text']}."
    from app.services import robot_faults
    for r in robots:                                  # die Meldung ist weg, sobald er wieder fährt
        if hit := next((f for f in robot_faults.since(svc, r, 7) if any(w in f["code"] for w in ("dust", "bin", "bag"))), None):
            from app.brain.tools import local_tz
            return (f"{r['name']} hat {when(hit['at'].astimezone(local_tz()), datetime.now(local_tz()))} gemeldet: {hit['text']}. "
                    "Im Moment meldet er nichts mehr. Ob der Beutel gewechselt wurde, sehe ich nicht.")
    return f"Den Füllstand {'meldet' if len(robots) == 1 else 'melden'} {' und '.join(r['name'] for r in robots)} mir nicht, eine Störung liegt aber nicht vor."


def when(at: datetime, now: datetime) -> str:
    days = (now.date() - at.date()).days
    day = {0: "heute", 1: "gestern", 2: "vorgestern"}.get(days) or f"am {at.day}.{at.month}."
    return f"{day} um {at:%H:%M} Uhr"


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if _ACCIDENT.search(text) and len(text) < 120 and not text.endswith("?"):
        from app.services import equipment
        try:
            robots = equipment.robots(equipment.config())
        except Exception:  # noqa: BLE001
            robots = []
        if robots:
            busy = [r["name"] for r in robots if str(r.get("base_state") or "").lower() == "cleaning"]
            return "Oh nein. Mach das besser von Hand weg, ein Saugroboter würde es nur verteilen. " + (
                f"Achtung, {' und '.join(busy)} {'ist' if len(busy) == 1 else 'sind'} gerade unterwegs, sag am besten: Hör auf zu saugen." if busy else "Ich schicke solange keinen los."), None
        return None, None
    if _MOWER.search(text) and len(text) < 100:
        try:
            return mower(ctx.core, text), None
        except Exception:  # noqa: BLE001
            return None, None
    full = _BIN.search(text) and text.endswith("?")
    last, who, home, care = _LAST.search(text) or _LONG.search(text) or _CLEANED.match(text) or _DID.search(text), _WHO.search(text), _HOME.search(text), _CARE.search(text)
    can_do = _CAN.search(text) and text.endswith("?")
    out_now = _OUT.match(text)
    if re.match(r"^\W*welche\s+(?:räume|zimmer)\s+(?:hat|haben)\b.*\b(?:schon|bereits|fertig|geschafft|gemacht)\b", text, _I) and len(text.split()) <= 10:
        named = ctx.core._robots_named(text, __import__("app.services.equipment", fromlist=["x"]).robots(__import__("app.services.equipment", fromlist=["x"]).config()))
        if named:
            return f"Welche Räume schon fertig sind, meldet {named[0]['name']} mir nicht.", None
    if not (last or who or home or care or can_do or full or out_now) or len(text.split()) > 14 or re.search(r"\b(?:ich|wir|erinner\w*|auto)\b", text, _I):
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
    if not robots or not (about or _CLEANED.match(text) or who or full):
        return None, None
    from app.brain.tools import local_tz
    from app.services import robot_speech, robot_status
    if out_now:
        rows = named or robots
        busy = [r for r in rows if str(r.get("base_state") or "").lower() not in ("docked", "idle", "unknown", "")]
        if busy:
            return ". ".join(robot_status.line(svc, r) for r in busy) + ".", None
        names = " und ".join(r["name"] for r in rows)
        return (f"Nein, {names} {'steht' if len(rows) == 1 else 'stehen'} in der Station." if all(str(r.get("base_state")) == "docked" for r in rows) else f"Nein, {names} {'fährt' if len(rows) == 1 else 'fahren'} gerade nicht."), None
    if full:
        return dust_bin(svc, named or robots), None
    if last:
        now, out = datetime.now(local_tz()), []
        for r in named or robots:
            if hit := robot_status.last_run(r):
                out.append(f"{r['name']} ist zuletzt {when(hit[0], now)} losgefahren und hat {hit[1]} geschafft.")
        if not out:
            names = " und ".join(r["name"] for r in named or robots)
            return f"Wann zuletzt gefahren wurde, {'meldet' if len(named or robots) == 1 else 'melden'} {names} mir nicht.", None
        return " ".join(out), None
    if can_do and not who:
        conf, wet = (cfg.get("robots") or {}).get("vacuum_configs") or {}, bool(re.search(r"wischen", text, _I))
        if not about:
            return None, None
        out = []
        for r in named or robots:
            keys = [str(m.get("key")) for m in (conf.get(r["entity_id"]) or {}).get("modes") or []]
            if keys:
                ok = any(("mop" if wet else "sweep") in k for k in keys)
                out.append(f"{r['name']} kann {'auch ' if ok and wet else ''}{'' if ok else 'nicht '}{'wischen' if wet else 'saugen'}")
        return (". ".join(out) + "." if out else "Das weiß ich nicht, für die Saugroboter sind noch keine Reinigungsarten eingerichtet."), None
    if who and not named and re.match(r"^\W*(?:erika\W+)?(?:wer|welcher)\b.*\b(?:saugt|wischt|putzt|reinigt)\b", text, _I) and not re.search(r"\b(?:heute|morgen|gerade|muss|soll)\b", text, _I):
        about = True                                  # „Wer putzt bei Lina?“
    if who and not named:
        conf = (cfg.get("robots") or {}).get("vacuum_configs") or {}
        hits = [(r["name"], str(x["name"])) for r in robots for x in (conf.get(r["entity_id"]) or {}).get("rooms") or []
                if x.get("name") and ctx.core._room_in_text(str(x["name"]), text.lower())]
        if about and not hits and (mop := robot_speech.mode_words(text)[1] or re.search(r"\bsaugen\b", text, _I)):
            wet = robot_speech.mode_words(text)[1]
            can = [r["name"] for r in robots if any(("mop" if wet else "sweep") in str(m.get("key")) for m in (conf.get(r["entity_id"]) or {}).get("modes") or [])]
            what = "wischen" if wet else "saugen"
            if not can:
                return "Das weiß ich nicht, für die Saugroboter sind noch keine Reinigungsarten eingerichtet.", None
            return (f"{' und '.join(can)} {'kann' if len(can) == 1 else 'können'} {what}." if can and mop else None), None
        if about and re.search(r"\bzuständig\b", text, _I) and not any((conf.get(r["entity_id"]) or {}).get("rooms") for r in robots):
            return "Für die Saugroboter sind noch keine Räume eingerichtet. Das geht im Admin unter Roboter.", None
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
        from app.services import robot_care
        known = {r["name"]: [p for p in robot_care.of_robot(svc, r) if robot_care.note(p) or p["due"]] for r in named or robots}
        parts = []
        for name, rows in known.items():
            due = [p["label"] + (f" ({n})" if (n := robot_care.note(p)) else "") for p in rows if p["due"]]
            if due:
                parts.append(f"{name}: {', '.join(due)}")
        if parts:
            return f"Zu warten ist bei {'; bei '.join(parts)}. Sag mir einfach, wenn du etwas davon erledigt hast.", None
        silent = [n for n, rows in known.items() if not rows]
        if len(silent) == len(known):
            return f"Einen Wartungsstand {'meldet' if len(silent) == 1 else 'melden'} {' und '.join(silent)} mir nicht.", None
        return "Im Moment meldet keiner etwas Fälliges.", None
    return None, None


SKILL = Skill(name="robot_facts", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
