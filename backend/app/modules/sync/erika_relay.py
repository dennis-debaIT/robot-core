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
WEATHER_REFRESH_S = 900.0
_weather_at = 0.0

_notifications_dirty = threading.Event()
# Roboter: nach einem Befehl bald neu hochladen; während einer Reinigung öfter
_robots_due_at = 0.0
_robots_active = False
_map_digest: dict[str, tuple[str, float]] = {}
ROBOT_ACTIVE_PUSH_S = 20.0
MAP_IDLE_REFRESH_S = 1800.0
_ROBOT_IDLE_STATES = {"winter_sleep", "docked", "charging", "charging_completed", "idle", "error", "unavailable", "unknown", "off"}
_last_enabled: dict[str, bool] = {}
_LAST_ENABLED_KEY = "erika_relay_last_enabled"
# Bereits ausgeführte Befehle (ID → (Zeit, Ergebnis)): scheitert /erika/done,
# liefert der Server sie erneut — dann nur melden, nicht nochmal ausführen
EXECUTED_TTL_S = 600.0
_executed: dict[str, tuple[float, dict[str, Any]]] = {}
_executed_lights: dict[str, float] = {}
_reading: set[str] = set()           # Fotos, die gerade gelesen werden: Das dauert bis zu 45 s und darf den Abruf nicht aufhalten
_chat_queue: "queue.Queue[dict[str, Any]]" = queue.Queue()
_chat_worker: threading.Thread | None = None
_chat_lock = threading.Lock()
# Ergebnis des letzten /erika/pending-Abrufs (False = Server nicht erreichbar)
# — erika_relay_loop verlängert danach seine Pause exponentiell (loop.py)
last_poll_ok = True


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
    keep = ("id", "rule_id", "message", "entity_id", "read", "created_at", "silent", "area")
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
    from app.modules.vehicles import carfile
    return carfile.extend({"enabled": bool(result.get("enabled", True)), "vehicles": vehicles}, cfg)


def robots_snapshot(cfg: dict[str, Any]) -> dict[str, Any]:
    """Roboter wie am Display: Zustand, Fehler, Räume, Reinigungsarten,
    Restzeit — gleiche Daten für Cloud-Snapshot und Heimnetz (/app/robots)."""
    from app.services.robot_service import RobotService
    keep = ("entity_id", "domain", "name", "state", "battery", "last_changed")
    vacuum_cfgs = ((cfg.get("robots") or {}).get("vacuum_configs") or {})
    out = []
    robot_service = RobotService()
    from app.services import robot_care, robot_status
    from app.services.homeassistant_service import HomeAssistantService
    states = HomeAssistantService().get_states() or []
    for r in robot_service.list_robots_with_config(cfg):
        item = {k: r.get(k) for k in keep}
        extras = r.get("extras") or {}
        try:
            # Fertige Sätze für App und Widget, damit dort nichts Englisches steht und ein Hinweis kein Fehler ist
            item.update(robot_status.short(robot_service, r))
            why = None if r.get("winter") else robot_status.cause(robot_service, r)      # auch ältere Apps zeigen „error“ unverändert an
            if why and not why["care"]:
                item["error"] = why["text"]
            item["care"] = robot_care.rows(robot_service, r, states)
        except Exception:  # noqa: BLE001 — ältere Felder reichen der App auch
            pass
        err = next((v.get("state") for k, v in extras.items()
                    if k in ("error", "fehler") and isinstance(v, dict)), None)
        if err and not r.get("winter") and "status_kind" not in item and str(err).lower() not in ("no_error", "kein fehler", "none", "ok", "unknown", "unavailable"):
            item["error"] = err
        vc = vacuum_cfgs.get(r.get("entity_id")) or {}
        if vc:
            item["rooms"] = [{"id": int(x["id"]), "name": str(x.get("name") or x["id"])}
                             for x in vc.get("rooms") or [] if str(x.get("id", "")).isdigit()]
            item["modes"] = [{"key": m.get("key"), "label": m.get("label") or m.get("key")}
                             for m in vc.get("modes") or [] if m.get("key")]
            item["default_mode"] = vc.get("default_mode")
            item["map_camera"] = vc.get("map_camera") or None
        if str(r.get("entity_id", "")).startswith("vacuum."):
            try:
                from app.modules.robots.eta import EtaService
                eta = EtaService().eta(r["entity_id"])
                if eta.get("available"):
                    item["eta"] = {k: eta.get(k) for k in ("remaining_min", "finish_at", "finish_hm", "partial")}
                    item["eta"]["rooms"] = [
                        {"room": x.get("room"), "status": x.get("status")}
                        for x in eta.get("rooms") or [] if isinstance(x, dict)
                    ]
            except Exception:  # noqa: BLE001 — Restzeit ist nur Zusatz
                pass
        try:
            # Letzte Störungen aus der lokalen Fehlerhistorie (ohne HA-Abfrage)
            item["errors"] = [
                {"when": e.get("when"), "state": e.get("state"), "severity": e.get("severity")}
                for e in robot_service._read_local_error_history(r["entity_id"], limit=5, config=cfg)
            ]
        except Exception:  # noqa: BLE001
            item["errors"] = []
        out.append(item)
    return {"robots": out}


