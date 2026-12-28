from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException

from . import service, store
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
    from .core import search as find
    return {"ids": [r["id"] for r in find(store.recipes(), q[:120])]}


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


@router.post("/app/kitchen")
def app_push(body: dict[str, Any]) -> dict[str, Any]:
    _shared()
    try:
        got = store.lan_push(body.get("docs"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    nudge()
    return {"docs": got}
