"""Reinigung für einen Roboter, der gerade nicht erreichbar ist: vormerken statt verlieren.

Home Assistant nimmt Befehle auch für ein nicht erreichbares Gerät an und lässt sie fallen. Display und App
zeigten darum „Reinigung gestartet“, obwohl nichts geschah. Jetzt wartet der Auftrag wie bei der Sprache bis zu
einen Tag (``device_online`` mit ``action``) und fährt los, sobald der Roboter wieder da ist. Je Roboter wartet
höchstens ein Auftrag von Display oder App, der neueste zählt."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

NIGHT = (22, 7)
_BODY = ("entity_id", "segments", "cleaning_mode_option", "cleaning_times", "suction_level", "water_volume")


def unreachable(entity_id: str) -> bool:
    from .online import _gone_state
    try:
        return _gone_state(entity_id)[0] is True
    except Exception:  # noqa: BLE001
        return False


def _name(entity_id: str) -> str:
    from app.services import equipment
    try:
        cfg = equipment.config()
        for r in equipment.robots(cfg) + equipment.robots(cfg, "lawn_mower"):
            if r.get("entity_id") == entity_id and r.get("name"):
                return str(r["name"])
    except Exception:  # noqa: BLE001
        pass
    return entity_id.partition(".")[2].replace("_", " ").title() or "Der Roboter"


def _job(body: dict[str, Any]) -> str:
    """„Flur, Küche (Nur saugen)“."""
    from app.services import equipment
    vc = ((equipment.config().get("robots") or {}).get("vacuum_configs") or {}).get(body.get("entity_id")) or {}
    wanted = {str(s) for s in body.get("segments") or []}
    rooms = ", ".join(str(r.get("name")) for r in vc.get("rooms") or [] if str(r.get("id")) in wanted) or "Reinigung"
    mode = next((str(m.get("label") or "") for m in vc.get("modes") or [] if m.get("cleaning_mode_option") == body.get("cleaning_mode_option")), "")
    mode = "".join(c for c in mode if c.isalnum() or c in " &-").strip(" &-")
    return f"{rooms} ({mode})" if mode else rooms


def waiting() -> dict[str, dict[str, Any]]:
    """{entity_id: {id, text}} der vorgemerkten Reinigungen."""
    from .service import active
    return {w["params"]["entity_id"]: {"id": w["id"], "text": str(w["text"]).partition(": ")[2] or str(w["text"])}
            for w in active() if w["kind"] == "device_online" and (w["params"].get("action") or {}).get("type") == "robot_clean"}


def drop(entity_id: str) -> int:
    from .service import active, cancel_id
    return sum(cancel_id(w["id"]) for w in active() if w["kind"] == "device_online" and w["params"].get("action")
               and w["params"].get("entity_id") == entity_id)


def clean(body: dict[str, Any], person: str | None = None) -> dict[str, Any]:
    """Reinigung starten oder, wenn der Roboter weg ist, vormerken (``deferred``)."""
    from app.services.robot_service import RobotService

    from . import service as ws
    entity = str(body.get("entity_id") or "")
    if not entity or not body.get("segments") or not unreachable(entity):
        res = RobotService().clean_segments(body)
        if res.get("ok"):
            drop(entity)                    # sonst führe er später noch einmal
        return res
    name = _name(entity)
    try:
        drop(entity)
        ws.defer_until_online({"type": "robot_clean", "label": "Reinigung", "name": name, **{k: body[k] for k in _BODY if k in body}},
                              name, person, f"{name}: {_job(body)}")
    except ValueError as exc:
        return {"ok": False, "error": f"{name} ist gerade nicht erreichbar. {exc}"}
    return {"ok": False, "deferred": True, "error_kind": "unreachable",
            "error": f"{name} ist gerade nicht erreichbar. Ich merke mir den Auftrag und schicke ihn los, sobald er wieder da ist."}


def command(entity_id: str, cmd: str) -> dict[str, Any]:
    """Start, Pause, Station: bei einem nicht erreichbaren Roboter ehrlich ablehnen."""
    from app.services.robot_service import RobotService
    if unreachable(entity_id):
        return {"ok": False, "entity_id": entity_id, "command": cmd, "error_kind": "unreachable", "error": f"{_name(entity_id)} ist gerade nicht erreichbar."}
    return RobotService().command(entity_id, cmd)


def sleeps(w: dict[str, Any], local: datetime) -> bool:
    """Nachts nicht losfahren, außer der Auftrag kam selbst in dieser Nacht."""
    if NIGHT[1] <= local.hour < NIGHT[0]:
        return False
    begin = local.replace(hour=NIGHT[0], minute=0, second=0, microsecond=0) - timedelta(days=0 if local.hour >= NIGHT[0] else 1)
    return datetime.fromisoformat(w["created_at"]) < begin


def tell_expired(now: datetime | None = None) -> int:
    """Kam der Roboter einen Tag lang nicht wieder, sagt Erika das, statt den Auftrag still zu vergessen."""
    import json

    from .service import _conn, _row
    now = now or datetime.now(timezone.utc)
    with _conn() as conn:
        rows = [_row(r) for r in conn.execute(
            "SELECT * FROM watches WHERE kind='device_online' AND fired_at IS NULL AND cancelled=0 AND expires_at <= ? AND expires_at > ?",
            (now.isoformat(), (now - timedelta(hours=6)).isoformat())).fetchall()]
        rows = [w for w in rows if w["params"].get("action") and not w["state"].get("told")]
        for w in rows:
            conn.execute("UPDATE watches SET state=? WHERE id=?", (json.dumps({**w["state"], "told": True}), w["id"]))
    from app.services.notification_service import NotificationService
    for w in rows:
        NotificationService().create_manual_notification(
            f"{w['text']}: nicht ausgeführt, {w['params'].get('name') or 'der Roboter'} war einen Tag lang nicht erreichbar.",
            entity_id=f"watch:{w['id']}", title="📌 Auftrag", quiet=True, channel="reminders", person=w.get("person_name"))
    return len(rows)
