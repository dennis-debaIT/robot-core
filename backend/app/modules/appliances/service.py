"""Erkennt, wann Haushaltsgeräte (Waschmaschine, Trockner, Spülmaschine …)
fertig sind, und lässt Erika das ansagen.

Zwei Wege je Gerät:
- Leistung (``power_entity``, z.B. smarte Steckdose): läuft, sobald die
  Leistung über ``start_watts`` steigt; fertig, wenn sie ``stop_minutes``
  lang unter ``stop_watts`` bleibt. Kurze Pausen im Programm (Einweichen,
  Schleuder-Pause) beenden den Lauf deshalb nicht. Läufe kürzer als
  ``min_run_minutes`` werden ignoriert (z.B. nur kurz Tür auf/Display an).
- Status (``status_entity``, z.B. Home Connect ``Finished``): fertig, wenn der
  Zustand in einen der ``done_states`` wechselt.

Der Zustand je Gerät liegt in ``system_state`` (``appliance_state:<id>``) und
übersteht damit Neustarts mitten im Waschgang.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

_STATE_PREFIX = "appliance_state:"
DEFAULT_DONE_STATES = ["finished", "end", "done", "fertig", "completed", "programmende", "ready_to_unload"]
_UNAVAILABLE = {"unavailable", "unknown", "none", ""}


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower().replace("ä", "ae").replace("ö", "oe")
               .replace("ü", "ue").replace("ß", "ss")).strip("_")
    return s or "geraet"


def _num(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", False))
    devices, seen = [], set()
    for d in section.get("devices") or []:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or "").strip()[:60]
        power = str(d.get("power_entity") or "").strip()
        status = str(d.get("status_entity") or "").strip()
        if not name or not (power or status):
            continue
        dev_id = _slug(str(d.get("id") or name))
        base, n = dev_id, 2
        while dev_id in seen:
            dev_id, n = f"{base}_{n}", n + 1
        seen.add(dev_id)
        done = d.get("done_states")
        if isinstance(done, str):
            done = [x for x in re.split(r"[,;]", done)]
        done = [str(x).strip().lower() for x in (done or DEFAULT_DONE_STATES) if str(x).strip()]
        start = _num(d.get("start_watts"), 10, 1, 5000)
        stop = _num(d.get("stop_watts"), 5, 0, 5000)
        devices.append({
            "id": dev_id,
            "name": name,
            "enabled": bool(d.get("enabled", True)),
            "power_entity": power,
            "status_entity": status,
            "done_states": done,
            "start_watts": start,
            "stop_watts": min(stop, start),
            "stop_minutes": _num(d.get("stop_minutes"), 5, 1, 120),
            "min_run_minutes": _num(d.get("min_run_minutes"), 10, 0, 600),
        })
    section["devices"] = devices[:20]
    return section


def fmt_duration(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} Std {m} Min"
    if h:
        return f"{h} Std"
    return f"{m} Min"


def _watts(state: dict[str, Any] | None) -> float | None:
    if not state:
        return None
    raw = str(state.get("state") or "").strip().lower()
    if raw in _UNAVAILABLE:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    unit = str((state.get("attributes") or {}).get("unit_of_measurement") or "").strip()
    return value * 1000 if unit == "kW" else value


def _load(dev_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        st = read_state(conn, _STATE_PREFIX + dev_id, None)
    return st if isinstance(st, dict) else {"phase": "idle"}


def _save(dev_id: str, st: dict[str, Any]) -> None:
    with get_connection() as conn:
        write_state(conn, _STATE_PREFIX + dev_id, st)


def step(dev: dict[str, Any], st: dict[str, Any], watts: float | None, status: str | None,
         now: datetime) -> tuple[dict[str, Any], float | None]:
    """Reine Zustandsmaschine (ohne HA/DB, gut testbar).
    Gibt (neuer Zustand, Laufzeit in Sekunden falls gerade fertig) zurück."""
    st = dict(st or {"phase": "idle"})
    iso = now.isoformat(timespec="seconds")
    finished: float | None = None

    if dev.get("status_entity") and status is not None:
        s = status.strip().lower()
        if s not in _UNAVAILABLE:
            last = st.get("last_status")
            is_done = s in dev["done_states"]
            if not is_done and s not in ("off", "inactive", "ready", "standby", "idle") and not st.get("status_since"):
                st["status_since"] = iso
            if is_done and last is not None and last not in dev["done_states"]:
                since = st.get("status_since")
                finished = (now - datetime.fromisoformat(since)).total_seconds() if since else 0.0
                st["status_since"] = None
            if not is_done and s in ("off", "inactive", "ready", "standby", "idle"):
                st["status_since"] = None
            st["last_status"] = s
        if not dev.get("power_entity"):
            return st, finished

    if not dev.get("power_entity") or watts is None:
        return st, finished
    st["last_watts"] = round(watts, 1)
    phase = st.get("phase", "idle")
    if phase == "idle":
        if watts >= dev["start_watts"]:
            st.update(phase="running", since=iso, low_since=None)
    elif phase in ("running", "ending"):
        if watts >= dev["stop_watts"] and watts > 0.5:
            low_raw = st.get("low_since") if phase == "ending" else None
            low_since = datetime.fromisoformat(low_raw) if low_raw else None
            if low_since and (now - low_since).total_seconds() >= dev["stop_minutes"] * 60:
                # Pause war lang genug (Prüflauf verpasst) → alter Lauf ist fertig, neuer beginnt
                run = (low_since - datetime.fromisoformat(st["since"])).total_seconds()
                if run >= dev["min_run_minutes"] * 60 and finished is None:
                    finished = run
                if watts >= dev["start_watts"]:
                    st.update(phase="running", since=iso, low_since=None)
                else:
                    st.update(phase="idle", since=None, low_since=None)
            else:
                st.update(phase="running", low_since=None)
        else:
            if phase == "running":
                st.update(phase="ending", low_since=iso)
            low_since = datetime.fromisoformat(st["low_since"])
            if (now - low_since).total_seconds() >= dev["stop_minutes"] * 60:
                run = (low_since - datetime.fromisoformat(st["since"])).total_seconds()
                st.update(phase="idle", since=None, low_since=None)
                if run >= dev["min_run_minutes"] * 60 and finished is None:
                    finished = run
    return st, finished


def announce(dev: dict[str, Any], seconds: float | None, extra: str = "") -> str:
    from app.services import narration
    from app.services.notification_service import NotificationService

    dur = fmt_duration(seconds) if seconds and seconds >= 60 else ""
    prompt = (
        f"Haushaltsgerät: {dev['name']} ist gerade fertig geworden"
        + (f", Laufzeit {dur}" if dur else "")
        + ". Formuliere eine kurze Ansage für die Familie, dass man es jetzt ausräumen bzw. "
          "die Wäsche aufhängen kann, je nachdem was zum Gerät passt (max. 1 Satz, kein Markdown, "
          "keine Anführungszeichen, auf Deutsch). Gerätename exakt übernehmen."
    )
    system = (
        "Du bist Erika, ein Haushaltsassistent mit freundlichem, leicht trocken-humorvollem Ton. "
        "Erfinde keine Fakten, Programme oder Zahlen, die nicht genannt wurden. "
        "Antworte ausschließlich auf Deutsch, kurz und natürlich."
    )
    key = f"appliance:{dev['id']}"
    from app.services import fixed_lines
    text = narration.generate(system, prompt, avoid=narration.recent(key)) or fixed_lines.say("appliance", str(dev["id"]), name=dev["name"], dur=f" (Laufzeit {dur})" if dur else "")
    narration.record(key, text)
    if extra:                           # Zahlen formuliert kein Sprachmodell
        text = f"{text.rstrip()} {extra}"
    NotificationService().create_manual_notification(
        text, entity_id=dev.get("power_entity") or dev.get("status_entity"), title=f"✅ {dev['name']}")
    return text


def _cost(config: dict[str, Any], ha: Any, dev: dict[str, Any], since: Any, seconds: float) -> str:
    """Was der Lauf gekostet hat, wenn die Steckdose mitgemessen hat (Erika Plus)."""
    if not dev.get("power_entity") or not since:
        return ""
    try:
        from app.modules.plugs import runs
        start = datetime.fromisoformat(str(since))
        return runs.finished(config, ha, dev["power_entity"], start, start + timedelta(seconds=seconds))
    except Exception as exc:  # noqa: BLE001 — die Ansage kommt auch ohne Kosten
        from app.audit.service import AuditService
        AuditService().log_warn(source="appliances", message=f"Kosten nicht berechnet: {type(exc).__name__}: {exc}")
        return ""


def check(config: dict[str, Any], ha: Any = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """Ein Prüflauf über alle Geräte. Gibt die angesagten Geräte zurück."""
    section = config.get("appliances") or {}
    if not section.get("enabled"):
        return []
    if ha is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
    now = now or datetime.now(timezone.utc)
    done = []
    for dev in section.get("devices") or []:
        if not dev.get("enabled", True):
            continue
        watts = _watts(ha.get_state(dev["power_entity"])) if dev.get("power_entity") else None
        status = None
        if dev.get("status_entity"):
            s = ha.get_state(dev["status_entity"])
            status = str(s.get("state")) if s else None
        before = _load(dev["id"])
        st, finished = step(dev, before, watts, status, now)
        _save(dev["id"], st)
        if finished is not None:
            extra = _cost(config, ha, dev, before.get("since"), finished)
            text = announce(dev, finished, *([extra] if extra else []))
            from app.audit.service import AuditService
            AuditService().log_info(source="appliances",
                                    message=f"{dev['name']} fertig (Laufzeit {fmt_duration(finished)}): {text[:120]}")
            done.append({"id": dev["id"], "seconds": finished, "message": text})
            try:
                from app.modules.watches.service import appliance_finished
                appliance_finished(dev["id"], dev["name"])
            except Exception:  # noqa: BLE001
                pass
    return done


def live_status(config: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for dev in (config.get("appliances") or {}).get("devices") or []:
        st = _load(dev["id"])
        out.append({"id": dev["id"], "name": dev["name"], "phase": st.get("phase", "idle"),
                    "since": st.get("since") or st.get("status_since"), "last_watts": st.get("last_watts"),
                    "last_status": st.get("last_status")})
    return out
