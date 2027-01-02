"""Wohin ein Tippen auf den Push führt: Roboter zu den Robotern, Müll zum Abfall, eine Frage ins Gespräch.

``open=chat`` bleibt immer dabei, damit ältere Apps wie bisher das Gespräch öffnen. ``area`` kennt die App ab 1.9.0."""
from __future__ import annotations

import json
from typing import Any

AREAS = {"waste": "waste", "calendar": "calendar", "chores": "chores", "pv": "pv", "solar_fault": "pv", "fuel": "fuel", "month_report": "report", "receipts": "receipts", "documents": "documents", "vehicle_file": "vehicles", "vehicle_doors": "vehicles", "kitchen": "kitchen", "freezer": "freezer", "faults": "faults",
         "weather": "start", "severe_weather": "start"}
_DOMAINS = {"vacuum": "robots", "lawn_mower": "robots", "light": "lights", "camera": "cameras", "calendar": "calendar"}


def area(entity_id: str | None) -> str:
    """Leer heißt: ins Gespräch, dort steht die Meldung."""
    eid = str(entity_id or "")
    if eid in AREAS:
        return AREAS[eid]
    if "." not in eid:
        return ""
    domain, name = eid.split(".", 1)
    if domain in _DOMAINS:
        return _DOMAINS[domain]
    try:
        from app.services import equipment
        cfg = equipment.config()
        robots = [str(e).split(".", 1)[-1] for e in (cfg.get("robots") or {}).get("selected_entities") or []]
        if any(r and name.startswith(r) for r in robots):
            return "robots"
        if any(eid in v.values() for v in equipment.cars(cfg)):
            return "vehicles"
        if eid in ((cfg.get("pv") or {}).get("sensors") or {}).values():
            return "pv"
        if eid in ((cfg.get("lights") or {}).get("selected_entities") or []):
            return "lights"
    except Exception:  # noqa: BLE001 — dann eben ins Gespräch
        pass
    return ""


def data(entity_id: str | None, actions: Any = None) -> dict[str, str]:
    from app.services.chat_feed_service import clean_actions
    out = {"open": "chat"}
    buttons = clean_actions(actions)
    if buttons:                         # Knöpfe stehen im Gespräch
        if say := [{"label": b["label"], "say": b["say"]} for b in buttons if b["type"] == "say"]:
            out["say"] = json.dumps(say, ensure_ascii=False)
    elif where := area(entity_id):
        out["area"] = where
    return out
