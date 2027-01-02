"""Push aufs Handy bei Kamera-Ereignissen. Jede Person wählt je Kamera selbst, anfangs ist alles aus."""
from __future__ import annotations

import threading
import time
from typing import Any

from . import events as E

KEY = "camera_push"
_lock = threading.RLock()
_sent: dict[tuple[str, int], set[str]] = {}      # (Person, Eintrag) → gemeldete Arten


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


def _target(camera: str, event_id: int) -> dict[str, str]:
    """``at``: Gleich nach der Meldung zeigt die App ab 1.21.0 die Kamera live, später das Bild zum Eintrag."""
    return {"open": "cameras", "camera": camera, "event": str(event_id), "at": str(int(time.time()))}


def _holiday(kinds: set[str], camera: str) -> set[str]:
    try:
        from app.modules.plus import holiday
        return holiday.camera_wants(kinds, camera)
    except Exception:  # noqa: BLE001 — die übrigen Meldungen gehen trotzdem raus
        return set()


def _due(who: str, event_id: int, hit: set[str], kinds: set[str]) -> bool:
    """Jeder Besuch meldet sich, eine Sperrzeit gibt es nicht (29.12.2026: sonst fehlt zu viel). Derselbe Besuch noch einmal nur für etwas Neues,
    erst Bewegung, dann Person. ``who``: Person oder ``*`` für alle Handys gemeinsam."""
    with _lock:
        told = _sent.get((who, event_id), set())
        if told and not hit - told - {"motion"}:
            return False
        if len(_sent) > 500:
            for old in list(_sent)[:250]:
                del _sent[old]
        _sent[(who, event_id)] = told | kinds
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
        return send_notification(name, text(extra), channel="notifications", data=_target(camera, event_id)) if _due("*", event_id, extra, extra) else 0
    for key, who in people.items():
        # Im Urlaub bekommt alles Wichtige, wer sich überhaupt für Kameras interessiert
        hit = kinds & set((who.get("cameras") or {}).get(camera) or []) | (extra if who.get("cameras") else set())
        if not hit or who.get("away") and presence.is_home(who.get("name")) is True:
            continue
        if not _due(key, event_id, hit, kinds):
            continue
        sent += send_notification(name, said or text(kinds), channel="notifications", person=who.get("name"), only_own=True,
                                  data=_target(camera, event_id))
    return sent
