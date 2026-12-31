"""Wartung der Roboter: Restlaufzeit der Verschleißteile lesen und nach der Pflege zurücksetzen.

Sensoren und Tasten werden am Namen erkannt, weil jede Integration sie anders nennt: Dreame
„button.x_reset_filter“ und „sensor.x_filter_left“, Roborock „…_reset_air_filter_consumable“, Ecovacs
„…_filter_lifespan“, eine deutsche Installation „…_filter_zurucksetzen“. Was es nicht gibt, fehlt einfach."""
from __future__ import annotations

import re
from typing import Any

# Schlüssel, Bezeichnung, Erkennung in der Entity-ID, Erkennung im Gesagten
PARTS: tuple[tuple[str, str, str, str], ...] = (
    ("filter", "Filter", r"filter", r"\bfilter\w*"),
    ("main_brush", "Hauptbürste", r"main_brush|roller|hauptburste|hauptbuerste", r"\b(?:haupt|roll)(?:bürste|walze)\w*|\b(?:walze|rolle)\b"),
    ("side_brush", "Seitenbürste", r"side_brush|seitenburste|seitenbuerste", r"\bseitenbürste\w*|\bbürstchen\b"),
    ("mop_pad", "Wischpads", r"mop_pad|(?:^|_)(?:round_)?mop(?:_|$)|rundwischer|wischpad|wischtuch|mopp", r"\b(?:wischpads?|wischtu\w+|wischmopps?|mopps?|wischlappen)\b"),
    ("sensor", "Sensoren", r"sensor", r"\bsensor\w*"),
    ("wheel", "Räder", r"wheel|(?:^|_)rad(?:reinigung|er)?(?:_|$)", r"\b(?:räder|rädern|rollen)\b"),
    ("blade", "Messer", r"blade|messer|klinge", r"\b(?:messer|klingen?)\b"),
    ("detergent", "Reinigungsmittel", r"detergent|reinigungsmittel|reinigungslosung|cleaning_solution", r"\breinigungsmittel\b"),
    ("unit_care", "Pflegeeinheit", r"pflegeeinheit|unit_care|care_unit", r"\bpflegeeinheit\w*"),
    ("dust_bag", "Staubbeutel", r"staubbeutel|dust_bag", r"\bstaubbeutel\w*"),
)
HINT = ("hint", "Hinweis")                       # „Waschbrett reinigen“ quittieren
_HINT_SAID = r"\b(?:waschbrett\w*|station|basisstation|hinweis|meldung|warnung)\b"
_RESET = re.compile(r"reset|zurucksetzen|zuruecksetzen")
_LEFT = re.compile(r"left|remaining|lifespan|life_span|lebensdauer|rest|verbleib|ubrig")
DUE = 10                                         # Prozent
DUE_HOURS = 5
_TO_HOURS = {"h": 1.0, "min": 1 / 60, "s": 1 / 3600, "d": 24.0}


def note(p: dict[str, Any]) -> str:
    """„fällig“, „noch 4 %“, „noch 8 Stunden“ oder leer."""
    rest = p["left"] if p["left"] is not None else p["hours"]
    if rest is None:
        return ""
    return "fällig" if rest <= 0 else f"noch {rest} %" if p["left"] is not None else f"noch {rest} Stunde{'n' if rest != 1 else ''}"


def _slugs(robot: dict[str, Any]) -> list[str]:
    own = robot["entity_id"].partition(".")[2]
    return list(dict.fromkeys(s for s in (robot.get("sensor_slug") or own, own) if s))


