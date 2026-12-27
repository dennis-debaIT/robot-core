from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import last_good
from app.services.integration_config_service import IntegrationConfigService

from . import events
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


@router.get("/calendar/writable")
def writable_calendars() -> dict[str, Any]:
    """Kalender, in die das Display eintragen darf, der übliche zuerst."""
    from app.services.app_info import calendars
    return calendars(None)


def _change(fn, payload: dict[str, Any]) -> dict[str, Any]:
    import threading
    try:
        result = fn(payload)
    except events.CalendarError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result.get("saved") is not False:
        threading.Thread(target=events.push_now, daemon=True).start()
    return result


@router.post("/calendar/event")
def calendar_event_create(payload: dict[str, Any]) -> dict[str, Any]:
    return _change(events.create, payload)


@router.post("/calendar/event/update")
def calendar_event_update(payload: dict[str, Any]) -> dict[str, Any]:
    return _change(events.update, payload)


@router.post("/calendar/event/delete")
def calendar_event_delete(payload: dict[str, Any]) -> dict[str, Any]:
    return _change(events.delete, payload)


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
    found = HomeAssistantProvider().get_month_events(y, m, selected if selected else None, exclude_calendars=exclude)
    # Gruppieren nach Datum
    by_date: dict[str, list] = {}
    known = events.features() if found else {}
    for ev in found:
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
            **events.ref(ev, ev.get("_entity_id", ""), known),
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
    provider = HomeAssistantProvider()
    result = provider.get_display_data(
        days=days,
        selected_calendars=selected if selected else None,
        exclude_calendars=exclude,
    )
    if result and getattr(provider, "last_fetch_ok", True):
        last_good.remember(_CAL_KEY, result)
        return result
    stale = _calendar_from_last_good()
    if stale:
        return stale
    if not result:
        raise HTTPException(status_code=503, detail="Kalender nicht verfügbar")
    return result


# Home Assistant antwortet beim Kalender gelegentlich nicht (vollständig).
# Dann gilt der letzte gute Stand (max. 12 h) — mit neu berechneten
# „Heute/Morgen"-Labels, ohne vergangene Tage und mit neuem nächsten Termin.
_CAL_KEY = "calendar"
_CAL_MAX_AGE_S = 12 * 3600


def _calendar_from_last_good() -> dict[str, Any] | None:
    from datetime import date as _date
    stale = last_good.recall(_CAL_KEY, max_age_s=_CAL_MAX_AGE_S)
    if not isinstance(stale, dict) or not isinstance(stale.get("days"), list):
        return None
    now = datetime.now()
    today = now.date()
    days = []
    for d in stale["days"]:
        try:
            dd = _date.fromisoformat(str(d.get("date_key")))
        except ValueError:
            continue
        if dd < today:
            continue
        label = ("Heute" if dd == today else "Morgen" if dd == today + timedelta(days=1)
                 else d.get("weekday") or d.get("label"))
        days.append({**d, "label": label})
    nxt = stale.get("next_event")
    try:
        if nxt and datetime.fromisoformat(str(nxt.get("start"))[:19]) <= now:
            nxt = None
    except ValueError:
        nxt = None
    if nxt is None:
        for d in days:
            for ev in d.get("events") or []:
                if ev.get("is_allday"):
                    continue
                try:
                    start = datetime.fromisoformat(str(ev.get("start"))[:19])
                except ValueError:
                    continue
                if start > now:
                    nxt = {"time": ev.get("time"), "title": ev.get("title"), "location": ev.get("location") or "",
                           "description": ev.get("description") or "", "calendar": ev.get("calendar") or "",
                           "start": ev.get("start"), "end": ev.get("end"),
                           "weekday": d.get("weekday"), "date": d.get("date")}
                    break
            if nxt:
                break
    return {**stale, "days": days, "next_event": nxt,
            "total_count": sum(len(d.get("events") or []) for d in days)}
