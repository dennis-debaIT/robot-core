"""Kamera-Modul: Home-Assistant-Kameras, Live-Streams (go2rtc) und Klingel.

* ``router.py`` – ``/ha/cameras*`` (Liste, Snapshot, MJPEG, Streams)
* ``still.py`` – das aktuellste Vorschaubild, auch für die App von unterwegs
* ``stream.py`` – ``CameraStreamService`` (go2rtc-Prozess)
* ``events.py``, ``watch.py`` – Protokoll (Bewegung, Person, Fahrzeug, Klingeln), ``vision.py`` – Bilderkennung (eigener PC oder geteiltes Modell),
  ``pictures.py`` – Bilder zum Protokoll, ``story.py`` – was darauf passiert, Pakete, Tagesrückblick, ``push.py`` – Meldungen je Person, ``app_view.py`` – Ansicht für die App

Konfiguration: ``config["cameras"]`` mit ``selected_entities`` und
``camera_configs`` (Name, Ring-Gerät, Live-Stream, Klingel-Sensor/-Dauer, ``share_pictures``).
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router
from .still import still_loop
from .watch import camera_events_loop


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]


def sanitize_camera_configs(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for entity_id, cfg in value.items():
        entity = str(entity_id or "").strip()
        if not entity or not isinstance(cfg, dict):
            continue
        duration_raw = cfg.get("doorbell_duration")
        try:
            duration = max(5, min(300, int(duration_raw))) if duration_raw is not None else 30
        except (TypeError, ValueError):
            duration = 30
        result[entity] = {
            "name": str(cfg.get("name") or "").strip(),
            "ring_device_id": str(cfg.get("ring_device_id") or "").strip(),
            "has_live_stream": bool(cfg.get("has_live_stream", True)),
            "doorbell_sensor": str(cfg.get("doorbell_sensor") or "").strip(),
            "doorbell_duration": duration,
            "share_pictures": cfg.get("share_pictures") is True,
        }
    return result


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    section["selected_entities"] = _string_list(section.get("selected_entities"))
    section["vision"] = bool(section.get("vision", True))
    section["pictures"] = bool(section.get("pictures", False))
    section["camera_configs"] = sanitize_camera_configs(section.get("camera_configs"))
    return section


MODULE = ModuleSpec(
    id="cameras",
    name="Kameras",
    routers=(router,),
    loops=(camera_events_loop, still_loop),
    config_defaults={"enabled": True, "selected_entities": [], "camera_configs": {}, "vision": True, "pictures": False},
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("cameras") or {}).get("enabled", True))
    and bool((cfg.get("cameras") or {}).get("selected_entities")),
)
