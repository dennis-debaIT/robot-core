"""Befehle mit Zeit, die sonst sofort ausgeführt wurden.

„Stell das Radio in einer halben Stunde aus“ schaltete sofort ab, „Saug jeden Montag das Wohnzimmer“ schickte den
Roboter sofort los. Radio geht mit Uhrzeit, Wiederholungen kann Erika nicht und sagt das."""
from __future__ import annotations

import re
from datetime import timedelta, timezone
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_DAYS = r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
_REGULAR = re.compile(rf"\b(?:jede[nrsm]?|alle)\s+(?:\w+\s+)?(?:tage?|morgen|mittag|abend|nacht|woche|wochen|stunde|{_DAYS}|wochenende|werktag\w*)\b|\b(?:täglich|wöchentlich|stündlich|werktags|regelmäßig)\b"
                      rf"|\b(?:{_DAYS})s\b|\bimmer\s+(?:um|ab|am|morgens|abends|montags)\b", _I)
_CLEAN = re.compile(r"\b(?:(?:staub)?saug(?:e|en|t)?|wisch(?:e|en|t)?|putz(?:e|en|t)?|reinig\w*|mäh(?:e|en|t)?|\w*roboter|\w*sauger|mäher)\b", _I)
_LIGHT = re.compile(r"\b(?:licht\w*|lampen?|beleuchtung)\b", _I)
_RADIO = re.compile(r"\b(?:radio|musik)\b", _I)
_NOT = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:wer|wie|was|wann|warum|wieso|ist|sind|hat|haben|ich|wir|er|sie)\b|\b(?:erinner\w*|weck\w*|timer|bescheid|liste|kalender|termin\w*|notier\w*|merk\w*|nicht|wenn|sobald)\b", _I)
_ASK_YOU = re.compile(r"^\W*(?:erika\W+)?(?:kannst|könntest|würdest)\s+du\b", _I)
_WAKE = re.compile(r"\bweck\w*\s+(?:mich|uns)\b.*\bmit\s+(?:dem\s+)?(?:radio|musik)\b", _I)
_FOR = re.compile(r"\bfür\s+(?=(?:\d|ein|zwei|drei|vier|fünf|sechs|acht|zehn|zwanzig|dreißig|fünfzehn))(?:[\wäöüß]+\s+){1,3}?(?:minuten?|min|stunden?|std)\b", _I)
_IN = re.compile(r"\bin\s+(?=(?:\d|ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|zwanzig|dreißig|fünfzehn|vierzig|fünfundvierzig|sechzig|halbe))", _I)


def when(text: str):
    """Zeitpunkt aus „um 22 Uhr“ oder „in einer halben Stunde“, sonst None."""
    from app.services import time_parse_de as T
    at = T.parse_when(text)
    if at.at is not None and not at.unsupported:
        return at.at
    seconds = T.parse_duration_seconds(text) if _IN.search(text) and not at.unsupported else None
    return T.now_local() + timedelta(seconds=seconds) if seconds and 0 < seconds <= 86400 else None


def radio(ctx: SkillContext, text: str, at=None, rule: str | None = None) -> str | None:
    from app.modules.radio import service
    from app.services import equipment
    from app.services.time_parse_de import describe_when, strip_time_expressions
    at = at or when(text)
    if not equipment.radio(equipment.config()) or not at:
        return None
    R = import_module("app.skills.035_radio")
    plan = R.parse(" ".join(re.sub(r"\bin\s*$|\bin\s+(?=(?:an|aus)\b)", " ", strip_time_expressions(text)).split()))
    if not plan or plan[0] not in ("stop", "play"):
        return None
    action, name, room = plan
    player = station = None
    if action == "play":
        station = service.find_station(name)
        if not station:
            return f"Einen Sender „{name}“ habe ich nicht gefunden." if name else "Sag mir dazu bitte, welchen Sender ich spielen soll."
        if room and not (player := service.find_player(R._PREP.sub("", room))):
            return f"Einen Lautsprecher „{R._PREP.sub('', room).title()}“ kenne ich nicht."
    import json
    command = "radio:" + json.dumps({"do": action, "station": station, "player": player, "client": getattr(ctx, "client_id", None)}, ensure_ascii=False)
    from app.services.repeating import spoken as _spoken
    label = "Radio aus" if action == "stop" else f"Radio {station['name'].removeprefix('Radio ')} an"
    ctx.core._store_light_schedule(f"{label} ({_spoken(rule)})" if rule else f"{label} um {at:%H:%M} Uhr", at.astimezone(timezone.utc).isoformat(), ctx.person_name, command, rule)
    if rule:
        from app.services.repeating import spoken
        return f"Okay, {spoken(rule)} um {at:%H:%M} Uhr: {'Radio aus' if action == 'stop' else station['name'] + ' an'}. Zum Beenden sag: Lösche die Erinnerung Radio."
    return f"Okay, ich schalte das Radio {describe_when(at)} aus." if action == "stop" else f"Okay, {station['name']} startet {describe_when(at)}."


