from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

_DEFAULT_MODULES = [
    {"type": "calendar",   "enabled": True,  "exclude_calendars": []},
    {"type": "reminders",  "enabled": True},
    {"type": "weather",    "enabled": True},
    {"type": "pv",         "enabled": True},
    {"type": "vehicles",   "enabled": True,  "vehicle_ids": []},
    {"type": "robots",     "enabled": True},
    {"type": "notifications", "enabled": True},
]

_DEFAULT_TRIGGERS = ["guten morgen", "tageszusammenfassung", "was steht heute an"]


def _state_key(person_id: int) -> str:
    return f"summary_config_{person_id}"


def get_config(person_id: int) -> dict[str, Any]:
    with get_connection() as conn:
        cfg = read_state(conn, _state_key(person_id))
    if not isinstance(cfg, dict):
        return {"trigger_phrases": _DEFAULT_TRIGGERS, "modules": _DEFAULT_MODULES}
    cfg.setdefault("trigger_phrases", _DEFAULT_TRIGGERS)
    cfg.setdefault("modules", _DEFAULT_MODULES)
    return cfg


def save_config(person_id: int, config: dict[str, Any]) -> None:
    with get_connection() as conn:
        write_state(conn, _state_key(person_id), config)


# Morgenbriefing: nur, was für den Start in den Tag zählt (kein PV, keine Roboter,
# keine alten Benachrichtigungen) — plus Abfall, falls heute/morgen etwas abgeholt wird.

# Trennzeichen in Termintiteln ("NDR1 NS | Hitquiz", "Team • Meeting") werden
# sonst von App- und Browser-Sprachausgabe mitgelesen → als kurze Pause (Komma).
_TITLE_SEPARATORS = re.compile(r"\s*(?:\||•|·|/{2,}|\\|_{2,}|={2,}|-{2,}|\*+)\s*")


def spoken_title(title: str) -> str:
    t = _TITLE_SEPARATORS.sub(", ", str(title or ""))
    t = re.sub(r"\s*,(\s*,)+", ",", t)
    return re.sub(r"\s{2,}", " ", t).strip(" ,")

_BRIEFING_TYPES = ("calendar", "reminders", "weather", "waste", "vehicles")
_BRIEFING_HOURS = (5, 11)


def maybe_morning_briefing(person_id: int, person_name: str) -> str | None:
    """Morgenbriefing bei der ersten Erkennung einer Person zwischen 5 und 11 Uhr,
    höchstens einmal pro Person und Tag. Abschaltbar unter Aufmerksamkeit
    (attention.morning_briefing_enabled) und nur bei aktiver Proaktivität."""
    from app.services.integration_config_service import IntegrationConfigService
    att = (IntegrationConfigService().get_config().get("attention") or {})
    if not att.get("morning_briefing_enabled", True) or not att.get("proactive_enabled", True):
        return None
    now = datetime.now(_tz())
    if not (_BRIEFING_HOURS[0] <= now.hour < _BRIEFING_HOURS[1]):
        return None
    key = f"morning_briefing_sent:{person_id}"
    today = now.date().isoformat()
    with get_connection() as conn:
        if read_state(conn, key) == today:
            return None
        write_state(conn, key, today)     # vor dem Aufbau merken → nie doppelt
    from app.modules.plus import moderation
    if moderation.enabled():
        try:
            return moderation.build(person_name)
        except Exception as exc:  # noqa: BLE001 — dann der sachliche Überblick
            from app.audit.service import AuditService
            AuditService().log_warn(source="plus.moderation", message=f"{type(exc).__name__}: {exc}")
    return build_summary(person_id, person_name, only_types=_BRIEFING_TYPES)


_EVENING_HOURS = (18, 22)


def maybe_evening_review(person_id: int, person_name: str) -> str | None:
    """Abendrückblick bei der ersten Erkennung zwischen 18 und 22 Uhr, höchstens
    einmal pro Person und Tag (attention.evening_review_enabled)."""
    from app.services.integration_config_service import IntegrationConfigService
    att = (IntegrationConfigService().get_config().get("attention") or {})
    if not att.get("evening_review_enabled", True) or not att.get("proactive_enabled", True):
        return None
    now = datetime.now(_tz())
    if not (_EVENING_HOURS[0] <= now.hour < _EVENING_HOURS[1]):
        return None
    key = f"evening_review_sent:{person_id}"
    today = now.date().isoformat()
    with get_connection() as conn:
        if read_state(conn, key) == today:
            return None
        write_state(conn, key, today)
    return build_evening_review(person_name, now)


