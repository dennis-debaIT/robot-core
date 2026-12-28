"""Lagebild-Zeile: Saugroboter, die gerade putzen, mit Restlaufzeit."""
from __future__ import annotations

from datetime import datetime
from typing import Any

_ACTIVE = {"cleaning", "returning", "paused"}


def situation_line(config: dict[str, Any]) -> str | None:
    if (config.get("robots") or {}).get("enabled") is False:
        return None
    from app.services import robot_status
    from app.services.robot_service import RobotService
    from .eta import EtaService, remark

    parts = []
    svc = None
    for robot in RobotService().list_robots_with_config(config):
        if robot.get("domain") != "vacuum":
            continue
        attrs = robot.get("attributes") or {}
        states = {str(attrs.get("status") or "").lower(), str(robot.get("state") or "").lower(), str(robot.get("base_state") or "").lower()}
        # "started" bleibt auch beim Zwischenstopp an der Station gesetzt
        if not (states & _ACTIVE or attrs.get("started") is True):
            continue
        svc = svc or EtaService()
        eta = svc.eta(robot["entity_id"])
        name = robot.get("name") or robot["entity_id"]
        room = robot_status.room(robot)
        now = f"putzt gerade ({room})" if room else "putzt gerade"
        if not eta.get("available"):
            if eta.get("reason") != "not_running":
                parts.append(f"{name} {now}")
            continue
        if eta.get("overdue"):
            rest = ("sollte gleich fertig sein" if eta.get("almost_done") or not eta.get("rough")
                    else f"grob noch ca. {eta.get('remaining_min')} Min")
            parts.append(f"{name} {now}, dauert länger als üblich (sonst ca. {eta.get('usual_min')} Min), {rest}")
            continue
        finish = datetime.fromisoformat(eta["finish_at"]).astimezone().strftime("%H:%M")
        rough = ", grob geschätzt" if eta.get("rough") else ""
        parts.append(f"{name} {now}, noch ca. {eta['remaining_min']} Min (fertig gegen {finish} Uhr{rough})"
                     + (f", {note[0].lower()}{note[1:].rstrip('.')}" if (note := remark(eta)) else ""))
    if not parts:
        return None
    return "Saugroboter: " + "; ".join(parts) + "."


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: putzt gerade ein Saugroboter? (ist schon kurz)"""
    return situation_line(config)
