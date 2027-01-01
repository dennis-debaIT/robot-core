"""„Sag Bescheid, wenn Berta wieder online ist“: nur melden, nichts losschicken.

Ein Gerät gilt erst als zurück, wenn es zweimal nacheinander erreichbar war. Bei Störungen in der Cloud
des Herstellers flackern Geräte oft kurz auf. Mit ``repeat`` meldet sich Erika nach jedem Ausfall."""
from __future__ import annotations

import re
from typing import Any

KIND = "device_online"
SEEN = 2
DAYS, DAYS_REPEAT = 14, 365
_I = re.IGNORECASE

_UP = (r"(?:online|erreichbar|verfügbar|verbunden|ansprechbar|einsatzbereit|betriebsbereit|startklar"
       r"|(?:am|im|ans|ins)\s+(?:netz|wlan|internet))")
_GONE = re.compile(rf"\b(?:nicht|nie)\s+(?:mehr\s+|länger\s+)?{_UP}\b|\boffline\b|\bunerreichbar\b"
                   r"|\bverbindung\s+(?:verlier\w*|abbricht|weg\s+ist)|\bausfällt\b", _I)
_NOT_GONE = re.compile(r"\bnicht\s+(?:mehr|länger)\s+(?:offline|unerreichbar|weg|gestört|ausgefallen)\b", _I)
# Diese Wörter meinen immer die Verbindung …
_HARD = re.compile(rf"\b{_UP}\b|\b(?:wieder\s+)?(?:eine?\s+)?verbindung\s+(?:\w+\s+)?(?:hat|besteht|steht|da\s+ist)\b|\bwieder\s+(?:eine?\s+)?(?:verbindung|empfang|netz|wlan)\b"
                   r"|\b(?:störung|ausfall|problem\w*|serverproblem\w*)\b.*\b(?:vorbei|behoben|weg|beendet|gelöst|erledigt|vorüber|zu\s+ende)\b", _I)
# … diese nur, solange das Gerät wirklich weg ist („wieder da“ heißt sonst: zurück an der Station)
_SOFT = re.compile(r"\bwieder\b.*\b(?:da|zurück|an|bereit|geht|läuft|funktioniert|reagiert|antwortet|meldet|auftaucht|aufgetaucht|lebt|ok|okay|normal|benutzbar|nutzbar|steuerbar|fit)\b"
                   r"|\bwiederkommt\b|\bzurückmeldet\b", _I)


def wants_offline(text: str) -> bool:
    """„… wenn er offline geht“: das Gegenteil."""
    return bool(_GONE.search(text) and not _NOT_GONE.search(text))


def wants_online(text: str) -> str | None:
    """"hard" | "soft" | None."""
    if _NOT_GONE.search(text):
        return "hard"
    if _GONE.search(text) or re.search(r"\b(?:nicht|nie|kein\w*)\b", text, _I):
        return None
    return "hard" if _HARD.search(text) else "soft" if _SOFT.search(text) else None


_RANK = ("vacuum", "lawn_mower", "media_player", "camera", "climate", "cover", "lock", "light", "switch", "fan", "binary_sensor", "sensor")


def find_device(name: str, ha: Any = None) -> dict[str, Any] | None:
    """Passendes Gerät aus Home Assistant → {entity_id, name}. Gibt es denselben Namen zweimal, zählt das ausgefallene."""
    from . import service as ws
    want = ws._norm(name)
    if len(want) < 3:
        return None
    if ha is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
    best = None
    for s in ha._get("/states") or []:
        eid = str(s.get("entity_id") or "")
        domain = eid.split(".", 1)[0]
        label = str((s.get("attributes") or {}).get("friendly_name") or eid)
        fn = ws._norm(label)
        if domain not in _RANK or not all(re.search(rf"\b{re.escape(t)}", fn) for t in want.split()):
            continue
        up = str(s.get("state") or "").lower() not in ws._OFFLINE
        key = (fn != want, _RANK.index(domain), len(fn), up)
        if best is None or key < best[0]:
            best = (key, {"entity_id": eid, "name": label})
    return best[1] if best else None


def add(entity_id: str, name: str, person: str | None, *, repeat: bool = False, text: str = "") -> str:
    """Auftrag anlegen → "new" | "known" (läuft schon) | "up" (ist schon erreichbar)."""
    from . import service as ws
    up = not ws._robot_offline(entity_id)
    if up and not repeat:
        return "up"
    for w in ws.active():
        p = w["params"]
        if w["kind"] == KIND and p.get("entity_id") == entity_id and not p.get("action") and (w.get("person_name") or None) == (person or None) and bool(w["repeat"]) >= repeat:
            return "known"
    made = ws.create(KIND, {"entity_id": entity_id, "name": name}, text or f"{name} ist wieder erreichbar", person,
                     days=DAYS_REPEAT if repeat else DAYS, repeat=repeat)
    if up:
        ws.disarm(made["id"])                # erst nach dem nächsten Ausfall
    return "new"


def check(w: dict[str, Any]) -> bool:
    """Ein Durchlauf → gemeldet?"""
    from . import service as ws
    p, st = w["params"], w.get("state") or {}
    if ws._robot_offline(p["entity_id"]):
        ws._note(w, "noch nicht erreichbar", rearm=bool(w.get("repeat")), state={**st, "seen": 0})
        return False
    if not int(w.get("armed", 1)):
        ws._note(w, "erreichbar", state={**st, "seen": 0})
        return False
    seen = int(st.get("seen") or 0) + 1
    ws._note(w, "erreichbar", state={**st, "seen": seen})
    if seen < SEEN:
        return False
    said = re.search(r"\b(?:erreichbar|online)\b", str(w["text"]), _I)
    return ws._fire(w, "" if said else f"{p.get('name')} ist wieder erreichbar")
