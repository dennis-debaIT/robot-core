"""Das aktuellste Vorschaubild einer Kamera.

Die Live-Ansicht der Ring-Integration zeigt als Bild die letzte *Aufnahme*: Tut sich nichts, bleibt es stundenlang stehen.
Daneben liefert ring-mqtt ein Standbild mit Zeitstempel (``camera.…_snapshot``). Gezeigt wird das neuere von beiden.
Akkukameras machen von sich aus nur bei Bewegung ein neues. Schaut jemand hin und ist das Bild alt, bestellt Erika
deshalb eins (``button.…_take_snapshot``), so wie es die Ring-App beim Öffnen auch tut.

Der Zeitstempel sagt nur, wann ring-mqtt das Bild geholt hat; Ring gibt manchmal minutenlang dasselbe heraus. ``still_loop``
merkt sich deshalb, seit wann genau dieses Bild da ist, und nur diese Zeit wird gezeigt. Gespeichert wird nichts, auch kein Bild.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from urllib import request

from . import events as E
from .pictures import WIDTH, _ffmpeg, ring_time

PLAN_S = 60          # so lange gilt, welche Entitäten zu einer Kamera gehören
OLD_S = 45           # kabelgebundene Kameras liefern von selbst alle 30 s
GAP_S = 60           # Abstand zwischen zwei Bestellungen
LONG_S, LONG_GAP_S = 600, 600    # steht die Ansicht länger offen, wird der Akku geschont
WAIT_S = 5           # so lange wartet ein einzelner Abruf (App) auf das bestellte Bild
AWAY_S = 120         # so lange ohne Abruf: niemand schaut mehr zu

_lock = threading.Lock()
_plans: dict[str, Any] = {"until": 0.0, "cams": {}}
_watch: dict[str, dict[str, float]] = {}
_seen: dict[str, tuple[float, str, float]] = {}      # Standbild → (letzter Zeitstempel, Prüfsumme, seit wann genau dieses Bild da ist)
LOOP_S = 30


def _ha() -> Any:
    from app.search.providers.homeassistant import HomeAssistantProvider
    return HomeAssistantProvider()


def _access() -> tuple[str, str]:
    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as H
    config = H.get_config()
    return H.build_base_url(config), config.get("token", "")


def _load(entity_id: str, base: str, token: str) -> tuple[bytes, str]:
    url = f"{base}/api/{'image_proxy' if entity_id.startswith('image.') else 'camera_proxy'}/{entity_id}"
    with request.urlopen(request.Request(url, headers={"Authorization": f"Bearer {token}"}), timeout=10) as r:  # noqa: S310
        return r.read(), r.headers.get("Content-Type", "image/jpeg")


def _since(entity_id: str, stamp: float) -> float:
    """Seit wann es dieses Bild wirklich gibt."""
    old = _seen.get(entity_id)
    if old and old[0] == stamp:
        return old[2]
    try:
        mark = hashlib.sha1(_load(entity_id, *_access())[0]).hexdigest()
    except Exception:  # noqa: BLE001 — nicht ladbar: dann bleibt es beim Zeitstempel
        return stamp
    first = old[2] if old and old[1] == mark else stamp
    _seen[entity_id] = (stamp, mark, first)
    return first


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _plan(entity_id: str) -> dict[str, Any] | None:
    """Was zu einer ausgewählten Kamera gehört; None für alles andere (Roboterkarten, Kameras ohne eigenes Standbild)."""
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
        # Ältere Apps fragen das Standbild selbst ab: derselbe Plan
        cams[cam["entity_id"]] = cams[cam["image_entity"]] = {"live": cam["entity_id"], "still": cam["image_entity"], "button": button if button in known else None,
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
    still = datetime.fromtimestamp(_since(plan["still"], stamp), timezone.utc) if stamp else None
    live = plan["live"]
    clip = ring_time(attrs(live).get("last_video_id"))
    newest = max((t for t in (stamp, clip.timestamp() if clip else None) if t), default=None)
    age = time.time() - newest if newest else None
    if _order(live, plan, age, time.monotonic()):
        threading.Thread(target=ha._post, args=("/services/button/press", {"entity_id": plan["button"]}), daemon=True).start()
        for _ in range(WAIT_S if wait else 0):
            time.sleep(1)
            fresh = _number(attrs(plan["still"]).get("timestamp"))
            if fresh and fresh != stamp:
                still = datetime.fromtimestamp(_since(plan["still"], fresh), timezone.utc)
                break
    if not still:
        return [(live, clip)]
    both = [(plan["still"], still), (live, clip)]
    return both[::-1] if clip and clip > still else both


def fetch(entity_id: str, base: str, token: str, wait: bool = False) -> tuple[bytes, str, datetime | None]:
    """(Bild, Typ, Aufnahmezeit). Klappt die neueste Quelle nicht, kommt die andere."""
    try:
        todo = sources(entity_id, wait)
    except Exception:  # noqa: BLE001 — ohne Zusatzwissen wie früher das Bild der Kamera selbst
        todo = [(entity_id, None)]
    for i, (eid, taken) in enumerate(todo):
        try:
            data, kind = _load(eid, base, token)
            if data or i == len(todo) - 1:
                return data, kind, taken
        except Exception:
            if i == len(todo) - 1:
                raise
    raise RuntimeError("kein Bild")


# ── Für die App, zu Hause und unterwegs ─────────────────────────────────────

MAX_CAMS = 24


def _light(data: bytes, small: bool) -> bytes:
    """Von unterwegs zählt jedes Kilobyte. Kleine Bilder bleiben, wie sie sind."""
    if len(data) <= (60_000 if small else 300_000):
        return data
    return _ffmpeg(["-i", "pipe:0", "-frames:v", "1", "-vf", f"scale='min({640 if small else WIDTH},iw)':-2", "-q:v", "6", "-f", "mjpeg", "pipe:1"], data, 20)


def bundle(wanted: Any, small: bool) -> dict[str, Any]:
    """Aktuelle Bilder als ``{Kamera: base64}`` samt Aufnahmezeit. Nur ausgewählte Kameras, gespeichert wird nichts."""
    from app.services import equipment
    chosen = set(equipment.camera_entities(equipment.config()))
    ids = [e for e in dict.fromkeys(x.strip() for x in str(wanted or "").split(",")) if e in chosen][:MAX_CAMS]
    if not ids:
        return {"pictures": {}, "taken": {}}
    base, token = _access()

    def one(eid: str) -> tuple[str, str, datetime | None] | None:
        try:
            data, _, taken = fetch(eid, base, token, wait=True)
            return eid, base64.b64encode(_light(data, small)).decode(), taken
        except Exception:  # noqa: BLE001 — eine Kamera ohne Bild hält die anderen nicht auf
            return None
    with ThreadPoolExecutor(6) as pool:
        got = [g for g in pool.map(one, ids) if g]
    return {"pictures": {e: b for e, b, _ in got}, "taken": {e: t.isoformat() for e, _, t in got if t}}


def _note() -> None:
    _plan("")
    with _lock:
        stills = {p["still"] for p in _plans["cams"].values()}
    ha = _ha()
    for eid in stills:
        stamp = _number(((ha._get(f"/states/{eid}") or {}).get("attributes") or {}).get("timestamp"))
        if stamp:
            _since(eid, stamp)


async def still_loop() -> None:
    await asyncio.sleep(60)
    while True:
        try:
            await asyncio.to_thread(_note)
        except Exception:  # noqa: BLE001 — Home Assistant weg: nächster Versuch
            pass
        await asyncio.sleep(LOOP_S)
