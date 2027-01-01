"""„Ist zu Hause alles in Ordnung?“, „Was ist im Haus gerade an?“ — nur aus dem, was dieser Haushalt wirklich meldet."""
from __future__ import annotations

import re
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_HERE = r"(?:zu\s*hause|daheim|im\s+haus|hier)"
_FINE = re.compile(rf"\b{_HERE}\b.*\balles\s+(?:in\s+ordnung|okay|ok|gut|klar)\b.*\?|\balles\s+(?:in\s+ordnung|okay|ok|gut)\s+{_HERE}\b.*\?", _I)
_ON = re.compile(r"\bwas\s+ist\s+(?:(?:im\s+haus|zu\s*hause|hier|gerade|denn|alles|noch)\s+)*(?:an|eingeschaltet)\W*$", _I)
_ALL_OFF = re.compile(r"^\W*(?:erika\W+)?(?:ist|sind)\s+(?:(?:jetzt|denn|auch|im\s+haus|zu\s*hause|hier|unten|oben)\s+)*(?:alles|alle\s+(?:lichter|lampen|geräte))\s+(?:(?:jetzt|wirklich|auch|im\s+haus|unten|oben)\s+)*aus\W*$", _I)
_DANGER = {"smoke": "Rauchmelder schlägt an", "gas": "Gasmelder schlägt an", "carbon_monoxide": "CO-Melder schlägt an", "moisture": "Wasser gemeldet"}
_OPEN = {"door", "window", "garage_door", "opening"}


def _name(s: dict) -> str:
    return str((s.get("attributes") or {}).get("friendly_name") or s.get("entity_id"))


def fine() -> str:
    from app.services import door_events, equipment, robot_status
    from app.services.homeassistant_service import HomeAssistantService
    from app.services.robot_service import RobotService
    state = equipment.home_assistant()
    if state == "weg":
        return "Home Assistant antwortet gerade nicht, deshalb kann ich das im Moment nicht sagen."
    states = door_events.without_cars(HomeAssistantService().get_states() or []) if state == "da" else []
    danger, wrong, checked, is_open = [], [], [], []
    sensors = [s for s in states or [] if str(s.get("entity_id")).startswith("binary_sensor.") and s.get("state") in ("on", "off")]
    kinds = {(s.get("attributes") or {}).get("device_class") for s in sensors if not door_events.is_shop(s)}
    for s in sensors:
        cls = (s.get("attributes") or {}).get("device_class")
        if cls in _OPEN and door_events.is_shop(s):
            continue
        if s["state"] == "on" and cls in _DANGER:
            danger.append(f"{_name(s)}: {_DANGER[cls]}")
        elif s["state"] == "on" and cls in _OPEN:
            is_open.append(_name(s))
    if danger:
        return "Nein, schau bitte sofort nach! " + ". ".join(danger) + "."
    if kinds & set(_DANGER):
        checked.append("kein Melder schlägt an")
    if is_open:
        wrong.append(f"Offen: {', '.join(is_open[:5])}")
    elif kinds & _OPEN:
        checked.append("alle Türen und Fenster mit Sensor sind zu")
    svc = RobotService()
    robots = svc.list_robots_with_config(equipment.config()) if states else []
    bad = [r for r in robots if robot_status.short(svc, r)["status_kind"] in ("error", "offline")]
    wrong += [robot_status.line(svc, r) for r in bad]
    if robots and not bad:
        checked.append("die Roboter melden keine Störung" if len(robots) > 1 else f"{robots[0]['name']} meldet keine Störung")
    if wrong:
        return "Nicht ganz. " + ". ".join(wrong) + "."
    if checked:
        return "Soweit ich das sehe, ja: " + (", ".join(checked[:-1]) + " und " if len(checked) > 1 else "") + checked[-1] + "."
    return "Das kann ich nicht beurteilen, bei mir sind dafür keine Sensoren eingerichtet."


