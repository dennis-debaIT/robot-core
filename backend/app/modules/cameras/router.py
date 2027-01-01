from __future__ import annotations

import json
import re
import secrets
import urllib.request as _req
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from . import live
from .stream import CameraStreamService
from app.api.admin_auth import require_admin
from app.services import premium
from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService


def _is_robot_map(entity_id: str) -> bool:
    """Ecovacs liefert die Karte als Bild statt als Kamera. Erlaubt ist nur das beim Saugroboter eingetragene."""
    from app.services import equipment
    configs = (equipment.config().get("robots") or {}).get("vacuum_configs") or {}
    return bool(re.fullmatch(r"image\.[a-z0-9_]+", entity_id)) and any((c or {}).get("map_camera") == entity_id for c in configs.values())


def _only_cameras(request: Request) -> None:
    """Kennung und Dateiname landen in Adressen und Pfaden: nur zulassen, was so aussehen kann."""
    eid, name = request.path_params.get("entity_id"), request.path_params.get("filename")
    if eid is not None and name is None and request.url.path.endswith("/snapshot") and _is_robot_map(eid):
        return
    if eid is not None and not re.fullmatch(r"camera\.[a-z0-9_]+", eid) or name is not None and not re.fullmatch(r"seg\d+\.ts|stream\.m3u8", name):
        raise HTTPException(status_code=404, detail="Kamera unbekannt")


router = APIRouter(dependencies=[Depends(_only_cameras)])
CameraStreamService.ensure_started()


def _camera_type(entity_id: str) -> str:
    eid = entity_id.lower()
    if "_snapshot" in eid:
        return "snapshot"
    if "_map" in eid or "_karte" in eid:
        return "map"
    if "_live" in eid:
        return "live"
    return "other"


@router.get("/ha/cameras")
def get_ha_cameras() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider

    all_cams = HomeAssistantProvider().get_cameras()
    ring_ids = CameraStreamService.ring_ids()
    camera_configs = CameraStreamService._get_cameras_db_config().get("camera_configs") or {}
    result = []
    for cam in all_cams:
        if cam["entity_id"] not in ring_ids:
            continue
        cfg = camera_configs.get(cam["entity_id"]) or {}
        if str(cfg.get("ring_device_id") or "").strip():
            cam["live_kind"] = "hls"
            cam["has_live_stream"] = bool(cfg.get("has_live_stream", True))
        else:                                       # andere Hersteller: Video über Home Assistant, sonst schnelle Bilder
            cam["live_kind"] = "webrtc" if live.able({"state": cam.get("state"), "attributes": {"supported_features": cam.get("supported_features")}}) else "pictures"
            cam["has_live_stream"] = cam.get("state") != "unavailable"
        cam["doorbell_sensor"] = str(cfg.get("doorbell_sensor") or "").strip()
        result.append(cam)
    return {"cameras": result}


@router.get("/ha/cameras/detect-ring")
async def detect_ring_cameras() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services.ha_websocket_service import get_ring_camera_id_map

    ha = HomeAssistantProvider()
    ha_config = HomeAssistantRuntimeConfigService.get_config()
    ha_host = ha_config.get("host", "")
    ha_token = ha_config.get("token", "")
    ha_url = HomeAssistantRuntimeConfigService.build_base_url(ha_config)

    # Ring-IDs via HA WebSocket Device-Registry ermitteln
    ring_id_map = await get_ring_camera_id_map(ha_url, ha_token)

    # Fallback: go2rtc REST API (Port 1984)
    go2rtc_ids: list[str] = []
    try:
        with _req.urlopen(f"http://{ha_host}:1984/api/streams", timeout=3) as resp:
            streams = json.loads(resp.read())
        go2rtc_ids = [
            name for name in streams
            if re.match(r"^[a-f0-9]{10,16}(_live)?$", name, re.IGNORECASE)
        ]
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="ha_cameras", message=f"go2rtc-Streamliste ({ha_host}:1984) nicht abrufbar: {type(exc).__name__}: {exc}")

    states = ha._get("/states") or []
    cameras: list[dict[str, Any]] = []
    for state in states:
        entity_id = state.get("entity_id", "")
        if not entity_id.startswith("camera."):
            continue
        attrs = state.get("attributes", {})
        # Aus WebSocket-Registry oder stream_source-Attribut
        ring_device_id = ring_id_map.get(entity_id, "")
        if not ring_device_id:
            stream_source = str(attrs.get("stream_source") or "")
            m = re.search(r"/([a-f0-9]{10,16})_live", stream_source)
            if m:
                ring_device_id = m.group(1)
        cam_type = _camera_type(entity_id)
        cameras.append({
            "entity_id": entity_id,
            "name": attrs.get("friendly_name", entity_id),
            "state": state.get("state", "unknown"),
            "type": cam_type,
            "ring_device_id": ring_device_id,
            "detected_via_registry": entity_id in ring_id_map,
        })
    cameras.sort(key=lambda c: c["name"].lower())
    return {"cameras": cameras, "go2rtc_ids": go2rtc_ids}


