"""Erika-Relay: Benachrichtigungen, Fahrzeuge, Roboter und Gespräch für die
Companion-App von unterwegs (über den Sync-Server, Endpunkte ``/erika/*``).

Alle Bereiche sind opt-in (``sync.modules.<bereich>``, Standard aus):

* ``notifications`` – letzte 50 Benachrichtigungen + Befehle gelesen/löschen
* ``vehicles``      – Fahrzeugdaten inkl. Standort, Adresse und letzter Orte
                      (Standortdaten liegen dann auf dem Sync-Server!)
* ``robots``        – Status der Saug-/Mähroboter + Start/Pause/Station
* ``chat``          – Fragen aus der App laufen hier durch ``stream_chat``

Ablauf: ``push_snapshots()`` läuft im 60-s-``sync_loop`` (nur bei Änderung),
``poll()`` jede Sekunde im ``erika_relay_loop`` — ein Abruf für Befehle,
Fragen und (wenn das Lichtmodul an ist) auch die Lichtbefehle.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any

RELAY_AREAS = ("notifications", "vehicles", "robots", "chat")
SNAPSHOT_AREAS = ("notifications", "vehicles", "robots")

_notifications_dirty = threading.Event()
_last_enabled: dict[str, bool] = {}
_chat_queue: "queue.Queue[dict[str, Any]]" = queue.Queue()
_chat_worker: threading.Thread | None = None
_chat_lock = threading.Lock()


def _modules(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    if cfg is None:
        from app.services.integration_config_service import IntegrationConfigService
        cfg = IntegrationConfigService().get_config()
    sync = cfg.get("sync") or {}
    if not sync.get("enabled", False):
        return {}
    return sync.get("modules") or {}


def active_areas(cfg: dict[str, Any] | None = None) -> set[str]:
    mods = _modules(cfg)
    return {a for a in RELAY_AREAS if mods.get(a, False)}


def notify_changed() -> None:
    """Von NotificationService aufgerufen, wenn sich die Liste ändert — der
    Relay-Loop schiebt sie dann binnen ~1 s hoch (nicht im Aufrufer-Thread,
    der hält evtl. noch eine offene DB-Transaktion)."""
    _notifications_dirty.set()


# ── Snapshots ────────────────────────────────────────────────────────────────

def _notifications_snapshot() -> dict[str, Any]:
    from app.services.notification_service import NotificationService
    svc = NotificationService()
    items = svc.list_notifications(False)[:50]
    keep = ("id", "rule_id", "message", "entity_id", "read", "created_at", "silent")
    return {"notifications": [{k: n.get(k) for k in keep} for n in items], "unread": svc.unread_count()}


def _vehicles_snapshot(cfg: dict[str, Any]) -> dict[str, Any]:
    from app.modules.vehicles.router import _vehicle_with_last_good
    from app.modules.vehicles.service import VehicleService
    svc = VehicleService()
    result = svc.list_vehicles(cfg)
    vehicles = []
    for v in result.get("vehicles") or []:
        v = _vehicle_with_last_good(v)
        loc = v.get("location") if isinstance(v.get("location"), dict) else None
        if loc and loc.get("latitude") is not None and loc.get("longitude") is not None:
            # Adresse gleich mitschicken (gecacht, Nominatim max. 1/s)
            loc = {**loc, "address": svc._reverse_geocode(float(loc["latitude"]), float(loc["longitude"]))}
            v = {**v, "location": loc}
        stops = []
        try:
            clustered = svc.location_history_clustered(str(v.get("id") or ""), 3).get("locations") or []
            for i, s in enumerate(clustered[:8]):
                s = dict(s)
                if i < 4 and not s.get("address"):
                    s["address"] = svc._reverse_geocode(float(s["lat"]), float(s["lon"]))
                stops.append(s)
        except Exception:
            pass
        vehicles.append({**v, "stops": stops})
    return {"enabled": bool(result.get("enabled", True)), "vehicles": vehicles}


def _robots_snapshot(cfg: dict[str, Any]) -> dict[str, Any]:
    from app.services.robot_service import RobotService
    keep = ("entity_id", "domain", "name", "state", "battery", "last_changed")
    robots = RobotService().list_robots_with_config(cfg)
    return {"robots": [{k: r.get(k) for k in keep} for r in robots]}


def push_snapshot(area: str, cfg: dict[str, Any] | None = None) -> bool:
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService
    cfg = cfg or IntegrationConfigService().get_config()
    try:
        if area == "notifications":
            data = _notifications_snapshot()
        elif area == "vehicles":
            data = _vehicles_snapshot(cfg)
        elif area == "robots":
            data = _robots_snapshot(cfg)
        else:
            return False
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="erika_relay", message=f"Snapshot {area} fehlgeschlagen: {type(exc).__name__}: {exc}")
        return False
    _sync._push_if_changed(f"erika_{area}", "POST", f"/erika/snapshot/{area}", {"data": data}, refresh=900.0)
    return True


def push_snapshots() -> None:
    """Im 60-s-sync_loop: aktive Bereiche hochschieben, abgeschaltete vom
    Server löschen (damit z. B. keine Standorte liegen bleiben)."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().get_config()
    active = active_areas(cfg)
    for area in SNAPSHOT_AREAS:
        on = area in active
        if on:
            push_snapshot(area, cfg)
        elif _last_enabled.get(area):
            _sync._sync_request("DELETE", f"/erika/snapshot/{area}")
            with _sync._push_cache_lock:
                _sync._push_cache.pop(f"erika_{area}", None)
        _last_enabled[area] = on


