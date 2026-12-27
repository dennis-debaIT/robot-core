"""Push aufs Handy bei Kamera-Ereignissen. Jede Person wählt je Kamera selbst, anfangs ist alles aus."""
from __future__ import annotations

import threading
import time
from typing import Any

from . import events as E

KEY = "camera_push"
QUIET_S = 300               # je Person und Kamera, damit Kinder im Garten kein Dauerfeuer auslösen
_lock = threading.RLock()
_sent: dict[tuple[str, str], tuple[float, int, set[str]]] = {}     # (Person, Kamera) → (wann, Eintrag, gemeldete Arten)


def _load() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        d = read_state(conn, KEY, {}) or {}
    return d if isinstance(d, dict) else {}


def wishes(person: str) -> dict[str, Any]:
    d = _load().get(person.lower()) or {}
    return {"cameras": dict(d.get("cameras") or {}), "away": bool(d.get("away"))}


def change(person: str, camera: str = "", kind: str = "", on: bool = False, away: bool | None = None) -> None:
    from app.database.db import get_connection, write_state
    with _lock:
        d = _load()
        mine = d.setdefault(person.lower(), {})
        mine["name"] = person
        if away is not None:
            mine["away"] = bool(away)
        else:
            have = set((mine.setdefault("cameras", {})).get(camera) or [])
            have = have | {kind} if on else have - {kind}
            mine["cameras"][camera] = [k for k in E.KINDS if k in have]
        with get_connection() as conn:
            write_state(conn, KEY, d)


def text(kinds: set[str]) -> str:
    return {"Geklingelt": "Es hat geklingelt.", "Bewegung": "Bewegung erkannt."}.get(t := E.title(kinds)) or f"{t} erkannt."


def notify(event_id: int, camera: str, name: str) -> int:
    """Wer das wollte, bekommt eine Meldung je Besuch. Darf mehrfach laufen, etwa wenn die Art erst später feststeht."""
    from app.modules.presence import service as presence
    from app.services import premium
    from app.services.push_service import send_notification
    kinds = E.kinds_of(event_id)
    if not kinds or not premium.has(E.FEATURE):
        return 0
    sent = 0
    for key, who in _load().items():
        hit = kinds & set((who.get("cameras") or {}).get(camera) or [])
        if not hit or who.get("away") and presence.is_home(who.get("name")) is True:
            continue
        with _lock:
            at, row, told = _sent.get((key, camera), (0.0, 0, set()))
            fresh = at and time.monotonic() - at < QUIET_S
            if "ring" in hit:
                if row == event_id and "ring" in told:
                    continue
            elif (fresh or row == event_id) and not (hit - told - {"motion"}):
                continue
            _sent[(key, camera)] = (time.monotonic(), event_id, (told if fresh or row == event_id else set()) | kinds)
        sent += send_notification(name, text(kinds), channel="notifications", person=who.get("name"), only_own=True,
                                  data={"open": "cameras", "camera": camera})
    return sent