@router.get("/ha/cameras/{entity_id}/snapshot")
def get_camera_snapshot(entity_id: str, wait: bool = True) -> Response:
    """``wait=0``: das Display holt das Bild alle paar Sekunden neu und braucht nicht auf ein bestelltes zu warten."""
    config = HomeAssistantRuntimeConfigService.get_config()
    ha_url = HomeAssistantRuntimeConfigService.build_base_url(config)
    ha_token = config.get("token", "")
    try:
        from . import still
        data, ctype, taken = still.fetch(entity_id, ha_url, ha_token, wait)
        return Response(content=data, media_type=ctype, headers={"Cache-Control": "no-store", **({"X-Picture-Taken": taken.isoformat()} if taken else {})})
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="ha_cameras", message=f"Kamera-Snapshot ({entity_id}) nicht erreichbar: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=502, detail=f"Snapshot nicht erreichbar: {exc}") from exc


@router.get("/ha/cameras/{entity_id}/mjpeg")
def get_camera_mjpeg(entity_id: str) -> StreamingResponse:
    config = HomeAssistantRuntimeConfigService.get_config()
    ha_url = HomeAssistantRuntimeConfigService.build_base_url(config)
    ha_token = config.get("token", "")
    url = f"{ha_url}/api/camera_proxy_stream/{entity_id}"
    try:
        req = _req.Request(url, headers={"Authorization": f"Bearer {ha_token}"})
        resp = _req.urlopen(req, timeout=60)
        ctype = resp.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=frame")

        def _stream():
            try:
                while True:
                    chunk = resp.read(8192)
                    if not chunk:
                        break
                    yield chunk
            except (TimeoutError, OSError):
                # HA liefert keine Bilder mehr (Kamera weg, HA-Neustart):
                # Stream sauber beenden statt ASGI-Traceback.
                pass
            finally:
                resp.close()

        return StreamingResponse(_stream(), media_type=ctype, headers={"Cache-Control": "no-store"})
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="ha_cameras", message=f"Kamera-MJPEG-Stream ({entity_id}) nicht erreichbar: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=502, detail=f"Stream nicht erreichbar: {exc}") from exc


