"""Was die Roboter in letzter Zeit gemeldet haben, aus der gespeicherten Fehlerliste."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def since(svc: Any, robot: dict[str, Any], days: float) -> list[dict[str, Any]]:
    """Störungen der letzten Tage, neueste zuerst: ``code``, ``text``, ``at``, ``count``. Ohne reine Statusmeldungen."""
    start, out = datetime.now(timezone.utc) - timedelta(days=days), []
    for e in svc._read_local_error_history(robot["entity_id"], limit=60):
        try:
            at = datetime.fromisoformat(str(e["when"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if at >= start and e["severity"] != "ok":
            out.append({"code": str(e["raw_state"]), "text": svc._translate_error_state(e["raw_state"]), "at": at, "count": e.get("count", 1)})
    return out
