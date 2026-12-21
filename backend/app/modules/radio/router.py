from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse

from app.api.admin_auth import require_admin

from . import service

router = APIRouter()


@router.get("/radio/now")
def radio_now() -> dict[str, Any]:
    return service.now_playing()


@router.get("/radio/image")
def radio_image(kind: str = "logo") -> Response:
    try:
        res = service.image("cover" if kind == "cover" else "logo")
    except Exception:  # noqa: BLE001
        res = None
    if not res:
        raise HTTPException(404, "Kein Bild")
    return Response(res[1], media_type=res[0], headers={"Cache-Control": "max-age=300"})


@router.get("/radio/stream")
def radio_stream() -> StreamingResponse:
    """Der laufende Sender für das Display (nur der von Erika gestartete)."""
    try:
        res = service.stream_chunks()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, "Sender nicht erreichbar.") from exc
    if not res:
        raise HTTPException(404, "Kein Radio aktiv.")
    return StreamingResponse(res[1], media_type=res[0], headers={"Cache-Control": "no-store"})


@router.get("/radio/search", dependencies=[Depends(require_admin)])
def radio_search(q: str = "") -> dict[str, Any]:
    try:
        return {"items": service.search(q)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, "Sendersuche gerade nicht erreichbar.") from exc


@router.get("/radio/players", dependencies=[Depends(require_admin)])
def radio_players() -> dict[str, Any]:
    try:
        return {"items": service.players()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, "Home Assistant nicht erreichbar.") from exc


@router.post("/radio/play", dependencies=[Depends(require_admin)])
def radio_play(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    st = payload.get("station") if isinstance(payload.get("station"), dict) else None
    if not st or not str(st.get("url") or "").startswith(("http://", "https://")):
        raise HTTPException(400, "Ungültiger Sender.")
    station = {"name": str(st.get("name") or "Radio")[:80], "url": str(st["url"])[:500],
               "logo": str(st.get("logo") or "")[:500]}
    ok, err = service.play(station, str(payload.get("player") or "") or None,
                           str(payload.get("client_id") or "") or None)
    if not ok:
        raise HTTPException(400, err)
    return {"ok": True}


@router.post("/radio/volume")   # Regler im Display (nur der laufende HA-Lautsprecher)
def radio_volume(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    try:
        level = float(payload.get("level"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ungültige Lautstärke.") from None
    return {"ok": service.set_volume(level)}


@router.post("/radio/stop")   # auch vom Display (Aus-Knopf) — Radio ausschalten ist harmlos
def radio_stop() -> dict[str, Any]:
    return {"ok": service.stop()}
