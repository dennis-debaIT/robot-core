"""Geräte, die lange weg sind: Saugroboter, Mähroboter und die Kameras, die in Erika eingerichtet sind.

* Eine Meldung nach ``device_minutes`` (Standard eine Stunde), eine Entwarnung. Kurze Aussetzer bleiben still.
* Fallen mehrere zusammen aus (WLAN, Cloud des Herstellers), kommt eine gemeinsame Meldung.
* Nur was Erika schon einmal erreichbar gesehen hat: Ein abgebautes Gerät ist kein Ausfall.
* Mähroboter zählen von November bis Februar nicht, da stehen sie ausgeschaltet im Schuppen. Ebenso im eingestellten Winterschlaf (``robots/winter.py``).
* Roboter melden sich nicht nachts, Kameras schon.
* Autos, Drucker, Lampen und Steckdosen fehlen mit Absicht, die schalten sich ab oder werden ausgesteckt. Wer das
  trotzdem wissen will, sagt „Sag Bescheid, wenn … offline geht“ (``watches/online.py``)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from app.database.db import get_connection, read_state, write_state

STATE_KEY = "device_outages"
TOGETHER_S = 10 * 60
NIGHT = (22, 7)
WINTER = (11, 12, 1, 2)


def monitored(config: dict[str, Any]) -> list[dict[str, str]]:
    from app.services import equipment
    out = []
    for domain in ("vacuum", "lawn_mower"):
        try:
            out += [{"id": r["entity_id"], "name": str(r.get("name") or r["entity_id"]), "kind": domain, **({"winter": "1"} if r.get("winter") else {})}
                    for r in equipment.robots(config, domain)]
        except Exception:  # noqa: BLE001
            continue
    cams = (config.get("cameras") or {}).get("camera_configs") or {}
    for eid in equipment.camera_entities(config):
        name = str((cams.get(eid) or {}).get("name") or "").strip() or eid.split(".", 1)[-1].replace("_", " ").title()
        out.append({"id": eid, "name": name if "kamera" in name.lower() else f"Kamera {name}", "kind": "camera"})
    return out


def _when(iso: str, now: datetime) -> str:
    at, here = datetime.fromisoformat(iso).astimezone(), now.astimezone()
    days = (here.date() - at.date()).days
    return f"{at:%H:%M} Uhr" if not days else f"gestern {at:%H:%M} Uhr" if days == 1 else f"{at:%d.%m.} {at:%H:%M} Uhr"


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " und " + names[-1]


def _asked_for(entity_id: str, kind: str, since: str) -> bool:
    """Hat jemand selbst um genau diese Meldung gebeten? Dann kommt sie von dort."""
    from app.modules.watches import service as ws
    try:
        return any(w["kind"] == kind and w["entity_id"] == entity_id for w in ws.recent_device_tasks(since))
    except Exception:  # noqa: BLE001
        return False


def check(config: dict[str, Any], send: Callable[[str, str], int] | None = None, now: datetime | None = None,
          states: list[dict[str, Any]] | None = None) -> list[str]:
    """Ein Durchlauf → gesendete Titel."""
    section = config.get("outage_alerts") or {}
    if not section.get("devices", True):
        return []
    from app.modules.watches.online import STEADY_S

    from .service import _fmt_minutes, _push
    send = send or _push
    now = now or datetime.now(timezone.utc)
    if states is None:
        from app.services.homeassistant_service import HomeAssistantService
        states = HomeAssistantService().get_states()
    if not states:
        return []                           # Home Assistant selbst ist weg, über die Geräte sagt das nichts
    by_id = {str(s.get("entity_id")): s for s in states}
    limit = int(section.get("device_minutes", 60)) * 60
    with get_connection() as conn:
        saved = read_state(conn, STATE_KEY, {})
    saved = saved if isinstance(saved, dict) else {}
    known, gone = set(saved.get("known") or []), dict(saved.get("gone") or {})
    before = (sorted(known), {k: dict(v) for k, v in gone.items()})
    hour = now.astimezone().hour
    night = hour >= NIGHT[0] or hour < NIGHT[1]
    devices = {d["id"]: d for d in monitored(config)}
    gone = {k: v for k, v in gone.items() if k in devices}

    due, back = [], []
    for eid, d in devices.items():
        raw = by_id.get(eid)
        if raw is None:
            continue                        # lädt noch oder umbenannt
        quiet = night and d["kind"] != "camera"
        st = gone.get(eid)
        if str(raw.get("state") or "").lower() != "unavailable":
            known.add(eid)
            if st:
                up = datetime.fromisoformat(st.setdefault("up", now.isoformat()))
                if (now - up).total_seconds() >= STEADY_S and not (st.get("alerted") and quiet):
                    back.append((d, gone.pop(eid)))
            continue
        if eid not in known:
            continue
        if not st:
            since = now
            try:
                since = min(now, datetime.fromisoformat(str(raw.get("last_changed")).replace("Z", "+00:00")))
            except (TypeError, ValueError):
                pass
            st = gone[eid] = {"since": since.isoformat()}
        st.pop("up", None)
        if not st.get("alerted") and not quiet and not d.get("winter") and not (d["kind"] == "lawn_mower" and now.astimezone().month in WINTER):
            age = (now - datetime.fromisoformat(st["since"])).total_seconds()
            if age >= limit - TOGETHER_S:
                due.append((age, d, st))

    out: list[str] = []

    def push(title: str, body: str) -> bool:
        try:
            ok = send(title, body) > 0
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            out.append(title)
        return ok

    if any(age >= limit for age, _d, _s in due):
        tell = []
        for _age, d, st in due:
            if _asked_for(d["id"], "device_offline", st["since"]):
                st["alerted"] = True
            else:
                tell.append((d, st))
        if tell:
            first = min(st["since"] for _d, st in tell)
            names = _names([d["name"] for d, _s in tell])
            span = _fmt_minutes((now - datetime.fromisoformat(first)).total_seconds())
            why = ("Fallen mehrere zusammen aus, liegt es oft am WLAN oder am Dienst des Herstellers." if len(tell) > 1 else
                   "Vielleicht fehlt das WLAN oder der Strom, oder der Dienst des Herstellers ist gestört.")
            if push(f"⚠️ {names} nicht erreichbar", f"Seit {_when(first, now)} ({span}) keine Verbindung. {why}"):
                for _d, st in tell:
                    st["alerted"] = True

    back = [(d, st) for d, st in back if st.get("alerted") and section.get("notify_recovery", True)
            and not _asked_for(d["id"], "device_online", st["since"])]
    if back:
        first = min(st["since"] for _d, st in back)
        up = max(datetime.fromisoformat(st["up"]) for _d, st in back)
        push(f"✅ {_names([d['name'] for d, _s in back])} wieder erreichbar",
             f"Ausfall von {_when(first, now)}, Dauer etwa {_fmt_minutes((up - datetime.fromisoformat(first)).total_seconds())}.")

    if (sorted(known), gone) != before:
        with get_connection() as conn:
            write_state(conn, STATE_KEY, {"known": sorted(known), "gone": gone})
    if out:
        from app.audit.service import AuditService
        AuditService().log_info(source="outage_alerts", message="Push gesendet: " + "; ".join(out))
    return out


def spoken(config: dict[str, Any]) -> str:
    """„Sag Bescheid, wenn ein Gerät ausfällt“ → was Erika davon schon tut."""
    kinds = {d["kind"] for d in monitored(config)}
    words = [w for k, w in (("vacuum", "ein Saugroboter"), ("lawn_mower", "ein Mähroboter"), ("camera", "eine Kamera")) if k in kinds]
    if not words:
        return "Sag mir bitte, welches Gerät ich im Blick behalten soll, zum Beispiel: Sag Bescheid, wenn der Fernseher offline geht."
    section = config.get("outage_alerts") or {}
    who = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " oder " + words[-1]
    if not section.get("devices", True):
        return f"Diese Meldung ist ausgeschaltet. In den Einstellungen unter Ausfälle von Geräten kannst du sie einschalten, dann melde ich mich, wenn {who} länger weg ist."
    from app.modules.watches.online import span
    return f"Das mache ich schon: Ist {who} länger als {span(int(section.get('device_minutes', 60)))} nicht erreichbar, bekommst du eine Nachricht. Für andere Geräte sag mir einfach, welches."