def _states(states: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if states is not None:
        return states
    from app.services.homeassistant_service import HomeAssistantService
    return HomeAssistantService().get_states() or []


def parts(robot: dict[str, Any], states: list[dict[str, Any]] | None = None, hint: str = "") -> list[dict[str, Any]]:
    """[{key, label, left (0–100 oder None), due, button}] — nur, was dieser Roboter wirklich hat."""
    left: dict[str, int] = {}
    hours: dict[str, float] = {}                 # manche Geräte nennen nur Stunden, keine Prozent
    attrs = robot.get("attributes") or {}
    for name, value in attrs.items():
        if str(name).endswith("_time_left") and (part := next((k for k, _, rx, _ in PARTS if re.search(rx, str(name))), None)):
            try:
                hours.setdefault(part, max(0.0, float(value)))
            except (TypeError, ValueError):
                continue
    buttons: dict[str, str] = {}
    clear = ""
    for s in _states(states):
        domain, _, obj = str(s.get("entity_id") or "").partition(".")
        if domain not in ("sensor", "button"):
            continue
        slug = next((x for x in _slugs(robot) if obj.startswith(x + "_")), None)
        state = str(s.get("state") or "").lower()
        if slug is None or state == "unavailable":
            continue
        name = obj[len(slug) + 1:]
        if domain == "button" and name in ("clear_warning", "warnung_loschen"):
            clear = s["entity_id"]
            continue
        part = next((k for k, _, rx, _ in PARTS if re.search(rx, name)), None)
        if part is None:
            continue
        if domain == "button":
            if _RESET.search(name):
                buttons.setdefault(part, s["entity_id"])
        elif _LEFT.search(name):
            unit = str((s.get("attributes") or {}).get("unit_of_measurement") or "")
            try:
                if unit == "%":
                    left.setdefault(part, max(0, min(100, round(float(state)))))
                elif unit in _TO_HOURS:
                    hours[part] = max(0.0, float(state) * _TO_HOURS[unit])
            except ValueError:
                continue
    out = []
    for k, label, _, _ in PARTS:
        if k in left or k in hours or k in buttons:
            due = left[k] <= DUE if k in left else k in hours and hours[k] <= DUE_HOURS
            out.append({"key": k, "label": label, "left": left.get(k), "hours": None if k in left or k not in hours else round(hours[k]),
                        "due": due, "button": buttons.get(k, "")})
    if hint and clear:
        out.append({"key": HINT[0], "label": hint, "left": None, "hours": None, "due": True, "button": clear})
    return out


def of_robot(svc: Any, robot: dict[str, Any], states: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Wie ``parts``, dazu ein offener Pflegehinweis des Geräts."""
    from app.services import robot_status
    why = robot_status.cause(svc, robot)
    return parts(robot, states, ("Waschbrett" if why["code"] == "clean_mop_pad" else why["text"]) if why and why["care"] else "")


def rows(svc: Any, robot: dict[str, Any], states: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Fertig für die Anzeige in App und Display."""
    return [{k: p[k] for k in ("key", "label", "left", "due")} | {"note": note(p), "can_reset": bool(p["button"])} for p in of_robot(svc, robot, states)]


def said(text: str) -> list[str]:
    """Welche Teile nennt der Satz? „Bürsten“ meint beide."""
    keys = [k for k, _, _, rx in PARTS if re.search(rx, text, re.IGNORECASE)]
    if re.search(r"\bbürsten?\b", text, re.IGNORECASE):
        keys += [k for k in ("main_brush", "side_brush") if k not in keys]
    if re.search(_HINT_SAID, text, re.IGNORECASE):
        keys.append(HINT[0])
    return keys


def reset(robot: dict[str, Any], keys: list[str] | None, care: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Tasten drücken. ``keys`` None = alles. → (erledigt, fehlgeschlagen) als Bezeichnungen."""
    from app.services.homeassistant_service import HomeAssistantService
    ha, done, failed = HomeAssistantService(), [], []
    for p in care:
        if not p["button"] or keys is not None and p["key"] not in keys:
            continue
        (done if ha.call_service("button", "press", {"entity_id": p["button"]}) else failed).append(p["label"])
    if done or failed:
        try:
            from app.audit.service import AuditService
            AuditService().log(action="robot.care_reset", target_type="robot", target_id=robot["entity_id"], actor_type="user", actor_id="",
                               summary=f"{robot['name']}: Wartung zurückgesetzt ({', '.join(done) or 'nichts'}).",
                               details={"done": done, "failed": failed}, level="info" if not failed else "warning")
        except Exception:  # noqa: BLE001
            pass
    return done, failed


def reset_by_id(cfg: dict[str, Any], entity_id: str, keys: Any) -> dict[str, Any]:
    """Für App und Display."""
    from app.services.robot_service import RobotService
    svc = RobotService()
    robot = next((r for r in svc.list_robots_with_config(cfg) if r.get("entity_id") == entity_id), None)
    if robot is None:
        return {"ok": False, "error": "Roboter unbekannt"}
    if keys != "all" and not (isinstance(keys, list) and keys and all(isinstance(k, str) for k in keys)):
        return {"ok": False, "error": "Kein Teil angegeben"}
    done, failed = reset(robot, None if keys == "all" else keys, of_robot(svc, robot))
    if not done and not failed:
        return {"ok": False, "error": f"{robot['name']} bietet dafür keine Taste an"}
    return {"ok": not failed, "done": done, "failed": failed, **({"error": f"Nicht geklappt: {', '.join(failed)}"} if failed else {})}
