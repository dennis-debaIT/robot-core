"""„Sag Bescheid, wenn Berta wieder online ist / offline geht“: nur melden, nichts losschicken.

Ein Gerät gilt erst als zurück, wenn es ``STEADY_S`` durchgehend erreichbar war. Bei Störungen in der Cloud
des Herstellers flackern Geräte auf (01.01.2027: nach anderthalb Stunden für knapp drei Minuten wieder da). Mit ``repeat`` meldet sich Erika nach jedem Ausfall."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

KIND, KIND_GONE = "device_online", "device_offline"
STEADY_S = 10 * 60
DAYS, DAYS_GONE, DAYS_REPEAT = 14, 30, 365
MINUTES, MINUTES_LONG = 5, 60
_I = re.IGNORECASE

_UP = (r"(?:online|erreichbar|verfügbar|verbunden|ansprechbar|einsatzbereit|betriebsbereit|startklar"
       r"|(?:am|im|ans|ins)\s+(?:netz|wlan|internet))")
_GONE = re.compile(rf"\b(?:nicht|nie)\s+(?:mehr\s+|länger\s+)?{_UP}\b|\boffline\b|\bunerreichbar\b"
                   r"|\bverbindung\s+(?:verlier\w*|abbricht|weg\s+ist)|\bkeine\s+verbindung\b|\bausf(?:ällt|allen)\b|\bausgefallen\b"
                   r"|\bnicht\s+mehr\s+(?:reagiert|antwortet|meldet)\b", _I)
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
        if domain not in _RANK or not all(re.search(rf"\b{re.escape(t)}\b", fn) for t in want.split()):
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


def check(w: dict[str, Any], now: datetime | None = None) -> bool:
    """Ein Durchlauf → gemeldet?"""
    from . import service as ws
    p, st = w["params"], w.get("state") or {}
    now = now or datetime.now(timezone.utc)
    if ws._robot_offline(p["entity_id"]):
        ws._note(w, "noch nicht erreichbar", rearm=bool(w.get("repeat")), state={})
        return False
    if not int(w.get("armed", 1)):
        ws._note(w, "erreichbar", state={})
        return False
    up = st.get("up") or now.isoformat()
    ws._note(w, "erreichbar, ich warte noch kurz ab", state={"up": up})
    if (now - datetime.fromisoformat(up)).total_seconds() < STEADY_S:
        return False
    said = re.search(r"\b(?:erreichbar|online)\b", str(w["text"]), _I)
    return ws._fire(w, "" if said else f"{p.get('name')} ist wieder erreichbar")


# ── Ausfall ────────────────────────────────────────────────────────────

_SPAN = re.compile(r"\b(?P<n>\d{1,4}|eine[rn]?|zwei|drei|vier|fünf|sechs|zehn|zwölf|fünfzehn|zwanzig|dreißig|halbe[n]?)\s+(?:(?P<half>halbe[n]?)\s+)?(?P<u>minuten?|stunden?|tage?n?)\b", _I)
_NUM = {"ein": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "zehn": 10, "zwölf": 12, "fünfzehn": 15, "zwanzig": 20, "dreißig": 30}


def minutes_in(text: str) -> int:
    """„länger als zwei Stunden“ → 120, „längere Zeit“ → 60, sonst 5."""
    if m := _SPAN.search(text):
        word = m["n"].lower()
        n = 0.5 if m["half"] or word.startswith("halb") else float(word) if word.isdigit() else float(_NUM.get(word) or 1)
        unit = m["u"].lower()
        return int(max(1, min(7 * 1440, n * (1 if unit.startswith("min") else 60 if unit.startswith("st") else 1440))))
    return MINUTES_LONG if re.search(r"\b(?:lang|lange|länger\w*)\b", _NOT_GONE.sub(" ", text), _I) else MINUTES


def span(minutes: int) -> str:
    if minutes % 1440 == 0:
        return "einen Tag" if minutes == 1440 else f"{minutes // 1440} Tage"
    if minutes % 60 == 0:
        return "eine Stunde" if minutes == 60 else f"{minutes // 60} Stunden"
    return "eine Minute" if minutes == 1 else f"{minutes} Minuten"


def _gone_state(entity_id: str) -> tuple[bool | None, str | None]:
    """(weg?, seit wann). None: Home Assistant antwortet nicht, über das Gerät sagt das nichts."""
    from app.services.homeassistant_service import HomeAssistantService
    raw = HomeAssistantService().get_state(entity_id) or {}
    if not raw.get("state"):
        return None, None
    return str(raw["state"]).lower() == "unavailable", raw.get("last_changed")


def add_gone(entity_id: str, name: str, person: str | None, minutes: int, *, repeat: bool = False, text: str = "") -> str:
    """→ "new" | "known" | "gone" (ist schon weg)."""
    from . import service as ws
    if _gone_state(entity_id)[0] and not repeat:
        return "gone"
    for w in ws.active():
        p = w["params"]
        if w["kind"] == KIND_GONE and p.get("entity_id") == entity_id and (w.get("person_name") or None) == (person or None) \
                and int(p.get("minutes") or 0) == minutes and bool(w["repeat"]) >= repeat:
            return "known"
    ws.create(KIND_GONE, {"entity_id": entity_id, "name": name, "minutes": minutes}, text or f"{name} ist nicht erreichbar", person,
              days=DAYS_REPEAT if repeat else DAYS_GONE, repeat=repeat)
    return "new"


def check_gone(w: dict[str, Any], now: datetime | None = None) -> bool:
    from . import service as ws
    p, st = w["params"], w.get("state") or {}
    away, changed = _gone_state(p["entity_id"])
    if away is None:
        return False
    if not away:
        ws._note(w, "erreichbar", rearm=bool(w.get("repeat")), state={})
        return False
    now = now or datetime.now(timezone.utc)
    since = st.get("since")
    if not since:
        try:
            since = min(now, datetime.fromisoformat(str(changed).replace("Z", "+00:00"))).isoformat()
        except (TypeError, ValueError):
            since = now.isoformat()
    ws._note(w, "nicht erreichbar", state={"since": since})
    at = datetime.fromisoformat(since)
    if not int(w.get("armed", 1)) or (now - at).total_seconds() < int(p.get("minutes") or MINUTES) * 60:
        return False
    said = f"{p.get('name')} ist seit {at.astimezone():%H:%M} Uhr nicht erreichbar"
    own = str(w["text"]) == f"{p.get('name')} ist nicht erreichbar"
    return ws._fire({**w, "text": said} if own else w, "" if own else said)