def switched_on() -> str:
    from app.services import equipment
    cfg, parts = equipment.config(), []
    if equipment.home_assistant() == "weg":
        return "Home Assistant antwortet gerade nicht, deshalb sehe ich das im Moment nicht."
    if equipment.lights():
        parts.append(import_module("app.skills.160_home_status").lights_answer("Welche Lichter sind an?"))
    if equipment.robots(cfg) or equipment.robots(cfg, "lawn_mower"):
        running = import_module("app.skills.140_robot")._who_cleans()
        if not running.startswith("Gerade ist kein"):
            parts.append(running)
    if use := import_module("app.skills.063_power_advice").current_use(cfg):
        parts.append(use)
    return " ".join(parts) or "Das sehe ich leider nicht, bei mir sind weder Lichter noch ein Stromzähler eingerichtet."


_KNOWN = re.compile(r"\bwie\s+viele\s+geräte\b.*\b(?:verbunden|kennst|siehst|steuerst|eingerichtet)\b|\b(?:finde|zeig|such|nenn)\w*\s+(?:mir\s+)?(?:alle\s+)?(?:meine\s+|unsere\s+)?geräte\W*$|\bwelche\s+(?:geräte|module)\b.*\b(?:kennst|hast|siehst|steuerst|verbunden|eingerichtet)\b|\bwas\s+ist\s+(?:bei\s+dir\s+|hier\s+|alles\s+)*(?:eingerichtet|angeschlossen)\W*$", _I)
_RUNS = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:läuft|funktioniert|geht)\s+(?:(?:gerade|noch|denn|bei\s+uns|zu\s*hause|daheim|im\s+haus|eigentlich|hier)\s+)*alles(?:\s+(?:rund|normal|richtig|gut|noch|gerade|hier|glatt|wie\s+(?:es\s+)?soll\w*|so\s+wie\s+es\s+soll|zu\s*hause|daheim|im\s+haus|bei\s+uns))*\W*$"
                   r"|\b(?:gibt\s+es|gibt['’]?s|haben\s+wir|hast\s+du|siehst\s+du|welche|zeig\w*|nenn\w*)\b(?:\s+(?:mir|uns|gerade|aktuell|im\s+moment|zurzeit|irgendwelche|irgendwo|die|alle|noch|eine|denn))*\s+(?:störungen|störung|ausfälle|störungsübersicht)(?:\s+(?:gerade|aktuell|zu\s*hause|im\s+haus|gibt\s+es|bei\s+uns|an|es|im\s+moment|hast\s+du))*\W*$"
                   r"|^\W*(?:erika\W+)?was\s+(?:läuft|funktioniert|geht)\s+(?:(?:gerade|denn|alles|zurzeit|aktuell|im\s+moment|zu\s*hause|im\s+haus|bei\s+uns)\s+)*nicht\W*$"
                   r"|^\W*(?:erika\W+)?ist\s+(?:(?:gerade|hier|bei\s+uns|zu\s*hause|im\s+haus)\s+)*(?:et|irgend)?was\s+(?:gestört|ausgefallen|kaputt|defekt)\W*$", _I)
_BATTERIES = re.compile(r"\b(?:welche|sind|gibt\s+es)\b.*\bbatterien?\b.*\b(?:leer|schwach|wechseln|tauschen|fast\s+leer)\b|\bbatterien?\b.*\b(?:gewechselt|getauscht)\s+werden\b", _I)
_HEATING = re.compile(r"\bist\s+die\s+heizung\s+(?:noch\s+|gerade\s+)?(?:an|aus)\b", _I)


