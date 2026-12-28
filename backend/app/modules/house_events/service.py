"""Ereignis-Meldungen — ein Durchlauf pro Minute (testbar ohne Loop).

Zustand liegt in system_state (``house_events_state``), damit nach einem
Neustart weder doppelt gemeldet noch ein laufender Zustand vergessen wird.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.database.db import get_connection, read_state, write_state

_STATE_KEY = "house_events_state"
_LIVE = {"IN_PLAY", "PAUSED", "LIVE"}
_BAD = {"unavailable", "unknown", "none", ""}

Send = Callable[[str, str, str], Any]   # (titel, text, kanal)


def _tz():
    try:
        return ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
    except ZoneInfoNotFoundError:
        return timezone.utc


def _default_send(title: str, body: str, channel: str) -> Any:
    from app.services.notification_service import NotificationService
    from app.services.push_target import AREAS
    return NotificationService().create_manual_notification(body, entity_id=channel if channel in AREAS else None, title=title, quiet=True, channel=channel)


def _minutes(hm: str) -> int:
    h, m = (int(x) for x in hm.split(":"))
    return h * 60 + m


def _num(value: Any) -> float | None:
    try:
        f = float(value)
        return None if f != f else f
    except (TypeError, ValueError):
        return None


def _fmt_num(v: float, digits: int = 0) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


def check(config: dict[str, Any], now: datetime | None = None, send: Send | None = None,
          ha: Any = None) -> list[str]:
    """Prüft alle Ereignisse einmal. Gibt die Titel der gesendeten Meldungen zurück."""
    section = config.get("house_events") or {}
    if not section.get("enabled", True):
        return []
    send = send or _default_send
    now = (now or datetime.now(timezone.utc)).astimezone(_tz())
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService()
    with get_connection() as conn:
        state = read_state(conn, _STATE_KEY, {})
    state = state if isinstance(state, dict) else {}
    sent: list[str] = []

    checks = (
        ("waste_evening", _check_waste),
        ("kitchen_evening", _check_kitchen),
        ("football_goals", _check_football),
    )
    for key, fn in checks:
        if not section.get(key, True):
            continue
        try:
            for title, body, channel in fn(config, section, state, now, ha):
                try:
                    send(title, body, channel)
                    sent.append(title)
                except Exception as exc:  # noqa: BLE001
                    from app.audit.service import AuditService
                    AuditService().log_warn(source="house_events", message=f"Meldung „{title}“ nicht zugestellt: {type(exc).__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 — ein kaputtes Modul darf die anderen nicht aufhalten
            from app.audit.service import AuditService
            AuditService().log_warn(source="house_events", message=f"{key}: {type(exc).__name__}: {exc}")

    with get_connection() as conn:
        write_state(conn, _STATE_KEY, state)
    return sent


# ── Müll am Vorabend ─────────────────────────────────────────────────────────

def _check_waste(config, section, state, now, ha):
    from app.services import premium
    if not (config.get("waste") or {}).get("enabled", False) or not premium.has("waste"):
        return []
    today = now.strftime("%Y-%m-%d")
    if state.get("waste_day") == today:
        return []
    if now.hour * 60 + now.minute < _minutes(section.get("waste_time", "19:00")):
        return []
    from app.modules.waste.service import WasteService
    bins = (WasteService().get_display_data(config) or {}).get("bins") or []
    tomorrow = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    labels: list[str] = []
    for b in bins:
        label = str(b.get("label") or "").strip()
        if str(b.get("date") or "")[:10] == tomorrow and label and label not in labels:
            labels.append(label)
    state["waste_day"] = today  # heute erledigt — auch wenn morgen nichts kommt
    if not labels:
        return []
    what = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " und " + labels[-1]
    verb = "wird" if len(labels) == 1 else "werden"
    return [("🗑️ Morgen Müllabfuhr", f"Morgen {verb} {what} abgeholt — denk dran, die Tonne rauszustellen.", "waste")]


def _check_kitchen(config, section, state, now, ha):
    """Einmal am Abend, und nur wenn für das Essen morgen heute schon etwas zu tun ist."""
    if not (config.get("kitchen") or {}).get("enabled", True):
        return []
    today = now.strftime("%Y-%m-%d")
    if state.get("kitchen_day") == today or now.hour * 60 + now.minute < _minutes(section.get("kitchen_time", "18:00")):
        return []
    from app.modules.kitchen.service import prepare_for
    title, todo = prepare_for(now.date() + timedelta(days=1))
    if now.hour >= 22 or not todo:
        return []                       # nichts merken: Wer erst um acht plant, bekommt den Hinweis trotzdem noch
    state["kitchen_day"] = today
    return [(f"🍳 Morgen gibt es {title}", todo, "kitchen")]


# ── Hilfen ──────────────────────────────────────────────────────────────────

def _entity_state(ha, entity_id: str) -> str | None:
    if not entity_id:
        return None
    st = ha.get_state(entity_id) or {}
    value = str(st.get("state") or "").strip()
    return None if value.lower() in _BAD else value


# ── Tore des Lieblingsvereins ───────────────────────────────────────────────

def _team_name(team: dict) -> str:
    return str((team or {}).get("shortName") or (team or {}).get("name") or "?")


def _is_fav(team: dict, fav_id: Any, fav_name: str) -> bool:
    team = team or {}
    if fav_id and team.get("id") is not None and str(team.get("id")) == str(fav_id):
        return True
    if not fav_name:
        return False
    names = {str(team.get(k) or "").lower() for k in ("name", "shortName", "tla")}
    fav = fav_name.lower()
    return any(n and (n == fav or n in fav or fav in n) for n in names if len(n) >= 4)


def _check_football(config, section, state, now, ha):
    liga = config.get("liga") or {}
    fav_id, fav_name = liga.get("favorite_team_id"), str(liga.get("favorite_team_name") or "").strip()
    codes = [c for c in (liga.get("leagues") or []) if c]
    if not liga.get("enabled") or not codes or not (fav_id or fav_name):
        return []
    from app.services.liga_service import LigaService
    leagues = LigaService(str(liga.get("api_key") or "")).get_state(codes) or []
    fstate = state.setdefault("football", {})
    seen: set[str] = set()
    out = []
    for lg in leagues:
        for m in lg.get("matches") or []:
            home, away = m.get("homeTeam") or {}, m.get("awayTeam") or {}
            fav_home, fav_away = _is_fav(home, fav_id, fav_name), _is_fav(away, fav_id, fav_name)
            if not (fav_home or fav_away):
                continue
            key = str(m.get("id") or f"{m.get('utcDate')}|{_team_name(home)}|{_team_name(away)}")
            seen.add(key)
            status = str(m.get("status") or "")
            ft = (m.get("score") or {}).get("fullTime") or {}
            h, a = ft.get("home"), ft.get("away")
            prev = fstate.get(key)
            cur = {"status": status, "h": h, "a": a}
            if status not in _LIVE and status != "FINISHED":
                fstate[key] = cur
                continue
            if prev is None or prev.get("status") not in _LIVE:
                # Erstes Mal live gesehen (oder schon beendet beim Start) — nur merken,
                # sonst kämen nach einem Neustart alte Tore als neue Meldung.
                fstate[key] = cur
                continue
            fav = _team_name(home if fav_home else away)
            line = f"{_team_name(home)} {h if h is not None else 0}:{a if a is not None else 0} {_team_name(away)}"
            ph, pa = prev.get("h") or 0, prev.get("a") or 0
            if isinstance(h, int) and isinstance(a, int) and (h > ph or a > pa):
                fav_scored = (h > ph and fav_home) or (a > pa and fav_away)
                title = f"⚽ Tor für {fav}!" if fav_scored else f"Gegentor für {fav}"
                out.append((title, line, "notifications"))
            if status == "FINISHED":
                fs = h if fav_home else a
                os_ = a if fav_home else h
                if isinstance(fs, int) and isinstance(os_, int):
                    res = "Sieg" if fs > os_ else ("Niederlage" if fs < os_ else "Unentschieden")
                    out.append((f"Abpfiff: {res} für {fav}", line, "notifications"))
            fstate[key] = cur
    for key in [k for k in fstate if k not in seen]:
        del fstate[key]  # Spiele vergangener Spieltage vergessen
    return out


# ── Lade-Tipp (genutzt vom PV-Überschuss-Hinweis in insight_service) ───────

def ev_charge_hint(config, ha) -> str | None:
    sug = ev_charge_suggestion(config, ha)
    return sug[0] if sug else None


def ev_charge_suggestion(config, ha) -> tuple[str, list[dict[str, str]]] | None:
    """Ein E-Auto, das nicht lädt und nicht voll ist → konkreter Lade-Tipp,
    dazu ein „Laden starten“-Knopf, wenn das Profil eine Start-Taste hat."""
    from app.modules.vehicles.service import VehicleService
    if not (config.get("vehicles") or {}).get("enabled", True):
        return None
    for v in (config.get("vehicles") or {}).get("items") or []:
        if not isinstance(v, dict) or not v.get("enabled", True) or not v.get("ev_profile_enabled"):
            continue
        raw = _entity_state(ha, str(v.get("charging_entity") or ""))
        if raw is not None and VehicleService._is_charging_state(raw):
            continue  # lädt schon
        battery = _num(_entity_state(ha, str(v.get("battery_entity") or "")))
        if battery is None or battery >= 90:
            continue
        label = v.get('label') or 'Wagen'
        actions = []
        start = str(v.get("start_charging_button_entity") or "").strip()
        from app.modules.vehicles.service import find_plug_entity, is_unplugged
        plug = find_plug_entity(v)
        if plug and is_unplugged(_entity_state(ha, plug)):
            return f"Guter Moment, den {label} anzustecken und zu laden ({_fmt_num(battery)} %).", []
        if start.startswith("button."):
            actions.append({"type": "button", "label": f"{label} laden", "entity_id": start})
        return f"Guter Moment, den {label} zu laden ({_fmt_num(battery)} %).", actions
    return None
