"""Was ein Roboter gerade macht und was ihm fehlt, als Satz.

Am 24.12.2026 meldete Erika „hat einen Fehler gemeldet und braucht eine kleine Pause“. Der Roboter
hatte den Grund genannt: Er war fertig, nur das Waschbrett sollte gereinigt werden."""
from __future__ import annotations

import re
from typing import Any

_NONE = {"kein fehler", "no_error", "none", "ok", "", "unknown", "unavailable"}
_GERMAN = re.compile(r"\b(?:der|die|das|den|ist|sind|bitte|wurde|nicht|und|kein\w*)\b", re.IGNORECASE)
_ACTIVE = {"cleaning", "sweeping", "mopping", "sweeping_and_mopping", "mowing", "cutting", "edgecut", "spot", "auto", "cruising"}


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
            out += f", bisher {round(float(extras['total_cleaned_area']['state']))} m² gereinigt"
        except (KeyError, TypeError, ValueError):
            pass
    return out