def _robots_any_active(snapshot: dict[str, Any]) -> bool:
    return any(str(r.get("state") or "").lower() not in _ROBOT_IDLE_STATES for r in snapshot.get("robots") or [])


def _fetch_camera(entity_id: str) -> tuple[bytes, str] | None:
    import urllib.request as _req
    from app.services.homeassistant_runtime_config_service import HomeAssistantRuntimeConfigService as _HA
    config = _HA.get_config()
    url = f"{_HA.build_base_url(config)}/api/camera_proxy/{entity_id}"
    req = _req.Request(url, headers={"Authorization": f"Bearer {config.get('token', '')}"})
    with _req.urlopen(req, timeout=10) as resp:
        return resp.read(), resp.headers.get("Content-Type", "image/png")


def push_robot_maps(snapshot: dict[str, Any], force: bool = False) -> int:
    """Karten der Saugroboter als Bild hochladen (nur bei Änderung, sonst
    höchstens alle 30 Min. zur Auffrischung)."""
    import hashlib
    from app.services import sync_service as _sync
    pushed = 0
    for r in snapshot.get("robots") or []:
        cam = r.get("map_camera")
        if not cam:
            continue
        try:
            got = _fetch_camera(cam)
        except Exception:
            continue
        if not got or not got[0]:
            continue
        data, ctype = got
        digest = hashlib.sha256(data).hexdigest()
        prev = _map_digest.get(r["entity_id"])
        if not force and prev and prev[0] == digest and time.monotonic() - prev[1] < MAP_IDLE_REFRESH_S:
            continue
        if _sync._sync_request_bytes("PUT", f"/erika/robot-map/{r['entity_id']}", data, ctype) is not None:
            _map_digest[r["entity_id"]] = (digest, time.monotonic())
            pushed += 1
    return pushed


def push_robots(cfg: dict[str, Any] | None = None) -> None:
    global _robots_active
    from app.services import sync_service as _sync
    from app.services.integration_config_service import IntegrationConfigService
    cfg = cfg or IntegrationConfigService().get_config()
    try:
        snap = robots_snapshot(cfg)
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="erika_relay", message=f"Snapshot robots fehlgeschlagen: {type(exc).__name__}: {exc}")
        return
    _sync._push_if_changed("erika_robots", "POST", "/erika/snapshot/robots", {"data": snap}, refresh=900.0)
    _robots_active = _robots_any_active(snap)
    push_robot_maps(snap)


def _storm_alerts() -> list[dict[str, Any]]:
    """Amtliche Warnungen, dieselben wie auf der Wetterkarte am Display."""
    from importlib import import_module
    return import_module("app.modules.weather.router")._alerts()