@router.post("/ha/cameras/{entity_id}/live/start")
def live_start(entity_id: str) -> dict[str, Any]:
    try:
        return CameraStreamService.live_start(entity_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/ha/cameras/{entity_id}/live/stop")
def live_stop(entity_id: str) -> dict[str, Any]:
    return CameraStreamService.live_stop(entity_id)


@router.post("/ha/cameras/{entity_id}/webrtc")
def live_webrtc(entity_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Live-Video für das Display bei Kameras ohne eigenen Ring-Strom (``do``: start, keep, stop)."""
    try:
        return live.handle({**body, "entity_id": entity_id})
    except live.LiveError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/ha/cameras/{entity_id}/stream")
def get_camera_stream(entity_id: str) -> Response:
    try:
        content = CameraStreamService.stream_playlist(entity_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/ha/cameras/{entity_id}/hls/{filename}")
def serve_hls_segment(entity_id: str, filename: str) -> Response:
    try:
        payload = CameraStreamService.read_segment(entity_id, filename)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Segment nicht gefunden") from exc
    return Response(content=payload, media_type="video/mp2t", headers={"Cache-Control": "no-store"})


@router.get("/ha/debug/ring-entities", dependencies=[Depends(require_admin)])
def debug_ring_entities() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider

    ha = HomeAssistantProvider()
    states = ha._get("/states") or []
    keywords = ["haustur", "haustür", "garten", "terrasse", "ding", "klingel", "motion", "bewegung", "ring", "camera"]
    results = []
    for state in states:
        eid = (state.get("entity_id") or "").lower()
        if any(keyword in eid for keyword in keywords):
            results.append(
                {
                    "entity_id": state.get("entity_id"),
                    "state": state.get("state"),
                    "last_changed": state.get("last_changed"),
                    "friendly_name": state.get("attributes", {}).get("friendly_name"),
                }
            )
    results.sort(key=lambda item: item["entity_id"])
    return {"count": len(results), "entities": results}


@router.post("/ha/cameras/stop-all")
def stop_all_camera_streams() -> dict[str, Any]:
    return {"stopped": CameraStreamService.stop_all()}


@router.get("/ha/cameras/events")
def get_ha_camera_events() -> dict[str, Any]:
    if not premium.has("camera_events"):
        return {"events": []}
    from app.services import door_events
    from app.services.integration_config_service import IntegrationConfigService
    from . import events, pictures

    cfg = IntegrationConfigService().get_config()
    rows = events.for_display(cfg, door_events.states())
    if pictures.wanted(cfg):
        from app.brain.tools import local_tz
        pictures.attach(rows, local_tz())
    return {"events": rows}


@router.get("/ha/cameras/pictures/{picture_id}")
def get_event_picture(picture_id: int, small: bool = False) -> Response:
    """Ein Bild zum Protokoll fürs Display."""
    from app.services.integration_config_service import IntegrationConfigService
    from . import pictures
    data = pictures.load(picture_id, small) if premium.has("camera_events") and pictures.wanted(IntegrationConfigService().get_config()) else None
    if data is None:
        raise HTTPException(status_code=404, detail="Dieses Bild gibt es nicht mehr.")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


_RING_SALT = secrets.token_hex(8)
_last_ring: dict[str, Any] = {"until": 0.0, "at": None}


@router.get("/ha/doorbell/last")
def get_last_ring() -> dict[str, Any]:
    """Wann wirklich zuletzt geklingelt wurde (24 Stunden, Erika Plus).

    Das Display nahm dafür ``last_changed``. Das springt aber auch, wenn der Sensor nach einem Ausfall von Internet oder
    Home Assistant zurückkommt: „Klingel um 17:41“, ohne dass jemand da war."""
    import time
    if not premium.has("camera_events"):
        return {"at": None}
    if time.monotonic() >= _last_ring["until"]:
        from app.services import door_events as D
        try:
            bells = [s for s in D.states() if D.is_bell(s)]
            at = D.last(bells)[0] if bells else None
        except Exception:  # noqa: BLE001 — lieber kein Hinweis als ein falscher
            at = None
        _last_ring.update(until=time.monotonic() + 60, at=at.isoformat() if at else None)
    return {"at": _last_ring["at"]}


@router.get("/ha/doorbell")
def get_doorbell_sensors() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider

    rows = HomeAssistantProvider().get_doorbell_sensors()
    if not premium.has("camera_events"):
        # Das Display braucht nur eine Kennung, die sich beim Klingeln ändert; der Zeitpunkt gehört zu Erika Plus
        import hashlib
        rows = [{**r, "last_changed": hashlib.sha256(f"{r['entity_id']}|{r['last_changed']}|{_RING_SALT}".encode()).hexdigest()[:16]} for r in rows]
    return {"doorbells": rows}
