"""Regeln für Gehen und Heimkommen: „Wenn ich nicht zu Hause bin, schalte das Licht im Arbeitszimmer aus“ (Erika Plus).

Steht ganz vorn: Licht- und Roboter-Skills lasen sonst nur den Befehl. Hier wird nie sofort geschaltet, nur eine Regel
angelegt (``modules/watches/presence_rule.py``). Zustimmen kann nur die Person selbst, in der App."""
from __future__ import annotations

import json
import re
import time
from importlib import import_module
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_FILL = r"(?:(?:gerade|mal|dann|wieder|schon|jetzt|endlich|abends|später|heute|das\s+nächste\s+mal)\s+)*"
_IN = r"(?:zu\s?hause|daheim|im\s+haus|da)"
_BE = r"(?:\s+(?:bin|ist|sind|war|waren))"
_GO = r"(?:gehe?|geht|gehen|fahre?|fährt|fahren)"
_AWAY = (rf"(?:nicht\s+(?:mehr\s+)?{_IN}{_BE}|(?:weg|unterwegs|fort|außer\s+haus|aus\s+dem\s+haus){_BE}"
         rf"|(?:das\s+haus|die\s+wohnung)\s+(?:verlasse|verlässt|verlassen(?:\s+hab\w*|\s+hat)?)"
         rf"|(?:los|weg|fort|raus|aus\s+dem\s+haus)\s*{_GO}|{_GO}(?=\s*(?:,|$|\b(?:schalt|mach|stell|saug|wisch|erinner|sag|reinig|putz)\w*\b)))")
_COME = (r"(?:(?:nach\s+hause|heim|zurück|an)\s*(?:komme|kommt|kommen|gekommen\s+(?:bin|ist|sind)|fahre|fährt)"
         rf"|(?:zu\s?hause|daheim|da|zurück){_BE}|(?:zu\s?hause|daheim)\s+(?:ankomme|ankommt|ankommen))")
_NOBODY = rf"(?:mehr\s+)?{_IN}(?:\s+mehr)?{_BE}"
_CLAUSE = re.compile(
    rf"\b(?P<if>immer\s+wenn|jedes\s+mal,?\s+wenn|wenn|sobald|falls)\s+(?:(?P<none>niemand|keiner)\s+{_FILL}{_NOBODY}"
    rf"|(?P<w>ich|wir|alle|jemand|[A-ZÄÖÜa-zäöü][\wäöüß-]+)\s+{_FILL}(?:(?P<away>{_AWAY})|(?P<home>{_COME})))"
    r"(?P<dark>\s+und\s+es\s+(?:\w+\s+)?dunkel\s+ist)?", _I)
_DARK = re.compile(r"\b(?:aber\s+)?(?:nur\s+)?(?:wenn|falls)\s+es\s+(?:\w+\s+)?dunkel\s+ist\b|\bim\s+dunkeln\b", _I)
_ONCE = re.compile(r"\b(?:heute|das\s+nächste\s+mal|einmal|nachher|gleich)\b", _I)
_ALWAYS = re.compile(r"\b(?:immer|jedes\s+mal|jedesmal)\b", _I)
_REMIND = re.compile(r"\berinner\w*\b(?:\W+(?:mich|uns|bitte|daran))*\W*(?P<x>.*)$", _I)
_TELL = re.compile(r"\b(?:sag\w*|gib)\s+(?:(?:mir|uns)\s+)?(?:bitte\s+)?bescheid\b|\bmeld\w*\s+dich\b|\bbenachrichtig\w*\s+(?:mich|uns)\b", _I)
_LIGHT = re.compile(r"\b(?:\w*licht\w*|\w*lampen?|beleuchtung)\b|\balles\s+aus\w*\b", _I)
_OFF, _ON = re.compile(r"\b(?:aus|ab)(?:schalten|machen)?\b", _I), re.compile(r"\b(?:an|ein)(?:schalten|machen)?\b|\b\d+\s*(?:%|prozent)", _I)
_RADIO = re.compile(r"\b(?:radio|musik)\b", _I)
_OTHER = re.compile(r"\b(?:heizung\w*|thermostat\w*|roll[lo]\w*|jalousie\w*|tür\w*|tor|garage\w*|steckdose\w*|fernseher|tv|kaffeemaschine|klimaanlage|alarm\w*|kamera\w*|auto|wagen)\b", _I)
_ORDER = re.compile(r"\b(?:schick|hol|schalt|mach|stell|dreh|dimm|lass|fahr|öffne|schließ|start|stopp|saug|wisch|putz|reinig|staubsaug)\w*\b", _I)
_ASKING = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:was|wie|wer|wo|wann|warum|wieso|welche\w*|kannst|könntest|geht)\b", _I)
_ASK_DO = re.compile(r"^\W*(?:erika\W+)?(?:kannst|könntest|würdest)\s+du\s+(?:bitte\s+)?", _I)

