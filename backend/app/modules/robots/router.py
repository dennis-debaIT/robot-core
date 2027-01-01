from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services.robot_service import RobotService


router = APIRouter()


@router.get("/ha/robots")
def get_ha_robots() -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService

    from app.modules.watches import robot_wait
    from app.services import robot_status
    svc = RobotService()
    robots = svc.list_robots_with_config(IntegrationConfigService().get_config())
    try:
        waiting = robot_wait.waiting()
    except Exception:  # noqa: BLE001
        waiting = {}
    return {"robots": [{**r, **robot_status.short(svc, r), "waiting": waiting.get(r.get("entity_id"))} for r in robots]}


@router.post("/ha/robots/{entity_id}/waiting/cancel")
def robot_waiting_cancel(entity_id: str) -> dict[str, Any]:
    """Vorgemerkte Reinigung verwerfen."""
    from app.modules.watches import robot_wait
    return {"ok": bool(robot_wait.drop(entity_id))}


@router.post("/ha/robots/{entity_id}/winter")
def robot_winter(entity_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Mähroboter in den Winterschlaf schicken oder wecken: ``{"on": true}``."""
    from app.modules.robots import winter
    from app.services import equipment
    robot = next((r for r in equipment.robots(equipment.config(), "lawn_mower") if r.get("entity_id") == entity_id), None)
    if robot is None:
        raise HTTPException(status_code=404, detail="Mähroboter unbekannt")
    winter.put(robot, bool(body.get("on")))
    return {"ok": True, "on": bool(body.get("on"))}


@router.get("/ha/robots/{entity_id}/errors")
def robot_error_log(entity_id: str) -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService

    return {"entries": RobotService().get_error_log(entity_id, IntegrationConfigService().get_config())}


@router.post("/ha/robots/{entity_id}/command")
def robot_command(entity_id: str, body: dict[str, Any]) -> dict[str, Any]:
    from app.modules.watches import robot_wait
    try:
        return robot_wait.command(entity_id, body.get("command", ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/ha/robots/{entity_id}/care")
def robot_care_parts(entity_id: str) -> dict[str, Any]:
    """Verschleißteile mit Restlaufzeit für das Wartungsmenü am Display."""
    from app.services import robot_care
    from app.services.integration_config_service import IntegrationConfigService
    svc = RobotService()
    robot = next((r for r in svc.list_robots_with_config(IntegrationConfigService().get_config()) if r.get("entity_id") == entity_id), None)
    if robot is None:
        raise HTTPException(status_code=404, detail="Roboter unbekannt")
    return {"parts": robot_care.rows(svc, robot)}


@router.post("/ha/robots/{entity_id}/care")
def robot_care_reset(entity_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Wartung zurücksetzen: ``{"parts": ["filter"]}`` oder ``{"parts": "all"}``."""
    from app.services import robot_care
    from app.services.integration_config_service import IntegrationConfigService
    res = robot_care.reset_by_id(IntegrationConfigService().get_config(), entity_id, body.get("parts"))
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["error"])
    return res


@router.post("/ha/dreame/clean_segments")
def dreame_clean_segments(body: dict[str, Any]) -> dict[str, Any]:
    from app.modules.watches import robot_wait
    try:
        return robot_wait.clean(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/ha/robots/{robot_name}/sensors")
def get_robot_sensors(robot_name: str) -> dict[str, Any]:
    return RobotService().get_robot_sensors(robot_name)


@router.get("/ha/robots/{entity_id}/detect-config")
def detect_vacuum_config(entity_id: str) -> dict[str, Any]:
    """Erkennt Vacuum-Konfiguration automatisch aus HA-Entities (Räume, Kamera, Modi)."""
    return RobotService().detect_vacuum_config(entity_id)


@router.get("/ha/robots/{entity_id}/eta")
def robot_eta(entity_id: str) -> dict[str, Any]:
    """Geschätzte Restlaufzeit einer laufenden Saugroboter-Reinigung
    (gelernt aus der HA-Historie, siehe modules/robots/eta.py)."""
    if not entity_id.startswith("vacuum.") or "/" in entity_id:
        raise HTTPException(status_code=400, detail="Nur für Saugroboter (vacuum.*) verfügbar.")
    from .eta import EtaService
    try:
        return EtaService().eta(entity_id)
    except Exception as exc:  # noqa: BLE001 — HA nicht erreichbar o.ä.
        return {"available": False, "reason": "error", "detail": type(exc).__name__}


@router.get("/ha/robots/{entity_id}/eta/preview")
def robot_eta_preview(entity_id: str, segments: str = "", mode: str = "", cycles: int = 1) -> dict[str, Any]:
    """Ungefähre Dauer einer Reinigung vor dem Start (Räume als Segment-IDs,
    z.B. ?segments=4,7&mode=mopping_after_sweeping&cycles=2)."""
    if not entity_id.startswith("vacuum.") or "/" in entity_id:
        raise HTTPException(status_code=400, detail="Nur für Saugroboter (vacuum.*) verfügbar.")
    segs = [x for x in (p.strip() for p in segments.split(",")) if x.isdigit()][:30]
    from .eta import EtaService
    try:
        return EtaService().preview(entity_id, segs, mode, max(1, min(int(cycles), 5)))
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "error", "detail": type(exc).__name__}
