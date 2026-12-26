"""Wie das Licht vor dem letzten Befehl war: „… und nun wieder wie vorher“.

Das Modell antwortete „dann bleibt das Licht im Flur bei 2 %“, der Flur stand weiter auf 100 % (26.12.2026)."""
from __future__ import annotations

import re
import threading
import time
from typing import Any

_I = re.IGNORECASE
KEEP_S = 2 * 3600
STEP_S = 5 * 60
_lock = threading.Lock()
_last: dict[str, Any] = {"at": 0.0, "lights": []}

_BACK = re.compile(r"\bwie\s+(?:es\s+|das\s+|sie\s+)?(?:vorher|davor|zuvor|vorhin|(?:gerade\s+)?eben)\b|\b(?:(?:vor|vorher)ige[nr]?|alte[nr]?|letzte[nr]?)\s+(?:einstellung|helligkeit|stand|zustand|licht\w*|wert)\b"
                   r"|^\W*(?:(?:und|nun|jetzt|bitte|dann|mach|stell|das|es|licht|wieder|doch)\W+)*(?:zurück|rückgängig)(?:\s*(?:stellen|setzen|machen|bitte))*\W*$", _I)
_ELSE = re.compile(r"\b(?:timer|wecker|liste|termin\w*|erinner\w*|radio|musik|sender|heizung|temperatur|auto|roboter|charakter|stimme|laut\w*|leise\w*|wetter|preis\w*|spiel\w*|display|fahr\w*|schick\w*|warum|wieso|was|wer|wann|nicht)\b|\?\s*$", _I)


# „Auf welcher Stufe war es vorher?“: Erika hatte den Wert gemerkt und sagte trotzdem, sie wisse ihn nicht
_ASK = re.compile(r"\b(?:welche[rsnm]?\s+(?:stufe|helligkeit|einstellung|prozent\w*|wert|farbe|stand)|wie\s*(?:hell|dunkel|stark|viele?\s+prozent)|wie\s+(?:war|stand|waren)|(?:war|waren|brannte\w*)\b.*\b(?:an|aus))\b", _I)
_BEFORE = re.compile(r"\b(?:war|waren|stand|standen|brannte\w*|eingestellt)\b.*\b(?:vorher|davor|zuvor|vorhin|eben)\b|\b(?:vorher|davor|zuvor|vorhin|eben)\b.*\b(?:war|waren|stand|standen|eingestellt)\b", _I)
_ELSE_ASK = re.compile(r"\b(?:timer|wecker|radio|musik|sender|heizung|temperatur|auto|akku|roboter|stimme|laut\w*|leise\w*|wetter|preis\w*|warum|wieso|wer|wann)\b", _I)


def asks_before(text: str) -> bool:
    t = " ".join((text or "").split())
    return 0 < len(t.split()) <= 12 and bool(_ASK.search(t) and _BEFORE.search(t)) and not _ELSE_ASK.search(t)


def wants_back(text: str) -> bool:
    t = " ".join((text or "").split())
    return 0 < len(t.split()) <= 14 and bool(_BACK.search(t)) and not _ELSE.search(t)


def remember(targets: list[dict[str, Any]], lights: list[dict[str, Any]], step: bool = False) -> None:
    """Vor dem Schalten aufrufen. ``targets``/``lights`` aus ``get_lights``. Bei „heller, heller“ bleibt der erste Zustand der alte."""
    known = {x["entity_id"]: x for x in lights if x.get("entity_id")}
    rows: dict[str, dict[str, Any]] = {}
    for x in targets:
        parts = [known[m] for m in x.get("members") or [] if m in known] or [x]
        for p in parts:
            state = str(p.get("state")).lower()
            if state not in ("on", "off"):
                continue
            data: dict[str, Any] = {}
            if state == "on" and p.get("brightness_pct"):
                data["brightness_pct"] = p["brightness_pct"]
                if p.get("color_mode") == "color_temp" and p.get("color_temp_kelvin"):
                    data["color_temp_kelvin"] = p["color_temp_kelvin"]
                elif p.get("color_mode") in ("hs", "rgb", "xy", "rgbw", "rgbww") and p.get("rgb_color"):
                    data["rgb_color"] = list(p["rgb_color"])
            rows[p["entity_id"]] = {"entity": p["entity_id"], "name": str(x.get("name") or "").strip(), "on": state == "on", "data": data}
    if not rows:
        return
    with _lock:
        same = {r["entity"] for r in _last["lights"]} == set(rows)
        if step and same and time.time() - _last["at"] < STEP_S:
            _last["at"] = time.time()
            return
        _last.update(at=time.time(), lights=list(rows.values()))