def weather_snapshot() -> dict[str, Any] | None:
    """Kurzes Wetter für die Startmeldung der App (jetzt, heute, morgen)."""
    from app.search.providers.weather import get_weather_display_data
    from app.services.integration_config_service import IntegrationConfigService
    wcfg = IntegrationConfigService().get_weather_config()
    if not wcfg.get("enabled", True):
        return None
    data = get_weather_display_data(wcfg, None)
    if not data or data.get("error"):
        return None
    day_keys = ("label", "temp_min", "temp_max", "description", "weathercode", "precipitation")
    cur = data.get("current") or {}
    return {
        "location": data.get("location"),
        "current": {k: cur.get(k) for k in ("temperature", "feels_like", "description", "weathercode")},
        "alerts": _storm_alerts(),
        "today": {k: (data.get("today") or {}).get(k) for k in day_keys},
        "tomorrow": {k: (data.get("tomorrow") or {}).get(k) for k in day_keys},
    }


def _push_weather() -> None:
    """Gehört zum Bereich Benachrichtigungen; höchstens alle 15 Minuten."""
    global _weather_at
    from app.services import sync_service as _sync
    now = time.monotonic()
    if _weather_at and now - _weather_at < WEATHER_REFRESH_S:
        return
    _weather_at = now
    try:
        data = weather_snapshot()
    except Exception:  # noqa: BLE001 — Wetter ist nur Zusatz
        return
    if data:
        _sync._push_if_changed("erika_weather", "POST", "/erika/snapshot/weather", {"data": data}, refresh=3600.0)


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
            push_robots(cfg)
            return True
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
    _load_last_enabled()
    before = dict(_last_enabled)
    for area in SNAPSHOT_AREAS:
        on = area in active
        if on:
            push_snapshot(area, cfg)
            if area == "notifications":
                _push_weather()
        elif _last_enabled.get(area):
            _sync._sync_request("DELETE", f"/erika/snapshot/{area}")
            with _sync._push_cache_lock:
                _sync._push_cache.pop(f"erika_{area}", None)
        _last_enabled[area] = on
    if _last_enabled != before:
        _save_last_enabled()


def _load_last_enabled() -> None:
    """Merker aus system_state laden — sonst bleiben nach einem Neustart
    abgeschaltete Snapshots (z. B. Standorte) auf dem Server liegen."""
    if _last_enabled:
        return
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            saved = read_state(conn, _LAST_ENABLED_KEY, {}) or {}
        if isinstance(saved, dict):
            _last_enabled.update({str(k): bool(v) for k, v in saved.items()})
    except Exception:
        pass


def _save_last_enabled() -> None:
    try:
        from app.database.db import get_connection, write_state
        with get_connection() as conn:
            write_state(conn, _LAST_ENABLED_KEY, dict(_last_enabled))
    except Exception:
        pass


# ── Befehle aus der App ──────────────────────────────────────────────────────