def known() -> str:
    from app.services import equipment as E
    cfg, parts = E.config(), []
    ha = E.home_assistant() == "da"
    if ha and E.lights():
        parts.append("eure Lichter")
    if ha:
        parts += [r["name"] for r in E.robots(cfg) + E.robots(cfg, "lawn_mower")]
    if E.vehicles(cfg):
        parts += [f"das Auto {name}" for name in E.car_names(cfg)[:3]]
    if E.solar(cfg):
        parts.append("die Solaranlage" + (" mit Speicher" if E.house_battery(cfg) else ""))
    elif E.meter(cfg):
        parts.append("der Stromzähler")
    for there, name in ((E.cameras(cfg), "die Kameras"), (E.printer(cfg), "der 3D-Drucker"), (E.waste(cfg), "der Abfuhrkalender"), (E.fuel(cfg), "die Tankstelle"), (E.radio(cfg), "das Radio")):
        if there:
            parts.append(name)
    if not parts:
        return "Im Moment sind noch keine Geräte eingerichtet. Kalender, Einkaufsliste, Timer, Erinnerungen und Wetter gehen auch so."
    return f"Eingerichtet sind bei mir: {', '.join(parts[:-1]) + ' und ' if len(parts) > 1 else ''}{parts[-1]}."


_ROOMS = re.compile(r"\bwelche\s+(?:räume|zimmer)\s+(?:kennst|hast|sind)\b", _I)


def rooms() -> str:
    from app.services import equipment as E
    cfg = E.config()
    conf = (cfg.get("robots") or {}).get("vacuum_configs") or {}
    known_ = {r["name"]: [str(x["name"]) for x in (conf.get(r["entity_id"]) or {}).get("rooms") or [] if x.get("name")] for r in E.robots(cfg)}
    parts = [f"{n}: {', '.join(v)}" for n, v in known_.items() if v]
    return f"Für die Saugroboter kenne ich diese Räume. {'. '.join(parts)}." if parts else "Räume sind bei mir noch nicht eingerichtet." + (" Für den Saugroboter geht das im Admin unter Roboter." if known_ else "")


def batteries() -> str:
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    if equipment.home_assistant() == "weg":
        return "Home Assistant antwortet gerade nicht, deshalb sehe ich das im Moment nicht."
    low, seen = [], 0
    for s in HomeAssistantService().get_states() or []:
        a, state = s.get("attributes") or {}, str(s.get("state"))
        if a.get("device_class") != "battery":
            continue
        if str(s.get("entity_id")).startswith("binary_sensor.") and state in ("on", "off"):
            seen += 1
            low += [(0.0, _name(s))] if state == "on" else []
        elif re.fullmatch(r"\d+(?:\.\d+)?", state):
            seen += 1
            low += [(float(state), f"{_name(s)} ({round(float(state))} %)")] if float(state) <= 20 else []
    if not seen:
        return "Batteriestände meldet mir kein Gerät."
    return f"Schwach sind: {', '.join(n for _, n in sorted(low)[:6])}{f' und {len(low) - 6} weitere' if len(low) > 6 else ''}." if low else "Von den Geräten, die ihren Stand melden, ist keine Batterie unter 20 Prozent."


def heating(text: str) -> str:
    from app.services.homeassistant_service import HomeAssistantService
    rows = [s for s in HomeAssistantService().get_states() or [] if str(s.get("entity_id")).startswith("climate.") and s.get("state") not in ("unavailable", "unknown")]
    if not rows:
        return "Eine Heizung ist bei mir nicht eingerichtet, das kann ich nicht sehen."
    warm = [_name(s) for s in rows if (s.get("attributes") or {}).get("hvac_action") == "heating" or not (s.get("attributes") or {}).get("hvac_action") and s.get("state") in ("heat", "auto", "heat_cool")]
    return f"Ja, sie läuft: {', '.join(warm[:5])}." if warm else "Nein, im Moment heizt nichts."


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    try:
        if _KNOWN.search(text):
            return known(), None
        if _ROOMS.search(text):
            return rooms(), None
        if _BATTERIES.search(text):
            return batteries(), None
        if _HEATING.search(text):
            return heating(text), None
        if _RUNS.search(text):
            from app.modules.faults import service as faults
            return faults.spoken(), None
        if _FINE.search(text):
            return fine(), None
        if _ON.search(text) or _ALL_OFF.match(text):       # „Ja, alles ist dunkel“, sagte das Modell bei brennendem Licht
            return switched_on(), None
    except Exception:  # noqa: BLE001
        pass
    return None, None


SKILL = Skill(name="home_check", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