def build_evening_review(person_name: str, now: datetime | None = None) -> str | None:
    """Was war heute, was kommt morgen. None, wenn es nichts Nennenswertes gibt."""
    from app.services.integration_config_service import IntegrationConfigService
    from app.search.providers.homeassistant import HomeAssistantProvider
    tz = _tz()
    now = now or datetime.now(tz)
    cfg = IntegrationConfigService().get_config()
    ha = HomeAssistantProvider()
    today_parts: list[str] = []
    tomorrow_parts: list[str] = []
    for fn, target in ((_evening_pv, today_parts), (_evening_appliances, today_parts), (_evening_fuel, today_parts),
                       (_evening_waste, tomorrow_parts), (_evening_calendar, tomorrow_parts),
                       (_evening_reminders, tomorrow_parts), (_evening_weather, tomorrow_parts)):
        try:
            seg = fn(cfg, ha, now, tz)
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="summary", message=f"Abendrückblick '{fn.__name__}': {type(exc).__name__}: {exc}")
            seg = None
        if seg:
            target.append(seg)
    try:
        from app.modules.threads.service import done_today
        done = done_today(person_name)
        if done:
            items = list(done[:3])
            joined = items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]
            today_parts.insert(0, f"Heute erledigt: {joined}.")
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="threads", message=f"Abendrückblick ohne Fäden: {type(exc).__name__}: {exc}")
    if not today_parts and not tomorrow_parts:
        return None
    return " ".join([f"Guten Abend {person_name}."] + today_parts + tomorrow_parts)


def _de_num(v: float, digits: int = 1) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


