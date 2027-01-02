"""Was läuft gerade nicht, und was kann man tun?

Jede Quelle steht für sich: Fällt eine beim Nachsehen selbst aus, fehlen nur ihre Zeilen. Was jemand kennt und nicht ändern will,
lässt sich ausblenden, bis es von selbst wieder gut ist; dieselbe Störung später erscheint dann neu."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.database.db import get_connection, read_state, write_state

STATE_KEY = "faults_hidden"
CACHE_S = 45
DEVICE_MIN, SERVICE_MIN = 10, 30            # kurze Aussetzer sind keine Störung
OLD_PICTURE = timedelta(days=3)
LOW_BATTERY = 10
WINTER = (11, 12, 1, 2)
_lock = threading.Lock()
_cache: dict[str, Any] = {"until": 0.0, "items": []}


def _row(key: str, title: str, text: str, todo: str, state: str = "warn", since: datetime | None = None, area: str = "") -> dict[str, Any]:
    return {"id": key, "title": title, "text": text, "todo": todo, "state": state, "since": since.isoformat(timespec="seconds") if since else "", "area": area}


def _at(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _when(at: datetime, now: datetime) -> str:
    from app.modules.outage_alerts.devices import _when as said
    return said(at.isoformat(), now)


def _home(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    from app.services import equipment
    if states or equipment.home_assistant() != "weg":
        return []
    return [_row("home_assistant", "Home Assistant antwortet nicht", "Licht, Roboter, Kameras und Sensoren lassen sich so lange nicht steuern.",
                 "Ist das Gerät mit Home Assistant an und im Netzwerk? Sonst dort einmal den Strom kurz trennen.", "bad")]


_TODO = {"vacuum": "Steht er an der Station, und hat sie Strom? Schalte ihn sonst einmal aus und wieder ein. Manchmal ist nur der Dienst des Herstellers gestört.",
         "lawn_mower": "Steht er an der Station, und hat sie Strom? Schalte ihn sonst einmal aus und wieder ein.",
         "camera": "Ist der Akku leer oder das WLAN dort zu schwach? Sieh in der App des Herstellers nach."}


def _devices(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    from app.modules.outage_alerts import devices
    with get_connection() as conn:
        known = set((read_state(conn, devices.STATE_KEY, {}) or {}).get("known") or [])
    by_id = {str(s.get("entity_id")): s for s in states}
    out = []
    for d in devices.monitored(cfg):
        s = by_id.get(d["id"])
        since = _at((s or {}).get("last_changed"))
        if not s or str(s.get("state")).lower() != "unavailable" or d["id"] not in known or not since or now - since < timedelta(minutes=DEVICE_MIN):
            continue
        if d.get("winter") or d["kind"] == "lawn_mower" and now.astimezone().month in WINTER:
            continue
        out.append(_row(f"offline:{d['id']}", f"{d['name']} ist nicht erreichbar", f"Keine Verbindung seit {_when(since, now)}.", _TODO[d["kind"]], "bad", since, "cameras" if d["kind"] == "camera" else "robots"))
    return out


def _robots(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    if not states:
        return []
    from app.services import robot_status
    from app.services.robot_service import RobotService
    svc, out = RobotService(), []
    for r in svc.list_robots_with_config(cfg):
        if r.get("winter") or str(r["entity_id"]).startswith("lawn_mower.") and now.astimezone().month in WINTER:
            continue                                # im Schuppen ist „Akku zu kalt“ keine Störung
        why = robot_status.cause(svc, r)
        if not why or why["care"]:
            continue
        out.append(_row(f"robot:{r['entity_id']}:{why['code']}", f"{r['name']} braucht Hilfe", why["text"].rstrip(".") + ".", why["advice"] or "Sieh kurz nach ihm und starte ihn danach neu.", "bad", None, "robots"))
    return out


_PLUG_TODO = {"off": "Steckdose wieder einschalten, zum Beispiel am Knopf daran.", "lost": "Steckt sie noch, und leuchtet sie? Sonst kurz herausziehen und wieder einstecken.",
              "silent": "Kühlt das Gerät noch? Sonst Strom und Stecker prüfen.", "running": "Ist die Tür richtig zu?"}


def _plugs(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    from app.modules.plugs import service as plugs
    if not states or not plugs.known():
        return []
    return [_row(f"plug:{r['id']}:{r['hit']['code']}", plugs.TITLE[r["hit"]["code"]].format(r["name"]).split(" ", 1)[1], r["hit"]["text"], _PLUG_TODO[r["hit"]["code"]], "bad")
            for r in plugs.rows(cfg, now, states=states) if r["hit"] and r["watch"] and r["hit"]["code"] in _PLUG_TODO]


def _pictures(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Kameras, die antworten, aber seit Tagen dasselbe Bild zeigen. Nur wo Ring eine Zeit dazu liefert."""
    if not states:
        return []
    from app.modules.cameras import events, still
    from app.modules.cameras.pictures import ring_time
    from app.services import equipment
    chosen, by_id, out = set(equipment.camera_entities(cfg)), {str(s.get("entity_id")): s for s in states}, []
    for cam in events.cameras(cfg, states):
        live, snap = by_id.get(cam["entity_id"]) or {}, by_id.get(cam["image_entity"]) or {}
        if cam["entity_id"] not in chosen or cam["image_entity"] == cam["entity_id"] or str(live.get("state")) == "unavailable":
            continue
        seen = still._seen.get(cam["image_entity"])
        stamp = seen[2] if seen else still._number((snap.get("attributes") or {}).get("timestamp"))
        clip = ring_time((live.get("attributes") or {}).get("last_video_id"))
        times = [t for t in (datetime.fromtimestamp(stamp, timezone.utc) if stamp else None, clip) if t]
        if times and now - max(times) > OLD_PICTURE:
            name = str(cam.get("name") or "Kamera")
            out.append(_row(f"picture:{cam['entity_id']}", f"{name if 'kamera' in name.lower() else f'Kamera {name}'} zeigt ein altes Bild", f"Das letzte neue Bild ist vom {max(times).astimezone():%d.%m.%Y}.",
                            "Ist in der App des Herstellers die Bewegungserkennung an? Ohne sie machen manche Kameras keine neuen Bilder.", "warn", max(times), "cameras"))
    return out


