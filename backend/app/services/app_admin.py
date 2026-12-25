"""Verwaltung in der Companion-App: Zustand, eigene Meldungen, Radiosender und ein paar Eingriffe.

Gleiche Freigabe wie die Einstellungen (``app_settings.allowed``): nur Personen, die im Admin ausgewählt sind. Nicht hier und
auch nicht später: Passwörter, Schlüssel, Lizenz, Zugang zu Home Assistant, Netzwerk, Personen und die Freigabe selbst, denn ein
Handy geht leichter verloren als ein Rechner im Haus. Eingriffe brauchen ``confirm`` und stehen im Protokoll."""
from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.app_settings import NO_PERSON, NOT_ALLOWED, SettingsError, allowed

_SECRET = re.compile(r"(?i)\b(?:bearer|token|key|passwor[td]|pin|secret)\b\s*[:=]?\s*\S+")
_ADDRESS = re.compile(r"\bhttps?://\S+")


def _log(text: str) -> None:
    from app.audit.service import AuditService
    AuditService().log_info(source="app", message=text)


def view(name: str, person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    if not allowed(person):
        return {"allowed": False, "message": NOT_ALLOWED if person else NO_PERSON}
    if name == "admin_status":
        return {"allowed": True, **status()}
    if name == "rules":
        return {"allowed": True, **rules()}
    if name == "rule_devices":
        return {"allowed": True, "devices": devices(str(args.get("query") or ""))}
    if name == "rule_device":
        return {"allowed": True, **device(str(args.get("entity_id") or ""))}
    if name == "radio":
        return {"allowed": True, **radio()}
    if name == "radio_search":
        return {"allowed": True, "stations": _stations(str(args.get("query") or ""))}
    raise SettingsError("Ansicht unbekannt.")


def action(name: str, person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    if not allowed(person):
        raise SettingsError(NOT_ALLOWED if person else NO_PERSON)
    todo = {"rule_save": rule_save, "rule_delete": rule_delete, "rule_test": rule_test,
            "radio_add": radio_add, "radio_remove": radio_remove, "admin_do": do}.get(name)
    if not todo:
        raise SettingsError("Aktion unbekannt.")
    return {"allowed": True, **todo(str(person), args)}


# ── Zustand ─────────────────────────────────────────────────────────────────

def _ago(iso: Any) -> tuple[str, float]:
    """(„vor 3 Tagen“, Tage)"""
    try:
        at = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "unbekannt", 0.0
    days = (datetime.now(timezone.utc) - (at if at.tzinfo else at.replace(tzinfo=timezone.utc))).total_seconds() / 86400
    if days < 1 / 24:
        return "gerade eben", days
    if days < 1:
        return f"vor {int(days * 24)} Std.", days
    return ("vor 1 Tag" if days < 2 else f"vor {int(days)} Tagen"), days


def _row(label: str, value: str, state: str = "ok", hint: str = "") -> dict[str, str]:
    return {"label": label, "value": value, "state": state, "hint": hint}      # state: ok | warn | bad


def _model_row() -> dict[str, str]:
    from app.brain import home_llm, no_llm
    if no_llm.active():
        return _row("Sprachmodell", "nicht eingerichtet", "ok", "Feste Antworten gehen trotzdem.")
    if home_llm.load().get("enabled"):
        ready, why = home_llm.status(start_load=False)
        return _row("Sprachmodell", "bereit" if ready else why, "ok" if ready else "warn",
                    "Eigenes Modell auf dem PC" if ready else "Bis dahin antwortet das Ersatzmodell.")
    return _row("Sprachmodell", "eingerichtet")


def _edition_row() -> dict[str, str]:
    from app.services.license_service import LicenseService
    lic = LicenseService()
    data, edition = lic.load() or {}, lic.current_edition()
    name = {"plus": "Erika Plus", "family": "Erika Family"}.get(edition, "Kostenlose Fassung")
    until = str(data.get("valid_until") or "") if edition in ("plus", "family") else ""
    try:
        end = datetime.fromisoformat(until[:10])
    except ValueError:
        return _row("Fassung", name)
    return _row("Fassung", name, "warn" if (end - datetime.now()).days < 30 else "ok", f"gültig bis {end:%d.%m.%Y}")


def _backup_row() -> dict[str, str]:
    from app.services.backup_service import backup_info
    info = backup_info()
    if not info.get("exists"):
        return _row("Cloud-Backup", "noch keins", "warn")
    text, days = _ago(info.get("created_at"))
    return _row("Cloud-Backup", text, "warn" if days > 30 else "ok")


def _home_assistant_row() -> dict[str, str]:
    from app.services import equipment
    value, state = {"da": ("verbunden", "ok"), "weg": ("antwortet nicht", "bad"), "fehlt": ("nicht eingerichtet", "warn")}[equipment.home_assistant()]
    return _row("Home Assistant", value, state)


def status() -> dict[str, Any]:
    from app.api.routers import system as S
    from app.services import last_good, premium
    rows: list[dict[str, str]] = []

    def add(label: str, make: Any) -> None:
        try:
            rows.append(make())
        except Exception:  # noqa: BLE001 — eine unklare Zeile ist besser als keine Ansicht
            rows.append(_row(label, "unbekannt", "warn"))

    add("Home Assistant", _home_assistant_row)
    add("Sprachmodell", _model_row)
    res = S.get_system_resources()
    if disk := res.get("disk"):
        pct = float(disk["percent"])
        rows.append(_row("Speicherplatz", f"{pct:.0f} % belegt", "bad" if pct >= 95 else "warn" if pct >= 85 else "ok",
                         f"{disk['used_gb']} von {disk['total_gb']} GB".replace(".", ",")))
    if ram := res.get("ram"):
        rows.append(_row("Arbeitsspeicher", f"{ram['percent']:.0f} % belegt", "warn" if ram["percent"] >= 92 else "ok"))
    add("Fassung", _edition_row)
    backup = premium.has("backup")
    if backup:
        add("Cloud-Backup", _backup_row)
    up = S.get_update_status()
    waiting = _newer(up)
    back = up.get("rolled_back")
    hint = f"Update auf {back['version']} hat nicht geklappt, die vorherige Fassung läuft" if back else f"Neu verfügbar: {up.get('latest_version')}" if waiting else "Update wird eingespielt" if up.get("installing") \
        else f"Geprüft {_ago(up.get('checked_at'))[0]}" if up.get("checked_at") else ""
    rows.append(_row("Erika-Version", str(up.get("current_version") or "unbekannt"), "warn" if waiting or back else "ok", hint))
    outages = [{"title": str(o.get("module") or k), "text": f"seit {_since(o.get('since'))} nicht erreichbar ({o.get('target') or 'unbekanntes Ziel'})"}
               for k, o in last_good.open_outages().items()]
    return {"items": rows, "outages": outages, "log": _recent(), "actions": _actions(waiting, backup)}


def _newer(up: dict[str, Any]) -> bool:
    """Die gemerkte Suche kann älter sein als die laufende Fassung; nie eine ältere anbieten."""
    numbers = lambda v: [int(n) for n in re.findall(r"\d+", str(v or ""))]  # noqa: E731
    latest, current = numbers(up.get("latest_version")), numbers(up.get("current_version"))
    return bool(up.get("update_available")) and (not latest or not current or latest > current)


def _since(iso: Any) -> str:
    from app.services.situation_service import local_tz
    try:
        return datetime.fromisoformat(str(iso)).astimezone(local_tz()).strftime("%d.%m. %H:%M")
    except (TypeError, ValueError):
        return "unbekannt"


def _recent(limit: int = 15) -> list[dict[str, str]]:
    """Letzte Warnungen, Fehler und Änderungen aus der App, ohne Adressen und Geheimnisse."""
    from app.audit.service import AuditService
    svc = AuditService()
    rows = svc.list_entries(limit=30, level="warning") + svc.list_entries(limit=10, level="error") + [e for e in svc.list_entries(limit=10, action="app") if e.get("action") == "app"]
    unique = {int(e["id"]): e for e in rows}
    return [{"at": str(e.get("created_at") or ""), "text": _SECRET.sub("…", _ADDRESS.sub("…", str(e.get("summary") or "")))[:180],
             "state": {"error": "bad", "warning": "warn"}.get(str(e.get("level")), "ok")} for _, e in sorted(unique.items(), reverse=True)[:limit]]


# ── Eingriffe ───────────────────────────────────────────────────────────────

def _actions(waiting: bool, backup: bool) -> list[dict[str, Any]]:
    from app.services import equipment
    out = [{"id": "update_check", "label": "Nach Update suchen", "confirm": "", "danger": False}]
    if waiting:
        out.insert(0, {"id": "update_install", "label": "Update einspielen", "danger": True,
                       "confirm": "Erika sichert ihre Daten, spielt das Update ein und ist dabei ein paar Minuten nicht erreichbar."})
    if backup:
        out.append({"id": "backup_create", "label": "Jetzt sichern", "confirm": "Das neue Cloud-Backup ersetzt das vorhandene.", "danger": False})
    if equipment.home_assistant() != "fehlt":
        out.append({"id": "ha_restart", "label": "Home Assistant neu starten", "danger": True,
                    "confirm": "Licht, Roboter und Sensoren sind für ein bis zwei Minuten nicht steuerbar."})
    out.append({"id": "reboot", "label": "Erika neu starten", "danger": True,
                "confirm": "Das ganze Gerät startet neu. Erika ist einige Minuten weg, laufende Timer können verloren gehen."})
    return out


def do(person: str, args: dict[str, Any]) -> dict[str, Any]:
    from app.api.routers import system as S
    from app.services import premium
    what = str(args.get("what") or "")
    offered = {a["id"]: a for a in _actions(True, premium.has("backup"))}
    if what not in offered:
        raise SettingsError("Das geht hier nicht.")
    if offered[what]["confirm"] and args.get("confirm") is not True:
        raise SettingsError("Bitte erst bestätigen.")
    if what == "update_check":
        found = S.check_for_update()
        text = "Die Suche nach Updates hat nicht geklappt." if found.get("error") \
            else "Ein Update ist verfügbar." if found.get("update_available") else "Erika ist auf dem neuesten Stand."
        return {"message": text, **status()}
    if what == "update_install" and not _newer(S.get_update_status()):
        raise SettingsError("Es wartet gerade kein Update.")
    _log(f"{offered[what]['label']} aus der App ({person})")
    if what == "update_install":
        S.trigger_install()
        return {"message": "Das Update läuft. Erika ist in ein paar Minuten wieder da."}
    if what == "ha_restart":
        from app.services.ha_setup_service import restart_ha
        threading.Thread(target=restart_ha, daemon=True).start()        # wartet sonst bis zu 20 s auf die Antwort
        return {"message": "Home Assistant startet neu."}
    if what == "backup_create":
        threading.Thread(target=_backup, daemon=True).start()
        return {"message": "Die Sicherung läuft im Hintergrund."}
    S.trigger_reboot()
    return {"message": "Erika startet neu."}


def _backup() -> None:
    from app.audit.service import AuditService
    try:
        from app.services.backup_service import create_backup
        create_backup()
        AuditService().log_info(source="app", message="Cloud-Backup erstellt")
    except Exception as exc:  # noqa: BLE001
        AuditService().log_error(source="backup", message=f"Cloud-Backup fehlgeschlagen: {type(exc).__name__}: {exc}")


# ── Eigene Meldungen ────────────────────────────────────────────────────────

_DOMAINS = ("binary_sensor", "sensor", "lock", "cover", "vacuum", "lawn_mower", "light", "switch", "climate", "device_tracker", "person", "media_player")
_ONOFF = {("door", "window", "garage_door", "opening", "garage"): ("offen", "geschlossen"), ("motion", "occupancy", "presence"): ("Bewegung", "ruhig"),
          ("moisture",): ("nass", "trocken"), ("smoke", "gas", "problem", "safety", "tamper"): ("Alarm", "in Ordnung"),
          ("battery",): ("fast leer", "in Ordnung"), ("connectivity",): ("verbunden", "getrennt")}
_WORDS = {"on": "an", "off": "aus", "open": "offen", "closed": "geschlossen", "opening": "öffnet", "closing": "schließt", "locked": "abgeschlossen",
          "unlocked": "offen", "home": "zu Hause", "not_home": "unterwegs", "docked": "an der Station", "returning": "fährt zurück", "cleaning": "reinigt",
          "mowing": "mäht", "paused": "pausiert", "idle": "bereit", "error": "Fehler", "charging": "lädt", "completed": "fertig", "playing": "spielt",
          "heat": "heizt", "cool": "kühlt", "auto": "automatisch", "unavailable": "nicht erreichbar"}
_FIXED = {"binary_sensor": ("on", "off"), "light": ("on", "off"), "switch": ("on", "off"), "lock": ("locked", "unlocked"), "cover": ("open", "closed"),
          "vacuum": ("cleaning", "returning", "docked", "error"), "lawn_mower": ("mowing", "returning", "docked", "error"),
          "person": ("home", "not_home"), "device_tracker": ("home", "not_home")}
_CONDITIONS = {"number": [("lt", "fällt unter"), ("gt", "steigt über")], "state": [("changed_to", "wechselt zu"), ("changed", "ändert sich")]}
_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


def _states() -> list[dict[str, Any]]:
    from app.services.homeassistant_service import HomeAssistantService
    return HomeAssistantService().get_states() or []


def _name(s: dict[str, Any]) -> str:
    return " ".join(str((s.get("attributes") or {}).get("friendly_name") or s.get("entity_id") or "").split())


def _unit(s: dict[str, Any] | None) -> str:
    return str(((s or {}).get("attributes") or {}).get("unit_of_measurement") or "")


def _is_number(s: dict[str, Any]) -> bool:
    if not str(s.get("entity_id")).startswith("sensor."):
        return False
    if _unit(s):
        return True
    try:
        float(str(s.get("state")))
        return True
    except ValueError:
        return False


def say_state(value: Any, s: dict[str, Any] | None = None) -> str:
    raw = str(value or "")
    if raw in ("on", "off") and str((s or {}).get("entity_id") or "").startswith("binary_sensor."):
        dc = str(((s or {}).get("attributes") or {}).get("device_class") or "")
        for classes, words in _ONOFF.items():
            if dc in classes:
                return words[raw == "off"]
    if raw.lower() in _WORDS:
        return _WORDS[raw.lower()]
    if unit := _unit(s):
        return f"{raw.replace('.', ',')} {unit}"
    from app.services.robot_service import RobotService
    return RobotService()._translate_error_state(raw)


def devices(query: str) -> list[dict[str, str]]:
    """Geräte nach Namen; alle Wörter müssen vorkommen. Die Kennung braucht man am Handy nicht zu kennen."""
    words = [w for w in query.strip().lower().split() if w]
    out = []
    for s in _states():
        eid = str(s.get("entity_id") or "")
        if eid.split(".", 1)[0] not in _DOMAINS or str(s.get("state")) == "unknown":
            continue
        name = _name(s)
        if all(w in f"{name} {eid}".lower() for w in words):
            out.append({"entity_id": eid, "name": name, "state": say_state(s.get("state"), s)[:60]})
    out.sort(key=lambda d: (not words or not d["name"].lower().startswith(words[0]), len(d["name"]), d["name"].lower()))
    return out[:40]


def device(entity_id: str) -> dict[str, Any]:
    s = next((x for x in _states() if x.get("entity_id") == entity_id), None)
    if not s:
        raise SettingsError("Dieses Gerät kennt Home Assistant nicht.")
    kind = "number" if _is_number(s) else "state"
    values: list[str] = []
    if kind == "state":
        values = list(_FIXED.get(entity_id.split(".", 1)[0], ()))
        if not values:                      # Zustände, die es in den letzten drei Tagen wirklich gab
            from app.services.homeassistant_service import HomeAssistantService
            now = datetime.now(timezone.utc)
            rows = HomeAssistantService().provider.get_history(entity_id, now - timedelta(days=3), now, chunk_hours=72) or []
            seen = dict.fromkeys([str(s.get("state")), *(str(h.get("state")) for h in reversed(rows))])
            values = [v for v in seen if v not in ("unknown", "unavailable", "", "None") and len(v) <= 60][:12]
    return {"entity_id": entity_id, "name": _name(s), "kind": kind, "unit": _unit(s), "current": say_state(s.get("state"), s),
            "conditions": [{"value": v, "label": t} for v, t in _CONDITIONS[kind]], "values": [{"value": v, "label": say_state(v, s)} for v in values]}


def _condition(rule: dict[str, Any], s: dict[str, Any] | None) -> str:
    kind, value = rule["condition_type"], str(rule.get("condition_value") or "")
    if kind in ("lt", "gt"):
        return f"{'unter' if kind == 'lt' else 'über'} {value.replace('.', ',')} {_unit(s)}".strip()
    if kind == "changed":
        return "bei jeder Änderung"
    return f"wechselt zu „{say_state(value, s)}“"


def rules() -> dict[str, Any]:
    from app.services.notification_service import NotificationService
    known = {str(s.get("entity_id")): s for s in _states()}
    out = []
    for r in NotificationService().list_rules():
        s = known.get(r["entity_id"])
        out.append({"id": r["id"], "label": r["label"], "enabled": bool(r["enabled"]), "entity_id": r["entity_id"], "device": _name(s) if s else r["entity_id"],
                    "condition": _condition(r, s), "condition_type": r["condition_type"], "condition_value": r.get("condition_value") or "",
                    "message": r.get("message") or "", "use_llm": bool(r.get("use_llm")), "current": say_state(s.get("state"), s) if s else "nicht gefunden"})
    return {"rules": out}


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def rule_save(person: str, args: dict[str, Any]) -> dict[str, Any]:
    from app.services.notification_service import NotificationService
    svc = NotificationService()
    rule_id = int(args.get("id") or 0)
    old = next((r for r in svc.list_rules() if r["id"] == rule_id), None)
    if rule_id and not old:
        raise SettingsError("Diese Meldung gibt es nicht mehr.")
    label, entity, kind = _text(args.get("label"), 60), str(args.get("entity_id") or ""), str(args.get("condition_type") or "")
    value = _text(args.get("condition_value"), 60)
    if not label:
        raise SettingsError("Bitte einen Namen eingeben.")
    known = bool(_ID.match(entity)) and any(x.get("entity_id") == entity for x in _states())
    if not known and not (old and old["entity_id"] == entity):
        raise SettingsError("Bitte ein Gerät auswählen.")
    if kind not in ("lt", "gt", "eq", "changed_to", "changed"):
        raise SettingsError("Bitte wählen, wann die Meldung kommen soll.")
    if kind in ("lt", "gt"):
        value = value.replace(",", ".")
        if not re.fullmatch(r"-?\d{1,9}(?:\.\d{1,4})?", value):
            raise SettingsError("Bitte eine Zahl eingeben.")
    elif kind == "changed":
        value = ""
    elif not value:
        raise SettingsError("Bitte einen Zustand auswählen.")
    active = bool(old["enabled"]) if old else True
    payload = {"label": label, "entity_id": entity, "condition_type": kind, "condition_value": value,
               "message": _text(args.get("message"), 200), "use_llm": args.get("use_llm") is True}
    trigger = ("entity_id", "condition_type", "condition_value")
    if old and all(str(old.get(k) or "") == payload[k] for k in trigger):
        svc.update_rule(rule_id, {**payload, "enabled": active})
    else:
        # Auslöser neu: aus, vergessen, wieder an. So gilt der Zustand von jetzt als bekannt und es kommt nicht sofort eine Meldung.
        if old:
            svc.update_rule(rule_id, {**payload, "enabled": False})
        elif len(svc.list_rules()) >= 100:
            raise SettingsError("Es gibt schon sehr viele Meldungen. Lösche bitte erst eine.")
        else:
            rule_id = int(svc.create_rule({**payload, "enabled": False})["id"])
        svc.forget_rule_state(rule_id)
        if active:
            svc.set_rule_enabled(rule_id, True)
    _log(f"Meldung aus der App {'geändert' if old else 'angelegt'} ({person}): {label}")
    return {"message": "Gespeichert.", **rules()}


def _rule(args: dict[str, Any]) -> dict[str, Any]:
    from app.services.notification_service import NotificationService
    found = next((r for r in NotificationService().list_rules() if r["id"] == int(args.get("id") or 0)), None)
    if not found:
        raise SettingsError("Diese Meldung gibt es nicht mehr.")
    return found


def rule_delete(person: str, args: dict[str, Any]) -> dict[str, Any]:
    from app.services.notification_service import NotificationService
    rule = _rule(args)
    if args.get("confirm") is not True:
        raise SettingsError("Bitte erst bestätigen.")
    NotificationService().delete_rule(rule["id"])
    _log(f"Meldung aus der App gelöscht ({person}): {rule['label']}")
    return {"message": "Gelöscht.", **rules()}


def rule_test(person: str, args: dict[str, Any]) -> dict[str, Any]:
    """Probemeldung, nur an das eigene Handy und ohne Ansage im Haus."""
    from app.services.notification_service import NotificationService
    rule = _rule(args)
    NotificationService().create_manual_notification(f"Probe: {rule.get('message') or rule['label']}", entity_id=rule["entity_id"],
                                                     title=rule["label"], quiet=True, person=person)
    return {"message": "Die Probe ist unterwegs."}


# ── Radiosender ─────────────────────────────────────────────────────────────

def _favorites() -> list[dict[str, Any]]:
    from app.services import equipment
    return list((equipment.config().get("radio") or {}).get("favorites") or [])


def radio() -> dict[str, Any]:
    from app.modules.radio.service import MAX_FAVORITES
    return {"favorites": [{"name": f["name"]} for f in _favorites()], "max": MAX_FAVORITES}


def _find_stations(query: str) -> list[dict[str, Any]]:
    from app.modules.radio.service import search
    try:
        return [s for s in search(query, limit=15) if s["id"]]
    except Exception:  # noqa: BLE001
        raise SettingsError("Die Sendersuche ist gerade nicht erreichbar.") from None


def _stations(query: str) -> list[dict[str, Any]]:
    return [{"id": s["id"], "name": s["name"], "country": s["country"]} for s in _find_stations(query)]


def _save_favorites(items: list[dict[str, Any]]) -> None:
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"radio": {"favorites": items}})