def _evening_pv(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    pv = cfg.get("pv") or {}
    daily_id = (pv.get("sensors") or {}).get("daily")
    if not pv.get("enabled") or not daily_id:
        return None
    st = ha.get_state(daily_id) or {}
    try:
        kwh = float(st.get("state"))
    except (TypeError, ValueError):
        return None
    if kwh <= 0:
        return None
    unit = (st.get("attributes") or {}).get("unit_of_measurement") or "kWh"
    return f"Die PV-Anlage hat heute {_de_num(kwh)} {unit} erzeugt."


def _evening_appliances(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT summary FROM audit_log WHERE action='appliances' AND created_at >= ? ORDER BY id",
            (start,)).fetchall()
    names: list[str] = []
    for r in rows:
        name = str(r["summary"] or "").split(" fertig (", 1)[0].strip()
        if name and " fertig (" in str(r["summary"]) and name not in names:
            names.append(name)
    if not names:
        return None
    return f"Heute fertig geworden: {', '.join(names)}."


def _evening_fuel(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    """Nur erwähnen, wenn Tanken gerade günstig ist."""
    from app.modules.fuel.context import week_stats
    from app.modules.watches.service import fuel_prices
    for p in fuel_prices(cfg):
        stats = week_stats(p.get("entity_id"), p["price"])
        if stats and stats["cheap"]:
            return (f"{p['label']} ist gerade günstig: {_de_num(p['price'], 3)} Euro"
                    f" (Wochenschnitt {_de_num(stats['avg'], 3)}).")
    return None


def _evening_waste(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    if not (cfg.get("waste") or {}).get("enabled", True):
        return None
    from app.modules.waste.router import get_waste
    tomorrow = [b["label"] for b in ((get_waste() or {}).get("bins") or []) if b.get("days") == 1]
    return f"Morgen wird {' und '.join(tomorrow)} abgeholt — heute Abend rausstellen." if tomorrow else None


def _evening_calendar(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    selected = (cfg.get("calendar") or {}).get("selected_calendars") or None
    events = ha.get_events_upcoming(days=2, selected_calendars=selected) or []
    tomorrow = (now + timedelta(days=1)).date()
    items: list[tuple[str, str]] = []
    for ev in events:
        summary = spoken_title(ev.get("summary") or "")
        start = (ev.get("start") or {})
        raw = start.get("dateTime") or start.get("date") or ""
        if not summary or not raw:
            continue
        try:
            local = _parse_event_time(raw, tz)
        except Exception:  # noqa: BLE001
            continue
        if local.date() == tomorrow:
            items.append((local.strftime("%H:%M") if "T" in raw else "", summary))
    if not items:
        return "Morgen stehen keine Termine an."
    items.sort()
    text = ", ".join(f"um {t} Uhr {s}" if t else s for t, s in items[:4])
    return f"Morgen {'steht' if len(items) == 1 else 'stehen'} an: {text}."


def _evening_reminders(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    t0 = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    t1 = t0.replace(hour=12)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT text FROM reminders WHERE dismissed=0 AND fire_at >= ? AND fire_at < ? ORDER BY fire_at",
            (t0.astimezone(timezone.utc).isoformat(), t1.astimezone(timezone.utc).isoformat())).fetchall()
    if not rows:
        return None
    return "Für morgen früh gibt es eine Erinnerung: " + ", ".join(r["text"] for r in rows[:3]) + "."


def _storm(cfg: dict, ahead: int) -> str:
    """Amtliche Warnung für heute oder morgen, mit Leerzeichen davor."""
    try:
        from datetime import timedelta
        from app.modules.storm import service
        from app.services.situation_service import now_local
        day = now_local().date() + timedelta(days=ahead)
        text = service.brief(cfg, day, day)
        return f" {text}" if text else ""
    except Exception:  # noqa: BLE001
        return ""


def _evening_weather(cfg: dict, ha: Any, now: datetime, tz: Any) -> str | None:
    from app.modules.weather.context import _day
    from app.modules.weather.router import get_weather_display
    data = get_weather_display()
    if not isinstance(data, dict) or data.get("error") or data.get("enabled") is False:
        return None
    line = _day(data.get("tomorrow"), "morgen")
    return f"Wetter {line}.{_storm(cfg, 1)}" if line else None


def _tz() -> Any:
    try:
        import os
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
    except Exception:
        return timezone.utc


def collect(person_name: str | None, types: tuple[str, ...]) -> list[str]:
    """Nur die Angaben, ohne Begrüßung und Datum — für die Morgensendung."""
    from app.services.integration_config_service import IntegrationConfigService
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha, cfg, tz = HomeAssistantProvider(), IntegrationConfigService().get_config(), _tz()
    out: list[str] = []
    for mtype in types:
        try:
            if segment := _build_module(mtype, {"type": mtype, "enabled": True}, ha, cfg, person_name or "", datetime.now(tz), tz):
                out.append(segment)
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="summary", message=f"Morgensendung ohne '{mtype}': {type(exc).__name__}: {exc}")
    return out


def tomorrow_facts() -> list[str]:
    """Termine, Müll, Erinnerungen und Wetter für morgen, nur aus den Daten."""
    from app.services.integration_config_service import IntegrationConfigService
    from app.search.providers.homeassistant import HomeAssistantProvider
    cfg, ha, tz, out = IntegrationConfigService().get_config(), HomeAssistantProvider(), _tz(), []
    for fn in (_evening_weather, _evening_calendar, _evening_reminders, _evening_waste):
        try:
            if seg := fn(cfg, ha, datetime.now(tz), tz):
                out.append(seg)
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="summary", message=f"Überblick für morgen ohne '{fn.__name__}': {type(exc).__name__}: {exc}")
    return out


def build_summary(person_id: int, person_name: str, only_types: tuple[str, ...] | None = None) -> str:
    from app.services.integration_config_service import IntegrationConfigService
    from app.search.providers.homeassistant import HomeAssistantProvider
    cfg = get_config(person_id)
    modules = cfg.get("modules") or _DEFAULT_MODULES
    if only_types is not None:
        configured = {m.get("type"): m for m in modules}
        modules = [configured.get(t) or {"type": t, "enabled": True} for t in only_types]
    ha = HomeAssistantProvider()
    int_cfg = IntegrationConfigService().get_config()
    parts: list[str] = []

    try:
        import os
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
    except Exception:
        tz = timezone.utc

    now = datetime.now(tz)
    weekdays = ["Montag","Dienstag","Mittwoch","Donnerstag","Freitag","Samstag","Sonntag"]
    months = ["Januar","Februar","März","April","Mai","Juni","Juli","August","September","Oktober","November","Dezember"]
    date_str = f"{weekdays[now.weekday()]}, der {now.day}. {months[now.month-1]}"
    parts.append(f"Guten Morgen {person_name}. Heute ist {date_str}.")

    for mod in modules:
        if not mod.get("enabled"):
            continue
        mtype = mod.get("type")
        try:
            segment = _build_module(mtype, mod, ha, int_cfg, person_name, now, tz)
            if segment:
                parts.append(segment)
        except Exception as exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="summary", message=f"Zusammenfassungs-Modul '{mtype}' fehlgeschlagen: {type(exc).__name__}: {exc}")

    return " ".join(parts)


def _build_module(
    mtype: str,
    mod: dict,
    ha: Any,
    int_cfg: dict,
    person_name: str,
    now: datetime,
    tz: Any,
) -> str | None:

    if mtype == "calendar":
        return _module_calendar(mod, ha, int_cfg, now, tz)

    if mtype == "reminders":
        return _module_reminders(now, tz, person_name)

    if mtype == "weather":
        return _module_weather(int_cfg)

    if mtype == "pv":
        return _module_pv(int_cfg, ha)

    if mtype == "vehicles":
        return _module_vehicles(mod, int_cfg)

    if mtype == "robots":
        return _module_robots(int_cfg, ha)

    if mtype == "notifications":
        return _module_notifications()

    if mtype == "waste":
        return _module_waste(int_cfg)

    return None


def _module_calendar(mod: dict, ha: Any, int_cfg: dict, now: datetime, tz: Any) -> str | None:
    cal_cfg = int_cfg.get("calendar") or {}
    selected = cal_cfg.get("selected_calendars") or None
    exclude = {str(e).strip() for e in (mod.get("exclude_calendars") or [])}

    # get_events_upcoming nutzt dieselbe HA-Abfrage wie das Display (korrekte URL-Formatierung)
    all_events = ha.get_events_upcoming(days=2, selected_calendars=selected)

    today = now.astimezone(tz).date() if now.tzinfo else now.date()
    today_events: list[tuple[str, str]] = []
    ongoing: list[str] = []
    for ev in all_events:
        summary = spoken_title(ev.get("summary") or "")
        if not summary:
            continue
        cal_name = ev.get("_calendar", "")
        if cal_name in exclude:
            continue
        start = ev.get("start") or {}
        time_str = start.get("dateTime") or start.get("date") or ""
        if not time_str:
            continue
        try:
            ev_local = _parse_event_time(time_str, tz)
            if ev_local.date() == today:
                time_label = ev_local.strftime("%H:%M") if "T" in time_str else "Ganztags"
                today_events.append((time_label, summary))
                continue
            if ev_local.date() > today:
                continue
            # Begann vor heute — läuft es noch (z.B. Urlaub seit gestern)?
            last_day = _event_last_day(ev, tz)
            if last_day is not None and last_day >= today:
                ongoing.append(f"{summary} ({_until_phrase(ev, last_day, today, tz)})")
        except Exception:
            continue

    ongoing_text = ""
    if ongoing:
        ongoing_text = " Außerdem läuft noch: " + ", ".join(ongoing[:3]) + "."

    if not today_events:
        return "Heute hast du keine Termine." + ongoing_text
    count = len(today_events)
    items = ", ".join(f"um {t} Uhr {s}" if t != "Ganztags" else s for t, s in today_events[:4])
    return f"Heute hast du {count} {'Termin' if count == 1 else 'Termine'}: {items}." + ongoing_text


_MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
              "September", "Oktober", "November", "Dezember"]
_WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def _parse_event_time(value: str, tz: Any) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _event_last_day(ev: dict, tz: Any):
    """Letzter Tag, an dem das Ereignis noch stattfindet. Ganztägige Enden
    (``end.date``) sind in iCal/HA exklusiv — ein Urlaub 16.–19. hat
    ``end.date`` = 20. Zeitgebundene Enden um genau 0:00 zählen ebenfalls
    nicht mehr zum Folgetag."""
    end = ev.get("end") or {}
    if end.get("dateTime"):
        end_local = _parse_event_time(end["dateTime"], tz)
        if (end_local.hour, end_local.minute, end_local.second, end_local.microsecond) == (0, 0, 0, 0):
            return end_local.date() - timedelta(days=1)
        return end_local.date()
    if end.get("date"):
        return datetime.fromisoformat(end["date"]).date() - timedelta(days=1)
    return None


def _until_phrase(ev: dict, last_day, today, tz: Any) -> str:
    end = ev.get("end") or {}
    if last_day == today:
        if end.get("dateTime"):
            end_local = _parse_event_time(end["dateTime"], tz)
            return f"läuft noch bis heute {end_local.strftime('%H:%M')} Uhr"
        return "endet heute"
    if last_day == today + timedelta(days=1):
        return "läuft noch bis morgen"
    if (last_day - today).days < 7:
        return f"läuft noch bis {_WEEKDAYS_DE[last_day.weekday()]}"
    return f"läuft noch bis {last_day.day}. {_MONTHS_DE[last_day.month - 1]}"


