"""Hört in Home Assistant auf die Melder der Kameras und füllt das Protokoll.

``subscribe_entities`` liefert nur die gewünschten Melder, auch wenn sich bloß ein Attribut ändert (ring-mqtt reicht so „Person
erkannt“ nach). Nach einem Neustart oder Ausfall wird die Lücke aus dem Verlauf von Home Assistant ergänzt, ohne Push."""
from __future__ import annotations

import asyncio
import json
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib import request

from . import events as E, pictures, push, story, vision

SETTLE_S = 4                # so lange auf „Person erkannt“ warten, bevor die Meldung rausgeht
FRESH = timedelta(minutes=2)
LATE = timedelta(minutes=10)    # so alt darf eine nachgereichte Aufnahme sein, um noch gemeldet zu werden
BACK = timedelta(days=7)
_running: set[asyncio.Task] = set()


def _setup() -> dict[str, Any] | None:
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import premium
    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as H
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().get_config()
    section = cfg.get("cameras") or {}
    if not section.get("enabled", True) or not section.get("selected_entities") or not premium.has(E.FEATURE):
        return None
    ha = H.get_config()
    if not ha.get("token"):
        return None
    cams = [c for c in E.cameras(cfg, HomeAssistantProvider()._get("/states") or []) if c["sensors"]]
    return {"url": H.build_base_url(ha), "token": ha["token"], "cams": cams, "vision": [c["entity_id"] for c in cams if vision.wanted(cfg, c["entity_id"])], "pictures": pictures.wanted(cfg)} if cams else None


