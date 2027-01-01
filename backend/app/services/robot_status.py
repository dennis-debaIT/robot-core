"""Was ein Roboter gerade macht und was ihm fehlt, als Satz.

Am 24.12.2026 meldete Erika „hat einen Fehler gemeldet und braucht eine kleine Pause“. Der Roboter
hatte den Grund genannt: Er war fertig, nur das Waschbrett sollte gereinigt werden."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

_NONE = {"kein fehler", "no_error", "none", "ok", "", "unknown", "unavailable"}
_GERMAN = re.compile(r"\b(?:der|die|das|den|ist|sind|bitte|wurde|nicht|und|kein\w*)\b", re.IGNORECASE)
_ACTIVE = {"cleaning", "sweeping", "mopping", "sweeping_and_mopping", "mowing", "cutting", "edgecut", "spot", "auto", "cruising"}


def _sensor(robot: dict[str, Any], key: str) -> dict[str, Any]:
    from app.services.homeassistant_service import HomeAssistantService
    slug = robot.get("sensor_slug") or robot["entity_id"].partition(".")[2]
    eid = f"sensor.{slug}_{key}"
    return next((s for s in HomeAssistantService().get_states() or [] if s.get("entity_id") == eid), {})


def last_run(robot: dict[str, Any]) -> tuple[datetime, str] | None:
    """(Beginn, „56 m² in 117 Minuten“) der letzten echten Fahrt aus dem Verlauf des Geräts."""
    from app.brain.tools import local_tz
    runs = []
    for run in (_sensor(robot, "cleaning_history").get("attributes") or {}).values():
        try:
            area, minutes = (int(re.match(r"\d+", str(run[k]))[0]) for k in ("cleaned_area", "cleaning_time"))
            if area > 0:
                runs.append((datetime.fromtimestamp(float(run["timestamp"]), local_tz()), f"{area} m² in {minutes} Minuten"))
        except (KeyError, TypeError, ValueError):
            continue
    return max(runs) if runs else None


def cause(svc: Any, robot: dict[str, Any]) -> dict[str, Any] | None:
    """Aktueller Fehler oder Hinweis: ``text`` (kurz), ``advice`` (Text des Geräts), ``care`` (Statusmeldung, kein Fehler)."""
    extras = robot.get("extras") or {}
    extra = extras.get("fehler") or extras.get("error") or {}
    code = str(extra.get("state") or "").strip().lower()
    if code in _NONE:
        return None
    advice = " ".join(str(extra.get("description") or "").split())
    if not _GERMAN.search(advice):
        advice = ""
    text = svc._translate_error_state(code)
    if (text == code or text.startswith("Gerätefehler (Code")) and advice:
        text = re.split(r"(?<=[.!?])\s", advice)[0].rstrip(".")
    return {"code": code, "text": text, "advice": advice, "care": code in svc._STATUS_NOTES}


def room(robot: dict[str, Any]) -> str:
    """Raum, in dem er gerade ist; leer, wenn er ihn nicht meldet."""
    try:
        name = str(_sensor(robot, "current_room").get("state") or "")
    except Exception:  # noqa: BLE001
        return ""
    return "" if name.lower() in ("", "unknown", "unavailable", "none") else name


def progress(robot: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """(Raum, Schätzung der Restzeit); beides leer, wenn er es nicht meldet."""
    try:
        from app.modules.robots.eta import EtaService
        eta = EtaService().eta(robot["entity_id"]) or {}
    except Exception:  # noqa: BLE001 — ohne Verlauf bleibt der Zustand allein
        eta = {}
    return room(robot), eta if eta.get("available") else {}


def now_at(robot: dict[str, Any]) -> str:
    """„Jetzt macht er den Flur, noch etwa 12 Minuten (fertig gegen 13:20 Uhr)“; leer, wenn beides fehlt."""
    from app.integrations.robot_core import _room_accusative
    where, eta = progress(robot)
    n = eta.get("remaining_min")
    rest = ""
    if n and not (eta.get("overdue") and not eta.get("rough")):
        at = datetime.fromisoformat(eta["finish_at"]).astimezone().strftime("%H:%M") if eta.get("finish_at") else ""
        rest = f"noch {'grob ' if eta.get('rough') else ''}etwa {n} Minute{'n' if n != 1 else ''}" + (f" (fertig gegen {at} Uhr)" if at else "")
    elif eta.get("overdue"):
        rest = "er sollte gleich fertig sein"
    if where:
        return f"Jetzt macht er {_room_accusative(where)}" + (f", {rest}" if rest else "")
    return f"Er braucht {rest}" if rest.startswith("noch") else rest[:1].upper() + rest[1:]


def line(svc: Any, robot: dict[str, Any]) -> str:
    """„Carsten saugt gerade (62 % Akku), bisher 14 m² gereinigt“ — ohne Punkt am Ende."""
    from app.services.summary_service import _translate_robot_state
    if robot.get("winter"):
        from app.modules.robots import winter
        return winter.line(robot).rstrip(".")
    name, extras = robot["name"], robot.get("extras") or {}
    state = str(robot.get("state") or "unknown").lower()
    why = cause(svc, robot)
    try:
        akku = f" ({int(float(robot['battery']))} % Akku)"
    except (KeyError, TypeError, ValueError):
        akku = ""
    if why and robot.get("base_state") == "unavailable":
        return f"{name} ist gerade nicht erreichbar. Zuletzt gemeldet: {why['text']}"
    if why and state == "error":
        return f"{name} meldet einen Fehler: {why['text']}{akku}"
    out = f"{name} {_translate_robot_state(state)}{akku}"
    if why:
        out += f". {why['text']}" if why["care"] else f" — Fehler: {why['text']}"
    if state in _ACTIVE:
        try:
            area = round(float(_sensor(robot, "cleaned_area")["state"]))      # total_cleaned_area zählt seit dem Kauf
            out += f", bisher {area} m² gereinigt" if area else ""
        except (KeyError, TypeError, ValueError):
            pass
        if robot.get("domain") == "vacuum" and (more := now_at(robot)):
            out += f". {more}"
    return out


def short(svc: Any, robot: dict[str, Any]) -> dict[str, str]:
    """Für App und Widget: ``status_text`` (kurz, deutsch), ``status_kind`` (error, note, active, ok, offline), ``status_detail``."""
    if robot.get("winter"):
        from app.modules.robots import winter
        return {"status_text": "Macht Winterschlaf", "status_kind": "ok", "status_detail": winter.since(robot["winter"])}
    state = str(robot.get("state") or "unknown").lower()
    why = cause(svc, robot)
    base = str(robot.get("base_state") or "").lower()
    text = _SHORT.get(state) or _SHORT.get(base) or ""
    if not text:
        from app.services.summary_service import _translate_robot_state
        text = _translate_robot_state(state)
        text = text[:1].upper() + text[1:]
    if base == "unavailable" or state in ("unavailable", "unknown"):
        return {"status_text": "Nicht erreichbar", "status_kind": "offline", "status_detail": why["text"] if why and not why["care"] else ""}
    if why and not why["care"]:
        return {"status_text": why["text"], "status_kind": "error", "status_detail": why["advice"]}
    if state == "error":
        return {"status_text": "Störung", "status_kind": "error", "status_detail": ""}
    if why:
        return {"status_text": text, "status_kind": "note",
                "status_detail": "Waschbrett reinigen" if why["code"] == "clean_mop_pad" else why["text"]}
    return {"status_text": text, "status_kind": "active" if state in _ACTIVE or base in _ACTIVE else "ok", "status_detail": ""}


_SHORT = {"docked": "In der Station", "charging": "Lädt", "charging_completed": "Geladen", "drying": "Trocknet das Wischpad", "washing": "Wäscht das Wischpad",
          "cleaning": "Reinigt", "sweeping": "Saugt", "mopping": "Wischt", "sweeping_and_mopping": "Saugt und wischt", "returning": "Fährt zurück",
          "returning_to_wash": "Fährt zum Waschen", "paused": "Pause", "idle": "Bereit", "sleeping": "Bereit", "mowing": "Mäht", "cutting": "Mäht", "edgecut": "Mäht die Kante",
          "auto_emptying": "Leert den Staubbehälter", "building": "Erstellt eine Karte", "rain_delay": "Wartet auf trockenes Wetter", "home": "In der Station"}
