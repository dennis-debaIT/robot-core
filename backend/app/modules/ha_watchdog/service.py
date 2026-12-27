"""HA-Wächter: hängende Integrationen in Home Assistant erkennen und neu laden.

Nur sichere Anzeichen, sonst nichts (viele Sensoren melden zu Recht
stundenlang nichts — "lange still" allein ist kein Hänger):

1. Home Assistant führt eine Integration selbst als fehlgeschlagen
   ("setup_error"/"setup_retry") und das seit WAIT_FAILED_S.
2. Zwei Integrationen desselben Roboters widersprechen sich: eine meldet
   seit WAIT_CONFLICT_S "reinigt", die andere hat seitdem gar nichts mehr
   gemeldet (Krümel am 15.12.: Dreame-Integration seit 04:01 still, die
   zweite meldete "cleaning").

3. Ein Saugroboter putzt laut Auftrag-Status, aber Reinigungszeit, Fläche
   und Status haben sich seit WAIT_SILENT_S nicht geändert (Krümel am
   15.12.: beide Integrationen sagten "reinigt", die Reinigungszeit stand
   25 Minuten auf 2 und später 14 Minuten auf 0, obwohl er wischte). In 25
   normalen Reinigungen vom 12.–14.12. änderte sich die Reinigungszeit jede
   Minute, die längste Pause war 3 Minuten. Das Kartenbild zählt nicht: es
   lief am Morgen weiter, als der Rest hing.

4. Eine Integration aus PARTIAL_DOMAINS ist nur noch halb da: viele ihrer
   Sensoren sind seit WAIT_PARTIAL_S "nicht verfügbar", andere derselben
   Integration melden aber weiter (Huawei am 20.12.: Wechselrichter und
   Akku ab 12:16 Uhr weg, der SDongle über dieselbe Verbindung lieferte
   weiter; erst Neuladen half). Kurze Aussetzer sind dort normal: Vom
   17. bis 27.12. gab es 74, davon endeten 48 binnen 20 Minuten von selbst,
   21 erst durch das Neuladen, das damals eine Stunde wartete. Nur für ausgewählte Integrationen: bei Zigbee & Co.
   sind einzelne tote Geräte neben lebenden normal. Bricht sie nach einem
   erfolgreichen Neuladen erneut weg, darf sie wieder neu geladen werden.

Leitplanken: je Integration höchstens ein Neuladen in COOLDOWN_S; jedes
Neuladen kommt ins Protokoll. Hat es geholfen, bleibt es dabei: Das ist ein
Status, kein Fehler. Eine stille Meldung (Glocke + Push, keine Ansage) gibt
es nur, wenn etwas weiter hängt, je Integration höchstens einmal am Tag.
Home Assistant antwortet erst, wenn das Neuladen fertig ist. Bei Huawei
dauert das länger als die 8 Sekunden Wartezeit; Erika meldete deshalb vom
21. bis 25.12. zwölfmal „fehlgeschlagen“, obwohl die Werte zurückkamen.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

FAILED_STATES = {"setup_error", "setup_retry"}
ACTIVE_STATES = {"cleaning", "returning", "mowing"}
WAIT_FAILED_S = 30 * 60
WAIT_CONFLICT_S = 5 * 60
WAIT_SILENT_S = 15 * 60
TASK_WORKING = {"cleaning", "room_cleaning", "segment_cleaning", "zone_cleaning", "spot_cleaning",
                "mopping", "sweeping"}
PARTIAL_DOMAINS = ("huawei_solar",)
WAIT_PARTIAL_S = 20 * 60
PARTIAL_MIN_DEAD = 3
PARTIAL_ALIVE_S = 15 * 60
COOLDOWN_S = 6 * 3600
TELL_AGAIN_S = 20 * 3600
STATE_KEY = "ha_watchdog_state"
LOG_KEY = "ha_watchdog_log"
LOG_KEEP = 30


def _ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _base_name(state: dict[str, Any]) -> str:
    raw = str((state.get("attributes") or {}).get("friendly_name") or "")
    return raw.split("  ")[0].strip().lower()   # HA doppelt Namen manchmal ("Carsten  Carsten")


def find_problems(entries: list[dict[str, Any]], states: list[dict[str, Any]], bad_since: dict[str, str],
                  now: datetime, entity_entries: dict[str, str] | None = None,
                  ) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Reine Erkennung. Gibt (Probleme, aktualisiertes bad_since) zurück.
    Problem: {key, label, reason, service_data}. entity_entries ordnet
    Entities der PARTIAL_DOMAINS ihrem Config-Eintrag zu (für Regel 4)."""
    problems: list[dict[str, Any]] = []
    seen: dict[str, str] = {}

    for e in entries or []:
        eid = str(e.get("entry_id") or "")
        if not eid or e.get("disabled_by") or e.get("state") not in FAILED_STATES:
            continue
        key = f"entry:{eid}"
        since = _ts(bad_since.get(key)) or now
        seen[key] = since.isoformat()
        if (now - since).total_seconds() >= WAIT_FAILED_S:
            title = e.get("title") or e.get("domain") or eid
            problems.append({"key": key, "label": f"{title} ({e.get('domain')})",
                             "reason": f"Home Assistant meldet „{e.get('state')}“ seit {since.astimezone():%H:%M} Uhr",
                             "service_data": {"entry_id": eid}})

    groups: dict[str, list[dict[str, Any]]] = {}
    for st in states or []:
        domain = str(st.get("entity_id", "")).split(".", 1)[0]
        if domain in ("vacuum", "lawn_mower") and _base_name(st):
            groups.setdefault(_base_name(st), []).append(st)
    for members in groups.values():
        if len(members) < 2:
            continue
        active = [m for m in members if str(m.get("state")) in ACTIVE_STATES]
        if not active:
            continue
        since = min(_ts(m.get("last_changed")) or now for m in active)
        if (now - since).total_seconds() < WAIT_CONFLICT_S:
            continue
        for m in members:
            if m in active or str(m.get("state")) in ("unavailable", "unknown"):
                continue
            reported = _ts(m.get("last_reported") or m.get("last_updated")) or now
            if reported < since:
                name = (m.get("attributes") or {}).get("friendly_name") or m["entity_id"]
                problems.append({"key": f"entity:{m['entity_id']}", "label": " ".join(str(name).split()[:3]),
                                 "reason": (f"meldet seit {reported.astimezone():%H:%M} Uhr nichts mehr, obwohl "
                                            f"{active[0]['entity_id']} seit {since.astimezone():%H:%M} Uhr "
                                            f"„{active[0].get('state')}“ meldet"),
                                 "service_data": {"entity_id": m["entity_id"]}})
    problems += _silent_robots(states, now, {p["key"] for p in problems})
    problems += _partly_dead(entries, states, entity_entries or {}, now, {p["key"] for p in problems})
    return problems, seen


