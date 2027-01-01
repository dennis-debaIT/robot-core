"""„Ist Berta gerade erreichbar?“, „Ist er noch offline?“, „Seit wann ist der Mäher weg?“

Am 01.01.2027 sagte das Sprachmodell „wieder im Dienst“, der Roboter war da seit drei Minuten weg. Hier wird nachgesehen."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_MID = r"(?:(?:gerade|grade|jetzt|wieder|noch|schon|denn|aktuell|momentan|im\s+moment|eigentlich|immer|endlich|auch|nun|mal|nicht|nie|mehr|überhaupt|so|lange|für\s+dich|bei\s+dir|eine?)\s+)*"
_UP = r"(?:online|erreichbar|verfügbar|verbunden|ansprechbar|am\s+netz|im\s+(?:netz|wlan|internet))"
_DOWN = r"(?:offline|unerreichbar|ausgefallen|weg)"
_SOFT = r"(?:wieder\s+da|zurück)"
_HEAD = r"^\W*(?:(?:erika|und|hey|ok|okay|du|sag\s+mal|sag|weißt\s+du|ob|bitte)\W+)*"
_ASK = [re.compile(_HEAD + x + r"(?:\s+(?:gerade|jetzt|im\s+moment|momentan|aktuell|oder(?:\s+nicht)?|eigentlich))*\W*$", _I) for x in (
    # „es Berta gerade erreichbar“: so kommt ein verschlucktes „ist“ aus der Spracherkennung
    rf"(?:(?P<why>seit\s+wann|wie\s+lange|warum|wieso|weshalb)\s+)?(?:ist|sind|is|es|war)\s+(?P<n>.+?)\s+{_MID}(?P<s>{_UP}|{_DOWN}|{_SOFT})",
    rf"(?:(?P<why>seit\s+wann|wie\s+lange|warum|wieso|weshalb)\s+)?(?:hat|haben)\s+(?P<n>.+?)\s+{_MID}(?:k?eine?\s+)?(?P<s>verbindung|empfang|netz|wlan|internet)",
    rf"(?:kannst|könntest)\s+du\s+(?P<n>.+?)\s+{_MID}(?P<s>erreichen)",
    rf"erreichst\s+du\s+(?P<n>.+?)(?P<s>)",
)]
_BARE = re.compile(_HEAD + rf"(?P<n>.+?)\s+(?:ist\s+)?{_MID}(?P<s>{_UP}|offline)\s*\?\s*$", _I)
_NOT = re.compile(r"\b(?:wenn|sobald|falls|bescheid|meld\w*|erinner\w*|kamera\w*|klingel\w*|drucker\w*|internet\s+\w+|home\s*assistant|sprachmodell|server|ich|wir|du\s+(?:online|offline|da))\b", _I)
_PRONOUN = re.compile(r"^(?:er|der|sie|es|ihn|den|die|das)$", _I)
_KIND = re.compile(r"\b(?P<m>\w*mäh\w*)\b|\b(?:\w*robot\w*|\w*sauger)\b", _I)
_ARTICLE = re.compile(r"^(?:der|die|das|den|dem|unser\w*|mein\w*|alle|beide|all\s+(?:die|unsere))\s+", _I)
_DEVICES = ("media_player", "climate", "switch", "light", "fan", "cover", "lock", "humidifier", "water_heater")


def _since(iso: str | None) -> str:
    """„seit 12:24 Uhr“, „seit gestern um 14:10 Uhr“, „seit dem 17.12.“"""
    from app.brain.tools import local_tz
    try:
        at = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(local_tz())
    except ValueError:
        return ""
    days = (datetime.now(local_tz()).date() - at.date()).days
    return f"seit {at:%H:%M} Uhr" if days <= 0 else f"seit gestern um {at:%H:%M} Uhr" if days == 1 else f"seit dem {at:%d.%m.}"


def _answer(eid: str, name: str, negative: bool, why: str, soft: bool) -> str | None:
    from app.modules.watches import online, robot_wait
    gone, since = online._gone_state(eid)
    if gone is None:
        return "Home Assistant antwortet mir gerade nicht, deshalb weiß ich es im Moment nicht."
    if gone and eid.startswith("lawn_mower."):
        from app.modules.robots import winter
        if nap := winter.asleep(eid):
            lead = "" if why else "Ja, " if negative else "Nein, "
            return f"{lead}{name} macht Winterschlaf{', ' + s.rstrip('.') if (s := winter.since(nap)) else ''}. Solange ist er nicht erreichbar, und das ist in Ordnung."
    if gone:
        out = f"{'' if why else 'Ja, ' if negative else 'Nein, '}{name} ist gerade nicht erreichbar, {_since(since)}".rstrip(" ,.") + "."
        if re.match(r"wa|wie?s|we", why, _I) and not why.lower().startswith("wie "):
            out += " Den Grund bekomme ich nicht gemeldet. Oft liegt es am WLAN, am Strom oder an einer Störung beim Hersteller."
        if job := robot_wait.waiting().get(eid):
            out += f" Vorgemerkt ist: {job['text']}."
        return out
    if soft:
        return None                       # „Ist er wieder da?“ heißt bei einem erreichbaren Roboter: zurück an der Station
    if negative or why:
        return f"{'Nein, ' if not why else ''}{name} ist gerade erreichbar."
    if eid.partition(".")[0] in ("vacuum", "lawn_mower"):
        try:
            from app.services import robot_status
            svc, robots = import_module("app.skills.009_robot_followup")._robots()
            robot = next(r for r in robots if r["entity_id"] == eid)
            return f"Ja, erreichbar. {robot_status.line(svc, robot)}."
        except Exception:  # noqa: BLE001 — ohne Einzelheiten bleibt die Antwort richtig
            pass
    return f"Ja, {name} ist erreichbar."


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text.split()) > 14 or _NOT.search(text):
        return None, None
    m = next((x for rx in _ASK if (x := rx.match(text))), None) or _BARE.match(text)
    if not m:
        return None, None
    state, why = m["s"].lower(), (m.groupdict().get("why") or "")
    negative = bool(re.match(_DOWN + "$", state, _I)) != bool(re.search(r"\b(?:nicht|nie|keine?)\b", text[m.end("n"):], _I))
    soft = state == "weg" and not why or bool(re.match(_SOFT + "$", state, _I))
    who = re.sub(r"\s+(?:noch|wieder|schon|gerade|denn|nicht|immer)$", "", m["n"].strip(), flags=_I)
    from app.services import equipment
    cfg = equipment.config()
    robots = equipment.robots(cfg) + equipment.robots(cfg, "lawn_mower")
    picked = ctx.core._robots_named(who, robots)
    if not picked and _PRONOUN.match(who):
        follow = import_module("app.skills.009_robot_followup")
        said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).lower()
        picked = [r for r in robots if r["name"].lower() in said]
        if not picked and (notices := follow.open_notices(ctx.person_name)):
            one = follow._of_notice(notices[0], robots)
            picked = [one] if one else []
        if len(picked) != 1:
            return None, None
    elif not picked and (k := _KIND.search(who)):
        mower = bool(k["m"])
        picked = [r for r in robots if (r["entity_id"].startswith("lawn_mower") if mower else r["entity_id"].startswith("vacuum") or "sauger" not in who.lower() and "saug" not in who.lower())]
        if not picked:
            return None, None
    if len(picked) > 1:
        if soft:
            return None, None
        from app.modules.watches import online
        seen = {r["name"]: online._gone_state(r["entity_id"]) for r in picked}
        if all(g is None for g, _ in seen.values()):
            return "Home Assistant antwortet mir gerade nicht, deshalb weiß ich es im Moment nicht.", None
        off = [f"{n} ({_since(at)})" for n, (g, at) in seen.items() if g]
        on = [n for n, (g, _) in seen.items() if g is False]
        join = lambda x: " und ".join(y for y in (", ".join(x[:-1]), x[-1]) if y)  # noqa: E731
        if not off:
            return f"{join(on)} sind alle erreichbar.", None
        return f"Nicht erreichbar {'ist' if len(off) == 1 else 'sind'} gerade {join(off)}." + (f" {join(on)} {'ist' if len(on) == 1 else 'sind'} erreichbar." if on else ""), None
    if picked:
        return _answer(picked[0]["entity_id"], picked[0]["name"], negative, why, soft), None
    if soft or state == "verbunden" or who.lower() in {n.lower() for n in ctx.core._person_names()}:
        return None, None
    try:
        from app.modules.watches import online, service as ws
        name = _ARTICLE.sub("", who)
        found = online.find_device(name)
    except Exception:  # noqa: BLE001
        return None, None
    # Nur bei genau diesem Namen: „Ist Lina online?“ meint nicht ihre Lampe
    if not found or found["entity_id"].partition(".")[0] not in _DEVICES or ws._norm(found["name"]) != ws._norm(name):
        return None, None
    return _answer(found["entity_id"], found["name"], negative, why, soft), None


SKILL = Skill(name="reachable", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
