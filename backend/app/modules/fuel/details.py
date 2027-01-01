"""Tanken auf einen Blick: Preise, andere Tankstellen und, mit Erika Plus, zu welcher Uhrzeit es meist günstig ist."""
from __future__ import annotations

from typing import Any


def details(cfg: dict[str, Any]) -> dict[str, Any] | None:
    from app.services import last_good

    from .service import FuelService
    data = FuelService().get_display_data(cfg) or last_good.recall("fuel", max_age_s=6 * 3600)
    if not data:
        return None

    def entry(e: dict[str, Any]) -> dict[str, Any]:
        return {"entity_id": e.get("entity_id"), "station": e.get("_station_name") or e.get("name"), "price": e.get("price"),
                "unit": e.get("unit") or "€/L", "updated_at": e.get("last_changed")}
    cards = [{"label": c.get("label"), **entry(c.get("primary") or {}), "alternatives": [entry(a) for a in c.get("alternatives") or []][:5]} for c in data.get("cards") or []]
    return {"station": data.get("station_name"), "updated_at": data.get("updated_at"), "cards": cards, **_advice(cfg)}


def _advice(cfg: dict[str, Any]) -> dict[str, Any]:
    from app.services import premium
    from app.services.situation_service import now_local

    from . import history
    if not premium.has("forecast"):
        return {"plus": False, "advice": []}
    try:
        return {"plus": True, "advice": history.advice_all(cfg, now_local())}
    except Exception as exc:  # noqa: BLE001 — die Preise sind wichtiger
        from app.audit.service import AuditService
        AuditService().log_warn(source="fuel", message=f"Tanktipp nicht möglich: {type(exc).__name__}: {exc}")
        return {"plus": True, "advice": []}