def _module_waste(int_cfg: dict) -> str | None:
    """Nur erwähnen, wenn heute oder morgen etwas abgeholt wird."""
    if not (int_cfg.get("waste") or {}).get("enabled", True):
        return None
    try:
        from app.modules.waste.router import get_waste
        bins = (get_waste() or {}).get("bins") or []
    except Exception:
        return None
    today = [b["label"] for b in bins if b.get("days") == 0]
    tomorrow = [b["label"] for b in bins if b.get("days") == 1]
    parts = []
    if today:
        parts.append(f"Heute wird {' und '.join(today)} abgeholt.")
    if tomorrow:
        parts.append(f"Morgen kommt {' und '.join(tomorrow)}, also heute Abend rausstellen.")
    return " ".join(parts) or None


def _module_reminders(now: datetime, tz: Any, person_name: str | None = None) -> str | None:
    end_of_day = now.replace(hour=23, minute=59, second=59).astimezone(timezone.utc)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT text, fire_at FROM reminders WHERE dismissed=0 AND fire_at <= ? AND light_command IS NULL "
            "AND (? IS NULL OR person_name IS NULL OR person_name = '' OR person_name = ? COLLATE NOCASE) ORDER BY fire_at ASC",
            (end_of_day.isoformat(), person_name, person_name),
        ).fetchall()
    if not rows:
        return None
    count = len(rows)
    if count == 1:
        return f"Du hast eine Erinnerung: {_bare(rows[0]['text'])}."
    return f"Du hast {count} Erinnerungen: {', '.join(_bare(r['text']) for r in rows[:3])}."


def _bare(text: Any) -> str:
    return str(text or "").strip().rstrip(".")


def _module_weather(int_cfg: dict) -> str | None:
    try:
        # Eingestellten Anbieter nutzen (Open-Meteo/yr.no/OWM); Werte liegen unter "current"
        from app.modules.weather.router import get_weather_display
        data = get_weather_display()
        if not isinstance(data, dict) or data.get("error") or data.get("enabled") is False or data.get("stale"):
            return None   # alter Stand wäre kein "aktuelles" Wetter
        cur = data.get("current") or {}
        temp = cur.get("temperature")
        desc = cur.get("description") or ""
        today = data.get("today") or {}
        hi = today.get("temp_max")
        if temp is not None:
            return f"Das Wetter: {desc}, {round(temp)} Grad" + (f", höchstens {round(hi)} Grad." if hi is not None else ".") + _storm(int_cfg, 0)
        return f"Das Wetter: {desc}." if desc else None
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="summary", message=f"Wetter-Abruf für Zusammenfassung fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None


def _module_pv(int_cfg: dict, ha: Any) -> str | None:
    sensors = (int_cfg.get("pv") or {}).get("sensors") or {}
    if not (int_cfg.get("pv") or {}).get("enabled"):
        return None
    power_id = sensors.get("power")
    daily_id = sensors.get("daily")
    if not power_id:
        return None
    try:
        power_state = ha.get_state(power_id)
        power = float((power_state or {}).get("state", "0") or 0)
        unit = ((power_state or {}).get("attributes") or {}).get("unit_of_measurement", "W")
        text = f"Die PV-Anlage liefert aktuell {round(power)} {unit}."
        if daily_id:
            daily_state = ha.get_state(daily_id)
            daily = float((daily_state or {}).get("state", "0") or 0)
            daily_unit = ((daily_state or {}).get("attributes") or {}).get("unit_of_measurement", "kWh")
            text += f" Heute wurden {daily} {daily_unit} erzeugt."
        return text
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="summary", message=f"PV-Abruf für Zusammenfassung fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None


