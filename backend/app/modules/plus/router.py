from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.admin_auth import require_admin
from app.services import premium

router = APIRouter()
FEATURES = ("character", "moderation", "week_review", "month_report", "forecast", "wishes", "stories", "habits")


@router.get("/plus/info")
def plus_info() -> dict[str, Any]:
    from .character import CHARACTERS
    on = {f: premium.has(f) for f in FEATURES}
    return {"licensed": all(on.values()), "features": on,
            "characters": [{"id": k, "label": c["label"], "about": c["about"], "sample": c["sample"]} for k, c in CHARACTERS.items()],
            "for_you": _for_house()}


def _for_house() -> list[dict[str, str]]:
    from . import discover
    try:
        return discover.for_house()
    except Exception:  # noqa: BLE001 — die Seite soll auch ohne diese Liste gehen
        return []


@router.get("/plus/forecast", dependencies=[Depends(premium.require("forecast"))])
def plus_forecast() -> dict[str, Any]:
    from .forecast import report
    return report()


@router.get("/plus/power", dependencies=[Depends(premium.require("energy_costs"))])
def plus_power() -> dict[str, Any]:
    from .power_check import report
    return report()


@router.get("/plus/report", dependencies=[Depends(premium.require("month_report"))])
def plus_report(month: str | None = None) -> dict[str, Any]:
    from .month_report import report
    return report(month)


@router.get("/plus/overview", dependencies=[Depends(require_admin)])
def plus_overview() -> dict[str, Any]:
    """Was in diesem Monat genutzt wurde (nur mit Lizenz) und was in diesem Haus noch ginge."""
    from . import discover
    data = discover.overview()
    if not premium.has("wishes"):
        data["items"] = [{**r, "used": 0, "new": True} for r in data["items"]]
    return data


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
