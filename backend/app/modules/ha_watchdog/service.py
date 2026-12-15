"""HA-Wächter: hängende Integrationen in Home Assistant erkennen und neu laden.

Zwei sichere Anzeichen, sonst nichts (viele Sensoren melden zu Recht
stundenlang nichts — "lange still" allein ist kein Hänger):

1. Home Assistant führt eine Integration selbst als fehlgeschlagen
   ("setup_error"/"setup_retry") und das seit WAIT_FAILED_S.
2. Zwei Integrationen desselben Roboters widersprechen sich: eine meldet
   seit WAIT_CONFLICT_S "reinigt", die andere hat seitdem gar nichts mehr
   gemeldet (Krümel am 15.12.: Dreame-Integration seit 04:01 still, die
   zweite meldete "cleaning").

Leitplanken: je Integration höchstens ein Neuladen in COOLDOWN_S; jedes
Neuladen kommt ins Protokoll und als stille Meldung (Glocke + Push, keine
Ansage). Hilft es nicht, meldet Erika das einmal und versucht es erst nach
der Sperrzeit wieder.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

FAILED_STATES = {"setup_error", "setup_retry"}
ACTIVE_STATES = {"cleaning", "returning", "mowing"}
WAIT_FAILED_S = 30 * 60
WAIT_CONFLICT_S = 5 * 60
COOLDOWN_S = 6 * 3600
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
                  now: datetime) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Reine Erkennung. Gibt (Probleme, aktualisiertes bad_since) zurück.
    Problem: {key, label, reason, service_data}."""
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
    return problems, seen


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

    def check(self, now: datetime | None = None) -> list[dict[str, Any]]:
        from app.audit.service import AuditService
        from app.database.db import get_connection, read_state, write_state
        now = now or datetime.now(timezone.utc)
        entries = self.provider._get("/config/config_entries/entry")
        entries = entries if isinstance(entries, list) else []
        states = self.ha.get_states()
        with get_connection() as conn:
            state = read_state(conn, STATE_KEY, {}) or {}
        problems, bad_since = find_problems(entries, states, state.get("bad_since") or {}, now)
        done = state.get("done") or {}
        actions = []
        for p in problems:
            last = done.get(p["key"]) or {}
            last_at = _ts(last.get("at"))
            if last_at and (now - last_at).total_seconds() < COOLDOWN_S:
                if not last.get("warned"):
                    # Neuladen hat nicht geholfen → einmal Bescheid geben
                    last["warned"] = True
                    done[p["key"]] = last
                    text = (f"{p['label']} hängt weiterhin ({p['reason']}). Neu laden hat nicht geholfen — "
                            "bitte in Home Assistant nachsehen.")
                    self._notify(text)
                    actions.append({"at": now.isoformat(), "target": p["label"], "reason": p["reason"],
                                    "result": "hilft nicht, gemeldet"})
                continue
            ok = bool(self.ha.call_service("homeassistant", "reload_config_entry", p["service_data"]))
            done[p["key"]] = {"at": now.isoformat(), "warned": False}
            msg = f"{p['label']} hing ({p['reason']}). Ich habe die Integration neu geladen."
            if not ok:
                msg = f"{p['label']} hängt ({p['reason']}), Neu laden ist fehlgeschlagen."
            AuditService().log_warn(source="ha_watchdog", message=msg)
            self._notify(msg)
            actions.append({"at": now.isoformat(), "target": p["label"], "reason": p["reason"],
                            "result": "neu geladen" if ok else "fehlgeschlagen"})
        with get_connection() as conn:
            write_state(conn, STATE_KEY, {"bad_since": bad_since, "done": done, "checked_at": now.isoformat()})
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
