"""„Wann wurde die Küche zuletzt gewischt?“, „Wie oft hat der Sauger diese Woche geputzt?“, „Wo wurde lange nicht gesaugt?“

Steht alles im Reinigungsprotokoll. Vorher nannte Erika bei „die Küche“ einfach die letzte Fahrt, egal in welchem Raum.
Heute und „zuletzt“ sind frei, der Rückblick auf andere Zeiträume gehört zu Erika Plus."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_CLEAN = r"(?:gesaugt|gewischt|geputzt|gereinigt|gefahren|gemacht|geschafft|sauber\s*gemacht)"
_ROBOT = re.compile(r"\b(?:\w*roboter\w*|\w*sauger|sauger\w*)\b", _I)
_LAST = re.compile(r"\bwann\b.*\b" + _CLEAN + r"\b|\bwie\s+lange\s+ist\s+es\s+her\b.*\b" + _CLEAN + r"\b|\b(?:wurde|ist)\b.*\b(?:heute|schon)\b.*\b" + _CLEAN + r"(?:\s+worden)?\W*$", _I)
_OFTEN = re.compile(r"\b(?:wie\s+oft|wie\s*viele?\s*mal\w*)\b.*\b" + _CLEAN + r"\b", _I)
_MUCH = re.compile(r"\bwie\s+(?:lange|viel\w*|groß\w*)\b.*\b" + _CLEAN + r"\b", _I)
_DID = re.compile(r"\bwas\s+(?:hat|haben)\b.*\b" + _CLEAN + r"\W*$|\bwelche\s+(?:räume|zimmer)\b.*\b(?:hat|haben|wurden?)\b.*\b" + _CLEAN + r"\b", _I)
_LONGEST = re.compile(r"\b(?:welche[rs]?\s+(?:raum|räume|zimmer)|wo)\b.*\b(?:am\s+längsten|(?:schon\s+)?lange|länger)\s+(?:nicht|nichts)\b"
                      r"|\b(?:welche[rs]?\s+(?:raum|räume|zimmer)|wo)\b.*\b(?:muss|müsste|sollte)\b.*\b(?:wieder|mal)\b.*\b(?:gesaugt|gewischt|geputzt)\s+werden\b", _I)
_USUAL = re.compile(r"\bwie\s+lange\s+(?:dauert|braucht)\b", _I)
_USUAL_WORD = re.compile(r"\b(?:normalerweise|gewöhnlich|üblicherweise|sonst|meistens|im\s+schnitt|durchschnittlich|für|saugen|wischen|putzen|zu\s+\w+en)\b", _I)
_NOT = re.compile(r"\b(?:ich|wir|du|erinner\w*|auto|fenster|wäsche|rasen|mäh\w*|noch)\b", _I)
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def _period(text: str, now: datetime) -> tuple[datetime, datetime, str] | None:
    """(Beginn, Ende, Wort) des gefragten Zeitraums."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if re.search(r"\bvorgestern\b", text, _I):
        return day - timedelta(days=2), day - timedelta(days=1), "vorgestern"
    if re.search(r"\bgestern\b", text, _I):
        return day - timedelta(days=1), day, "gestern"
    if re.search(r"\bheute\b", text, _I):
        return day, now, "heute"
    week, month = day - timedelta(days=day.weekday()), day.replace(day=1)
    if re.search(r"\b(?:letzte[nr]?|vorige[nr]?|vergangene[nr]?)\s+woche\b", text, _I):
        return week - timedelta(days=7), week, "letzte Woche"
    if re.search(r"\bwoche\b", text, _I):
        return week, now, "diese Woche"
    if re.search(r"\b(?:letzte[nrm]?|vorige[nrm]?|vergangene[nrm]?)\s+monat\b", text, _I):
        return (month - timedelta(days=1)).replace(day=1), month, "letzten Monat"
    if re.search(r"\bmonat\b", text, _I):
        return month, now, "diesen Monat"
    if m := re.search(r"\b(\d{1,2})\s+tage\w*\b", text, _I):
        return day - timedelta(days=int(m[1]) - 1), now, f"in den letzten {m[1]} Tagen"
    return None


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} und {parts[-1]}" if parts else ""


def _when(at: datetime, now: datetime, clock: bool = True) -> str:
    days = (now.date() - at.date()).days
    day = "heute" if days == 0 else "gestern" if days == 1 else "vorgestern" if days == 2 else f"am {_DAYS[at.weekday()]}" if days < 7 else f"am {at.day}.{at.month}."
    return f"{day} um {at:%H:%M} Uhr" if clock and days < 7 else day


def _duration(minutes: float) -> str:
    n = max(1, round(minutes))
    if n < 90:
        return f"{n} Minute{'n' if n != 1 else ''}"
    h, m = divmod(n, 60)
    return f"{h} Stunde{'n' if h != 1 else ''}" + (f" und {m} Minuten" if m > 1 else "")