def _allowed_buttons(cfg: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for item in (cfg.get("vehicles") or {}).get("items") or []:
        for key in ("climate_button_entity", "stop_charging_button_entity", "start_charging_button_entity"):
            ent = str(item.get(key) or "").strip()
            if ent:
                out.add(ent)
    return out


TTS_MAX_CHARS = 1500


def synthesize_for_app(text: str) -> tuple[bytes, str]:
    """Erikas Stimme (gleicher Anbieter, Stimme und Tempo wie das Display) für
    die App. Schreibt bewusst kein last_speech_text — das Display soll nicht
    glauben, es spreche selbst (Untertitel, Mikro-Sperre)."""
    from app.api.deps import get_core
    text = " ".join(str(text or "").split())[:TTS_MAX_CHARS]
    if not text:
        raise ValueError("Kein Text")
    result = get_core().tts.synthesize(text)
    return result.audio_bytes, getattr(result, "audio_format", "wav")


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
    if ctype == "chat_history":
        if "chat" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services import chat_feed_service
        res = chat_feed_service.history(
            str(payload.get("person_name") or "") or None,
            min(int(payload.get("limit") or 40), 60),
            str(payload.get("before") or "") or None,
        )
        return {"ok": True, **res}
    if ctype == "lan_key":
        # Handy koppelt sich fürs Heimnetz: nur der Hash kommt hier an, Person aus dem Konto
        from app.services import app_keys
        from app.services.person_resolve import person_for_sync_user
        try:
            res = app_keys.register(str(payload.get("key_hash") or ""), person_for_sync_user(cmd.get("user_id")),
                                    str(payload.get("label") or ""))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **res, "lan": app_keys.lan_info()}
    if ctype in ("app_info", "app_action"):
        if "chat" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services import app_info
        from app.services.person_resolve import person_for_sync_user
        person = person_for_sync_user(cmd.get("user_id"))
        try:
            if ctype == "app_info":
                return {"ok": True, **app_info.view(str(payload.get("view") or ""), person,
                                                    payload.get("args") or {}, cloud=True)}
            return {"ok": True, **app_info.action(str(payload.get("action") or ""), person, payload.get("args") or {})}
        except app_info.AppInfoError as exc:
            return {"ok": False, "error": str(exc)}
    if ctype in ("memory_view", "memory_action"):
        if "chat" not in active:
            return {"ok": False, "error": "Bereich aus"}
        # Nur das eigene Gedächtnis: Person aus dem Konto, nie aus dem Befehl
        from app.services.person_resolve import person_for_sync_user
        person = person_for_sync_user(cmd.get("user_id"))
        if not person:
            return {"ok": False, "error": "Dein Konto ist auf Erika noch keiner Person zugeordnet."}
        from app.services import person_memory_view as pmv
        if ctype == "memory_view":
            data = pmv.view(person)
            return {"ok": True, **data} if data else {"ok": False, "error": "Person unbekannt"}
        try:
            item = int(payload.get("id") or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "id ungültig"}
        return {"ok": pmv.act(person, str(payload.get("action") or ""), item)}
    if ctype == "tts":
        if "chat" not in active:
            return {"ok": False, "error": "Bereich aus"}
        import base64
        try:
            audio, fmt = synthesize_for_app(str(payload.get("text") or ""))
        except Exception as exc:  # noqa: BLE001 — App liest dann selbst vor
            return {"ok": False, "error": f"Sprachausgabe nicht möglich: {type(exc).__name__}"}
        return {"ok": True, "format": fmt, "audio_b64": base64.b64encode(audio).decode()}
    if ctype in ("tasks_list", "task_cancel", "task_pause"):
        if "chat" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.modules.watches import service as ws
        if ctype == "task_cancel":
            return {"ok": ws.cancel_id(int(payload.get("id") or 0))}
        if ctype == "task_pause":
            from app.modules.watches import routine
            return {"ok": routine.pause(int(payload.get("id") or 0), bool(payload.get("on", True)))}
        return {"ok": True, "items": ws.list_for_app()}
    if ctype == "button_press":
        if "vehicles" not in active:
            return {"ok": False, "error": "Bereich aus"}
        entity = str(payload.get("entity_id") or "")
        # Nur Tasten, die in der Fahrzeug-Konfiguration hinterlegt sind
        if entity not in _allowed_buttons(cfg):
            return {"ok": False, "error": "Taste nicht freigegeben"}
        from app.modules.lights.service import LightService
        return {"ok": bool(LightService().press_button(entity).get("ok"))}
    if ctype == "robot_clean_rooms":
        if "robots" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services.person_resolve import person_for_sync_user
        return clean_rooms(cfg, payload, person_for_sync_user(cmd.get("user_id")))
    if ctype == "robot_eta_preview":
        if "robots" not in active:
            return {"ok": False, "error": "Bereich aus"}
        return {"ok": True, "preview": eta_preview(cfg, payload)}
    if ctype == "robot_care":
        if "robots" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services import robot_care
        res = robot_care.reset_by_id(cfg, str(payload.get("entity_id") or ""), payload.get("parts"))
        schedule_robots_push()
        return res
    if ctype == "robot_command":
        if "robots" not in active:
            return {"ok": False, "error": "Bereich aus"}
        from app.services.robot_service import RobotService
        svc = RobotService()
        entity = str(payload.get("entity_id") or "")
        known = {r.get("entity_id") for r in svc.list_robots_with_config(cfg)}
        if entity not in known:
            return {"ok": False, "error": "Roboter unbekannt"}
        from app.modules.watches import robot_wait
        res = robot_wait.command(entity, str(payload.get("command") or ""))
        schedule_robots_push()
        return {"ok": bool(res.get("ok")), **({"error": res["error"]} if res.get("error") else {})}
    return {"ok": False, "error": "Unbekannter Befehl"}


