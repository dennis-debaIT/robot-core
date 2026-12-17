from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException

from app.services.integration_config_service import IntegrationConfigService

from .service import CalendarWriteService

router = APIRouter()


@router.get("/ha/calendar/entities")
def list_calendar_entities() -> dict[str, Any]:
    return {"entities": CalendarWriteService.list_calendar_entities()}


@router.post("/ha/calendar/create")
def create_calendar_event(payload: dict[str, Any]) -> dict[str, Any]:
    entity_id  = str(payload.get("entity_id") or "").strip()
    summary    = str(payload.get("summary") or "").strip()
    start_iso  = str(payload.get("start_datetime") or "").strip()
    duration_m = int(payload.get("duration_min") or 60)
    description = str(payload.get("description") or "").strip()

    if not entity_id or not summary or not start_iso:
        raise HTTPException(status_code=400, detail="entity_id, summary und start_datetime sind Pflicht")

    try:
        start_dt = datetime.fromisoformat(start_iso)
        # HA nimmt lokale Wandzeit: ohne Zone = lokal, mit Zone → lokal umrechnen
        from app.services.situation_service import local_tz
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=local_tz())
        start_dt = start_dt.astimezone(local_tz())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Ungültiges Datum: {start_iso}") from exc

    end_dt = start_dt + timedelta(minutes=max(1, duration_m))
    svc = CalendarWriteService()
    ok = svc.create_event(entity_id, summary, start_dt, end_dt, description)
    if not ok:
        raise HTTPException(status_code=502, detail="HA-Kalender-Eintrag fehlgeschlagen")
    return {"ok": True, "summary": summary, "start": start_dt.isoformat(), "end": end_dt.isoformat()}


@router.get("/calendar/month")
def get_calendar_month(year: int = 0, month: int = 0) -> dict[str, Any]:
    from datetime import datetime as _dt
    from app.search.providers.homeassistant import HomeAssistantProvider
    config = IntegrationConfigService().get_config()
    cal_cfg = config.get("calendar") or {}
    selected = [s for s in (cal_cfg.get("selected_calendars") or []) if s]
    colors   = cal_cfg.get("colors") or {}
    _waste = ((config.get("waste") or {}).get("calendar_entity") or "").strip()
    exclude = [_waste] if _waste else None
    now = _dt.now()
    y = year  or now.year
    m = month or now.month
    events = HomeAssistantProvider().get_month_events(y, m, selected if selected else None, exclude_calendars=exclude)
    # Gruppieren nach Datum
    by_date: dict[str, list] = {}
    for ev in events:
        start_raw = ev.get("start", {})
        is_allday  = "date" in start_raw and "dateTime" not in start_raw
        date_key   = start_raw.get("date", "")[:10] if is_allday else start_raw.get("dateTime", "")[:10]
        if not date_key:
            continue
        if date_key not in by_date:
            by_date[date_key] = []
        by_date[date_key].append({
            "title":     ev.get("summary", "–"),
            "calendar":  ev.get("_calendar", ""),
            "entity_id": ev.get("_entity_id", ""),
            "color":     colors.get(ev.get("_entity_id", ""), ""),
            "is_allday": is_allday,
            "time":      "" if is_allday else start_raw.get("dateTime", "")[11:16],
            # Für das Detail-Popup
            "location":    ev.get("location") or "",
            "description": ev.get("description") or "",
            "start":       start_raw.get("dateTime") or start_raw.get("date") or "",
            "end":         (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or "",
        })
    # Legende: alle ausgewählten Kalender mit Name + Farbe
    ha = HomeAssistantProvider()
    all_cals = {c["entity_id"]: c.get("name", c["entity_id"]) for c in (ha.list_calendars() or [])}
    legend_entities = selected if selected else list(all_cals.keys())
    if _waste:
        legend_entities = [e for e in legend_entities if e != _waste]
    _DEFAULT_COLORS = ["#4285f4","#0f9d58","#db4437","#f4b400","#ab47bc","#00acc1","#ff7043","#9e9d24"]
    legend = [
        {
            "entity_id": eid,
            "name": all_cals.get(eid, eid),
            "color": colors.get(eid) or _DEFAULT_COLORS[i % len(_DEFAULT_COLORS)],
        }
        for i, eid in enumerate(legend_entities)
        if eid
    ]
    return {"year": y, "month": m, "events": by_date, "colors": colors, "legend": legend}


@router.get("/ha/calendars")
def list_ha_calendars() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider
    return {"calendars": HomeAssistantProvider().list_calendars()}


@router.get("/calendar")
def get_calendar() -> dict[str, Any]:
    from app.search.providers.homeassistant import HomeAssistantProvider
    config = IntegrationConfigService().get_config()
    cal_cfg = config.get("calendar") or {}
    days = max(1, min(30, int(cal_cfg.get("days_count") or 7)))
    selected = [s for s in (cal_cfg.get("selected_calendars") or []) if s]
    # Abfallkalender nie im normalen Kalender-Widget zeigen (eigenes Abfall-Widget)
    _waste = ((config.get("waste") or {}).get("calendar_entity") or "").strip()
    exclude = [_waste] if _waste else None
    result = HomeAssistantProvider().get_display_data(
        days=days,
        selected_calendars=selected if selected else None,
        exclude_calendars=exclude,
    )
    if not result:
        raise HTTPException(status_code=503, detail="Kalender nicht verfügbar")
    return result