def _times(n: int) -> str:
    return "einmal" if n == 1 else "zweimal" if n == 2 else "dreimal" if n == 3 else f"{n}-mal"


def _the(room: str) -> str:
    from app.integrations.robot_core import _room_accusative
    return _room_accusative(room)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _verb(run: dict[str, Any]) -> str:
    return "gesaugt und gewischt" if run["wet"] and run["dry"] else "gewischt" if run["wet"] else "gesaugt"


def _usual(core: Any, text: str, robots: list, conf: dict[str, Any]) -> str | None:
    """„Wie lange braucht er für die Küche?“ — aus gleichen Reinigungen."""
    from app.modules.robots import history as H
    from app.modules.robots.eta import EtaService
    from app.services import robot_speech
    out = []
    for r in robots:
        vc = conf.get(r["entity_id"]) or {}
        hits = [x for x in vc.get("rooms") or [] if x.get("name") and core._room_in_text(str(x["name"]), text.lower())]
        if not hits:
            continue
        dry, wet = robot_speech.mode_words(text)
        modes = {str(m.get("key")): str(m.get("cleaning_mode_option") or m.get("key")) for m in vc.get("modes") or []}
        want = (["sweeping_and_mopping", "mopping_after_sweeping"] if dry and wet else ["mopping", "sweeping_and_mopping"] if wet
                else ["sweeping"] if dry else [str(vc.get("default_mode") or "")])
        key = next((k for k in want if k in modes), None) or next(iter(modes), "")
        res = EtaService().preview(r["entity_id"], [x["id"] for x in hits], modes.get(key, key), 1)
        rooms = _join([_the(str(x["name"])) for x in hits])
        if seen := H.usual(H.load(r, days=90), [str(x["name"]) for x in hits], dry, wet)[:3]:
            out.append(f"{r['name']} braucht für {rooms} " + (f"etwa {_duration(seen[0][1])}, bei „{seen[0][0]}“." if len(seen) == 1 else
                       "meistens etwa " + "; ".join(f"{_duration(m)} bei „{name}“" for name, m, _ in seen) + "."))
            continue
        what = {"sweeping": "nur gesaugt", "mopping": "nur gewischt", "sweeping_and_mopping": "gesaugt und gewischt",
                "mopping_after_sweeping": "erst gesaugt, dann gewischt"}.get(key, "")
        if res.get("available"):
            out.append(f"{r['name']} braucht für {rooms} etwa {_duration(res['remaining_min'])}" + (f", {what}" if what else "")
                       + (". Das ist grob gerechnet." if res.get("rough") else "."))
        else:
            out.append(f"Für {rooms} habe ich bei {r['name']} noch keine Erfahrungswerte.")
    return " ".join(out) or None


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    usual = _USUAL.search(text) and _USUAL_WORD.search(text)
    kind = ("longest" if _LONGEST.search(text) else "often" if _OFTEN.search(text) else "did" if _DID.search(text)
            else "much" if _MUCH.search(text) else "last" if _LAST.search(text) else "usual" if usual else None)
    if not kind or _NOT.search(text) or len(text.split()) > 14:
        return None, None
    from app.brain.tools import local_tz
    from app.modules.robots import history as H
    from app.services import equipment, premium
    try:
        cfg = equipment.config()
        robots = equipment.robots(cfg)
    except Exception:  # noqa: BLE001 — ohne Home Assistant antwortet der normale Weg
        return None, None
    if not robots:
        return None, None
    named = ctx.core._robots_named(text, robots)
    about, picked = bool(named or _ROBOT.search(text)), named or robots
    conf = (cfg.get("robots") or {}).get("vacuum_configs") or {}
    if kind == "usual":
        return _usual(ctx.core, text, picked, conf), None
    known = {str(x["name"]) for r in picked for x in (conf.get(r["entity_id"]) or {}).get("rooms") or [] if x.get("name")}
    passive = bool(re.search(r"\b(?:wurden?|worden|ist)\b", text, _I))
    now = datetime.now(local_tz())
    period = _period(text, now)
    for r in picked:
        try:
            H.catch_up(r["entity_id"])
        except Exception:  # noqa: BLE001 — dann gilt der letzte Stand
            pass
    runs = sorted((x for r in picked for x in H.load(r)), key=lambda x: x["start"])
    for x in runs:
        x["start"], x["end"] = x["start"].astimezone(local_tz()), x["end"].astimezone(local_tz())
    names = known | {room for x in runs for room in x["rooms"]}
    asked = [n for n in names if ctx.core._room_in_text(n, text.lower())]
    # Ohne Roboter in der Frage nur, wenn es um einen seiner Räume geht und niemand als Putzender genannt ist
    if not about and not (kind == "longest" or passive and asked):
        return None, None
    if named and len(named) < len(robots) and not asked:
        other = {str(x["name"]) for r in robots for x in (conf.get(r["entity_id"]) or {}).get("rooms") or [] if x.get("name")}
        if miss := [n for n in other if ctx.core._room_in_text(n, text.lower())]:
            return f"{_cap(_the(miss[0]))} macht {named[0]['name']} nicht.", None
    if kind == "last" and not asked or not runs:
        return None, None                         # „Wann zuletzt gefahren?“ beantwortet robot_facts aus dem Gerät
    wet = bool(re.search(r"\bgewischt\b", text, _I))
    if wet:
        runs = [x for x in runs if x["wet"]]
    if asked:
        # „Bad“ steckt auch in „Badezimmer“: der längste Treffer gewinnt
        asked = [n for n in asked if not any(n != o and n.lower() in o.lower() for o in asked)]
        runs = [x for x in runs if set(asked) & set(x["rooms"])]
    what = "gewischt" if wet else "gesaugt" if re.search(r"\bgesaugt\b", text, _I) else "geputzt"
    where = f" {_join([_the(n) for n in asked])}" if asked else ""
    if kind == "last" and not period:
        out = []
        for room in asked:
            hit = H.last_by_room(runs).get(room)
            out.append(f"{_cap(_the(room))} hat {hit['robot']} zuletzt {_when(hit['start'], now)} {_verb(hit)}." if hit
                       else f"{room} wurde, seit ich mitschreibe, von keinem Roboter {what}.")
        return " ".join(out), None
    if kind == "longest":
        last = H.last_by_room([x for x in runs if x["start"] > now - timedelta(days=60)], wet)
        rows = sorted(last.items(), key=lambda kv: kv[1]["start"])
        if not rows:
            return None, None
        never = sorted(n for n in known if n not in last)
        first = f"Am längsten nicht {what} wurde {rows[0][0]}, zuletzt {_when(rows[0][1]['start'], now, clock=False)}."
        more = f" Danach kommt {rows[1][0]}, zuletzt {_when(rows[1][1]['start'], now, clock=False)}." if len(rows) > 1 else ""
        return (first + more).replace("..", ".") + (f" Für {_join(never)} habe ich gar keinen Eintrag." if never else ""), None
    if period is None:
        if kind != "often":
            return None, None
        period = (now - timedelta(days=7), now, "in den letzten sieben Tagen")
    start, end, word = period
    if word != "heute" and not premium.has("robot_history"):
        return premium.refusal("robot_history"), None
    hits = H.between(runs, start, end)
    busy = [r["name"] for r in picked if str(r.get("base_state") or "").lower() == "cleaning"] if word == "heute" else []
    tail = f" Gerade {'ist' if len(busy) == 1 else 'sind'} {_join(busy)} noch unterwegs, das zählt erst am Ende." if busy else ""
    who = _join([r["name"] for r in named]) if named else ""
    if not hits:
        return (f"{who or 'Kein Saugroboter'} hat {word}{where} {'nicht ' if who else ''}{what}." + tail)[0:], None
    done = [f"{n} {_times(c)}" for n in dict.fromkeys(x["robot"] for x in hits) if (c := sum(x["robot"] == n for x in hits))]
    if kind == "often":
        return f"{word[0].upper()}{word[1:]} {'haben' if len(done) > 1 else 'hat'} {_join(done)}{where} {what}." + tail, None
    out = []
    for n in dict.fromkeys(x["robot"] for x in hits):
        own = [x for x in hits if x["robot"] == n]
        minutes = sum(x["minutes"] for x in own)
        area = round(sum(float(x["area"] or 0) for x in own))
        # Fläche und Zeit gelten für die ganze Fahrt, nicht für den einen Raum darin
        whole = not asked or all(len(x["rooms"]) == 1 for x in own)
        line = f"{n} hat {word} {_times(len(own))}{where} {what}"
        if whole:
            line += f", zusammen {_duration(minutes)}" if len(own) > 1 else f", {_duration(minutes)} lang"
            line += f", {area} m²" if area and all(x["area"] for x in own) else ""
        if kind in ("did", "last") and not asked:
            count: dict[str, int] = {}
            for x in own:
                for room in x["rooms"]:
                    count[room] = count.get(room, 0) + 1
            top = sorted(count.items(), key=lambda kv: -kv[1])
            line += ". Dran waren " if len(top) > 1 else ". Dran war "
            line += _join([room + (f" ({_times(c)})" if c > 1 else "") for room, c in top])
        out.append(line + ".")
    return " ".join(out) + tail, None


SKILL = Skill(name="robot_history", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