def changed_at() -> float:
    return float(_last["at"])


def _said(rows: list[dict[str, Any]]) -> str:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r["name"], []).append(r)
    parts = []
    for name, group in groups.items():
        levels = {(r["on"], r["data"].get("brightness_pct")) for r in group}
        on, pct = next(iter(levels))
        parts.append(f"{name} {'wie vorher' if len(levels) > 1 else 'aus' if not on else f'auf {pct}%' if pct else 'an'}")
    return f"Licht {parts[0]}." if len(parts) == 1 else "Lichter wieder wie vorher: " + ", ".join(parts) + "."


def describe(text: str = "", ha: Any = None) -> str | None:
    """„Das Licht Flur war vorher auf 40%.“ None: nichts gemerkt."""
    with _lock:
        rows = list(_last["lights"]) if time.time() - _last["at"] < KEEP_S else []
    if not rows:
        return None
    if re.search(r"\b(?:im|in\s+der|in)\s+[\wäöüß]{3,}", text, _I):
        if ha is None:
            from app.search.providers.homeassistant import HomeAssistantProvider
            ha = HomeAssistantProvider()
        if named := {n["name"].strip() for n in ha._find_lights(text.lower(), ha.get_lights())}:
            rows = [r for r in rows if r["name"] in named]
            if not rows:
                return "In dem Raum habe ich zuletzt nichts geschaltet, deshalb weiß ich nicht, wie es vorher war."
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r["name"], []).append(r)
    parts = []
    for name, group in groups.items():
        on = [r for r in group if r["on"]]
        pct = sorted({r["data"]["brightness_pct"] for r in on if r["data"].get("brightness_pct")})
        level = "aus" if not on else "an" if not pct else f"auf {pct[0]}%" if pct[-1] - pct[0] <= 2 else f"zwischen {pct[0]}% und {pct[-1]}%"
        some = f", {len(on)} von {len(group)} Lampen an" if on and len(on) < len(group) else ""
        parts.append((name, level + some))
    said = f"Das Licht {parts[0][0]} war vorher {parts[0][1]}" if len(parts) == 1 else "Vorher war es so: " + "; ".join(f"{n} {v}" for n, v in parts[:6])
    return said + ". Sag „wieder wie vorher“, dann stelle ich es zurück."


def restore(text: str = "", ha: Any = None) -> str | None:
    """Stellt den gemerkten Zustand her. Wird ein Raum genannt („nur im Flur“), nur dort. None: nichts gemerkt."""
    with _lock:
        rows = list(_last["lights"]) if time.time() - _last["at"] < KEEP_S else []
    if not rows:
        return None
    if ha is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
    lights = ha.get_lights()
    if re.search(r"\b(?:im|in\s+der|in)\s+[\wäöüß]{3,}", text, _I) and (named := {n["name"].strip() for n in ha._find_lights(text.lower(), lights)}):
        rows = [r for r in rows if r["name"] in named]
        if not rows:
            return "In dem Raum habe ich zuletzt nichts geschaltet, deshalb weiß ich nicht, wie es vorher war."
    ids = {r["entity"] for r in rows}
    now = [{**x, "name": next(r["name"] for r in rows if r["entity"] == x["entity_id"]), "members": []} for x in lights if x["entity_id"] in ids]
    ok = [bool(ha.call_service(r["entity"].split(".")[0], "turn_on" if r["on"] else "turn_off", {"entity_id": r["entity"], **(r["data"] if r["on"] else {})})) for r in rows]
    if not all(ok):
        return "Das hat leider nicht geklappt, die Lichter haben nicht reagiert." if not any(ok) else "Nicht alle Lichter haben reagiert. Sag mir bitte, welches noch falsch steht."
    remember(now, now)                       # „wieder wie vorher“ geht dann auch zurück
    return _said(rows)