def radio_add(person: str, args: dict[str, Any]) -> dict[str, Any]:
    """Nur Sender aus der Suche: Die Adresse kommt aus dem Verzeichnis, nicht vom Handy."""
    from app.modules.radio.service import MAX_FAVORITES
    favs = _favorites()
    if len(favs) >= MAX_FAVORITES:
        raise SettingsError(f"Mehr als {MAX_FAVORITES} Lieblingssender gehen nicht. Entferne bitte erst einen.")
    hit = next((s for s in _find_stations(str(args.get("query") or "")) if s["id"] == str(args.get("id") or "")), None)
    if not hit:
        raise SettingsError("Diesen Sender finde ich nicht mehr.")
    if any(f["url"] == hit["url"] for f in favs):
        raise SettingsError("Der Sender ist schon dabei.")
    _save_favorites([*favs, {"name": hit["name"], "url": hit["url"], "logo": hit["logo"]}])
    _log(f"Radiosender aus der App hinzugefügt ({person}): {hit['name']}")
    return {"message": f"{hit['name']} ist jetzt dabei.", **radio()}


def radio_remove(person: str, args: dict[str, Any]) -> dict[str, Any]:
    favs, name = _favorites(), str(args.get("name") or "")
    left = [f for f in favs if f["name"] != name]
    if len(left) == len(favs):
        raise SettingsError("Diesen Sender gibt es nicht mehr.")
    _save_favorites(left)
    _log(f"Radiosender aus der App entfernt ({person}): {name}")
    return {"message": "Entfernt.", **radio()}
