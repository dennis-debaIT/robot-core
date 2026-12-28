"""Entscheidet, wann für einen Ausfall ein Push rausgeht (testbar ohne Loop)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from app.database.db import get_connection, read_state, write_state

_STATE_KEY = "outage_alerts_sent"
MAX_ATTEMPTS = 60  # bei 60-s-Takt rund eine Stunde Versuche, falls Push selbst gestört ist


def _local_hm(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return "?"


def _fmt_minutes(seconds: float) -> str:
    m = int(round(seconds / 60))
    h, m = divmod(m, 60)
    return f"{h} Std {m} Min" if h and m else (f"{h} Std" if h else f"{m} Min")


def _push(title: str, body: str) -> int:
    """Aufs Handy und in den Gesprächsverlauf, dorthin führt das Antippen."""
    from app.services import chat_feed_service
    from app.services.push_service import send_notification
    sent = send_notification(title=title, body=body, channel="reminders", data={"open": "chat"})
    if sent:
        with get_connection() as conn:
            chat_feed_service.add(conn, body, title=title, kind="notice")
    return sent


def check(config: dict[str, Any], send: Callable[[str, str], int] | None = None,
          now: datetime | None = None) -> list[str]:
    """Ein Durchlauf. Gibt die gesendeten Titel zurück.

    Zustand je Ausfall-Key in system_state: {"since", "alerted", "attempts"} —
    so gibt es pro Ausfall genau eine Meldung (auch über Neustarts), und eine
    Entwarnung nur für Ausfälle, die vorher gemeldet wurden."""
    from app.services import last_good
    section = config.get("outage_alerts") or {}
    if not section.get("enabled", True):
        return []
    if send is None:
        send = _push
    now = now or datetime.now(timezone.utc)
    limit = int(section.get("after_minutes", 30)) * 60
    opened = last_good.open_outages()
    with get_connection() as conn:
        sent_state = read_state(conn, _STATE_KEY, {})
    sent_state = sent_state if isinstance(sent_state, dict) else {}
    out: list[str] = []
    changed = False

    for key, entry in opened.items():
        since = str(entry.get("since") or "")
        st = sent_state.get(key)
        if st and st.get("since") != since:
            st = None  # neuer Ausfall desselben Dienstes
        if st and (st.get("alerted") or st.get("attempts", 0) >= MAX_ATTEMPTS):
            continue
        try:
            age = (now - datetime.fromisoformat(since)).total_seconds()
        except (TypeError, ValueError):
            continue
        if age < limit:
            continue
        module = entry.get("module") or key
        title = f"⚠️ {module} nicht erreichbar"
        body = (f"Seit {_local_hm(since)} Uhr ({_fmt_minutes(age)}) keine Verbindung zu "
                f"{entry.get('target') or 'dem Dienst'}. Erika zeigt bis dahin den letzten Stand.")
        st = dict(st or {"since": since, "attempts": 0})
        st["attempts"] = int(st.get("attempts", 0)) + 1
        try:
            ok = send(title, body) > 0
        except Exception:  # noqa: BLE001
            ok = False
        st["alerted"] = ok
        st["module"] = module
        sent_state[key] = st
        changed = True
        if ok:
            out.append(title)

    # Wieder erreichbar: nur für Ausfälle, die gemeldet wurden
    for key in [k for k in sent_state if k not in opened]:
        st = sent_state.pop(key)
        changed = True
        if key in last_good.forgotten:
            continue                        # nicht mehr abgefragt, ob es wieder geht, weiß niemand
        if not (st.get("alerted") and section.get("notify_recovery", True)):
            continue
        try:
            dur = (now - datetime.fromisoformat(st["since"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            dur = 0
        title = f"✅ {st.get('module') or key} wieder erreichbar"
        body = f"Ausfall von {_local_hm(st.get('since', ''))} Uhr, Dauer etwa {_fmt_minutes(dur)}."
        try:
            if send(title, body) > 0:
                out.append(title)
        except Exception:  # noqa: BLE001
            pass

    if changed:
        with get_connection() as conn:
            write_state(conn, _STATE_KEY, sent_state)
    if out:
        from app.audit.service import AuditService
        AuditService().log_info(source="outage_alerts", message="Push gesendet: " + "; ".join(out))
    return out