_KNOW = r"(?:ob|wann)\s+ich\s+(?:gerade\s+)?(?:zu\s?hause|daheim|da)\s+bin"
_CONSENT = re.compile(rf"^\W*(?:erika\W+)?(?:bitte\s+)?(?:merk\w*\s+dir|du\s+darfst\s+(?:dir\s+merken|wissen|sehen|merken)|achte\s+darauf|schau\w*)\s*,?\s*(?:bitte\s+|ab\s+jetzt\s+)?{_KNOW}\W*$", _I)
_REVOKE = re.compile(rf"\b(?:nicht\s+mehr|nicht\s+länger|hör\w*\s+auf)\b.*\b{_KNOW}|\b(?:vergiss|lösch\w*)\s+meine\s+anwesenheit\b|\banwesenheit\b.*\baus(?:schalten)?\W*$", _I)
_LIST = re.compile(r"^\W*(?:erika\W+)?(?:welche|was\s+für|zeig\w*(?:\s+mir)?(?:\s+alle)?(?:\s+(?:meine|unsere|die))?|nenn\w*(?:\s+mir)?(?:\s+(?:meine|unsere|die|alle))*)\s+regeln\b", _I)
_DROP = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:lösch\w*|entfern\w*|vergiss|beende\w*)\s+(?:bitte\s+)?(?P<all>alle\s+)?(?:die|meine|unsere)?\s*regeln?\b\s*(?P<x>.*?)\W*$", _I)
_YES, _NO = re.compile(r"^\W*(?:ja|klar|gern\w*|einverstanden|okay|ok|mach\s+das|in\s+ordnung)\b[\w\s,]{0,20}\W*$", _I), re.compile(r"^\W*(?:nein|nee|lieber\s+nicht|nicht)\b", _I)

ASK_FIRST = ("Dafür muss ich merken, ob du zu Hause bist. Ich erkenne das an deinem Handy im WLAN, nie an deinem Standort. "
             "Andere im Haus können mich dann fragen, ob du da bist. Einverstanden?")
IN_APP = ("Dafür muss ich merken dürfen, ob du zu Hause bist, und das entscheidest nur du selbst. "
          "Schalte es in der App unter Einstellungen, Für dich ein. Danach lege ich die Regel gern an.")
_pending: dict[str, tuple[str, float]] = {}