def _module_vehicles(mod: dict, int_cfg: dict) -> str | None:
    from app.modules.vehicles.service import VehicleService
    svc = VehicleService()
    data = svc.list_vehicles(int_cfg)
    vehicles = data.get("vehicles") or []
    selected_ids = [str(v) for v in (mod.get("vehicle_ids") or [])]
    if selected_ids:
        vehicles = [v for v in vehicles if v.get("id") in selected_ids]
    if not vehicles:
        return None
    parts = []
    for v in vehicles:
        label = v.get("label") or v.get("id")
        # E-Auto: Akku + Reichweite
        battery = v.get("battery")
        if battery:
            pct = battery.get("state")
            rng = v.get("range")
            rng_text = f", Reichweite {rng['state']} {rng.get('unit','km')}" if rng else ""
            parts.append(f"{label}: {pct}%{rng_text}.")
            continue
        # Verbrenner: Tank + Reichweite
        fuel = v.get("fuel_level")
        if fuel:
            pct = fuel.get("state")
            unit = fuel.get("unit") or "%"
            rng = v.get("range")
            rng_text = f", Reichweite {rng['state']} {rng.get('unit','km')}" if rng else ""
            parts.append(f"{label}: {pct} {unit} Tank{rng_text}.")
    return " ".join(parts) if parts else None


# Vollständige Übersetzungstabelle für Roboter-States
_ROBOT_STATE_DE: dict[str, str] = {
    # Saugroboter (iRobot, Roborock, Ecovacs, Dreame, Viomi …)
    "docked":              "steht in der Basis",
    "charging":            "lädt",
    "cleaning":            "saugt gerade",
    "returning":           "fährt zur Basis",
    "returning_to_dock":   "fährt zur Basis",
    "idle":                "ist bereit",
    "paused":              "ist pausiert",
    "error":               "hat einen Fehler",
    "unavailable":         "nicht erreichbar",
    "unknown":             "Status unbekannt",
    "manual":              "manuelle Steuerung",
    "mapping":             "erstellt Karte",
    "spot":                "reinigt einen Bereich",
    "auto":                "saugt automatisch",
    "edge":                "reinigt Kanten",
    "moving":              "ist unterwegs",
    # Dreame / Roborock erweitert
    "washing":             "reinigt das Wischpad",
    "drying":              "trocknet das Wischpad",
    "self_cleaning":       "reinigt sich selbst",
    "self_drying":         "trocknet das Wischpad",
    "charging_completed":  "ist voll geladen",
    "charge":              "lädt",
    "sleep":               "schläft",
    "standby":             "wartet",
    "full_charge":         "ist voll geladen",
    "sweeping":            "saugt gerade",
    "sweeping_and_mopping":"saugt und wischt",
    "mopping":             "wischt gerade",
    "cruising":            "patrouilliert",
    # Mähroboter (Husqvarna Automower, Worx Landroid …)
    "mowing":              "mäht gerade",
    "going_home":          "fährt zur Basis",
    "parked":              "parkt",
    "stopped":             "ist gestoppt",
    "cutting":             "mäht gerade",
    "leaving":             "verlässt Basis",
    "searching_zone":      "sucht Mähzone",
    "zone_out":            "mäht außerhalb Zone",
    "week_timer":          "Wochenplan aktiv",
    "completed":           "ist fertig",
    "not_applicable":      "nicht verfügbar",
    "connection_issue":    "Verbindungsproblem",
}


def _translate_robot_state(state: str, custom_mappings: dict | None = None) -> str:
    s = state.strip().lower()
    # 1. Custom-Mapping aus HA-Konfiguration (höchste Priorität)
    if custom_mappings:
        for k, v in custom_mappings.items():
            if k.lower() == s:
                return v
    # 2. Eingebaute Tabelle
    if s in _ROBOT_STATE_DE:
        return _ROBOT_STATE_DE[s]
    # 3. Rohtext als Fallback (lesbarer machen)
    return state.replace("_", " ")


def _module_robots(int_cfg: dict, ha: Any) -> str | None:
    from app.services.robot_service import RobotService
    try:
        svc = RobotService()
        robots = svc.list_robots()
        if not robots:
            return None
        # Custom state_mappings aus Konfiguration laden
        robots_cfg = int_cfg.get("robots") or {}
        state_mappings = robots_cfg.get("state_mappings") or {}

        parts = []
        for r in robots[:5]:
            name = r.get("name") or r.get("entity_id", "Roboter")
            state = r.get("state") or ""
            if state.lower() in ("unavailable", "unknown", ""):
                continue
            label = _translate_robot_state(state, state_mappings)
            parts.append(f"{name} {label}.")
        return " ".join(parts) if parts else None
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="summary", message=f"Roboter-Abruf für Zusammenfassung fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None


def _module_notifications() -> str | None:
    with get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM notifications WHERE read=0").fetchone()["n"]
    if count == 0:
        return None
    return f"Du hast {count} ungelesene {'Benachrichtigung' if count == 1 else 'Benachrichtigungen'}."
