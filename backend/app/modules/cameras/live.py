"""Live-Video fürs Handy: Erika vermittelt nur, das Bild läuft nie über sie oder den Sync-Server.

Die App schickt ihr WebRTC-Angebot, Home Assistant antwortet, danach sprechen Handy und Kamera direkt miteinander. Bei Ring ist die
Gegenstelle der Dienst von Ring, deshalb geht das auch von unterwegs. Andere Kameras stellt Home Assistant selbst bereit: im Heimnetz
immer, von unterwegs nur, wenn das Netz einen direkten Weg zulässt.

Home Assistant beendet das Video, sobald die Verbindung zu ihm abreißt. Sie bleibt deshalb offen, bis die App aufhört oder sich nicht
mehr meldet.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from typing import Any

ANSWER_S = 20          # Akku-Kameras wachen erst auf
SILENT_S = 75          # so lange ohne Lebenszeichen der App, dann ist Schluss
MAX_SDP = 30_000
STREAM = 2             # Home Assistant: CameraEntityFeature.STREAM


class LiveError(ValueError):
    pass


class _Session:
    def __init__(self, entity_id: str, sdp: str) -> None:
        self.id, self.entity_id, self.sdp = uuid.uuid4().hex, entity_id, sdp
        self.seen = time.monotonic()
        self.answer: str | None = None
        self.error: str | None = None
        self.candidates: list[dict[str, Any]] = []
        self.ready = threading.Event()
        self.stop = threading.Event()


_sessions: dict[str, _Session] = {}
_lock = threading.Lock()


def able(state: dict[str, Any] | None) -> bool:
    """Kann diese Kamera mehr als Standbilder?"""
    try:
        return bool(int(((state or {}).get("attributes") or {}).get("supported_features") or 0) & STREAM) and (state or {}).get("state") != "unavailable"
    except (TypeError, ValueError):
        return False


def _inline(sdp: str) -> list[dict[str, Any]]:
    """Die Wege aus dem Angebot einzeln: manche Gegenstellen lesen sie nicht aus dem Text."""
    out: list[dict[str, Any]] = []
    index, mid = -1, None
    for line in sdp.replace("\r", "").split("\n"):
        if line.startswith("m="):
            index, mid = index + 1, None
        elif line.startswith("a=mid:"):
            mid = line[6:].strip()
        elif line.startswith("a=candidate:") and index >= 0:
            out.append({"candidate": line[2:].strip(), "sdpMid": mid if mid is not None else str(index), "sdpMLineIndex": index})
    return out


async def _talk(s: _Session) -> None:
    import websockets

    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as Runtime
    cfg = Runtime.get_config()
    url = Runtime.build_base_url(cfg).replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
    async with websockets.connect(url, open_timeout=8, close_timeout=3, max_size=2 ** 21) as ws:
        await asyncio.wait_for(ws.recv(), 8)
        await ws.send(json.dumps({"type": "auth", "access_token": cfg.get("token", "")}))
        if json.loads(await asyncio.wait_for(ws.recv(), 8)).get("type") != "auth_ok":
            raise LiveError("Home Assistant lässt mich nicht an die Kamera.")
        await ws.send(json.dumps({"id": 1, "type": "camera/webrtc/offer", "entity_id": s.entity_id, "offer": s.sdp}))
        nr = 1
        while not s.stop.is_set() and time.monotonic() - s.seen < SILENT_S:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 1))
            except (asyncio.TimeoutError, TimeoutError):
                continue
            if msg.get("type") == "result" and msg.get("id") == 1 and not msg.get("success"):
                raise LiveError("Diese Kamera kann kein Live-Bild.")
            event = msg.get("event") if msg.get("id") == 1 else None
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "session":
                for c in _inline(s.sdp):
                    nr += 1
                    await ws.send(json.dumps({"id": nr, "type": "camera/webrtc/candidate", "entity_id": s.entity_id, "session_id": event.get("session_id"), "candidate": c}))
            elif kind == "answer":
                s.answer = str(event.get("answer") or "")
                s.ready.set()
            elif kind == "candidate":
                c = event.get("candidate")
                s.candidates.append(c if isinstance(c, dict) else {"candidate": str(c), "sdpMLineIndex": 0})
            elif kind == "error":
                raise LiveError("Die Kamera antwortet gerade nicht. Versuch es gleich noch einmal.")


def _run(s: _Session) -> None:
    try:
        asyncio.run(_talk(s))
    except LiveError as exc:
        s.error = str(exc)
    except Exception as exc:  # noqa: BLE001
        s.error = "Das Live-Bild kommt gerade nicht. Versuch es gleich noch einmal."
        from app.audit.service import AuditService
        AuditService().log_warn(source="ha_cameras", message=f"Live-Video ({s.entity_id}) abgebrochen: {type(exc).__name__}")
    finally:
        s.ready.set()
        with _lock:
            _sessions.pop(s.id, None)


def start(entity_id: str, sdp: Any) -> dict[str, Any]:
    from app.services import equipment
    if entity_id not in equipment.camera_entities(equipment.config()):
        raise LiveError("Diese Kamera gibt es nicht mehr.")
    if not isinstance(sdp, str) or not sdp.startswith("v=0") or len(sdp) > MAX_SDP:
        raise LiveError("Die App hat kein gültiges Angebot geschickt.")
    s = _Session(entity_id, sdp)
    with _lock:
        _sessions[s.id] = s
    threading.Thread(target=_run, args=(s,), name="camera-live", daemon=True).start()
    s.ready.wait(ANSWER_S)
    if not s.answer:
        s.stop.set()
        raise LiveError(s.error or "Die Kamera antwortet gerade nicht. Versuch es gleich noch einmal.")
    return {"ok": True, "session": s.id, "answer": s.answer, "candidates": list(s.candidates)}


def keep(session: str, since: Any = 0) -> dict[str, Any]:
    """Lebenszeichen der App, zurück kommen Wege, die seitdem dazugekommen sind."""
    with _lock:
        s = _sessions.get(session)
    if s is None:
        return {"ok": True, "open": False, "candidates": []}
    s.seen = time.monotonic()
    have = since if isinstance(since, int) and since >= 0 else 0
    return {"ok": True, "open": True, "candidates": s.candidates[have:]}


def stop(session: str) -> dict[str, Any]:
    with _lock:
        s = _sessions.pop(session, None)
    if s:
        s.stop.set()
    return {"ok": True}


def handle(body: dict[str, Any]) -> dict[str, Any]:
    """Ein Aufruf für Heimnetz und Sync-Server."""
    what, session = body.get("do"), str(body.get("session") or "")
    if what == "start":
        entity = str(body.get("entity_id") or "")
        if not re.fullmatch(r"camera\.[a-z0-9_]{1,90}", entity):
            raise LiveError("Diese Kamera gibt es nicht mehr.")
        return start(entity, body.get("sdp"))
    if what == "keep":
        return keep(session, body.get("since"))
    if what == "stop":
        return stop(session)
    raise LiveError("Die Angaben passen nicht.")