_NO_BATTERY = re.compile(r"solar|speicher|photovolt|wallbox|\bauto\b|handy|iphone|ipad|tablet|watch|galaxy|pixel|notebook|laptop|macbook", re.I)
_BATTERY_WORD = re.compile(r"[\s_\-:]*\b(?:batterie\w*|battery|akku\w*|ladezustand|level|stand)\b[\s_\-:]*", re.I)


def _carried(entities: list[str]) -> set[str] | None:
    """Akkus von Handys, Autos und Robotern: die lädt man ohnehin. Nur Home Assistant kennt das Gerät dahinter."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    safe = [e for e in entities if re.fullmatch(r"(?:binary_)?sensor\.[a-z0-9_]+", e)]
    got = HomeAssistantProvider()._post("/template", {"template": "[{% set mobile = integration_entities('mobile_app') %}{% for e in " + repr(safe) + " %}{% set d = device_id(e) %}"
                                        "{% if e in mobile or (d and device_entities(d) | select('match', '^(device_tracker|vacuum|lawn_mower|person)[.]') | list | count) %}{{ e | tojson }},{% endif %}{% endfor %}null]"})
    return {str(x) for x in got if x} if isinstance(got, list) else None


def _batteries(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    low: dict[str, tuple[str, float | None]] = {}
    for s in states:
        eid, a = str(s.get("entity_id")), s.get("attributes") or {}
        name = " ".join(str(a.get("friendly_name") or eid).split())
        if a.get("device_class") != "battery" or _NO_BATTERY.search(f"{name} {eid.replace('_', ' ')}"):
            continue
        short = " ".join(_BATTERY_WORD.sub(" ", name).split()) or name
        if eid.startswith("binary_sensor.") and s.get("state") == "on":
            low[eid] = (short, None)
        elif eid.startswith("sensor."):
            try:
                pct = float(str(s.get("state")))
            except ValueError:
                continue
            if 0 <= pct <= LOW_BATTERY:
                low[eid] = (short, pct)
    used = {str(v) for section in ("pv", "energy", "vehicles", "ev") for v in re.findall(r"(?:binary_)?sensor\.[a-z0-9_]+", str(cfg.get(section) or ""))}
    low = {k: v for k, v in low.items() if k not in used}
    if not low or (skip := _carried(sorted(low))) is None:
        return []
    names: dict[str, float | None] = {}
    for eid, (name, pct) in sorted(low.items()):
        if eid not in skip and names.get(name) is None:
            names[name] = pct
    if not names:
        return []
    said = [n + (f" ({pct:.0f} %)" if pct is not None else "") for n, pct in names.items()]
    return [_row("battery:" + "|".join(sorted(names)), "Batterie fast leer" if len(said) == 1 else f"{len(said)} Batterien fast leer", ", ".join(said[:8]) + ".", "Batterie wechseln oder Akku laden.")]


def _backup(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Nur, wenn es nach drei Wochen noch immer nicht geklappt hat; ein einzelner Fehlversuch ist keine Störung."""
    from app.services import ha_backup, premium
    st = ha_backup._state()
    last = _at(st.get("last"))
    if not st.get("error") or st.get("on") is False or not premium.has("backup") or last is None or now - last < timedelta(days=21):
        return []
    return [_row("ha_backup", "Home Assistant wird nicht mehr gesichert", f"Die letzte Sicherung ist vom {last.day}.{last.month}. {st['error']}", "Im Admin unter System, Updates und Backup auf „Jetzt sichern“ tippen.", "warn", last)]