# ── Befehle aus der App ──────────────────────────────────────────────────────

def _allowed_buttons(cfg: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for item in (cfg.get("vehicles") or {}).get("items") or []:
        for key in ("climate_button_entity", "stop_charging_button_entity", "start_charging_button_entity"):
            ent = str(item.get(key) or "").strip()
            if ent:
                out.add(ent)
    return out


def execute_command(cmd: dict[str, Any], cfg: dict[str, Any], active: set[str]) -> dict[str, Any]:
    ctype = cmd.get("type")
    payload = cmd.get("payload") or {}
    if ctype in ("notification_read", "notification_delete", "notification_read_all", "notification_delete_all"):
        if "notifications" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services.notification_service import NotificationService
        svc = NotificationService()
        if ctype == "notification_read":
            svc.mark_read(int(payload["id"]))
        elif ctype == "notification_delete":
            svc.delete_notification(int(payload["id"]))
        elif ctype == "notification_delete_all":
            svc.delete_all()
        else:
            svc.mark_all_read()
        notify_changed()
        return {"ok": True}
    if ctype == "button_press":
        if "vehicles" not in active:
            return {"ok": False, "error": "Bereich aus"}
        entity = str(payload.get("entity_id") or "")
        # Nur Tasten, die in der Fahrzeug-Konfiguration hinterlegt sind
        if entity not in _allowed_buttons(cfg):
            return {"ok": False, "error": "Taste nicht freigegeben"}
        from app.modules.lights.service import LightService
        return {"ok": bool(LightService().press_button(entity).get("ok"))}
    if ctype == "robot_command":
        if "robots" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services.robot_service import RobotService
        svc = RobotService()
        entity = str(payload.get("entity_id") or "")
        known = {r.get("entity_id") for r in svc.list_robots_with_config(cfg)}
        if entity not in known:
            return {"ok": False, "error": "Roboter unbekannt"}
        res = svc.command(entity, str(payload.get("command") or ""))
        return {"ok": bool(res.get("ok"))}
    return {"ok": False, "error": "Unbekannter Befehl"}


# ── Gespräch ─────────────────────────────────────────────────────────────────

def _parse_sse(chunk: str) -> list[dict[str, Any]]:
    events = []
    for block in chunk.split("\n\n"):
        etype, data = "message", None
        for line in block.splitlines():
            if line.startswith("event:"):
                etype = line[6:].strip()
            elif line.startswith("data:"):
                try:
                    data = json.loads(line[5:].strip())
                except ValueError:
                    data = None
        if etype == "delta" and isinstance(data, dict):
            events.append({"type": "delta", "text": str(data.get("text") or "")})
        elif etype == "searching":
            events.append({"type": "searching"})
        elif etype == "done" and isinstance(data, dict):
            events.append({"type": "done", "reply": data.get("reply")})
    return events


def run_chat(chat: dict[str, Any]) -> None:
    """Eine Frage aus der App beantworten und die Antwort stückweise hochschicken."""
    from app.api.deps import get_core
    from app.services import sync_service as _sync
    chat_id = chat["id"]
    pending: list[dict[str, Any]] = []
    last_flush = time.monotonic()
    done = False

    def flush() -> None:
        nonlocal pending, last_flush
        if pending:
            _sync._sync_request("POST", f"/erika/chat/{chat_id}/events", {"events": pending})
            pending = []
        last_flush = time.monotonic()

    try:
        for chunk in get_core().stream_chat(str(chat.get("message") or ""), chat.get("person_name") or None):
            for ev in _parse_sse(chunk if isinstance(chunk, str) else chunk.decode("utf-8", "replace")):
                pending.append(ev)
                done = done or ev["type"] == "done"
            if done or time.monotonic() - last_flush > 0.3:
                flush()
        if not done:
            pending.append({"type": "done", "reply": None})
        flush()
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="erika_relay", message=f"Gespräch aus der App fehlgeschlagen: {type(exc).__name__}: {exc}")
        pending.append({"type": "error", "message": "Erika konnte die Frage gerade nicht beantworten."})
        flush()