def _partly_dead(entries: list[dict[str, Any]], states: list[dict[str, Any]], entity_entries: dict[str, str],
                 now: datetime, known: set[str]) -> list[dict[str, Any]]:
    """Regel 4: Integration läuft, aber ein Teil ihrer Sensoren ist lange weg."""
    by_entry: dict[str, list[dict[str, Any]]] = {}
    for st in states or []:
        eid = str(st.get("entity_id", ""))
        entry = entity_entries.get(eid)
        if entry and eid.split(".", 1)[0] in ("sensor", "binary_sensor"):
            by_entry.setdefault(entry, []).append(st)
    out = []
    for e in entries or []:
        entry_id = str(e.get("entry_id") or "")
        key = f"entry:{entry_id}"
        if (e.get("domain") not in PARTIAL_DOMAINS or e.get("state") != "loaded" or e.get("disabled_by")
                or key in known or entry_id not in by_entry):
            continue
        dead, alive = [], False
        for st in by_entry[entry_id]:
            if str(st.get("state")) == "unavailable":
                changed = _ts(st.get("last_changed"))
                if changed and (now - changed).total_seconds() >= WAIT_PARTIAL_S:
                    dead.append(changed)
            elif str(st.get("state")) != "unknown":
                seen = _ts(st.get("last_reported") or st.get("last_updated"))
                alive = alive or bool(seen and (now - seen).total_seconds() <= PARTIAL_ALIVE_S)
        if len(dead) < PARTIAL_MIN_DEAD or not alive:
            continue   # ganz weg (Gerät aus, Netz weg) ist Regel 1 oder kein Hänger
        since = min(dead)
        title = e.get("title") or e.get("domain") or entry_id
        out.append({"key": key, "label": f"{title} ({e.get('domain')})",
                    "reason": (f"{len(dead)} Werte sind seit {since.astimezone():%H:%M} Uhr nicht verfügbar, "
                               "obwohl die Integration sonst weiter meldet"),
                    "service_data": {"entry_id": entry_id}, "since": since.isoformat(), "renew": True})
    return out