def regular(ctx: SkillContext, text: str) -> str | None:
    """„Mach jeden Abend um 8 das Licht im Flur an“, „Radio werktags um 7 an“"""
    from app.services import repeating, time_parse_de as T
    hit = repeating.parse(text)
    if not hit:
        return None
    rule, rest = hit
    clock = import_module("app.skills.109_every").clock(rest)
    if not clock:
        return "Dafür brauche ich eine Uhrzeit. Sag zum Beispiel: Mach jeden Abend um 20 Uhr das Licht im Flur an."
    rule, at = repeating.first(rule, *clock, T.now_local())
    order = " ".join(T.strip_time_expressions(rest).split())
    if _RADIO.search(text) and not _LIGHT.search(text):
        return radio(ctx, order, at, rule)
    from app.services import equipment
    if not equipment.lights() or not ctx.core._LIGHT_SCHEDULE_PATTERN.search(order):
        return None
    ctx.core._store_light_schedule(f"{order[:80]} ({repeating.spoken(rule)})", at.astimezone(timezone.utc).isoformat(), ctx.person_name, order, rule)
    what = re.search(r"\b(?:licht\w*|lampe\w*)\b.*?(?=\s+(?:an|aus|ein|auf)\b)", order, _I)
    return f"Okay, {repeating.spoken(rule)} um {at:%H:%M} Uhr: {order.rstrip(' .!')}. Zum Beenden sag: Lösche die Erinnerung {what.group(0) if what else order.rstrip(' .!')}."


def light_for(ctx: SkillContext, text: str, span: str) -> str | None:
    """„Schalte das Licht im Flur für 10 Minuten ein“ — ging an und nie wieder aus."""
    from app.services import time_parse_de as T
    now = " ".join(text.replace(span, " ").split())
    seconds = T.parse_duration_seconds(span)
    if not seconds or seconds > 86400 or not re.search(r"\b(?:ein|an)\W*$", now, _I) or T.parse_when(now).at is not None:
        return None
    said = ctx.core._try_light_command(now, ctx.person_name)
    if not said or said.endswith("?") or re.search(r"\b(?:nicht|kein\w*|welche\w*)\b", said, _I):
        return said
    at = T.now_local() + timedelta(seconds=seconds)
    ctx.core._store_light_schedule(f"Licht aus um {at:%H:%M} Uhr", at.astimezone(timezone.utc).isoformat(), ctx.person_name, re.sub(r"\b(?:ein|an)\W*$", "aus", now, flags=_I))
    return f"{said} Um {at:%H:%M} Uhr mache ich es wieder aus."


def run_radio(command: str) -> str:
    """Aufgerufen vom Zeitplaner (main.py), wenn die Zeit gekommen ist."""
    import json
    from app.modules.radio import service
    job = json.loads(command.removeprefix("radio:"))
    if job["do"] == "stop":
        if service._read_now():
            service.stop()
        return "Radio aus"
    ok, err = service.play(job["station"], job.get("player"), job.get("client"))
    return "Radio an" if ok else err


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text) > 160 or re.search(r"\b(?:neue\s+(?:haus)?aufgabe|(?:leg|erstell|trag|füg)\w*\s+.*\b(?:haus)?aufgabe)\b", text, _I):
        return None, None                       # „Neue Aufgabe: Fenster putzen alle vier Wochen“ meint keinen Saugroboter
    if _WAKE.search(text) and not text.endswith("?") and not _REGULAR.search(text):
        try:
            said = radio(ctx, re.sub(r"\bweck\w*\s+(?:mich|uns)\b(.*?)\bmit\s+(?:dem\s+)?(?:radio|musik)\b", r"Mach das Radio\1 an", text, flags=_I))
            return (said if said and "startet" in said else None), None
        except Exception:  # noqa: BLE001
            return None, None
    if _NOT.search(text) and not (_ASK_YOU.search(text) and _REGULAR.search(text) and not re.search(r"\berinner|\bweck", text, _I)):
        return None, None
    if _LIGHT.search(text) and not _REGULAR.search(text) and (m := _FOR.search(text)):
        return light_for(ctx, text, m.group(0)), None
    if _REGULAR.search(text):
        if _LIGHT.search(text) or _RADIO.search(text):
            try:
                return regular(ctx, text) or "Das kann ich so nicht regelmäßig einplanen.", None
            except Exception:  # noqa: BLE001 — nie weiterreichen: sonst wird sofort geschaltet
                return "Das konnte ich gerade nicht einplanen. Versuch es bitte noch einmal.", None
        if _CLEAN.search(text):
            from app.services import equipment
            cfg = equipment.config()
            kind = "lawn_mower" if re.search(r"\bmäh|\brasen", text, _I) else "vacuum"
            if equipment.robots(cfg, kind):
                return "Regelmäßige Fahrten kann ich nicht einplanen. Einen festen Zeitplan stellst du in der App des Roboters ein.", None
        return None, None
    try:
        return (radio(ctx, text) if _RADIO.search(text) else None), None
    except Exception:  # noqa: BLE001
        return None, None


SKILL = Skill(name="later_and_regular", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
