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
    return {"cameras": dict(d.get("cameras") or {}), "away": bool(d.get("away")), "recap": bool(d.get("recap"))}


def recap_for() -> list[str]:
    """Wer abends den Tagesrückblick möchte."""
    return [str(d["name"]) for d in _load().values() if isinstance(d, dict) and d.get("recap") and d.get("name")]


def change(person: str, camera: str = "", kind: str = "", on: bool = False, away: bool | None = None, recap: bool | None = None) -> None:
    from app.database.db import get_connection, write_state
    with _lock:
        d = _load()
        mine = d.setdefault(person.lower(), {})
        mine["name"] = person
        if away is not None:
            mine["away"] = bool(away)
        elif recap is not None:
            mine["recap"] = bool(recap)
        else:
            have = set((mine.setdefault("cameras", {})).get(camera) or [])
            have = have | {kind} if on else have - {kind}
            mine["cameras"][camera] = [k for k in E.KINDS if k in have]
        with get_connection() as conn:
            write_state(conn, KEY, d)


def text(kinds: set[str]) -> str:
    if "package" in kinds:
        return "Jemand ist mit einem Paket da."
    return {"Geklingelt": "Es hat geklingelt.", "Bewegung": "Bewegung erkannt."}.get(t := E.title(kinds)) or f"{t} erkannt."


def _holiday(kinds: set[str], camera: str) -> set[str]:
    try:
        from app.modules.plus import holiday
        return holiday.camera_wants(kinds, camera)
    except Exception:  # noqa: BLE001 — die übrigen Meldungen gehen trotzdem raus
        return set()


def _once(camera: str, event_id: int, hit: set[str]) -> bool:
    """Für alle Handys gemeinsam: jeder Besuch einmal, Klingeln immer."""
    with _lock:
        at, row, told = _sent.get(("*", camera), (0.0, 0, set()))
        fresh = at and time.monotonic() - at < QUIET_S
        if row == event_id and not hit - told or fresh and row != event_id and "ring" not in hit:
            return False
        _sent[("*", camera)] = (time.monotonic(), event_id, (told if row == event_id else set()) | hit)
    return True


def notify(event_id: int, camera: str, name: str, said: str = "") -> int:
    """Wer das wollte, bekommt eine Meldung je Besuch. Darf mehrfach laufen, etwa wenn die Art erst später feststeht. ``said``: was die Bilder ergeben haben."""
    from app.modules.presence import service as presence
    from app.services import premium
    from app.services.push_service import send_notification
    kinds = E.kinds_of(event_id)
    if not kinds or not premium.has(E.FEATURE):
        return 0
    sent, extra, people = 0, _holiday(kinds, camera), _load()
    if extra and not any((who.get("cameras") or {}) for who in people.values()):
        return send_notification(name, text(extra), channel="notifications", data={"open": "cameras", "camera": camera, "event": str(event_id)}) if _once(camera, event_id, extra) else 0
    for key, who in people.items():
        # Im Urlaub bekommt alles Wichtige, wer sich überhaupt für Kameras interessiert
        hit = kinds & set((who.get("cameras") or {}).get(camera) or []) | (extra if who.get("cameras") else set())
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
        sent += send_notification(name, said or text(kinds), channel="notifications", person=who.get("name"), only_own=True,
                                  data={"open": "cameras", "camera": camera, "event": str(event_id)})
    return sent
