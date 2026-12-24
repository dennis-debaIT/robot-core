"""Unbekannte Formulierungen in einen Befehl übersetzen, den Erika kennt.

„Kannst du Karsten mal durch die Bude jagen?“ passt auf kein Muster. Das Sprachmodell nennt über
dieses Werkzeug den bekannten Befehl („schick Carsten los“). Ausgeführt wird hier nichts: Erika
fragt „Meinst du: …?“ und erst ein Ja (Skill 005) löst den Befehl aus. Was sich gar nicht
übersetzen lässt, steht als „Nicht verstanden“ im Protokoll und kann später eingebaut werden.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any

NAME = "befehl_vorschlagen"
TTL_S = 120
SOURCE = "chat.unverstanden"
_I = re.IGNORECASE
_pending: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()

_THING = re.compile(r"\b(?:\w*licht\w*|\w*lampe\w*|funzel\w*|\w*leuchte\w*|beleuchtung|\w*robot\w*|\w*sauger|radio\w*|musik|sender|lied\w*|szene\w*|stimmung|gemütlich\w*|auto|wagen|"
                    r"\w*heiz\w*|klima\w*|laden|dreckig|sauber|krümel\w*|staub\w*|putz\w*|wisch\w*|saug\w*|\w*feg\w*)\b", _I)
_ASK = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:mach|schalt|stell|schick|fahr|start|stopp|spiel|dreh|lass|sorg|jag|kümmer|heiz|kühl|lad|leg|tu|bring|"
                  r"park|weck|ruf|hol|dimm|knips|zünd|wirf|schmeiß)\w*\b"
                  r"|\b(?:kannst|könntest|würdest|magst|willst)\s+du\b|\bich\s+(?:möchte|will|hätte\s+gern\w*|brauche)\b|\bbitte\b"
                  r"|\b(?:soll|sollte|müsste|muss|könnte|darf)\w*\s+(?:\w+\s+){0,6}(?:werden|mal|wieder|los|an|aus)\b", _I)
_INFO = re.compile(r"^\W*(?:erika\W+)?(?:wie|was|wer|wo|wann|warum|wieso|welch\w*|ist|sind|hat|haben|läuft|gibt)\b"
                   r"|\bsagen\b.*\b(?:ob|wie|was|wann|wo|warum)\b|\b(?:erzähl|erklär|sing|gedicht|witz|rezept|geschichte|empfehl|tipp|idee)\w*\b", _I)
# „Das kann ich leider nicht“ — die Absage, nicht „ich kann nicht glauben, dass …“
_REFUSE = re.compile(r"\b(?:das|dies\w*|dir\s+dabei|dabei|\w+)\s+kann\s+ich\s+(?:(?:dir|dabei|leider|gerade|derzeit|aktuell|im\s+moment|momentan|noch|so|selbst|direkt|hier)\s+)*nicht\b"
                     r"|\bich\s+kann\b[^.!?]*\bnicht\b[^.!?]*\b(?:steuern|schalten|starten|ausführen|machen|tun|bedienen|losschicken|abspielen|übernehmen|einstellen|regeln)\b"
                     r"|\b(?:habe|hab)\s+ich\s+(?:leider\s+|gerade\s+)*kein\w*\s+(?:\w+\s+)?(?:zugriff|möglichkeit|\w*werkzeug|funktion)"
                     r"|\bich\s+(?:habe|hab)\s+(?:leider\s+|gerade\s+|dafür\s+|dazu\s+)*kein\w*\s+(?:passende\w*\s+)?(?:zugriff|möglichkeit|werkzeug|funktion)", _I)


def relevant(text: str, robots: list[str] | None = None) -> bool:
    """Klingt der Satz nach einem Auftrag ans Haus?"""
    t = text or ""
    if _INFO.search(t) or not _ASK.search(t):
        return False
    if re.search(r"\b(?:wenn|sobald|falls|bevor|nachdem)\b", t, _I):
        return False                # Bedingung ginge verloren: „erst los, wenn wir weg sind“ wurde „sauge Wohnzimmer“
    if _THING.search(t):
        return True
    return any(re.search(rf"\b{re.escape(w)}", _norm(t)) for n in (robots if robots is not None else _robot_names())
               for w in _norm(n).split() if len(w) > 3)


def _norm(text: str) -> str:
    from app.integrations.robot_core import RobotCore
    return RobotCore._name_norm(text)


def refuses(sentence: str) -> bool:
    return bool(_REFUSE.search(sentence or "")) and not (sentence or "").rstrip().endswith("?")


def _house() -> tuple[list[tuple[str, list[str]]], list[str], list[str]]:
    """(Saugroboter mit Räumen, Szenen, Autos) — nur aus gespeicherter Konfiguration, ohne Netz."""
    from app.database.db import get_connection
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().get_config() or {}
    robots = []
    for eid, c in ((cfg.get("robots") or {}).get("vacuum_configs") or {}).items():
        if isinstance(c, dict):
            robots.append((str(c.get("name") or c.get("label") or eid.split(".")[-1].replace("_", " ")),
                           [str(r.get("name")) for r in c.get("rooms") or [] if isinstance(r, dict) and r.get("name")]))
    try:
        with get_connection() as conn:
            scenes = [r["name"] for r in conn.execute("SELECT name FROM light_scenes").fetchall()]
    except Exception:  # noqa: BLE001
        scenes = []
    cars = [str(v.get("label")) for v in ((cfg.get("vehicles") or {}).get("items") or []) if isinstance(v, dict) and v.get("label")]
    return robots, scenes, cars


def _robot_names() -> list[str]:
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.robot_service import RobotService
        return [str(r.get("name")) for r in RobotService().list_robots_with_config(IntegrationConfigService().get_config() or {})
                if r.get("domain") == "vacuum" and r.get("name")]
    except Exception:  # noqa: BLE001
        return []


def _forms() -> list[str]:
    robots, scenes, cars = _house()
    names = _robot_names()
    rooms = sorted({r for _, rs in robots for r in rs})
    out = ["Licht <Raum> an", "Licht <Raum> aus", "Licht <Raum> auf 30 Prozent", "alle Lichter aus", "spiel Radio", "spiel Radio in <Raum>",
           "spiel <Sender> (nur wenn ein Sender genannt wurde)", "Radio aus"]
    if rooms:
        out += [f"sauge <Raum> (schickt den passenden Saugroboter los, Räume: {', '.join(rooms)})", "wische <Raum>"]
    out += [f"{n} nach Hause (hört auf zu putzen)" for n in names[:4]] + [f"{n} stopp" for n in names[:4]]
    out += [f"aktiviere Szene {s}" for s in scenes[:6]]
    if cars:
        out += ["heize das Auto vor", "lade das Auto", "stoppe das Laden"]
    return out


def recognise(command: str, core: Any) -> bool:
    """Würde ein Skill diesen Befehl ausführen? Prüft nur, führt nichts aus."""
    from app.services import robot_speech
    q = " ".join((command or "").split())
    if not q or len(q) > 120 or "<" in q or q.upper().startswith("KEINER") or "?" in q:
        return False
    try:
        from importlib import import_module
        if import_module("app.skills.035_radio").parse(q):
            return True
    except Exception:  # noqa: BLE001
        pass
    if core._VEHICLE_CLIMATE_PATTERN.search(q) or core._VEHICLE_START_PATTERN.search(q) or core._VEHICLE_STOP_PATTERN.search(q):
        return bool(_house()[2])
    if re.search(r"\bszene\b", q, _I):
        return any(s.lower() in q.lower() for s in _house()[1])
    if core.LIGHT_COMMAND_PATTERN.search(q) and re.search(r"licht|lampe|beleuchtung", q, _I):
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
        return bool(re.search(r"\balle\b", q, _I) or ha._find_lights(q.lower(), ha.get_lights()))
    robots, _, _ = _house()
    rooms = [r for _, rs in robots for r in rs if core._room_in_text(r, q.lower())]
    named = [n for n in _robot_names() if core._robots_named(q, [{"name": n}])]
    if named and robot_speech.steer(q):
        return True
    return bool(rooms or named) and robot_speech.intent(q, [r.lower() for r in rooms], [], bool(named)) == "start"


def clean(command: Any) -> str:
    text = re.sub(r"\s*\([^)]*\)", "", " ".join(str(command or "").split())).strip(" .!„“\"'")
    return re.sub(r"\b(radio)\s+(?=radio\b)", "", text, flags=_I)


_BACK_HOME = re.compile(r"\b(?:zurück|hol\w*|raus|weg|nach\s+hause|heim|stopp\w*|aufhören|station|basis|pause|anhalten|genug|schluss)\b", _I)


# Der Vorschlag muss zu dem passen, was gesagt wurde: Aus „heiz den Backofen vor“ wurde „Licht Küche an“
_KIND = (
    (re.compile(r"\b(?:licht\w*|lampe\w*)\b", _I), re.compile(r"licht|lampe|leucht|funzel|birne|dunkel|hell|dimm|finster|\balles\s+aus\b|gemütlich|\bstrahler", _I)),
    (re.compile(r"\bradio\b|^\W*spiel", _I), re.compile(r"radio|musik|sender|lied|song|spiel|hören|laut|sound|mucke|\bfm\b", _I)),
    (re.compile(r"\bauto\b", _I), re.compile(r"auto|wagen|\blad|\bheiz\w*\s+(?:\w+\s+)?vor\b|{cars}", _I)),
    (re.compile(r"\bszene\b", _I), re.compile(r"szene|stimmung|licht|gemütlich|abend|romant|{scenes}", _I)),
)


def fits(command: str, said: str) -> bool:
    if not said:
        return True
    _, scenes, cars = _house()
    for kind, words in _KIND:
        if kind.search(command):
            extra = [re.escape(w) for w in (cars if "{cars}" in words.pattern else scenes if "{scenes}" in words.pattern else []) if w]
            rx = words.pattern.replace("{cars}", "|".join(extra) or "e-auto").replace("{scenes}", "|".join(extra) or "szene")
            return bool(re.search(rx, said, _I)) and not re.search(r"\b(?:back)?ofen\b|\bherd\b", said, _I)
    return True


def _keep_room(command: str, said: str, core: Any) -> str:
    """„Jag Karsten durchs Schlafzimmer“ wurde zu „Carsten nach Hause“. Nennt die Person Roboter und
    Raum und will ihn nicht zurückholen, gehört der Raum in den Befehl."""
    if not said or _BACK_HOME.search(said) or not _BACK_HOME.search(command):
        return command
    named = [n for n in _robot_names() if core._robots_named(said, [{"name": n}])]
    rooms = [r for _, rs in _house()[0] for r in rs if core._room_in_text(r, said.lower())]
    if len(named) != 1 or not rooms:
        return command
    better = f"{named[0]} soll {rooms[0]} saugen"
    return better if recognise(better, core) else command


def remember(person: str | None, command: str) -> None:
    with _lock:
        _pending[(person or "").lower()] = (time.monotonic(), command)


def take(person: str | None, text: str) -> str | None:
    """Vorgemerkter Befehl, wenn ``text`` ein Ja ist. Jede andere Antwort verwirft ihn."""
    with _lock:
        at, command = _pending.pop((person or "").lower(), (0.0, ""))
    if not command or time.monotonic() - at > TTL_S:
        return None
    from app.services import robot_speech
    return command if robot_speech.is_yes(text) else None


def _run(args: dict[str, Any], ctx: Any) -> str:
    command = clean(args.get("befehl"))
    command = _keep_room(command, ctx.user_message, ctx.core)
    if not recognise(command, ctx.core) or not fits(command, ctx.user_message):
        note_unknown(ctx.user_message, ctx.person_name)
        return "FEHLER: Dafür gibt es keinen passenden Befehl. War es ein Auftrag, sag ehrlich, dass du das nicht kannst, ohne etwas zu versprechen. War es eine Frage, beantworte sie."
    remember(ctx.person_name, command)
    return f"OK: Meinst du: {command[:1].upper()}{command[1:]}? Dann sag einfach Ja."


def note_unknown(text: str, person: str | None) -> None:
    from app.audit.service import AuditService
    AuditService().log_info(source=SOURCE, message=f"Nicht verstanden{f' ({person})' if person else ''}: {' '.join((text or '').split())[:200]}")


def tool() -> Any:
    from app.brain.tools import Tool
    return Tool(
        name=NAME, label="Unbekannte Befehle verstehen (mit Rückfrage)",
        description=("Die Person will, dass im Haus etwas passiert, hat es aber ungewöhnlich formuliert. Übersetze es in genau einen dieser "
                     "Befehle; Erika fragt dann selbst nach. Passt keiner, gib KEINER an. Befehle: " + "; ".join(_forms())),
        parameters={"properties": {"befehl": {"type": "string", "description": "Einer der Befehle mit eingesetztem Raum oder Namen, sonst KEINER"}}},
        required=("befehl",), run=_run)