def _services(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    from app.services import last_good
    open_now = [(k, o, at) for k, o in last_good.open_outages().items() if (at := _at(o.get("since"))) and now - at >= timedelta(minutes=SERVICE_MIN)]
    by_target = {str(o.get("target")) for _k, o, _at_ in open_now}
    recent = [x for x in open_now if now - x[2] < timedelta(days=1)]
    if len(by_target) >= 3 and len({str(o.get("target")) for _k, o, _a in recent}) >= 3:
        names = list(dict.fromkeys(str(o.get("module") or k) for k, o, _a in recent))
        first = min(a for _k, _o, a in recent)
        rest = [x for x in open_now if x not in recent]
        return [_row("internet", "Das Internet fehlt vermutlich", f"Seit {_when(first, now)} ohne Antwort: {', '.join(names[:5])}. Licht, Roboter und alles im Haus geht trotzdem.",
                     "Router prüfen und notfalls 30 Sekunden vom Strom nehmen.", "bad", first)] + [_service(*x, now) for x in rest]
    return [_service(*x, now) for x in open_now]


def _service(key: str, o: dict[str, Any], at: datetime, now: datetime) -> dict[str, Any]:
    days = (now - at).days
    return _row(f"service:{key}", f"{o.get('module') or key} nicht erreichbar", f"Keine Antwort seit {_when(at, now)}" + (f" von {o['target']}." if o.get("target") else "."),
                "Das dauert schon länger. Prüfe bitte die Zugangsdaten im Admin." if days >= 2 else "Meist ist das nach kurzer Zeit von selbst wieder gut.", "warn", at)


def _self(cfg: dict[str, Any], states: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    from app.api.routers import system as S
    from app.services import app_admin, premium
    out = []
    disk = (S.get_system_resources() or {}).get("disk") or {}
    if float(disk.get("percent") or 0) >= 85:
        out.append(_row("disk", "Erikas Speicher wird voll", f"{float(disk['percent']):.0f} Prozent sind belegt.", "Im Admin unter System nachsehen, was sich löschen lässt.", "bad" if disk["percent"] >= 95 else "warn"))
    if back := (S.get_update_status() or {}).get("rolled_back"):
        out.append(_row(f"update:{back.get('version')}", "Ein Update hat nicht geklappt", f"Die Fassung {back.get('version')} lief nicht, Erika arbeitet mit der vorherigen weiter.", "Du musst nichts tun. Kommt es wieder vor, melde dich beim Support."))
    if premium.has("backup") and (row := app_admin._backup_row())["state"] != "ok":
        out.append(_row("backup", "Die Sicherung ist alt" if row["value"] != "noch keins" else "Es gibt noch keine Sicherung", f"Letztes Cloud-Backup: {row['value']}.", "In der App unter Erika verwalten, Zustand auf „Jetzt sichern“ tippen."))
    return out


SOURCES: tuple[Callable[..., list[dict[str, Any]]], ...] = (_home, _devices, _robots, _plugs, _backup, _services, _pictures, _batteries, _self)


def collect(cfg: dict[str, Any] | None = None, states: list[dict[str, Any]] | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
    from app.services import equipment
    cfg, now = cfg if cfg is not None else equipment.config(), now or datetime.now(timezone.utc)
    if states is None:
        from app.services.homeassistant_service import HomeAssistantService
        try:
            states = HomeAssistantService().get_states() or []
        except Exception:  # noqa: BLE001
            states = []
    out: list[dict[str, Any]] = []
    for source in SOURCES:
        try:
            out += source(cfg, states, now)
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="faults", message=f"{source.__name__}: {type(exc).__name__}: {str(exc)[:160]}")
    return sorted(out, key=lambda r: r["state"] != "bad")


def items() -> list[dict[str, Any]]:
    with _lock:
        if time.monotonic() >= _cache["until"]:
            _cache.update(items=collect(), until=time.monotonic() + CACHE_S)
        return list(_cache["items"])


def _hidden(now_open: list[dict[str, Any]]) -> set[str]:
    """Ausgeblendetes, das es noch gibt. Ist Home Assistant weg, weiß niemand, ob die Geräte wieder gut sind."""
    with get_connection() as conn:
        saved = read_state(conn, STATE_KEY, []) or []
        ids = {r["id"] for r in now_open}
        keep = saved if "home_assistant" in ids else [x for x in saved if x in ids]
        if keep != saved:
            write_state(conn, STATE_KEY, keep)
    return set(keep)


def view() -> dict[str, Any]:
    rows = items()
    gone = _hidden(rows)
    return {"items": [r for r in rows if r["id"] not in gone], "hidden": [r for r in rows if r["id"] in gone]}


def hide(key: str) -> dict[str, Any]:
    """Ausblenden oder wieder zeigen (zweiter Aufruf)."""
    if key in {r["id"] for r in items()}:
        with get_connection() as conn:
            saved = read_state(conn, STATE_KEY, []) or []
            write_state(conn, STATE_KEY, [x for x in saved if x != key] if key in saved else [*saved, key][-100:])
    return view()


def spoken() -> str:
    rows = view()["items"]
    if not rows:
        return "Ja, es läuft alles. Ich sehe gerade keine Störung."
    say = [f"{r['title']}." if len(rows) > 2 else f"{r['title']}. {r['text']} {r['todo']}" for r in rows[:4]]
    more = f" Und {len(rows) - 4} weitere. " if len(rows) > 4 else " "
    return (f"Nicht ganz, {len(rows)} Dinge laufen gerade nicht: " if len(rows) > 1 else "Fast alles. ") + " ".join(say) + more.rstrip() + (" Einzelheiten stehen am Display in der Störungsübersicht." if len(rows) > 2 else "")
