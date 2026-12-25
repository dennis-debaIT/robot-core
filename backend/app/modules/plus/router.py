from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.admin_auth import require_admin
from app.services import premium

router = APIRouter()
FEATURES = ("character", "moderation", "week_review", "wishes", "stories")


@router.get("/plus/info")
def plus_info() -> dict[str, Any]:
    from .character import CHARACTERS
    on = {f: premium.has(f) for f in FEATURES}
    return {"licensed": all(on.values()), "features": on,
            "characters": [{"id": k, "label": c["label"], "about": c["about"], "sample": c["sample"]} for k, c in CHARACTERS.items()]}


@router.post("/plus/example/{what}", dependencies=[Depends(require_admin)])
def plus_example(what: str) -> dict[str, Any]:
    if what not in ("moderation", "week_review"):
        raise HTTPException(404, "Unbekannt")
    premium.require(what)()
    if what == "moderation":
        from .moderation import build
        return {"text": build(None)}
    from .week_review import build as review
    return {"text": review() or "Dafür ist noch zu wenig aufgezeichnet."}


@router.delete("/plus/wishes", dependencies=[Depends(require_admin)])
def forget_wishes() -> dict[str, Any]:
    from . import wishes
    wishes._store({})
    return {"ok": True}
