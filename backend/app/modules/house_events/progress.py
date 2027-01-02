"""Fortschritt auf dem Sperrbildschirm: Roboter, Timer und ladendes Auto als stille Meldung mit Balken (App ab 1.23.0).

Erika schickt nur Daten, die App baut daraus EINE Meldung je Vorgang und zählt die Restzeit selbst herunter. Gesendet wird
deshalb nur, wenn sich etwas ändert: Beginn, Ende, anderer Text, verschobenes Ende oder ein Stück mehr Balken.
Ältere Apps übergehen die Nachricht, sie trägt keinen ``title``.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable

from app.database.db import get_connection, read_state, write_state

STATE_KEY = "live_progress"
MIN_TIMER_S = 60            # kürzer lohnt keinen Balken
STEP = 5                    # Prozentpunkte
SHIFT_S = 120               # so weit muss sich das Ende verschieben
HEARTBEAT_S = 3600          # die App räumt nach drei Stunden ohne Nachricht auf
STALE_CAR_S = 4 * 3600      # so alt darf der Ladestand sein, sonst hängt die Auto-Anbindung
_RESTING = {"docked", "idle", "unavailable", "unknown", "off", "sleeping", "", "none"}
Send = Callable[[dict[str, str], bool], Any]


def _ts(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _hm(ts: float) -> str:
    from .service import _tz
    return datetime.fromtimestamp(ts, _tz()).strftime("%H:%M")


def _num(raw: dict[str, Any] | None) -> float | None:
    try:
        return float((raw or {}).get("state"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def timers(now: float) -> list[dict[str, Any]]:
    from app.api.routers.timer import _get_timers
    with get_connection() as conn:
        rows = _get_timers(conn)
    out = []
    for t in rows:
        start, secs = float(t["started_at"]), float(t["duration_seconds"])
        if secs < MIN_TIMER_S:
            continue
        end = start + secs
        label = str(t.get("label") or "Timer")
        item = {"id": f"timer:{t['id']}", "run": str(int(start)), "area": "timers", "head": label}
        if end <= now:
            # erst quittiert verschwindet er aus der Liste; die App soll es vorher schon sagen
            out.append({**item, "text": "Abgelaufen", "pct": 100, "until": None, "done": True})
        else:
            out.append({**item, "text": f"Klingelt um {_hm(end)} Uhr", "pct": int((now - start) / secs * 100), "until": end})
    return out


def robots(config: dict[str, Any], by_id: dict[str, Any], shown: set[str], now: float) -> list[dict[str, Any]]:
    from app.modules.outage_alerts.devices import monitored
    from app.modules.robots.eta import EtaService
    ids = [d["id"] for d in monitored(config) if str(d["id"]).startswith("vacuum.") and not d.get("winter")]
    # Mitten im Auftrag steht er auch mal an der Station (waschen, nachladen), deshalb die laufenden immer mit ansehen
    busy = [i for i in ids if str((by_id.get(i) or {}).get("state") or "").lower() not in _RESTING or f"robot:{i}" in shown]
    if not busy:
        return []
    from app.services import robot_status
    from app.services.robot_service import RobotService
    svc, service = RobotService(), EtaService()
    out = []
    for r in svc.list_robots_with_config(config):
        eid = str(r.get("entity_id") or "")
        if eid not in busy:
            continue
        state = str((by_id.get(eid) or {}).get("state") or "").lower()
        eta = service.eta(eid)
        if not eta.get("available") and eta.get("reason") in ("not_running", None):
            continue
        if not eta.get("available") and state not in ("cleaning", "paused"):
            continue
        st = robot_status.short(svc, r)
        if st["status_kind"] in ("error", "offline"):
            continue                                   # dafür gibt es eigene Meldungen
        text, until, pct = st["status_text"], None, None
        room = next((str(x.get("room")) for x in eta.get("rooms") or [] if isinstance(x, dict) and x.get("status") == "current"), "")
        if room:
            text += f" · {room}"
        end, start = _ts(eta.get("finish_at")), _ts(eta.get("started_at"))
        if eta.get("available") and end and not eta.get("overdue"):
            # Räume ohne Erfahrungswert fehlen in der Rechnung, dann dauert es länger
            text += f" · {'frühestens' if eta.get('partial') else 'fertig gegen'} {_hm(end)} Uhr"
            until = end
            if start and end > start:
                pct = max(0, min(99, round((now - start) / (end - start) * 100)))
        out.append({"id": f"robot:{eid}", "run": "", "area": "robots",
                    "head": str(r.get("name") or "Roboter"), "text": text, "pct": pct, "until": until})
    return out


def cars(config: dict[str, Any], by_id: dict[str, Any], now: float) -> list[dict[str, Any]]:
    from app.modules.vehicles.service import VehicleService
    section = config.get("vehicles") or {}
    if not section.get("enabled"):
        return []
    out = []
    for v in section.get("items") or []:
        if not isinstance(v, dict) or not v.get("enabled", True):
            continue
        charging = by_id.get(str(v.get("charging_entity") or ""))
        if not charging or not VehicleService._is_charging_state(str(charging.get("state") or "")):
            continue
        battery, rest = by_id.get(str(v.get("battery_entity") or "")), by_id.get(str(v.get("remaining_charge_time_entity") or ""))
        pct = _num(battery)
        seen = max((t for t in (_ts((x or {}).get("last_updated")) for x in (battery, charging)) if t), default=now)
        if now - seen > STALE_CAR_S or (pct is not None and pct >= 100):
            continue
        text, until, minutes = "Lädt", None, _num(rest)
        if pct is not None:
            text += f" · {pct:.0f} %"
        if minutes and minutes > 0:
            factor = {"h": 3600, "s": 1}.get(str(((rest or {}).get("attributes") or {}).get("unit_of_measurement") or "min"), 60)
            end = (_ts((rest or {}).get("last_updated")) or now) + minutes * factor     # der Wert gilt ab seiner Meldung
            if end > now + 60:
                text += f" · fertig gegen {_hm(end)} Uhr"
                until = end
        out.append({"id": f"car:{v.get('id')}", "run": "", "area": "vehicles", "head": str(v.get("label") or "Auto"), "text": text,
                    "pct": None if pct is None else int(pct), "until": until})
    return out


def _plain(text: str) -> str:
    """Ohne Uhrzeit und Prozent: Die ändern sich laufend, das allein ist keine neue Nachricht wert."""
    return " · ".join(p for p in text.split(" · ") if not p.endswith((" Uhr", " %")))


def _changed(old: dict[str, Any], new: dict[str, Any], now: float) -> bool:
    if old.get("run") != new["run"] or _plain(old.get("text") or "") != _plain(new["text"]) or bool(old.get("done")) != bool(new.get("done")):
        return True
    if (old.get("until") is None) != (new["until"] is None) or abs((old.get("until") or 0) - (new["until"] or 0)) >= SHIFT_S:
        return True
    return abs((old.get("pct") or 0) - (new["pct"] or 0)) >= STEP or (now - float(old.get("sent") or 0) >= HEARTBEAT_S and not new.get("done"))


def _message(item: dict[str, Any], now: float, end: bool = False) -> dict[str, str]:
    out = {"kind": "progress", "id": item["id"], "run": str(item["run"]), "at": str(int(now * 1000))}
    if end:
        return {**out, "end": "1"}
    out.update(head=item["head"], text=item["text"], area=item["area"])
    if item.get("pct") is not None:
        out["pct"] = str(item["pct"])
    if item.get("until"):
        out["until"] = str(int(item["until"]))
    if item.get("done"):
        out["done"] = "1"
    return out


def check(config: dict[str, Any], now: float | None = None, send: Send | None = None, states: list[dict[str, Any]] | None = None) -> list[str]:
    """Ein Durchlauf → Kennungen, zu denen etwas gesendet wurde."""
    section = config.get("house_events") or {}
    on = bool(section.get("enabled", True) and section.get("progress", True))
    with get_connection() as conn:
        old = read_state(conn, STATE_KEY, {})
    old = old if isinstance(old, dict) else {}
    if not on and not old:
        return []
    if send is None:
        from app.services.push_service import send_progress
        send = send_progress
    now = time.time() if now is None else now
    if states is None and on:
        from app.services.homeassistant_service import HomeAssistantService
        states = HomeAssistantService().get_states()
    by_id = {str(s.get("entity_id")): s for s in states or []}
    items: dict[str, dict[str, Any]] = {}
    keep: set[str] = set()                                     # Quelle gerade nicht lesbar: stehen lassen statt beenden
    sources = (("timer:", lambda: timers(now)), ("robot:", lambda: robots(config, by_id, set(old), now)), ("car:", lambda: cars(config, by_id, now)))
    for prefix, read in sources if on else ():
        if prefix != "timer:" and not by_id:
            keep.add(prefix)
            continue
        try:
            items.update({i["id"]: i for i in read()})
        except Exception as exc:  # noqa: BLE001 — eine Quelle darf die anderen nicht aufhalten
            keep.add(prefix)
            from app.audit.service import AuditService
            AuditService().log_warn(source="progress", message=f"{prefix} {type(exc).__name__}: {exc}")
    new, sent = {}, []
    for key, item in items.items():
        was = old.get(key)
        item["run"] = item["run"] or (was or {}).get("run") or str(int(now))      # derselbe Vorgang, bis er endet
        if was is None and item.get("done"):
            continue                                           # war nie zu sehen
        if was is None or _changed(was, item, now):
            # Nur was man merkt, darf das Handy wecken; ein Stück Balken wartet, bis es ohnehin wach ist
            urgent = was is None or item["run"] != was.get("run") or bool(item.get("done")) or abs((was.get("until") or 0) - (item["until"] or 0)) >= SHIFT_S
            send(_message(item, now), urgent)
            sent.append(key)
            new[key] = {**item, "sent": now}
        else:
            new[key] = was
    for key, was in old.items():
        if key in new:
            continue
        if any(key.startswith(p) for p in keep):
            new[key] = was
            continue
        send(_message(was, now, end=True), True)
        sent.append(key)
    if new != old:
        with get_connection() as conn:
            write_state(conn, STATE_KEY, new)
    return sent
