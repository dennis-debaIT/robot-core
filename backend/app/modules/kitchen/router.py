from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request, Response

from . import pictures, service, store
from .loop import nudge

router = APIRouter()


def _try(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return fn()
    except service.KitchenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/kitchen/recipes")
def recipes() -> dict[str, Any]:
    return service.overview()


@router.get("/kitchen/search")
def search(q: str = "") -> dict[str, Any]:
    """``ids``: alles Gesuchte ist drin. ``some``: verbraucht einen Teil davon („Paprika, Hähnchen“)."""
    from .core import search as find, use_up
    rows, ids = store.recipes(), []
    ids = [r["id"] for r in find(rows, q[:120])]
    return {"ids": ids, "some": [x for x in use_up(rows, q[:120]) if x["id"] not in ids]}


def _picture(pid: str, size: str) -> Response:
    data = pictures.read(pid, size)
    if data is None:
        raise HTTPException(status_code=404, detail="Dieses Bild ist noch nicht da.")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})


@router.get("/kitchen/picture/{pid}/{size}")
def picture(pid: str, size: str) -> Response:
    return _picture(pid, size)


@router.get("/kitchen/recipe/{rid}")
def recipe(rid: str, servings: int | None = None) -> dict[str, Any]:
    return _try(lambda: service.detail(rid, servings))


@router.get("/kitchen/draft/{rid}")
def draft(rid: str) -> dict[str, Any]:
    d = store.get("draft", rid) if service.plus() else None
    if not d or not d.get("recipe"):
        raise HTTPException(status_code=404, detail="Diesen Vorschlag gibt es nicht mehr.")
    return service.shown(d["recipe"])


@router.get("/kitchen/state")
def state() -> dict[str, Any]:
    return service.state()


@router.get("/kitchen/freezer")
def freezer_list() -> dict[str, Any]:
    from . import freezer
    return freezer.view()


@router.get("/kitchen/plan")
def plan() -> dict[str, Any]:
    return _try(lambda: (service.need_plus(), service.week(10))[1])


@router.post("/kitchen/shopping")
def shopping(body: dict[str, Any]) -> dict[str, Any]:
    parts = body.get("parts")
    return _try(lambda: {"rows": service.shopping([p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else [])})


@router.post("/kitchen/action")
def action(body: dict[str, Any]) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        out = service.action(str(body.get("name") or ""), body)
        nudge()
        return out
    return _try(run)


# ── App im Heimnetz, falls der Sync-Server nicht erreichbar ist (Geräteschlüssel: services/app_keys.py) ──

def _shared() -> None:
    from .loop import wanted
    if not wanted():
        raise HTTPException(status_code=403, detail="Rezepte in der App sind in Erikas Admin ausgeschaltet.")


@router.get("/app/kitchen")
def app_pull(since: int = 0) -> dict[str, Any]:
    _shared()
    return store.lan_pull(since)


@router.get("/app/kitchen/picture/{pid}/{size}")
def app_picture(pid: str, size: str) -> Response:
    _shared()
    return _picture(pid, size)


@router.put("/app/kitchen/picture/{pid}/{size}")
async def app_put_picture(pid: str, size: str, request: Request) -> dict[str, Any]:
    _shared()
    if int(request.headers.get("content-length") or 0) > max(pictures.LIMIT.values()):
        raise HTTPException(status_code=413, detail="Das Bild ist zu groß.")
    try:
        pictures.write(pid, size, await request.body())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    pictures.new.set()
    return {"ok": True}


@router.post("/app/kitchen")
def app_push(body: dict[str, Any]) -> dict[str, Any]:
    _shared()
    try:
        got = store.lan_push(body.get("docs"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    nudge()
    return {"docs": got}
