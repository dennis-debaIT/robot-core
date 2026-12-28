"""Letzter gültiger Wert für Display-Daten aus dem Internet.

Fällt die Internetverbindung aus, zeigt das Display statt „nicht verfügbar“
den zuletzt erfolgreich geladenen Stand mit Zeitstempel. Der Wert liegt in
``system_state`` und übersteht damit auch einen Neustart während des Ausfalls.

    remember("weather", data)            # nach jedem erfolgreichen Abruf
    recall("weather", max_age_s=86400)   # im Fehlerfall → data + stale/as_of
    mark_failed("weather", "Wetter", "api.open-meteo.com", "Timeout")

Ausfall-Protokoll: mark_failed() merkt sich beim ersten Fehlschlag Beginn,
Modul und Ziel (system_state ``outage:<key>``, übersteht Neustarts) und
schreibt einen Eintrag ins Protokoll. Der nächste erfolgreiche remember()
schließt den Ausfall und protokolliert Beginn, Ende, Dauer, Modul und Ziel.
Fragt niemand mehr nach (Fahrzeug entfernt, Funktion ausgeschaltet), käme dieser
Erfolg nie: Nach ``_FORGET_S`` ohne neuen Fehlschlag fällt der Eintrag weg.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

_PREFIX = "last_good:"
# Unveränderte Daten höchstens alle 10 Min neu schreiben (Kraftstoff wird
# minütlich abgefragt — keine unnötigen SQLite-Schreibzugriffe).
_REWRITE_SECONDS = 600

_OUTAGE_PREFIX = "outage:"
_HISTORY_KEY = "outage_history"
_HISTORY_DAYS = 30
_HISTORY_MAX = 300

_lock = threading.Lock()
_written: dict[str, tuple[str, float]] = {}  # key -> (hash, zeitpunkt)
# Offene Ausfälle im Speicher (key -> Eintrag); None = noch nicht aus der DB geladen
_outages: dict[str, dict[str, Any]] | None = None
# Keys ohne je erfolgreichen Abruf (z.B. Sprit gar nicht eingerichtet) —
# dort ist ein Fehlschlag kein Ausfall und wird nicht protokolliert.
_never_good: set[str] = set()
_FORGET_S = 3 * 86400
_CONFIRM_S = 3600           # so oft wird ein andauernder Ausfall bestätigt (``last``)
# Weggefallen statt behoben: dafür darf es keine Entwarnung geben
forgotten: set[str] = set()


def _load_outages() -> dict[str, dict[str, Any]]:
    global _outages
    if _outages is None:
        loaded: dict[str, dict[str, Any]] = {}
        try:
            with get_connection() as conn:
                rows = conn.execute(
                    "SELECT key FROM system_state WHERE key LIKE ?", (_OUTAGE_PREFIX + "%",)
                ).fetchall()
                for row in rows:
                    entry = read_state(conn, row[0])
                    if isinstance(entry, dict) and entry.get("since"):
                        loaded[row[0][len(_OUTAGE_PREFIX):]] = entry
        except Exception:
            return {}
        _outages = loaded
    return _outages


def _age(iso: Any, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat(str(iso))).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def _forget_old(outages: dict[str, dict[str, Any]]) -> None:
    now = datetime.now(timezone.utc)
    for key in [k for k, e in outages.items() if _age(e.get("last") or e.get("since"), now) > _FORGET_S]:
        entry = outages.pop(key)
        forgotten.add(key)
        try:
            with get_connection() as conn:
                conn.execute("DELETE FROM system_state WHERE key = ?", (_OUTAGE_PREFIX + key,))
            from app.audit.service import AuditService
            AuditService().log_info(source="offline", message=f"Ausfall nicht weiter verfolgt: {entry.get('module', key)} wurde seit Tagen nicht mehr abgefragt.")
        except Exception:
            pass


def _fmt_local(dt: datetime) -> str:
    return dt.astimezone().strftime("%d.%m. %H:%M")


def _fmt_duration(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return "unter 1 Min"
    h, m = divmod(minutes, 60)
    d, h = divmod(h, 24)
    parts = ([f"{d} Tg"] if d else []) + ([f"{h} Std"] if h else []) + ([f"{m} Min"] if m or not (d or h) else [])
    return " ".join(parts)


def mark_ok(key: str) -> None:
    """Abruf erfolgreich, ohne Daten zu speichern (z.B. Sprachmodell) —
    schließt nur einen offenen Ausfall."""
    if _outages is None or key in _outages:
        _close_outage(key)


def mark_failed(key: str, module: str, target: str, error: str = "", require_history: bool = True) -> None:
    """Abruf für ``key`` ist fehlgeschlagen. Beim ersten Mal wird der Ausfall
    mit Beginn, Modul und Ziel festgehalten und protokolliert; weitere
    Fehlschläge desselben Ausfalls kosten nur einen Speicherzugriff."""
    with _lock:
        outages = _load_outages()
        _forget_old(outages)
        if key in outages:
            now = datetime.now(timezone.utc)
            if _age(outages[key].get("last") or outages[key].get("since"), now) >= _CONFIRM_S:
                outages[key] = {**outages[key], "last": now.isoformat(timespec="seconds")}
                try:
                    with get_connection() as conn:
                        write_state(conn, _OUTAGE_PREFIX + key, outages[key])
                except Exception:
                    pass
            return
        if key in _never_good:
            return
        if require_history and key not in _written:
            try:
                with get_connection() as conn:
                    had_data = read_state(conn, _PREFIX + key) is not None
            except Exception:
                had_data = False
            if not had_data:
                _never_good.add(key)
                return
        now = datetime.now(timezone.utc)
        entry = {"since": now.isoformat(timespec="seconds"), "module": module,
                 "target": target, "error": (error or "")[:160]}
        outages[key] = entry
        forgotten.discard(key)
    try:
        with get_connection() as conn:
            write_state(conn, _OUTAGE_PREFIX + key, entry)
        from app.audit.service import AuditService
        AuditService().log_warn(
            source="offline",
            message=f"Offline: {module} – Ziel {target} nicht erreichbar seit {_fmt_local(now)} Uhr"
                    + (f" ({entry['error']})" if entry["error"] else "")
                    + ". Angezeigt wird der letzte Stand.",
        )
    except Exception:
        pass


def _close_outage(key: str) -> None:
    with _lock:
        outages = _load_outages()
        entry = outages.pop(key, None)
    if not entry:
        return
    try:
        since = datetime.fromisoformat(entry["since"])
        end = datetime.now(timezone.utc)
        seconds = round((end - since).total_seconds())
        with get_connection() as conn:
            conn.execute("DELETE FROM system_state WHERE key = ?", (_OUTAGE_PREFIX + key,))
            history = read_state(conn, _HISTORY_KEY, [])
            history = history if isinstance(history, list) else []
            cutoff = (end - timedelta(days=_HISTORY_DAYS)).isoformat(timespec="seconds")
            history = [h for h in history if isinstance(h, dict) and str(h.get("until", "")) >= cutoff]
            history.append({"key": key, "module": entry.get("module", key), "target": entry.get("target", ""),
                            "error": entry.get("error", ""), "since": entry["since"],
                            "until": end.isoformat(timespec="seconds"), "seconds": seconds})
            write_state(conn, _HISTORY_KEY, history[-_HISTORY_MAX:])
        from app.audit.service import AuditService
        AuditService().log_info(
            source="offline",
            message=f"Wieder online: {entry.get('module', key)} – Ziel {entry.get('target', '?')}; "
                    f"offline von {_fmt_local(since)} bis {_fmt_local(end)} Uhr "
                    f"(Dauer {_fmt_duration((end - since).total_seconds())})"
                    + (f"; Fehler: {entry['error']}" if entry.get("error") else ""),
        )
    except Exception:
        pass


def outage_report(days: int = _HISTORY_DAYS) -> dict[str, Any]:
    """Offene und beendete Ausfälle der letzten ``days`` Tage (neueste zuerst)."""
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).isoformat(timespec="seconds")
    try:
        with get_connection() as conn:
            history = read_state(conn, _HISTORY_KEY, [])
    except Exception:
        history = []
    closed = [h for h in (history if isinstance(history, list) else [])
              if isinstance(h, dict) and str(h.get("until", "")) >= cutoff]
    closed.sort(key=lambda h: h.get("since", ""), reverse=True)
    current = []
    for key, e in open_outages().items():
        try:
            secs = round((now - datetime.fromisoformat(e["since"])).total_seconds())
        except (KeyError, ValueError):
            secs = None
        current.append({"key": key, "module": e.get("module", key), "target": e.get("target", ""),
                        "error": e.get("error", ""), "since": e.get("since"), "until": None, "seconds": secs})
    current.sort(key=lambda h: h.get("since") or "", reverse=True)
    total = sum(h.get("seconds") or 0 for h in closed)
    return {"days": days, "open": current, "closed": closed, "count": len(closed), "total_seconds": total}


def open_outages() -> dict[str, dict[str, Any]]:
    """Aktuell offene Ausfälle (für Status/Tests)."""
    with _lock:
        _forget_old(_load_outages())
        return dict(_load_outages())


def remember(key: str, data: Any) -> None:
    """Speichert ``data`` als letzten gültigen Stand und beendet einen offenen
    Ausfall für ``key``. Fehler werden ignoriert."""
    _never_good.discard(key)
    if _outages is None or key in _outages:
        _close_outage(key)
    try:
        blob = json.dumps(data, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return
    digest = hashlib.sha256(blob.encode()).hexdigest()
    now = time.time()
    with _lock:
        prev = _written.get(key)
        if prev and prev[0] == digest and now - prev[1] < _REWRITE_SECONDS:
            return
        _written[key] = (digest, now)
    try:
        with get_connection() as conn:
            write_state(conn, _PREFIX + key, {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "data": json.loads(blob),
            })
    except Exception:
        with _lock:
            _written.pop(key, None)


def recall(key: str, max_age_s: float) -> Any | None:
    """Letzter Stand, höchstens ``max_age_s`` alt — als Dict ergänzt um
    ``stale: True`` und ``as_of`` (ISO-UTC). Sonst ``None``."""
    try:
        with get_connection() as conn:
            entry = read_state(conn, _PREFIX + key)
    except Exception:
        return None
    if not isinstance(entry, dict) or "data" not in entry:
        return None
    try:
        at = datetime.fromisoformat(entry["at"])
    except (KeyError, TypeError, ValueError):
        return None
    if (datetime.now(timezone.utc) - at).total_seconds() > max_age_s:
        return None
    data = entry["data"]
    if isinstance(data, dict):
        data = {**data, "stale": True, "as_of": entry["at"]}
    return data
