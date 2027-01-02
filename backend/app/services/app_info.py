"""Infos und kleine Aktionen für die Companion-App — ein Weg für LAN und Cloud.

Ansichten (``view``): today, timers, fuel, calendars, cameras, vehicle_details.
Aktionen (``action``): timer_set, timer_cancel, calendar_create (ältere App), calendar_save, calendar_update,
calendar_delete.

Die LAN-Endpunkte ``/app/info/{view}`` / ``/app/action`` und die Cloud-Befehle
``app_info`` / ``app_action`` rufen beide hierher, damit die App überall das
Gleiche sieht. Kameras nur im Heimnetz (``CLOUD_VIEWS`` ohne cameras).
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from typing import Any

VIEWS = ("today", "timers", "fuel", "fuel_history", "calendars", "cameras", "vehicle_details", "settings", "report", "forecast", "power_check",
         "admin_status", "rules", "rule_devices", "rule_device", "radio", "radio_search", "camera_log", "pv_stats", "receipts", "documents", "search", "freezer", "faults")
CLOUD_VIEWS = ("today", "timers", "fuel", "fuel_history", "calendars", "vehicle_details", "settings", "report", "forecast", "power_check",
               "admin_status", "rules", "rule_devices", "rule_device", "radio", "radio_search", "camera_log", "pv_stats", "receipts", "documents", "search", "freezer", "faults")
ACTIONS = ("timer_set", "timer_cancel", "calendar_create", "calendar_save", "calendar_update", "calendar_delete", "setting_set",
           "rule_save", "rule_delete", "rule_test", "radio_add", "radio_remove", "admin_do", "camera_push",
           "receipt_save", "receipt_delete", "document_save", "document_delete", "document_keep", "document_last", "document_compare", "car_answer", "car_km", "car_papers", "freezer_save", "freezer_take", "fault_hide")
# Ansichten und Aktionen, für die im Heimnetz nur der Geräteschlüssel zählt
VERIFIED = ("settings", "setting_set", "admin_status", "rules", "rule_devices", "rule_device", "radio", "radio_search",
            "rule_save", "rule_delete", "rule_test", "radio_add", "radio_remove", "admin_do", "camera_log", "camera_push", "receipts", "documents", "search", "receipt_save", "receipt_delete", "document_save", "document_delete", "document_keep", "document_last", "document_compare", "car_answer", "car_km", "car_papers")
_SKIP_CALENDARS = ("feiertag", "holiday", "germany", "deutschland", "waste", "abfall", "müll", "mull")
_SKIP_DETAIL_DOMAINS = ("button.", "device_tracker.", "camera.", "image.", "update.")


class AppInfoError(ValueError):
    pass


def _cfg() -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService
    return IntegrationConfigService().get_config()


def _person_row(name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    from app.database.db import get_connection
    from app.services.person_resolve import resolve_person_name
    with get_connection() as conn:
        row = conn.execute("SELECT id, name FROM persons WHERE lower(name)=lower(?)",
                           (resolve_person_name(name),)).fetchone()
    return {"id": int(row["id"]), "name": row["name"]} if row else None


# ── Ansichten ───────────────────────────────────────────────────────────────

def _today(person: str | None) -> dict[str, Any]:
    from app.services.summary_service import build_summary
    p = _person_row(person)
    if not p:
        raise AppInfoError("In der App ist noch nicht hinterlegt, wer du bist.")
    return {"person": p["name"], "text": build_summary(p["id"], p["name"])}


def _timers() -> dict[str, Any]:
    from app.api.routers.timer import get_timer_status
    return {"timers": get_timer_status().get("timers") or []}


def _fuel() -> dict[str, Any]:
    from app.modules.fuel.details import details
    data = details(_cfg())
    if not data:
        raise AppInfoError("Spritpreise sind gerade nicht verfügbar.")
    return data


def _fuel_history(entity_id: str, days: Any, now: datetime | None = None) -> dict[str, Any]:
    """Preisverlauf eines Tankstellen-Sensors: Änderungen, Min/Max, günstigste Tageszeit."""
    from datetime import timedelta, timezone
    from app.modules.fuel.service import FuelService
    from app.search.providers.homeassistant import HomeAssistantProvider
    data = FuelService().get_display_data(_cfg()) or {}
    allowed = {str(e.get("entity_id")) for c in data.get("cards") or []
               for e in [c.get("primary") or {}, *(c.get("alternatives") or [])] if e.get("entity_id")}
    if entity_id not in allowed:
        raise AppInfoError("Diese Tankstelle ist hier nicht eingerichtet.")
    try:
        days = max(1, min(int(float(days or 7)), 30))
    except (TypeError, ValueError):
        days = 7
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    raw = HomeAssistantProvider().get_history(entity_id, start, now, chunk_hours=48)
    pts: list[tuple[datetime, float]] = []
    for st in raw:
        try:
            v = float(str(st.get("state")).replace(",", "."))
            t = datetime.fromisoformat(str(st.get("last_changed") or st.get("last_updated")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if not 0.3 < v < 5:
            continue
        t = max(t, start)
        if pts and pts[-1][1] == v:
            continue
        pts.append((t, v))
    pts.sort(key=lambda p: p[0])
    if not pts:
        return {"entity_id": entity_id, "days": days, "points": []}
    # Stufenfunktion stündlich abtasten → günstigste Tageszeit
    from app.services.situation_service import local_tz
    tz = local_tz()
    by_hour: dict[int, list[float]] = {}
    # zur halben Stunde abtasten: steht für die ganze Stunde (Preissprünge kommen oft kurz nach voll)
    i, t = 0, pts[0][0].replace(minute=30, second=0, microsecond=0) + timedelta(hours=1)
    while t <= now:
        while i + 1 < len(pts) and pts[i + 1][0] <= t:
            i += 1
        by_hour.setdefault(t.astimezone(tz).hour, []).append(pts[i][1])
        t += timedelta(hours=1)
    avg_hour = {h: sum(v) / len(v) for h, v in by_hour.items() if len(v) >= max(1, days // 2)}
    lo = min(pts, key=lambda p: p[1])
    hi = max(pts, key=lambda p: p[1])
    out: dict[str, Any] = {
        "entity_id": entity_id, "days": days,
        "points": [{"t": p[0].isoformat(), "price": p[1]} for p in pts][-500:],
        "min": {"t": lo[0].isoformat(), "price": lo[1]}, "max": {"t": hi[0].isoformat(), "price": hi[1]},
        "current": pts[-1][1],
    }
    if len(avg_hour) >= 12:
        best = min(avg_hour, key=avg_hour.get)
        worst = max(avg_hour, key=avg_hour.get)
        out["cheapest_hour"] = best
        out["priciest_hour"] = worst
        out["hour_spread"] = round(avg_hour[worst] - avg_hour[best], 3)
    return out


def calendars(person: str | None) -> dict[str, Any]:
    from app.modules.calendar.service import CalendarWriteService
    items = [c for c in CalendarWriteService.list_calendar_entities()
             if c.get("writable", True) and not any(k in f"{c['entity_id']} {c['name']}".lower() for k in _SKIP_CALENDARS)]
    p = _person_row(person)
    default = CalendarWriteService().resolve_entity(p["name"] if p else None)
    names = {}
    try:   # Personen statt Mailadressen anzeigen, wo der Kalender zugeordnet ist
        from app.modules.threads.calendar_followup import person_calendars
        names = person_calendars()[0]
    except Exception:  # noqa: BLE001
        pass
    out = [{"entity_id": c["entity_id"],
            "name": f"{names[c['entity_id']]} ({c['name']})" if c["entity_id"] in names else c["name"]}
           for c in items]
    out.sort(key=lambda c: (c["entity_id"] != default, c["name"].lower()))
    from app.modules.calendar.extras import people_names
    return {"calendars": out, "default": default if any(c["entity_id"] == default for c in out) else None, "people": people_names()}


def _camera_ids() -> set[str]:
    try:
        from app.search.providers.homeassistant import HomeAssistantProvider
        return {str(c.get("entity_id")) for c in HomeAssistantProvider().get_cameras()}
    except Exception:  # noqa: BLE001
        return set()


def _cameras() -> dict[str, Any]:
    from app.modules.cameras.router import get_ha_cameras
    all_ids = _camera_ids()
    cams = []
    for c in get_ha_cameras().get("cameras") or []:
        eid = str(c.get("entity_id") or "")
        name = str(c.get("name") or c.get("friendly_name") or eid)
        # Ring: das „Live-Ansicht“-Bild weckt die Kamera — fürs Standbild die Snapshot-Kamera nehmen
        snap = re.sub(r"_live_ansicht$|_live_view$|_live$", "_snapshot", eid)
        name = re.sub(r"\s*(Live-Ansicht|Live View|Live)$", "", name, flags=re.IGNORECASE) or name
        # kein entity_picture: enthält einen HA-Zugangsschlüssel
        cams.append({"entity_id": eid, "image_entity": snap if snap != eid and snap in all_ids else eid,
                     "name": name, "has_live_stream": bool(c.get("has_live_stream"))})
    return {"cameras": cams}


def _vehicle_details(vehicle_id: str) -> dict[str, Any]:
    from app.modules.vehicles.router import get_vehicle_charging_history
    from app.search.providers.homeassistant import HomeAssistantProvider
    item = next((v for v in (_cfg().get("vehicles") or {}).get("items") or []
                 if str(v.get("id") or "") == vehicle_id), None)
    if not item:
        raise AppInfoError("Fahrzeug unbekannt.")
    from app.services import premium
    history = get_vehicle_charging_history(vehicle_id, "7days") if premium.has("vehicle_history") else {}
    cap = float(item.get("battery_capacity_kwh") or 0)
    if cap and history.get("charged_pct"):
        history["charged_kwh"] = [round(cap * float(p or 0) / 100, 1) for p in history["charged_pct"]]
    values: list[dict[str, Any]] = []
    anchor = str(item.get("battery_entity") or "").strip()
    if anchor:
        p = HomeAssistantProvider()
        try:
            raw = p._post("/template", {"template": "{{ device_entities(device_id('%s')) | list | tojson }}"
                                                    % anchor.replace("'", "")})
            ents = json.loads(raw) if isinstance(raw, str) else (raw or [])
        except Exception:  # noqa: BLE001
            ents = []
        shown = {str(v).strip() for k, v in item.items() if k.endswith("_entity") and isinstance(v, str) and v}
        for eid in ents[:40]:
            if eid.startswith(_SKIP_DETAIL_DOMAINS) or eid in shown:
                continue
            st = p.get_state(eid) or {}
            state = str(st.get("state") or "")
            if state.lower() in ("", "unknown", "unavailable", "none"):
                continue
            attrs = st.get("attributes") or {}
            values.append({"entity_id": eid, "name": attrs.get("friendly_name") or eid, "state": state,
                           "unit": attrs.get("unit_of_measurement") or "",
                           "device_class": attrs.get("device_class") or "",
                           "kind": eid.split(".", 1)[0]})
    return {"vehicle_id": vehicle_id, "charging_history": history, "values": values}


def view(name: str, person: str | None = None, args: dict[str, Any] | None = None, cloud: bool = False) -> dict[str, Any]:
    args = args or {}
    if name not in (CLOUD_VIEWS if cloud else VIEWS):
        raise AppInfoError("Ansicht unbekannt.")
    if name == "forecast":
        from app.modules.plus import forecast
        return forecast.report()
    if name == "power_check":
        from app.modules.plus import power_check
        return power_check.full_report()
    if name == "report":
        from app.modules.plus import month_report
        return month_report.report(args.get("month"))
    if name == "pv_stats":
        from app.modules.pv import app_view as pv_view
        return pv_view.report(str(args.get("period") or ""), str(args.get("month") or ""))
    if name == "freezer":
        from app.modules.kitchen import freezer
        return freezer.view()
    if name == "faults":
        from app.modules.faults import service as faults
        return faults.view()
    if name == "receipts":
        from app.modules.plus import receipts
        from app.services.app_settings import NO_PERSON
        if not person:
            raise AppInfoError(NO_PERSON)
        return receipts.view()
    if name == "documents":
        from app.modules.plus import documents
        from app.services.app_settings import NO_PERSON
        if not person:
            raise AppInfoError(NO_PERSON)
        return documents.view(person)
    if name == "search":
        from app.services import find_all
        return find_all.view(str(args.get("query") or "")[:120], person)
    if name == "camera_log":
        from app.modules.cameras import app_view
        try:
            return app_view.view(person, str(args.get("entity_id") or ""), args.get("days"))
        except app_view.CameraError as exc:
            raise AppInfoError(str(exc))
    if name in VERIFIED and name != "settings":
        from app.services import app_admin
        from app.services.app_settings import SettingsError
        try:
            return app_admin.view(name, person, args)
        except SettingsError as exc:
            raise AppInfoError(str(exc))
    if name == "settings":
        from app.services import app_settings
        return app_settings.view(person)
    if name == "today":
        return _today(person)
    if name == "timers":
        return _timers()
    if name == "fuel":
        return _fuel()
    if name == "fuel_history":
        return _fuel_history(str(args.get("entity_id") or ""), args.get("days"))
    if name == "calendars":
        return calendars(person)
    if name == "cameras":
        return _cameras()
    return _vehicle_details(str(args.get("vehicle_id") or ""))


# ── Aktionen ────────────────────────────────────────────────────────────────

def action(name: str, person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    if name == "timer_set":
        from app.api.routers.timer import set_timer
        try:
            secs = int(float(args.get("duration_seconds") or 0))
        except (TypeError, ValueError):
            secs = 0
        label = " ".join(str(args.get("label") or "").split())[:40]
        res = set_timer({"duration_seconds": secs, "label": label})
        if not res.get("ok"):
            raise AppInfoError(res.get("error") or "Timer ging nicht.")
        return {"ok": True, "id": res["id"]}
    if name == "timer_cancel":
        from app.api.routers.timer import cancel_timer_by_id
        try:
            tid = int(args.get("id"))
        except (TypeError, ValueError):
            raise AppInfoError("id fehlt.")
        return cancel_timer_by_id(tid)
    if name == "calendar_create":
        return _calendar_create(person, args)
    if name in ("calendar_save", "calendar_update", "calendar_delete"):
        return _calendar_change(name, person, args)
    if name in ("freezer_save", "freezer_take"):
        from app.modules.kitchen import service as kitchen
        try:
            return kitchen.action(name, args, person)
        except kitchen.KitchenError as exc:
            raise AppInfoError(str(exc))
    if name == "fault_hide":
        from app.modules.faults import service as faults
        return faults.hide(str(args.get("id") or ""))
    if name in ("receipt_save", "receipt_delete"):
        from app.modules.plus import receipts
        from app.services.app_settings import NO_PERSON
        if not person:
            raise AppInfoError(NO_PERSON)
        try:
            return receipts.action(name, person, args)
        except receipts.ReceiptError as exc:
            raise AppInfoError(str(exc))
    if name.startswith("document_"):
        from app.modules.plus import documents
        from app.services.app_settings import NO_PERSON
        if not person:
            raise AppInfoError(NO_PERSON)
        try:
            return documents.action(name, person, args)
        except documents.DocumentError as exc:
            raise AppInfoError(str(exc))
    if name in ("car_answer", "car_km", "car_papers"):
        return _car_file(name, person, args)
    if name == "camera_push":
        from app.modules.cameras import app_view
        try:
            return app_view.change(person, args)
        except app_view.CameraError as exc:
            raise AppInfoError(str(exc))
    if name in VERIFIED and name != "setting_set":
        from app.services import app_admin
        from app.services.app_settings import SettingsError
        try:
            return app_admin.action(name, person, args)
        except (SettingsError, TypeError, ValueError) as exc:
            raise AppInfoError(str(exc) if isinstance(exc, SettingsError) else "Die Angaben passen nicht.")
    if name == "setting_set":
        from app.services import app_settings
        try:
            return app_settings.change(person, str(args.get("id") or ""), args.get("value"))
        except app_settings.SettingsError as exc:
            raise AppInfoError(str(exc))
    raise AppInfoError("Aktion unbekannt.")


def _calendar_change(name: str, person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    from app.modules.calendar import events
    run = {"calendar_save": events.create, "calendar_update": events.update, "calendar_delete": events.delete}[name]
    try:
        res = run(args, f"App, {person or '?'}")
    except events.CalendarError as exc:
        raise AppInfoError(str(exc))
    if res.get("saved") is False:
        return res
    # Möglichst vor der Antwort, damit die App danach den neuen Stand lädt; sie wartet aber nur 20 Sekunden
    push = threading.Thread(target=events.push_now, daemon=True)
    push.start()
    push.join(6)
    return res


def _car_file(name: str, person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    from app.modules.vehicles import carfile
    from app.services import premium
    from app.services.app_settings import NO_PERSON
    if not person:
        raise AppInfoError(NO_PERSON)
    if not premium.has(carfile.FEATURE):
        raise AppInfoError(premium.refusal(carfile.FEATURE))
    vid = str(args.get("vehicle_id") or "")
    try:
        if name == "car_km":
            carfile.save(vid, {"km": args.get("km")}, f"App, {person}")
            text = "Kilometerstand gespeichert."
        elif name == "car_papers":
            from app.modules.vehicles import registration
            registration.store(person, args)
            text = "Gespeichert."
        else:
            text = carfile.answer(vid, str(args.get("kind") or ""), str(args.get("answer") or ""), f"App, {person}")
    except carfile.CarFileError as exc:
        raise AppInfoError(str(exc))
    # Gleich der neue Stand: Von unterwegs liegt auf dem Sync-Server sonst noch der alte
    return {"ok": True, "text": text, **carfile.extend({"vehicles": [{"id": str(v["id"])} for v in carfile.items(_cfg()) if carfile.connected(v)]}, _cfg())}


def _calendar_create(person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from app.modules.calendar.router import create_calendar_event
    summary = " ".join(str(args.get("summary") or "").split())[:120]
    start = str(args.get("start") or "").strip()
    if not summary or not start:
        raise AppInfoError("Titel und Beginn fehlen.")
    try:
        datetime.fromisoformat(start)
    except ValueError:
        raise AppInfoError("Beginn ist kein gültiges Datum.")
    allowed = {c["entity_id"] for c in calendars(person)["calendars"]}
    entity = str(args.get("entity_id") or "").strip() or calendars(person)["default"] or ""
    if entity not in allowed:
        raise AppInfoError("Diesen Kalender gibt es hier nicht.")
    try:
        dur = max(5, min(int(args.get("duration_min") or 60), 24 * 60))
    except (TypeError, ValueError):
        dur = 60
    try:
        res = create_calendar_event({"entity_id": entity, "summary": summary, "start_datetime": start,
                                     "duration_min": dur, "description": str(args.get("description") or "")[:500]})
    except HTTPException as exc:
        raise AppInfoError(str(exc.detail))
    try:
        from app.audit.service import AuditService
        AuditService().log_info(source="app", message=f"Termin aus der App ({person or '?'}): {summary} {start}")
    except Exception:  # noqa: BLE001
        pass
    return res
