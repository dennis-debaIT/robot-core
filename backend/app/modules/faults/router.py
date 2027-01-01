from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from . import service

router = APIRouter()


@router.get("/faults")
def faults() -> dict[str, Any]:
    return service.view()


@router.post("/faults/hide")
def hide(body: dict[str, Any]) -> dict[str, Any]:
    return service.hide(str(body.get("id") or ""))
