"""Das aktuellste Vorschaubild einer Kamera.

Die Live-Ansicht der Ring-Integration zeigt als Bild die letzte *Aufnahme*: Tut sich nichts, bleibt es stundenlang stehen.
Daneben liefert ring-mqtt ein Standbild mit Zeitstempel (``camera.…_snapshot``). Gezeigt wird das neuere von beiden.
Akkukameras machen von sich aus nur bei Bewegung ein neues. Schaut jemand hin und ist das Bild alt, bestellt Erika
deshalb eins (``button.…_take_snapshot``), so wie es die Ring-App beim Öffnen auch tut.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib import request

from . import events as E
from .pictures import ring_time

PLAN_S = 60          # so lange gilt, welche Entitäten zu einer Kamera gehören
OLD_S = 45           # kabelgebundene Kameras liefern von selbst alle 30 s
GAP_S = 60           # Abstand zwischen zwei Bestellungen
LONG_S, LONG_GAP_S = 600, 600    # steht die Ansicht länger offen, wird der Akku geschont
WAIT_S = 5           # so lange wartet ein einzelner Abruf (App) auf das bestellte Bild
AWAY_S = 120         # so lange ohne Abruf: niemand schaut mehr zu

_lock = threading.Lock()
_plans: dict[str, Any] = {"until": 0.0, "cams": {}}
_watch: dict[str, dict[str, float]] = {}


def _ha() -> Any:
    from app.search.providers.homeassistant import HomeAssistantProvider
    return HomeAssistantProvider()


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _plan(entity_id: str) -> dict[str, Any] | None:
    """Was zu einer ausgewählten Kamera gehört; None für alles andere (Roboterkarten, Standbilder selbst)."""
    with _lock:
        if time.monotonic() < _plans["until"]:
            return _plans["cams"].get(entity_id)
    from app.services import door_events
    from app.services.integration_config_service import IntegrationConfigService
    states = door_events.states()
    known = {str(s.get("entity_id")): s for s in states}
    cams = {}
    for cam in E.cameras(IntegrationConfigService().get_config(), states):
        if cam["image_entity"] == cam["entity_id"]:
            continue
        button = f"button.{cam['stem']}_take_snapshot"
        cells = [e for e in known if re.fullmatch(rf"sensor\.{re.escape(cam['stem'])}_(?:battery|batterie)(?:_level|_\d)?", e)]
        cams[cam["entity_id"]] = {"still": cam["image_entity"], "button": button if button in known else None,
                                  "battery": any(_number(known[e].get("state")) is not None for e in cells)}
    with _lock:
        _plans.update(until=time.monotonic() + (PLAN_S if states else 5), cams=cams)
    return cams.get(entity_id)


def _order(entity_id: str, plan: dict[str, Any], age: float | None, now: float) -> bool:
    """Ein neues Bild bestellen? Merkt sich dabei, seit wann jemand hinschaut."""
    with _lock:
        w = _watch.setdefault(entity_id, {"since": now, "seen": now, "asked": -1e9})
        if now - w["seen"] > AWAY_S:
            w["since"] = now
        w["seen"] = now
        gap = LONG_GAP_S if plan["battery"] and now - w["since"] > LONG_S else GAP_S
        if not plan["button"] or age is not None and age <= OLD_S or now - w["asked"] < gap:
            return False
        w["asked"] = now
        return True


def sources(entity_id: str, wait: bool = False) -> list[tuple[str, datetime | None]]:
    """(Entität, Aufnahmezeit), die neueste zuerst."""
    plan = _plan(entity_id)
    if not plan:
        return [(entity_id, None)]
    ha = _ha()

    def attrs(eid: str) -> dict[str, Any]:
        return (ha._get(f"/states/{eid}") or {}).get("attributes") or {}
    stamp = _number(attrs(plan["still"]).get("timestamp"))
    still = datetime.fromtimestamp(stamp, timezone.utc) if stamp else None
    clip = ring_time(attrs(entity_id).get("last_video_id"))
    newest = max((t for t in (still, clip) if t), default=None)
    age = (datetime.now(timezone.utc) - newest).total_seconds() if newest else None
    if _order(entity_id, plan, age, time.monotonic()):
        threading.Thread(target=ha._post, args=("/services/button/press", {"entity_id": plan["button"]}), daemon=True).start()
        for _ in range(WAIT_S if wait else 0):
            time.sleep(1)
            fresh = _number(attrs(plan["still"]).get("timestamp"))
            if fresh and fresh != stamp:
                still = datetime.fromtimestamp(fresh, timezone.utc)
                break
    if not still:
        return [(entity_id, clip)]
    both = [(plan["still"], still), (entity_id, clip)]
    return both[::-1] if clip and clip > still else both


def fetch(entity_id: str, base: str, token: str, wait: bool = False) -> tuple[bytes, str, datetime | None]:
    """(Bild, Typ, Aufnahmezeit). Klappt die neueste Quelle nicht, kommt die andere."""
    try:
        todo = sources(entity_id, wait)
    except Exception:  # noqa: BLE001 — ohne Zusatzwissen wie früher das Bild der Kamera selbst
        todo = [(entity_id, None)]
    for i, (eid, taken) in enumerate(todo):
        url = f"{base}/api/{'image_proxy' if eid.startswith('image.') else 'camera_proxy'}/{eid}"
        try:
            with request.urlopen(request.Request(url, headers={"Authorization": f"Bearer {token}"}), timeout=10) as r:  # noqa: S310
                data, kind = r.read(), r.headers.get("Content-Type", "image/jpeg")
            if data or i == len(todo) - 1:
                return data, kind, taken
        except Exception:
            if i == len(todo) - 1:
                raise
    raise RuntimeError("kein Bild")
