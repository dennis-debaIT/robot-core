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


_PARTS = (("filter", "Filter"), ("main_brush", "Hauptbürste"), ("side_brush", "Seitenbürste"), ("mop_pad", "Wischpads"),
          ("sensor_dirty", "Sensoren (reinigen)"), ("wheel_dirty", "Räder (reinigen)"))


def upkeep(robot: dict[str, Any]) -> list[str]:
    """Was bald fällig ist (höchstens 10 % Rest). Ohne eigene Sensoren leer."""
    from app.services.homeassistant_service import HomeAssistantService
    slug = robot.get("sensor_slug") or robot["entity_id"].partition(".")[2]
    states = {s.get("entity_id"): s.get("state") for s in HomeAssistantService().get_states() or []}
    out = []
    for key, label in _PARTS:
        try:
            left = float(states[f"sensor.{slug}_{key}_left"])
        except (KeyError, TypeError, ValueError):
            continue
        if left <= 10:
            out.append(label if left <= 0 else f"{label} (noch {round(left)} %)")
    return out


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


def line(svc: Any, robot: dict[str, Any]) -> str:
    """„Carsten saugt gerade (62 % Akku), bisher 14 m² gereinigt“ — ohne Punkt am Ende."""
    from app.services.summary_service import _translate_robot_state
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
    return out