def _silent_robots(states: list[dict[str, Any]], now: datetime, known: set[str]) -> list[dict[str, Any]]:
    """Saugroboter, deren Auftrag läuft, deren Integration aber verstummt ist."""
    from app.services.robot_service import RobotService
    by_id = {str(s.get("entity_id", "")): s for s in states or []}
    out = []
    for eid, st in by_id.items():
        if not eid.startswith("vacuum.") or f"entity:{eid}" in known:
            continue
        slug = RobotService._resolve_robot_slug(eid.split(".", 1)[1], set(by_id))
        task = by_id.get(f"sensor.{slug}_status")
        if not task or str(task.get("state", "")).lower() not in TASK_WORKING:
            continue
        progress = by_id.get(f"sensor.{slug}_cleaning_time")
        if not progress:
            continue   # ohne Reinigungszeit-Sensor lässt sich Stille nicht sicher erkennen
        own = [task, progress, by_id.get(f"sensor.{slug}_cleaned_area") or {}]
        stamps = [_ts(s.get("last_changed")) for s in own]
        latest = max((t for t in stamps if t), default=None)
        if latest is None or (now - latest).total_seconds() < WAIT_SILENT_S:
            continue
        name = " ".join(str((st.get("attributes") or {}).get("friendly_name") or eid).split("  ")[0].split())
        out.append({"key": f"entity:{eid}", "label": name,
                    "reason": f"Reinigungszeit steht seit {latest.astimezone():%H:%M} Uhr still, obwohl die Reinigung läuft",
                    "service_data": {"entity_id": eid}})
    return out


