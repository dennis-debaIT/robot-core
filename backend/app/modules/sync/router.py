"""Sync-Endpunkte — Einkaufsliste (lokal + Sync-Trigger). Erika Plus."""
from __future__ import annotations

import asyncio
import json
import ssl
import urllib.request as _ureq
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from app.api.admin_auth import require_admin
from fastapi.responses import Response, StreamingResponse

from app.services import sync_service as svc

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode    = ssl.CERT_NONE

router = APIRouter()

_LICENSE_FILE = Path("/data/license.json")
_DEFAULT_SYNC_URL = "https://erika.wdk-it.de:9000"


def _require_sync() -> None:
    from app.services.feature_service import FeatureService
    if not FeatureService().has_feature("sync"):
        raise HTTPException(status_code=403, detail="Companion-App erfordert Erika Plus")


@router.get("/sync/items")
def get_items() -> dict[str, Any]:
    _require_sync()
    return {"items": svc.list_items()}


@router.get("/sync/items/stream")
async def stream_items(request: Request) -> StreamingResponse:
    """SSE-Stream fürs Display: sendet die aktuelle Liste sofort bei jeder
    lokalen Änderung (200ms Poll auf die lokale DB, kein Cloud-Roundtrip
    nötig — der läuft unabhängig im 3s-Fast-Sync-Loop)."""
    await asyncio.to_thread(_require_sync)

    # SQLite-Zugriffe im Thread: der Poll läuft alle 200 ms pro offenem
    # Display — direkt in der Event-Loop blockierte jede gesperrte DB
    # (busy_timeout) das ganze Backend.
    async def generate():
        last = await asyncio.to_thread(svc.items_max_updated_at)
        items = await asyncio.to_thread(svc.list_items)
        yield f"data: {json.dumps({'items': items})}\n\n"
        while not await request.is_disconnected():
            await asyncio.sleep(0.2)
            current = await asyncio.to_thread(svc.items_max_updated_at)
            if current != last:
                last = current
                items = await asyncio.to_thread(svc.list_items)
                yield f"data: {json.dumps({'items': items})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/sync/items")
def add_item(payload: dict[str, Any]) -> dict[str, Any]:
    _require_sync()
    text = str(payload.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="text fehlt")
    item = svc.create_item(text)
    svc.push_item(item)
    return item


