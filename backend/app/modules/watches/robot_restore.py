"""Nach der Fahrt am Roboter wieder einstellen, was vorher galt.

„Im Turbo Modus“ meint diesen einen Auftrag. Die Saugstufe steht aber am Gerät und bliebe sonst stehen, auch für
Fahrten aus der App des Herstellers. Ebenso „individuell je Raum“, das Erika für ihren Auftrag ausschalten muss."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection

_KEY = "robot_restore:"
SETTLE = timedelta(minutes=5)           # so lange nach dem Start gilt „steht an der Station“ noch nicht als fertig
GIVE_UP = timedelta(days=3)


def remember(robot: str, entity_id: str, before: str, now: str, attr: str = "") -> None:
    """``before`` galt vorher, ``now`` stellt Erika ein. Bei mehreren Aufträgen nacheinander zählt der erste Stand."""
    if not before or before == now or before.lower() in ("unavailable", "unknown", "none"):
        before = ""
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM system_state WHERE key=?", (_KEY + robot,)).fetchone()
        data: dict[str, Any] = json.loads(row["value"]) if row else {"items": {}}
        old = data["items"].get(entity_id)
        if not old and not before:
            return
        data["items"][entity_id] = {"before": old["before"] if old else before, "now": now, "attr": attr}
        data["at"] = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT OR REPLACE INTO system_state(key, value) VALUES (?, ?)", (_KEY + robot, json.dumps(data)))


def forget(robot: str, entity_id: str) -> None:
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM system_state WHERE key=?", (_KEY + robot,)).fetchone()
        data = json.loads(row["value"]) if row else {"items": {}}
        if data["items"].pop(entity_id, None) is None:
            return
        if data["items"]:
            conn.execute("UPDATE system_state SET value=? WHERE key=?", (json.dumps(data), _KEY + robot))
        else:
            conn.execute("DELETE FROM system_state WHERE key=?", (_KEY + robot,))


def check(ha: Any = None, now: datetime | None = None) -> int:
    """Wer fertig an der Station steht, bekommt seine Einstellungen zurück. Was inzwischen jemand anders gestellt hat, bleibt."""
    with get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM system_state WHERE key LIKE ?", (_KEY + "%",)).fetchall()
    if not rows:
        return 0
    from . import robot_after
    if ha is None:
        from app.services.homeassistant_service import HomeAssistantService
        ha = HomeAssistantService()
    now, done = now or datetime.now(timezone.utc), 0
    for row in rows:
        robot, data = row["key"][len(_KEY):], json.loads(row["value"])
        age = now - datetime.fromisoformat(data["at"])
        if age < SETTLE or robot_after.busy(robot, ha) is not False and age < GIVE_UP:
            continue
        left = {}
        # erst die Stufe, dann der Schalter: der sperrt die Stufe wieder
        for eid, it in sorted(data["items"].items(), key=lambda x: x[0].startswith("switch.")):
            if age >= GIVE_UP:
                break
            st = ha.get_state(eid) or {}
            is_now = str((st.get("attributes") or {}).get(it["attr"]) if it["attr"] else st.get("state") or "")
            if is_now.lower() != it["now"].lower():
                continue
            if it["attr"]:
                ok = ha.call_service("vacuum", "set_fan_speed", {"entity_id": eid, "fan_speed": it["before"]})
            elif eid.startswith("switch."):
                ok = ha.call_service("switch", f"turn_{it['before']}", {"entity_id": eid})
            else:
                ok = ha.call_service("select", "select_option", {"entity_id": eid, "option": it["before"]})
            done += bool(ok)
            if not ok:
                left[eid] = it
        with get_connection() as conn:
            if left:
                conn.execute("UPDATE system_state SET value=? WHERE key=?", (json.dumps({**data, "items": left}), row["key"]))
            else:
                conn.execute("DELETE FROM system_state WHERE key=?", (row["key"],))
    return done