def _chat_worker_main() -> None:
    while True:
        chat = _chat_queue.get()
        try:
            run_chat(chat)
        finally:
            _chat_queue.task_done()


def _enqueue_chat(chat: dict[str, Any]) -> None:
    global _chat_worker
    with _chat_lock:
        if _chat_worker is None or not _chat_worker.is_alive():
            _chat_worker = threading.Thread(target=_chat_worker_main, name="erika-relay-chat", daemon=True)
            _chat_worker.start()
    _chat_queue.put(chat)


# ── Abruf (jede Sekunde) ─────────────────────────────────────────────────────

def poll(cfg: dict[str, Any] | None = None) -> int:
    """Holt Befehle, Fragen und ggf. Lichtbefehle in einem Abruf.
    Gibt die Zahl ausgeführter Lichtbefehle zurück (für den Licht-Status-Push)."""
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService
    cfg = cfg or IntegrationConfigService().get_config()
    active = active_areas(cfg)
    if not active:
        return 0
    if "notifications" in active and _notifications_dirty.is_set():
        _notifications_dirty.clear()
        push_snapshot("notifications", cfg)
    lights = bool(_modules(cfg).get("lights", False))
    result = _sync._sync_request("GET", "/erika/pending" + ("?include_lights=true" if lights else ""))
    if not result:
        return 0
    done_ids: list[str] = []
    results: dict[str, Any] = {}
    for cmd in result.get("commands") or []:
        try:
            results[cmd["id"]] = execute_command(cmd, cfg, active)
        except Exception as exc:
            results[cmd["id"]] = {"ok": False, "error": type(exc).__name__}
        done_ids.append(cmd["id"])
    light_ids = _sync.execute_light_commands(result.get("light_commands") or []) if lights else []
    if done_ids or light_ids:
        _sync._sync_request("POST", "/erika/done", {"ids": done_ids, "results": results, "light_ids": light_ids})
    for chat in result.get("chats") or []:
        if "chat" in active:
            _enqueue_chat(chat)
        else:
            _sync._sync_request("POST", f"/erika/chat/{chat['id']}/events",
                                {"events": [{"type": "error", "message": "Gespräch von unterwegs ist auf Erika ausgeschaltet."}]})
    if "notifications" in active and _notifications_dirty.is_set():
        _notifications_dirty.clear()
        push_snapshot("notifications", cfg)
    return len(light_ids)
