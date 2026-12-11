"""Ausfall-Meldungen: Push aufs Handy, wenn ein Dienst (Wetter, Sprachmodell,
Kraftstoff, Fahrzeug-Cloud, News …) länger als ``after_minutes`` nicht
erreichbar ist — und eine Entwarnung, sobald er wieder da ist.

Grundlage sind die offenen Ausfälle aus ``app/services/last_good.py``
(dieselben, die im Admin unter „Ausfälle der letzten 30 Tage“ stehen).
Nur Push, keine Ansage — Ausfälle sollen niemanden im Raum anquatschen.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .loop import outage_alerts_loop


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    try:
        minutes = int(section.get("after_minutes", 30))
    except (TypeError, ValueError):
        minutes = 30
    section["after_minutes"] = max(5, min(24 * 60, minutes))
    section["notify_recovery"] = bool(section.get("notify_recovery", True))
    return section


MODULE = ModuleSpec(
    id="outage_alerts",
    name="Ausfall-Meldungen",
    loops=(outage_alerts_loop,),
    config_defaults={"enabled": True, "after_minutes": 30, "notify_recovery": True},
    normalize_config=normalize_config,
)