class _DryRun:
    """Nimmt Roboter-Befehle nur auf. So entsteht die Regel aus demselben Code, ohne dass etwas losfährt."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.other = False

    def clean_segments(self, body: dict[str, Any]) -> dict[str, Any]:
        self.jobs.append(dict(body))
        return {"ok": True}

    def command(self, *_a: Any, **_k: Any) -> dict[str, Any]:
        self.other = True
        return {"ok": True}


def _robot_jobs(ctx: SkillContext, rest: str) -> tuple[list[dict[str, Any]], str | None]:
    from app.services import equipment
    core, cfg = ctx.core, equipment.config()
    try:
        vacuums = [{**r, "state": "docked", "base_state": "docked"} for r in equipment.robots(cfg)]
    except Exception:  # noqa: BLE001
        vacuums = []
    if not vacuums:
        return [], "Ein Saugroboter ist bei mir nicht eingerichtet."
    dry, choice, started = _DryRun(), dict(core._robot_choice), {k: list(v) for k, v in core._just_started.items()}
    try:
        said = core._vacuum_command(rest.lower(), vacuums, (cfg.get("robots") or {}).get("vacuum_configs") or {}, dry, ctx.person_name)
    finally:
        core._robot_choice, core._just_started = choice, started
    if not dry.other and not dry.jobs and str(said or "").rstrip().endswith("?"):
        return [], str(said)                      # „Den Flur gibt es oben und unten. Welcher soll fahren?“
    if dry.other or not dry.jobs or any(not j.get("segments") for j in dry.jobs):
        return [], "Sag mir dazu bitte genau, was geputzt werden soll, zum Beispiel: Wenn niemand zu Hause ist, saug die Küche."
    names = {r["entity_id"]: r["name"] for r in vacuums}
    what = rest.strip(" ,.!")
    return [{"type": "robot_clean", "label": f"{names[j['entity_id']]}: {what}", "name": names[j["entity_id"]], **j} for j in dry.jobs], None


def _light(ctx: SkillContext, rest: str) -> tuple[dict[str, Any] | None, str | None]:
    from app.modules.floors import service as F
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.light_words import plain
    command = plain(rest)
    if re.search(r"\balles\b|\b(?:alle|überall)\b", command, _I) and _OFF.search(command):
        command = "Schalte alle Lichter aus" if F.pick(command) is None and not re.search(r"\baußer\b", command, _I) else command
    ha = HomeAssistantProvider()
    lights = ha.get_lights()
    if not lights:
        return None, "Lichter sind bei mir nicht eingerichtet."
    everywhere = re.search(r"\b(?:alle|überall)\b", command, _I) or F.pick(command) is not None
    if not everywhere and not ha._find_lights(command.lower(), lights):
        if re.search(r"\b(?:im|in|bei|am)\b", command, _I):
            groups = [" ".join(str(x["name"]).split()) for x in lights if x.get("is_group")] or [" ".join(str(x["name"]).split()) for x in lights]
            return None, f"Dieses Licht kenne ich nicht. Schalten kann ich: {', '.join(groups[:8])}."
        if not _OFF.search(command):
            return None, "Welches Licht soll das sein? Sag mir bitte den Raum dazu."
        command = "Schalte alle Lichter aus"
    obj, act = ctx.core._light_phrase(command)
    return {"type": "light", "label": "Licht", "command": command, "object": obj, "act": act}, None


def _spoken(p: dict[str, Any], me: str | None) -> str:
    from app.modules.watches.presence_rule import describe
    if p["who"] != "*" and me and p["who"] == me.lower():
        text = "du nicht zu Hause bist" if p["event"] == "away" else "du nach Hause kommst"
        return text + (" und es dunkel ist" if p.get("dark") else "")
    return describe(p)


def _make(ctx: SkillContext, text: str, m: re.Match[str]) -> str | None:
    from app.modules.presence import service as P
    from app.modules.watches import presence_rule, service as ws
    from app.services import app_keys, equipment, premium
    core, me = ctx.core, ctx.person_name
    rest = f"{text[:m.start()]} {text[m.end():]}"
    dark = bool(m["dark"] or _DARK.search(rest))
    rest = " ".join(re.sub(r"\s*,(?:\s*,)*", ",", _DARK.sub(" ", rest)).split())
    rest = re.sub(r"^\W*(?:erika\W+)?(?:(?:dann|bitte|immer)\W+)*|\s*,\s*$", "", rest, flags=_I).strip(" ,")
    if _ASK_DO.match(rest):
        rest = _ASK_DO.sub("", rest).rstrip("? ")
    elif _ASKING.search(rest):
        return None
    who = (m["w"] or "").lower()
    remind, tell = _REMIND.search(rest), _TELL.search(rest)
    if not (remind or tell or _LIGHT.search(rest) or _RADIO.search(rest) or _OTHER.search(rest) or _ORDER.search(rest)):
        return None
    names = {n.lower(): n for n in core._person_names()}
    if who not in ("", "ich", "wir", "alle", "jemand") and who not in names:
        return None                       # „wenn Willi fertig ist“, „wenn es regnet“: nicht unsere Sache
    if not (equipment.config().get("watches") or {}).get("enabled", True):
        return "Aufträge sind im Admin ausgeschaltet, deshalb kann ich mir keine Regel merken."
    if not premium.has(P.FEATURE):
        return premium.refusal(P.FEATURE)

    # Wer?
    if m["none"] or who in ("wir", "alle", "jemand"):
        event = "away" if m["none"] or m["away"] else "any_home" if who == "jemand" else "all_home"
        p: dict[str, Any] = {"who": "*", "name": "alle", "event": event}
        if who == "jemand" and m["away"]:
            return None
        if not P.people():
            return "Noch darf ich von niemandem merken, ob er zu Hause ist. Das schaltet jede Person selbst in der App ein, unter Einstellungen, Für dich."
    else:
        person = me if who == "ich" else names[who]
        if not person:
            return "Dafür muss ich wissen, wer du bist. Sag es mir am besten in der App auf deinem Handy."
        if not P.consented(person):
            if who != "ich":
                return f"Von {person} darf ich nicht merken, ob jemand zu Hause ist. Das geht nur, wenn {person} es selbst in der App einschaltet, unter Einstellungen, Für dich."
            if (app_keys.verified_person() or "").lower() != person.lower():
                return IN_APP
            _pending[person.lower()] = (text, time.monotonic())
            return ASK_FIRST
        p = {"who": person.lower(), "name": person, "event": "away" if m["away"] else "home"}
    if dark:
        p["dark"] = True

    # Was?
    always = bool(_ALWAYS.search(f"{m['if']} {text}"))
    repeat = always or not (remind or tell or _ONCE.search(text))
    jobs: list[dict[str, Any] | None] = [None]
    label, note = "", ""
    if remind:
        what = re.sub(r"^(?:an|dass|ans)\s+", "", remind["x"].strip(" ,.!"), flags=_I).strip()
        if not what:
            return "Woran soll ich denken?"
        label = f"{what[0].upper()}{what[1:]}"
    elif tell:
        label = presence_rule.reason(p)
    elif _OTHER.search(rest) and not _LIGHT.search(rest):
        return "Das kann ich in so einer Regel nicht. Es geht mit Licht, Saugrobotern, dem Ausschalten vom Radio und mit Erinnerungen."
    elif re.search(r"\bnicht\b|\bkein\w*\b", rest, _I):
        return "Sag mir bitte, was ich tun soll, nicht was ich lassen soll."
    elif _RADIO.search(rest):
        if not _OFF.search(rest):
            return "Das Radio kann ich in so einer Regel nur ausschalten."
        jobs = [{"type": "radio", "label": "Radio", "object": "das Radio", "act": "aus",
                 "command": "radio:" + json.dumps({"do": "stop", "station": None, "player": None, "client": None})}]
        label = "Radio aus"
    elif _LIGHT.search(rest) and (_OFF.search(rest) or _ON.search(rest)):
        job, problem = _light(ctx, rest)
        if not job:
            return problem
        jobs, label = [job], f"{job['object'][:1].upper()}{job['object'][1:]} {job['act']}"
    else:
        from app.services import robot_speech
        if core._robot_later(rest) or not robot_speech.wants_cleaning(rest):
            return None if not _ORDER.search(rest) else "Das habe ich für die Regel nicht verstanden. Es geht mit Licht, Saugrobotern, dem Ausschalten vom Radio und mit Erinnerungen."
        found, problem = _robot_jobs(ctx, rest)
        if problem:
            return problem
        jobs = list(found)
        # Nachts im Flugmodus sieht ein Handy aus, als wäre es weg
        p.update(daily=True, from_h=8, to_h=20)
        note = " Höchstens einmal am Tag und nur zwischen 8 und 20 Uhr."

    now = presence_rule.met(p)
    try:
        for job in jobs:
            params = {**p, **({"action": job} if job else {})}
            made = ws.create("presence", params, job["label"] if job and job["type"] == "robot_clean" else label, me, days=365 if repeat else 30, repeat=repeat)
            if now and p["event"] != "away":
                ws.disarm(made["id"])       # schon zu Hause: gilt ab dem nächsten Mal
    except ValueError as exc:
        return str(exc)
    from app.modules.plus import discover
    discover.note("presence")
    cond = _spoken(p, me)
    if remind:
        said = f"Okay, ich erinnere dich, {'jedes Mal ' if repeat else ''}wenn {cond}: {label}."
    elif tell:
        said = f"Okay, ich melde mich{', jedes Mal' if repeat else ''}, wenn {cond}."
    elif jobs[0]["type"] == "robot_clean":
        said = f"Okay, {'immer ' if repeat else ''}wenn {cond}, schicke ich {' und '.join(dict.fromkeys(j['name'] for j in jobs))} los.{note}"
    else:
        said = f"Okay, {'immer ' if repeat else ''}wenn {cond}, schalte ich {jobs[0]['object']} {jobs[0]['act']}."
    if p["event"] == "away" and not (remind or tell):
        said += " Als weg zählt, wessen Handy zehn Minuten nicht im WLAN war."
    if p["who"] == "*" and (missing := [n for k, n in names.items() if k not in P.people()]):
        said += f" Von {' und '.join(missing) if len(missing) < 3 else ', '.join(missing[:-1]) + ' und ' + missing[-1]} weiß ich nicht, ob jemand da ist."
    elif p["who"] != "*" and P.is_home(p["name"]) is None:
        said += " Öffne die App dafür bitte einmal zu Hause im WLAN, damit ich dein Handy erkenne."
    return f"{said} Du findest das unter Aufträge."


def _consent(person: str | None, on: bool) -> str:
    from app.modules.presence import service as P
    from app.services import app_keys, premium
    if not person:
        return "Dafür muss ich wissen, wer du bist. Sag es mir am besten in der App auf deinem Handy."
    if not on:
        if not P.consented(person):
            return "Das merke ich mir auch jetzt nicht."
        P.set_consent(person, False)
        return "Okay, ich merke mir nicht mehr, ob du zu Hause bist. Den Verlauf habe ich gelöscht."
    if not premium.has(P.FEATURE):
        return premium.refusal(P.FEATURE)
    if P.consented(person):
        return "Das mache ich schon."
    if (app_keys.verified_person() or "").lower() != person.lower():
        return IN_APP.replace(" Danach lege ich die Regel gern an.", "")
    P.set_consent(person, True)
    return ("Okay, ab jetzt merke ich mir, ob dein Handy im WLAN ist."
            + ("" if P.is_home(person) is not None else " Öffne die App dafür bitte einmal zu Hause."))


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    me = ctx.person_name
    key = (me or "").lower()
    if len(text) > 220:
        return None, None
    if key in _pending:
        asked, at = _pending.pop(key)
        if time.monotonic() - at < 180:
            if _YES.match(text):
                said = _consent(me, True)
                if not (m := _CLAUSE.search(asked)):
                    return said, None
                return _make(ctx, asked, m) or said, None
            if _NO.match(text):
                return "In Ordnung, dann merke ich mir das nicht und lege keine Regel an.", None
    if _REVOKE.search(text):
        return _consent(me, False), None
    if _CONSENT.match(text):
        return _consent(me, True), None
    from app.modules.watches import service as ws
    if _LIST.match(text):
        rules = [w for w in ws.active() if w["kind"] == "presence"]
        if not rules:
            return "Es gibt noch keine Regeln. Sag zum Beispiel: Wenn ich nicht zu Hause bin, schalte alle Lichter aus.", None
        return f"{'Eine Regel gibt es' if len(rules) == 1 else f'Es gibt {len(rules)} Regeln'}: " + "; ".join(f"wenn {_spoken(w['params'], me)}: {w['text']}" for w in rules) + ".", None
    if d := _DROP.match(text):
        rules = [w for w in ws.active() if w["kind"] == "presence"]
        words = [w for w in re.findall(r"[\wäöüß]{3,}", d["x"].lower()) if w not in ("mit", "dem", "der", "das", "die", "für", "vom", "den", "zum", "wenn", "ich")]
        hit = rules if d["all"] else [w for w in rules if words and all(x in f"{w['text']} {ws.describe('presence', w['params'])}".lower() for x in words)]
        if not rules:
            return "Es gibt keine Regeln.", None
        if not hit and not words and len(rules) == 1:
            hit = rules
        if not hit or not d["all"] and len(hit) > 1:
            return "Welche Regel meinst du: " + "; ".join(w["text"] for w in (hit or rules)[:6]) + "?", None
        for w in hit:
            ws.cancel_id(w["id"])
        return "Gelöscht: " + "; ".join(w["text"] for w in hit) + ".", None
    m = _CLAUSE.search(text)
    return (_make(ctx, text, m) if m else None), None


SKILL = Skill(name="presence_rules", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