def schedule_robots_push(delay_s: float = 5.0) -> None:
    """Nach einem Befehl den neuen Zustand bald an die App schicken."""
    global _robots_due_at
    _robots_due_at = time.monotonic() + delay_s


def eta_preview(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Wie lange dauert diese Reinigung ungefähr? (vor dem Start, wie am Display)"""
    from app.modules.robots.eta import EtaService
    entity = str(payload.get("entity_id") or "")
    vc = ((cfg.get("robots") or {}).get("vacuum_configs") or {}).get(entity) or {}
    if not vc:
        return {"available": False, "reason": "no_rooms"}
    known = {int(x["id"]) for x in vc.get("rooms") or [] if str(x.get("id", "")).isdigit()}
    try:
        segments = [int(s) for s in payload.get("segments") or [] if int(s) in known]
    except (TypeError, ValueError):
        segments = []
    if not segments:
        return {"available": False, "reason": "no_rooms"}
    mode_key = str(payload.get("mode") or vc.get("default_mode") or "")
    mode = next((m for m in vc.get("modes") or [] if m.get("key") == mode_key), None) or {}
    try:
        cycles = max(1, min(3, int(payload.get("cycles") or 1)))
    except (TypeError, ValueError):
        cycles = 1
    try:
        res = EtaService().preview(entity, [str(s) for s in segments],
                                   mode.get("cleaning_mode_option") or mode_key, cycles)
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "error", "detail": type(exc).__name__}
    keep = ("available", "reason", "remaining_min", "rough", "scaled_cycles", "basis", "samples")
    return {k: res.get(k) for k in keep if k in res}


def clean_rooms(cfg: dict[str, Any], payload: dict[str, Any], person: str | None = None) -> dict[str, Any]:
    """Räume reinigen wie am Display: Räume, Reinigungsart (aus der
    Roboter-Konfiguration) und Durchgänge 1–3."""
    from app.modules.watches import robot_wait
    entity = str(payload.get("entity_id") or "")
    vc = ((cfg.get("robots") or {}).get("vacuum_configs") or {}).get(entity) or {}
    if not vc:
        return {"ok": False, "error": "Roboter hat keine Raumkonfiguration"}
    known = {int(x["id"]) for x in vc.get("rooms") or [] if str(x.get("id", "")).isdigit()}
    try:
        segments = [int(s) for s in payload.get("segments") or []]
    except (TypeError, ValueError):
        return {"ok": False, "error": "Räume ungültig"}
    if not segments or any(s not in known for s in segments):
        return {"ok": False, "error": "Raum unbekannt"}
    mode_key = str(payload.get("mode") or vc.get("default_mode") or "")
    mode = next((m for m in vc.get("modes") or [] if m.get("key") == mode_key), None)
    if mode_key and mode is None:
        return {"ok": False, "error": "Reinigungsart unbekannt"}
    try:
        cycles = max(1, min(3, int(payload.get("cycles") or 1)))
    except (TypeError, ValueError):
        cycles = 1
    body: dict[str, Any] = {"entity_id": entity, "segments": segments, "cleaning_times": cycles}
    if mode:
        body["cleaning_mode_option"] = mode.get("cleaning_mode_option") or mode_key
        body["suction_level"] = mode.get("suction_level")
        body["water_volume"] = mode.get("water_volume")
    try:
        res = robot_wait.clean(body, person)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    schedule_robots_push()
    if res.get("deferred") and not payload.get("shows_error"):
        # Ältere Apps sagen dazu nur „Befehl wurde abgelehnt“
        try:
            from app.services.notification_service import NotificationService
            NotificationService().create_manual_notification(res["error"], entity_id=entity, title="📌 Auftrag vorgemerkt", quiet=True,
                                                             channel="reminders", person=person)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": bool(res.get("ok")), **{k: res[k] for k in ("error", "deferred") if res.get(k)}}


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
            ev = {"type": "done", "reply": data.get("reply")}
            if isinstance(data.get("card"), dict):
                ev["card"] = data["card"]
            events.append(ev)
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
        # Einheitlicher Nutzer: das App-Konto ist mit einer Erika-Person verknüpft
        from app.services.person_resolve import person_for_sync_user
        person = person_for_sync_user(chat.get("user_id")) or chat.get("person_name") or None
        from app.services.app_keys import signed_in
        with signed_in(person_for_sync_user(chat.get("user_id"))):
            for chunk in get_core().stream_chat(str(chat.get("message") or ""), person):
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


def _recipe_photo(image: str) -> dict[str, Any]:
    from app.modules.kitchen import ideas, loop
    got = ideas.read_photo(image)
    loop.nudge()
    return got


def _read_photo(cid: str, allowed: bool, talk: bool = False, user_id: Any = None, receipt: bool = False, recipe: bool = False, car: bool = False, share: bool = False, doc: bool = False) -> None:
    """Foto von unterwegs: einmal vom Sync-Server holen (dort ist es dann weg), lesen lassen, nichts speichern."""
    import base64
    result: dict[str, Any] = {"ok": False, "error": "Das Lesen hat nicht geklappt. Versuch es gleich noch einmal."}
    try:
        from app.modules.plus import long_read, photo_note, photo_talk, receipts
        from app.modules.vehicles import registration
        from app.services import sync_service as _sync
        from app.services.person_resolve import person_for_sync_user
        got = _sync._sync_request_bytes("GET", f"/erika/photo/{cid}", timeout=30)
        if not allowed:
            result = {"ok": False, "error": "Bereich aus"}
        elif got is None:
            result = {"ok": False, "error": "Das Foto ist nicht bei mir angekommen. Versuch es gleich noch einmal."}
        elif talk and got[1].startswith("application/"):        # Seiten eines langen Scans
            result = {"ok": True, **long_read.read_file(got[0], got[1], person_for_sync_user(user_id))}
        else:
            image = base64.b64encode(got[0]).decode()
            if share:
                from app.modules.plus import share as shared
                result = {"ok": True, **(shared.read(image, person_for_sync_user(user_id)) if photo_note._mime(got[0]) else shared.read_text(got[0].decode("utf-8", "replace")))}
                return
            if talk:                                 # aus dem Gespräch: Bild, Textdatei oder der Text eines PDF
                who = person_for_sync_user(user_id)
                result = {"ok": True, **(photo_talk.read_text(got[0].decode("utf-8", "replace"), who, doc) if got[1].startswith("text/") else photo_talk.read(image, who, doc))}
                return
            result = {"ok": True, **(registration.read(image, person_for_sync_user(user_id)) if car else _recipe_photo(image) if recipe else receipts.draft(image, person_for_sync_user(user_id)) if receipt else photo_note.read(image))}
    except Exception as exc:  # noqa: BLE001
        from app.modules.plus.photo_note import PhotoError
        if isinstance(exc, PhotoError):
            result = {"ok": False, "error": str(exc)}
        else:
            from app.audit.service import AuditService
            AuditService().log_warn(source="erika_relay", message=f"Foto aus der App fehlgeschlagen: {type(exc).__name__}: {str(exc)[:120]}")
    finally:
        _executed[cid] = (time.monotonic(), result)
        _reading.discard(cid)


def _send_pictures(cid: str, allowed: bool, payload: dict[str, Any]) -> None:
    """Bilder zum Kameraprotokoll nach unterwegs: Der Sync-Server hält sie nur im Arbeitsspeicher, bis die App sie einmal abgeholt hat."""
    import json
    result: dict[str, Any] = {"ok": False, "error": "Die Bilder sind nicht angekommen. Versuch es gleich noch einmal."}
    try:
        from app.modules.cameras import pictures, still
        from app.services import sync_service as _sync
        if not allowed:
            result = {"ok": False, "error": "Bereich aus"}
        else:
            small = bool(payload.get("small"))
            got = still.bundle(payload["live"], small) if payload.get("live") else pictures.bundle(payload.get("ids"), small)
            if not got["pictures"]:
                result = {"ok": True, "count": 0}
            elif _sync._sync_request_bytes("PUT", f"/erika/pictures/{cid}", json.dumps(got).encode(), "application/json") is not None:
                result = {"ok": True, "count": len(got["pictures"])}
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="erika_relay", message=f"Kamerabilder für unterwegs fehlgeschlagen: {type(exc).__name__}")
    finally:
        _executed[cid] = (time.monotonic(), result)
        _reading.discard(cid)


def _document_original(cid: str, allowed: bool, number: Any, user_id: Any) -> None:
    """Von unterwegs: das Original zu einem Dokument in der Mappe. Der Sync-Server hält es nur, bis es abgeholt ist."""
    result: dict[str, Any] = {"ok": False, "error": "Die Datei ist nicht bei mir angekommen."}
    try:
        from app.modules.plus import documents
        from app.services import sync_service as _sync
        from app.services.person_resolve import person_for_sync_user
        got = _sync._sync_request_bytes("GET", f"/erika/photo/{cid}", timeout=60)
        try:
            if not allowed:
                result = {"ok": False, "error": "Bereich aus"}
            elif got is not None:
                result = documents.attach(number, person_for_sync_user(user_id), got[0], got[1])
        except documents.DocumentError as exc:
            result = {"ok": False, "error": str(exc)}
    finally:
        _executed[cid] = (time.monotonic(), result)
        _reading.discard(cid)


def _document_file(cid: str, allowed: bool, payload: dict[str, Any], user_id: Any) -> None:
    """Ein Dokument aus der Mappe nach unterwegs, auf demselben Weg wie die Kamerabilder: einmal abgeholt, dann weg."""
    result: dict[str, Any] = {"ok": False, "error": "Das Dokument ist nicht angekommen. Versuch es gleich noch einmal."}
    try:
        from app.modules.plus import documents
        from app.services import sync_service as _sync
        from app.services.person_resolve import person_for_sync_user
        try:
            if not allowed:
                result = {"ok": False, "error": "Bereich aus"}
            else:
                data, mime, name = documents.file(payload.get("id"), person_for_sync_user(user_id))
                if _sync._sync_request_bytes("PUT", f"/erika/pictures/{cid}", data, "application/octet-stream", timeout=90) is not None:
                    result = {"ok": True, "mime": mime, "name": name}
        except documents.DocumentError as exc:
            result = {"ok": False, "error": str(exc)}
    finally:
        _executed[cid] = (time.monotonic(), result)
        _reading.discard(cid)


def _camera_live(cid: str, allowed: bool, payload: dict[str, Any]) -> None:
    """Live-Video von unterwegs anbahnen. Über den Sync-Server geht nur dieser Verbindungsaufbau, nie ein Bild."""
    result: dict[str, Any] = {"ok": False, "error": "Das Live-Bild kommt gerade nicht. Versuch es gleich noch einmal."}
    try:
        from app.modules.cameras import live
        try:
            result = live.handle(payload) if allowed else {"ok": False, "error": "Bereich aus"}
        except live.LiveError as exc:
            result = {"ok": False, "error": str(exc)}
    finally:
        _executed[cid] = (time.monotonic(), result)
        _reading.discard(cid)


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
    global last_poll_ok
    lights = bool(_modules(cfg).get("lights", False))
    result = _sync._sync_request("GET", "/erika/pending" + ("?include_lights=true" if lights else ""))
    last_poll_ok = result is not None
    if not result:
        return 0
    now = time.monotonic()
    for store in (_executed, _executed_lights):
        for key in [k for k, v in list(store.items()) if now - (v[0] if isinstance(v, tuple) else v) > EXECUTED_TTL_S]:
            store.pop(key, None)
    done_ids: list[str] = []
    results: dict[str, Any] = {}
    for cmd in result.get("commands") or []:
        cid = cmd["id"]
        if cid in _reading:
            continue
        if cmd.get("type") == "photo_read" and cid not in _executed and (cmd.get("payload") or {}).get("original"):
            _reading.add(cid)
            threading.Thread(target=_document_original, args=(cid, "chat" in active, cmd["payload"]["original"], cmd.get("user_id")), name="erika-relay-original", daemon=True).start()
            continue
        if cmd.get("type") == "document_file" and cid not in _executed:
            _reading.add(cid)
            threading.Thread(target=_document_file, args=(cid, "chat" in active, cmd.get("payload") or {}, cmd.get("user_id")), name="erika-relay-document", daemon=True).start()
            continue
        if cmd.get("type") == "photo_read" and cid not in _executed:
            _reading.add(cid)
            threading.Thread(target=_read_photo, args=(cid, "chat" in active, bool((cmd.get("payload") or {}).get("talk")), cmd.get("user_id"),
                                                               bool((cmd.get("payload") or {}).get("receipt")), bool((cmd.get("payload") or {}).get("recipe")), bool((cmd.get("payload") or {}).get("car")),
                                                               bool((cmd.get("payload") or {}).get("share")), bool((cmd.get("payload") or {}).get("doc"))), name="erika-relay-photo", daemon=True).start()
            continue                 # das Ergebnis meldet ein späterer Abruf
        if cmd.get("type") == "camera_pictures" and cid not in _executed:
            _reading.add(cid)
            threading.Thread(target=_send_pictures, args=(cid, "chat" in active, cmd.get("payload") or {}), name="erika-relay-pictures", daemon=True).start()
            continue
        if cmd.get("type") == "camera_live" and cid not in _executed:
            _reading.add(cid)           # eine Akku-Kamera braucht Sekunden zum Aufwachen
            threading.Thread(target=_camera_live, args=(cid, "chat" in active, cmd.get("payload") or {}), name="erika-relay-live", daemon=True).start()
            continue
        if cid in _executed:
            # schon ausgeführt, nur /erika/done ging verloren → nur melden
            results[cid] = _executed[cid][1]
        else:
            try:
                results[cid] = execute_command(cmd, cfg, active)
            except Exception as exc:
                results[cid] = {"ok": False, "error": type(exc).__name__}
            _executed[cid] = (now, results[cid])
        done_ids.append(cid)
    light_ids: list[str] = []
    executed: list[str] = []
    if lights:
        light_cmds = result.get("light_commands") or []
        light_ids = [c["id"] for c in light_cmds if c.get("id") in _executed_lights]
        fresh = [c for c in light_cmds if c.get("id") not in _executed_lights]
        executed = _sync.execute_light_commands(fresh) if fresh else []
        for lid in executed:
            _executed_lights[lid] = now
        light_ids += executed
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
    _maybe_push_robots(cfg, active)
    return len(executed) if lights else 0


_last_robots_push = 0.0


def _maybe_push_robots(cfg: dict[str, Any], active: set[str]) -> None:
    """Nach Befehlen und während einer Reinigung den Roboterstand öfter als
    im 60-s-Takt schicken (Restzeit, Karte)."""
    global _robots_due_at, _last_robots_push
    if "robots" not in active:
        return
    now = time.monotonic()
    due = (_robots_due_at and now >= _robots_due_at) or (_robots_active and now - _last_robots_push >= ROBOT_ACTIVE_PUSH_S)
    if not due:
        return
    _robots_due_at = 0.0
    _last_robots_push = now
    push_robots(cfg)