def catch_up(cams: list[dict[str, Any]], now: datetime | None = None) -> int:
    """Was Home Assistant noch weiß und im Protokoll fehlt (höchstens sieben Tage)."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    now, count = now or datetime.now(timezone.utc), 0
    for cam in cams:
        start = max(E.newest(cam["entity_id"]) or now - BACK, now - BACK)
        found = []
        for eid, kind in cam["sensors"].items():
            late = eid.startswith("sensor.")
            begin = now - BACK if late else start      # kommt spät, die Lücke kann vor dem neuesten Eintrag liegen
            got = HomeAssistantProvider()._get(f"/history/period/{urllib.parse.quote(begin.isoformat())}?filter_entity_id={eid}&end_time={urllib.parse.quote(now.isoformat())}")
            for s in (got[0] if isinstance(got, list) and got else []):
                found += [(late, *f) for f in E.read(eid, kind, str(s.get("state")), E.parse_time(s.get("last_changed")), s.get("attributes") or {}) if f[0] >= begin]
        for late, at, kind in sorted(set(found)):               # Aufnahmen zuletzt: sie gehören zu dem, was live gemeldet wurde
            count += E.add(cam["entity_id"], kind, at, cam["near"], late)[1]
    return count


def _picture(setup: dict[str, Any], cam: dict[str, Any]) -> tuple[float, bytes]:
    """(Aufnahmezeit, Bild)"""
    head = {"Authorization": f"Bearer {setup['token']}"}
    with request.urlopen(request.Request(f"{setup['url']}/api/states/{cam['image_entity']}", headers=head), timeout=8) as r:  # noqa: S310
        taken = float((json.loads(r.read().decode()).get("attributes") or {}).get("timestamp") or 0)
    with request.urlopen(request.Request(f"{setup['url']}/api/camera_proxy/{cam['image_entity']}", headers=head), timeout=8) as r:  # noqa: S310
        return taken, r.read()


async def _look(setup: dict[str, Any], cam: dict[str, Any], at: datetime) -> set[str]:
    """Bild vor der Bewegung mit dem ersten danach vergleichen."""
    start = at.timestamp()
    try:
        taken, before = await asyncio.to_thread(_picture, setup, cam)
        if taken >= start:
            return set()                    # das Bild von vorher ist schon überschrieben
        for _ in range(9):
            await asyncio.sleep(5)
            taken, after = await asyncio.to_thread(_picture, setup, cam)
            if taken >= start:
                return await asyncio.to_thread(vision.compare, before, after)
    except Exception:  # noqa: BLE001 — ohne Bild bleibt es bei der Meldung der Kamera
        pass
    return set()


async def _follow(setup: dict[str, Any], cam: dict[str, Any], event_id: int, at: datetime, ring: bool) -> None:
    look = asyncio.create_task(_look(setup, cam, at)) if cam["entity_id"] in setup["vision"] and cam["dated"] and not ring else None
    if not ring:
        await asyncio.sleep(SETTLE_S)
    await asyncio.to_thread(push.notify, event_id, cam["entity_id"], cam["name"])
    if look and (seen := await look):
        for kind in seen:
            await asyncio.to_thread(E.add, cam["entity_id"], kind, at, cam["near"])
        await asyncio.to_thread(push.notify, event_id, cam["entity_id"], cam["name"])


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _running.add(task)
    task.add_done_callback(_running.discard)


async def _take(setup: dict[str, Any], entity_id: str, state: str, changed: datetime | None, attrs: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc)
    for cam in setup["cams"]:
        kind = cam["sensors"].get(entity_id)
        if not kind:
            continue
        for at, what in E.read(entity_id, kind, state, changed, attrs):
            late = entity_id.startswith("sensor.")
            if now - at > (LATE if late else FRESH):
                if late and now - at < BACK:
                    await asyncio.to_thread(E.add, cam["entity_id"], what, at, cam["near"], late)      # steht dann wenigstens im Protokoll
                continue                    # Älteres holt catch_up
            event_id, new, more = await asyncio.to_thread(E.add, cam["entity_id"], what, at, cam["near"], late)
            if what != "person":
                _spawn(pictures.collect(setup, cam, event_id, at))
            if new and what == "ring":
                from app.modules.watches import routine
                _spawn(asyncio.to_thread(routine.ring))
            if new:
                _spawn(_follow(setup, cam, event_id, at, what == "ring"))
            elif more:
                _spawn(asyncio.to_thread(push.notify, event_id, cam["entity_id"], cam["name"]))


def _tidy() -> None:
    from app.services.integration_config_service import IntegrationConfigService
    pictures.sweep(IntegrationConfigService().get_config())


def _stories() -> None:
    try:
        story.catch_up()
        story.tick()
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="camera_story", message=f"{type(exc).__name__}: {str(exc)[:160]}")


async def _listen(setup: dict[str, Any]) -> None:
    import websockets
    address = setup["url"].replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
    last: dict[str, dict[str, Any]] = {}
    async with websockets.connect(address, open_timeout=10, close_timeout=5, max_size=None) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": setup["token"]}))
        if json.loads(await ws.recv()).get("type") != "auth_ok":
            raise PermissionError("Home Assistant lehnt den Zugang ab")
        await ws.send(json.dumps({"id": 1, "type": "subscribe_entities", "entity_ids": sorted({e for c in setup["cams"] for e in c["sensors"]})}))
        await asyncio.to_thread(catch_up, setup["cams"])
        check = time.monotonic() + 120
        while True:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
            except asyncio.TimeoutError:
                msg = {}
            event = msg.get("event") or {}
            for eid, s in (event.get("a") or {}).items():
                last[eid] = {"s": s.get("s"), "lc": s.get("lc"), "a": dict(s.get("a") or {})}
                await _take(setup, eid, str(s.get("s")), E.parse_time(s.get("lc")), last[eid]["a"])
            for eid, diff in (event.get("c") or {}).items():
                was, plus = last.setdefault(eid, {"s": None, "lc": None, "a": {}}), diff.get("+") or {}
                was["a"].update(plus.get("a") or {})
                was.update({k: plus[k] for k in ("s", "lc") if k in plus})
                await _take(setup, eid, str(was["s"]), E.parse_time(was["lc"]), was["a"])
            if time.monotonic() > check:
                check = time.monotonic() + 120
                await asyncio.to_thread(_tidy)
                _spawn(asyncio.to_thread(_stories))
                if await asyncio.to_thread(_setup) != setup:
                    return                  # Auswahl, Zugang oder Lizenz geändert


async def camera_events_loop() -> None:
    from app.audit.service import AuditService
    await asyncio.sleep(30)
    while True:
        pause = 60
        try:
            await asyncio.to_thread(_tidy)          # auch ohne Kameras oder Lizenz: alte Bilder müssen weg
            setup = await asyncio.to_thread(_setup)
            if setup:
                pause = 10
                await _listen(setup)
        except Exception as exc:  # noqa: BLE001
            AuditService().log_warn(source="camera_events", message=f"Verbindung zu den Kamera-Meldern unterbrochen: {type(exc).__name__}: {str(exc)[:160]}")
            pause = 30
        await asyncio.sleep(pause)