def prune_done(done: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Einträge älter als COOLDOWN_S wirken nicht mehr → entfernen (State wächst sonst ewig)."""
    out = {}
    for key, entry in (done or {}).items():
        at = _ts((entry or {}).get("at")) if isinstance(entry, dict) else None
        if at and (now - at).total_seconds() < COOLDOWN_S:
            out[key] = entry
    return out


class WatchdogService:
    def __init__(self, provider: Any = None, ha: Any = None) -> None:
        if provider is None:
            from app.search.providers.homeassistant import HomeAssistantProvider
            provider = HomeAssistantProvider()
        if ha is None:
            from app.services.homeassistant_service import HomeAssistantService
            ha = HomeAssistantService(provider=provider)
        self.provider, self.ha = provider, ha

    def _notify(self, text: str) -> None:
        try:
            from app.services.notification_service import NotificationService
            NotificationService(ha=self.ha).create_manual_notification(
                text, entity_id="ha_watchdog", title="Home Assistant", quiet=True)
        except Exception:  # noqa: BLE001
            pass

    def _reload(self, data: dict[str, Any]) -> bool:
        """Zeitüberschreitung heißt nur: Home Assistant lädt noch. Ob es half, zeigt die nächste Prüfung."""
        detail = getattr(self.ha, "call_service_detail", None)
        if detail is None:
            return bool(self.ha.call_service("homeassistant", "reload_config_entry", data))
        ok, kind, _ = detail("homeassistant", "reload_config_entry", data)
        return bool(ok) or kind == "timeout"

    def _entity_entries(self, entries: list[dict[str, Any]]) -> dict[str, str]:
        """Entity → Config-Eintrag für die PARTIAL_DOMAINS (die REST-API kennt
        die Zuordnung nur über das Template-Rendering)."""
        domains = sorted({str(e.get("domain")) for e in entries
                          if e.get("domain") in PARTIAL_DOMAINS and e.get("state") == "loaded"})
        post = getattr(self.provider, "_post", None)
        if not domains or post is None:
            return {}
        tpl = ("[{% for d in " + repr(domains) + " %}{% for e in integration_entities(d) %}"
               "{{ [e, config_entry_id(e)] | tojson }},{% endfor %}{% endfor %}null]")
        rows = post("/template", {"template": tpl})
        if not isinstance(rows, list):
            return {}
        return {str(r[0]): str(r[1]) for r in rows if isinstance(r, list) and len(r) == 2 and r[1]}

    def check(self, now: datetime | None = None) -> list[dict[str, Any]]:
        from app.audit.service import AuditService
        from app.database.db import get_connection, read_state, write_state
        now = now or datetime.now(timezone.utc)
        entries = self.provider._get("/config/config_entries/entry")
        entries = entries if isinstance(entries, list) else []
        states = self.ha.get_states()
        with get_connection() as conn:
            state = read_state(conn, STATE_KEY, {}) or {}
        problems, bad_since = find_problems(entries, states, state.get("bad_since") or {}, now,
                                            self._entity_entries(entries))
        done = prune_done(state.get("done") or {}, now)
        told = {k: v for k, v in (state.get("told") or {}).items() if (t := _ts(v)) and (now - t).total_seconds() < TELL_AGAIN_S}
        actions = []

        def tell(key: str, text: str) -> None:
            if key not in told:
                told[key] = now.isoformat()
                self._notify(text)

        for p in problems:
            last = done.get(p["key"]) or {}
            last_at = _ts(last.get("at"))
            since = _ts(p.get("since"))
            renewed = bool(p.get("renew") and last_at and since and since > last_at)   # nach Neuladen erneut weg
            if last_at and (now - last_at).total_seconds() < COOLDOWN_S and not renewed:
                if not last.get("warned"):
                    # Neuladen hat nicht geholfen → einmal Bescheid geben
                    last["warned"] = True
                    done[p["key"]] = last
                    text = (f"{p['label']} hängt weiterhin ({p['reason']}). Neu laden hat nicht geholfen — "
                            "bitte in Home Assistant nachsehen.")
                    tell(p["key"], text)
                    actions.append({"at": now.isoformat(), "target": p["label"], "reason": p["reason"],
                                    "result": "hilft nicht, gemeldet"})
                continue
            ok = self._reload(p["service_data"])
            done[p["key"]] = {"at": now.isoformat(), "warned": False}
            msg = f"{p['label']} hing ({p['reason']}). Ich habe die Integration neu geladen."
            if not ok:
                msg = f"{p['label']} hängt ({p['reason']}), Neu laden ist fehlgeschlagen."
            AuditService().log_warn(source="ha_watchdog", message=msg)
            if not ok:
                tell(p["key"], msg)
            actions.append({"at": now.isoformat(), "target": p["label"], "reason": p["reason"],
                            "result": "neu geladen" if ok else "fehlgeschlagen"})
        with get_connection() as conn:
            write_state(conn, STATE_KEY, {"bad_since": bad_since, "done": done, "told": told, "checked_at": now.isoformat()})
            if actions:
                log = read_state(conn, LOG_KEY, []) or []
                write_state(conn, LOG_KEY, (log + actions)[-LOG_KEEP:])
        return actions


def status() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        log = read_state(conn, LOG_KEY, []) or []
        state = read_state(conn, STATE_KEY, {}) or {}
    return {"log": list(reversed(log))[:LOG_KEEP], "checked_at": state.get("checked_at")}