@router.patch("/sync/items/{item_id}")
def patch_item(item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    _require_sync()
    item = svc.update_item(
        item_id,
        text=payload.get("text"),
        checked=payload.get("checked"),
        sort_order=payload.get("sort_order"),
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    svc.push_item(item)
    return item


@router.delete("/sync/items/{item_id}")
def remove_item(item_id: str) -> dict[str, Any]:
    _require_sync()
    if not svc.delete_item(item_id):
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    svc.push_item({"id": item_id, "deleted": True})
    return {"ok": True}


@router.delete("/sync/items")
def clear_checked() -> dict[str, Any]:
    _require_sync()
    return {"deleted": svc.clear_checked()}


@router.post("/sync/trigger")
def trigger_sync() -> dict[str, Any]:
    _require_sync()
    """Manuellen Sync anstoßen — alle aktivierten Module."""
    import traceback as _tb
    from app.services.integration_config_service import IntegrationConfigService
    try:
        modules = (IntegrationConfigService().get_config().get("sync") or {}).get("modules", {})
    except Exception as exc:
        return {"pushed": 0, "pulled": 0, "error": f"config: {exc}"}

    pushed = pulled = 0
    errors: list[str] = []

    if modules.get("shopping", True):
        try:
            pushed += svc.push_unsynced()
            svc.reconcile_items()
            since   = svc.get_last_sync_time()
            pulled += svc.pull_and_merge(since)
        except Exception as exc:
            errors.append(f"shopping: {exc}")

    if modules.get("notes", False):
        try:
            svc.push_persons()
            pushed += svc.push_notes()
            pulled += svc.pull_notes()
        except Exception as exc:
            errors.append(f"notes: {exc}")

    if modules.get("reminders", False):
        try:
            pushed += svc.push_reminders()
            pulled += svc.pull_reminders()
        except Exception as exc:
            errors.append(f"reminders: {exc}")

    if modules.get("chores", False):
        try:
            sent, got = svc.sync_chores(IntegrationConfigService().get_config())
            pushed += sent
            pulled += got
        except Exception as exc:
            errors.append(f"chores: {_tb.format_exc()}")

    if modules.get("lights", False):
        try:
            svc.push_lights()
            svc.push_light_scenes()
            svc.poll_light_commands()
        except Exception as exc:
            errors.append(f"lights: {exc}")

    try:
        svc.push_device_heartbeat()
    except Exception:
        pass

    result: dict[str, Any] = {"pushed": pushed, "pulled": pulled}
    if errors:
        result["errors"] = errors
    return result


# ── Sync-Credentials (Admin-Konfiguration) ────────────────────────────────

@router.get("/sync/config", dependencies=[Depends(require_admin)])
def get_sync_config() -> dict[str, Any]:
    """Aktuelle Sync-Credentials lesen. Passwort wird nicht zurückgegeben."""
    try:
        if _LICENSE_FILE.exists():
            lic = json.loads(_LICENSE_FILE.read_text(encoding="utf-8"))
            url   = str(lic.get("sync_url")      or "").rstrip("/")
            email = str(lic.get("sync_email")    or "").strip()
            has_pw = bool(str(lic.get("sync_password") or "").strip())
            device_paired = bool(str(lic.get("sync_device_token") or "").strip())
            return {"url": url, "email": email, "has_password": has_pw,
                    "configured": bool(url and email and has_pw),
                    "device_paired": device_paired}
    except Exception:
        pass
    return {"url": "", "email": "", "has_password": False, "configured": False, "device_paired": False}


def _bg_update_edition() -> None:
    """Erneuert die signierte Lizenz vom Lizenzserver (falls license_key vorhanden).

    Läuft als FastAPI-Background-Task, damit der HTTP-Handler sofort antwortet.
    Kein direktes DB-Schreiben — Editionen sind nur via signierter Lizenz gültig.
    """
    try:
        from app.api.routers.license import renew_license
        renew_license()
    except Exception:
        pass


@router.post("/sync/config", dependencies=[Depends(require_admin)])
def save_sync_config(payload: dict[str, Any], bg: BackgroundTasks) -> dict[str, Any]:
    """Sync-Credentials speichern. Bestehende Lizenzfelder bleiben erhalten."""
    url   = str(payload.get("url") or _DEFAULT_SYNC_URL).rstrip("/").strip()
    email = str(payload.get("email")    or "").strip()
    pw    = str(payload.get("password") or "").strip()
    if not email or not pw:
        raise HTTPException(400, "email und password sind erforderlich")
    lic: dict = {}
    try:
        if _LICENSE_FILE.exists():
            lic = json.loads(_LICENSE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    # sync_url ist Teil der signierten Lizenz. Nur setzen wenn:
    # a) noch keine signierte Lizenz (kein sync_jwt) — normaler Erstsetup
    # b) sync_url fehlt (z.B. nach Entfernen) — Wiederherstellung mit Default
    # Wenn sync_jwt + sync_url beide vorhanden: nicht überschreiben (Signatur!)
    if not lic.get("sync_jwt") or not lic.get("sync_url"):
        lic["sync_url"] = url
    if (why := svc.check_login(str(lic["sync_url"]).rstrip("/"), email, pw)) not in ("", "-"):
        raise HTTPException(400, why)           # nichts speichern, was der Server ablehnt
    lic["sync_email"]    = email
    lic["sync_password"] = pw
    _LICENSE_FILE.parent.mkdir(parents=True, exist_ok=True)
    _LICENSE_FILE.write_text(json.dumps(lic, indent=2), encoding="utf-8")
    svc.reset_token_cache()
    # Edition-Update läuft im Hintergrund — Handler antwortet sofort.
    bg.add_task(_bg_update_edition)
    return {"ok": True}


@router.delete("/sync/config", dependencies=[Depends(require_admin)])
def remove_sync_config() -> dict[str, Any]:
    """Sync-Credentials aus license.json entfernen."""
    try:
        if _LICENSE_FILE.exists():
            lic = json.loads(_LICENSE_FILE.read_text(encoding="utf-8"))
            # sync_url ist Teil der signierten Lizenz — darf NICHT entfernt werden
            for k in ("sync_email", "sync_password"):
                lic.pop(k, None)
            _LICENSE_FILE.write_text(json.dumps(lic, indent=2), encoding="utf-8")
    except Exception:
        pass
    svc.reset_token_cache()
    return {"ok": True}


@router.get("/sync/account", dependencies=[Depends(require_admin)])
def get_sync_account() -> dict[str, Any]:
    """Ruft /auth/me vom Sync-Server ab — Tier, Ablaufdatum, Rolle."""
    url_base, token = svc.get_credentials()
    if not url_base or not token:
        return {"connected": False}
    req = _ureq.Request(f"{url_base}/auth/me")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with _ureq.urlopen(req, timeout=8, context=_SSL_CTX) as resp:
            data = json.loads(resp.read())
        return {"connected": True, **data}
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="sync", message=f"Sync-Server /auth/me nicht erreichbar: {type(exc).__name__}: {exc}")
        return {"connected": False, "error": str(exc)}


# ── Companion-App im Heimnetz: Geräteschlüssel (Verwaltung) ─────────────────

@router.get("/sync/app-devices", dependencies=[Depends(require_admin)])
def app_devices() -> dict[str, Any]:
    from app.services import app_keys
    from app.modules.presence import service as presence
    devices = [{**x, "presence": presence.counts(x) if presence.consented(x.get("person")) else None} for x in app_keys.list_devices()]
    return {"mode": app_keys.mode(), "devices": devices, "unkeyed": app_keys.unkeyed_clients()}


@router.post("/sync/app-devices/{device_id}/presence", dependencies=[Depends(require_admin)])
def app_device_presence(device_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Zählt dieses Gerät für die Anwesenheit? Zustimmen kann nur die Person selbst in der App."""
    from app.modules.presence import service as presence
    presence.set_counts(device_id, bool(body.get("on")))
    return {"ok": True}


@router.post("/sync/app-devices/{device_id}/revoke", dependencies=[Depends(require_admin)])
def app_device_revoke(device_id: int) -> dict[str, Any]:
    from app.services import app_keys
    return {"ok": app_keys.revoke(device_id)}


@router.post("/sync/app-devices/mode", dependencies=[Depends(require_admin)])
def app_devices_mode(body: dict[str, Any]) -> dict[str, Any]:
    from app.services import app_keys
    try:
        return {"ok": True, "mode": app_keys.set_mode(str(body.get("mode") or ""))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Companion-App im Heimnetz: Roboter wie am Display ─────────────────────────
# Gleiche Daten wie der Cloud-Snapshot des Erika-Relays, damit die App beide Wege
# gleich behandeln kann (siehe modules/sync/erika_relay.py).

@router.get("/app/robots")
def app_robots() -> dict[str, Any]:
    from app.modules.sync import erika_relay
    from app.services.integration_config_service import IntegrationConfigService
    return erika_relay.robots_snapshot(IntegrationConfigService().get_config())


@router.post("/app/robots/preview")
def app_robots_preview(body: dict[str, Any]) -> dict[str, Any]:
    from app.modules.sync import erika_relay
    from app.services.integration_config_service import IntegrationConfigService
    return erika_relay.eta_preview(IntegrationConfigService().get_config(), body)


@router.post("/app/robots/care")
def app_robots_care(body: dict[str, Any]) -> dict[str, Any]:
    """Wartung zurücksetzen: {entity_id, parts: ["filter"] | "all"}"""
    from app.modules.sync import erika_relay
    from app.services import robot_care
    from app.services.integration_config_service import IntegrationConfigService
    res = robot_care.reset_by_id(IntegrationConfigService().get_config(), str(body.get("entity_id") or ""), body.get("parts"))
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["error"])
    erika_relay.schedule_robots_push()
    return res


@router.get("/app/chat/history")
def app_chat_history(person_name: str | None = None, limit: int = 60, before: str | None = None) -> dict[str, Any]:
    """Gemeinsamer Verlauf: eigene Gespräche + Erikas eigene Meldungen."""
    from app.services import chat_feed_service
    from app.services.app_keys import bound_person
    return chat_feed_service.history(bound_person(person_name), limit, before)


@router.get("/app/info/{view}")
def app_info_view(view: str, person_name: str | None = None, vehicle_id: str | None = None,
                  entity_id: str | None = None, days: int | None = None, query: str | None = None, month: str | None = None,
                  period: str | None = None) -> dict[str, Any]:
    """Tagesüberblick, Timer, Spritpreise, Kalender, Kameras, Fahrzeug-Details."""
    from app.services import app_info
    try:
        from app.services.app_keys import bound_person, verified_person
        return app_info.view(view, verified_person() if view in app_info.VERIFIED else bound_person(person_name),
                             {"vehicle_id": vehicle_id or "", "entity_id": entity_id or "", "days": days or 7, "query": query or "", "month": month or "", "period": period or ""})
    except app_info.AppInfoError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/app/action")
def app_info_action(body: dict[str, Any]) -> dict[str, Any]:
    from app.services import app_info
    try:
        from app.services.app_keys import bound_person, verified_person
        name = str(body.get("action") or "")
        person = verified_person() if name in app_info.VERIFIED else bound_person(body.get("person_name"))
        return app_info.action(name, person, body.get("args") or {})
    except app_info.AppInfoError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/app/photo")
def app_photo(body: dict[str, Any]) -> dict[str, Any]:
    """Foto eines Briefes im Heimnetz lesen. Von unterwegs kommt es über den Sync-Server (erika_relay, ``photo_read``)."""
    from app.modules.plus import photo_note, photo_talk
    from app.services.app_keys import bound_person
    try:
        if body.get("share"):                   # aus einer anderen App geteilt: Erika erkennt selbst, was es ist
            from app.modules.plus import share
            if body.get("text"):
                return share.read_text(body["text"])
            return share.read(body.get("image"), bound_person(str(body.get("person_name") or "") or None))
        if body.get("recipe"):                  # Rezept abfotografieren: kommt als Vorschlag zurück
            from app.modules.kitchen import ideas, loop
            got = ideas.read_photo(body.get("image"))
            loop.nudge()
            return got
        if body.get("receipt"):                 # „Beleg fotografieren“: Formular ausfüllen, gespeichert wird später
            from app.modules.plus import receipts
            return receipts.draft(body.get("image"), bound_person(str(body.get("person_name") or "") or None))
        if body.get("car"):                     # „Fahrzeugschein fotografieren“
            from app.modules.vehicles import registration
            return registration.read(body.get("image"), bound_person(str(body.get("person_name") or "") or None))
        if body.get("talk"):                    # aus dem Gespräch: Erika schlägt vor und fragt nach
            file, who = bool(body.get("doc")), bound_person(str(body.get("person_name") or "") or None)
            return photo_talk.read_text(body["text"], who, file) if body.get("text") else photo_talk.read(body.get("image"), who, file)
        return photo_note.read(body.get("image"))
    except photo_note.PhotoError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/app/document")
async def app_document(request: Request, person_name: str = "") -> dict[str, Any]:
    """Lange Datei im Gespräch: der ganze Text (``text/plain``) oder die Seiten eines Scans. Höchstens 20 MB, gelesen wird im Hintergrund."""
    from app.modules.plus import document, long_read, photo_note
    from app.services.app_keys import bound_person
    data, limit = bytearray(), document.MAX_BYTES if (request.headers.get("content-type") or "").startswith("text/") else document.MAX_SCAN
    async for part in request.stream():
        data += part
        if len(data) > limit:
            raise HTTPException(status_code=413, detail=long_read.TOO_BIG)
    try:
        return await asyncio.to_thread(long_read.read_file, bytes(data), request.headers.get("content-type") or "", bound_person(person_name or None))
    except photo_note.PhotoError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/app/documents/{number}/original")
async def app_document_original(number: int, request: Request) -> dict[str, Any]:
    """Das Original zu einem Dokument in der Mappe (PDF, Word, Excel …)."""
    from app.modules.plus import document, documents, long_read
    from app.services.app_keys import verified_person
    person, data = verified_person(), bytearray()
    async for part in request.stream():
        data += part
        if len(data) > document.MAX_BYTES:
            raise HTTPException(status_code=413, detail=long_read.TOO_BIG)
    try:
        return await asyncio.to_thread(documents.attach, number, person, bytes(data), request.headers.get("content-type") or "")
    except documents.DocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/app/documents/{number}/file")
def app_document_file(number: int) -> Response:
    """Ein Dokument aus der Mappe öffnen. Von unterwegs kommt es über den Sync-Server (erika_relay, ``document_file``)."""
    from app.modules.plus import documents
    from app.services.app_keys import verified_person
    try:
        data, mime, _name = documents.file(number, verified_person())
    except documents.DocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return Response(content=data, media_type=mime, headers={"Cache-Control": "no-store"})


@router.get("/app/camera/pictures")
def app_camera_pictures(ids: str = "", small: bool = False, live: str = "") -> dict[str, Any]:
    """Bilder zum Kameraprotokoll. Von unterwegs kommen sie über den Sync-Server (erika_relay, ``camera_pictures``).
    ``live``: stattdessen das aktuelle Bild dieser Kameras."""
    from app.modules.cameras import pictures, still
    if live:
        return still.bundle(live, small)
    return pictures.bundle(ids, small)


@router.post("/app/camera/live")
def app_camera_live(body: dict[str, Any]) -> dict[str, Any]:
    """Live-Video anbahnen (``do``: start, keep, stop). Das Bild selbst läuft direkt zwischen Kamera und Handy."""
    from app.modules.cameras import live
    try:
        return live.handle(body)
    except live.LiveError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/app/memory")
def app_memory(person_name: str | None = None) -> dict[str, Any]:
    """„Erika merkt sich“: Steckbrief, Gemerktes, Vorschläge, offene Fäden."""
    from app.services import person_memory_view as pmv
    from app.services.app_keys import bound_person
    data = pmv.view(bound_person(person_name))
    if data is None:
        raise HTTPException(status_code=404, detail="Person unbekannt")
    return data


@router.post("/app/memory/action")
def app_memory_action(body: dict[str, Any]) -> dict[str, Any]:
    from app.services import person_memory_view as pmv
    try:
        item = int(body.get("id") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="id ungültig")
    from app.services.app_keys import bound_person
    return {"ok": pmv.act(str(bound_person(body.get("person_name")) or ""), str(body.get("action") or ""), item)}


@router.post("/app/tts")
def app_tts(body: dict[str, Any]):
    """Antwort mit Erikas Display-Stimme vorlesen (MP3 bei Edge-TTS)."""
    from app.modules.sync import erika_relay
    try:
        audio, fmt = erika_relay.synthesize_for_app(str(body.get("text") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(content=audio, media_type="audio/mpeg" if fmt == "mp3" else "audio/wav",
                    headers={"X-TTS-Format": fmt})


@router.get("/app/tasks")
def app_tasks() -> dict[str, Any]:
    """Aufträge (Wächter): laufende + kürzlich erledigte."""
    from app.modules.watches import service as ws
    return {"items": ws.list_for_app()}


@router.post("/app/tasks/{task_id}/cancel")
def app_task_cancel(task_id: int) -> dict[str, Any]:
    from app.modules.watches import service as ws
    return {"ok": ws.cancel_id(task_id)}


@router.post("/app/tasks/{task_id}/pause")
def app_task_pause(task_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """Regelmäßigen Ablauf ruhen lassen (``on``) oder fortsetzen."""
    from app.modules.watches import routine
    return {"ok": routine.pause(task_id, bool((body or {}).get("on", True)))}


@router.get("/app/weather")
def app_weather() -> dict[str, Any]:
    from app.modules.sync import erika_relay
    return erika_relay.weather_snapshot() or {}


@router.post("/app/robots/clean")
def app_robots_clean(body: dict[str, Any]) -> dict[str, Any]:
    from app.modules.sync import erika_relay
    from app.services.integration_config_service import IntegrationConfigService
    res = erika_relay.clean_rooms(IntegrationConfigService().get_config(), body)
    if not res.get("ok") and res.get("error") and not res.get("deferred"):
        raise HTTPException(status_code=400, detail=res["error"])
    return res
