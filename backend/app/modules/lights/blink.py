"""Lampen als Zeichen blinken lassen. Danach ist alles wieder wie vorher.

Kaum eine Lampe meldet Home Assistant einen eigenen Blinkmodus, deshalb wird geschaltet. Steckdosen nicht: Was dahinter hängt, kann
davon Schaden nehmen. Der Takt bleibt langsam (unter einem Blitz pro Sekunde), das ist auch für empfindliche Menschen unbedenklich."""
from __future__ import annotations

import re
import threading
import time
from typing import Any

TIMES, MOST = 5, 10
PAUSE_S = 1.0
_busy: set[str] = set()
_lock = threading.Lock()
_I = re.IGNORECASE
_NUM = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10}
_COUNT = r"(?P<n>\d{1,2}|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn)\s*-?mal"
_ONOFF = re.compile(rf"\b(?:{_COUNT}|mehrfach|mehrmals|mehrere\s+male?|ein\s+paar\s*mal|immer\s+wieder|ständig|abwechselnd)\s+(?:an|ein)\s*-?\s*(?:und|/)\s*(?:wieder\s+)?aus\s*-?(?:\s*(?:gehen|geht|schalten|schaltet|machen|macht))?(?=\W|$)", _I)
_WORD = re.compile(r"\b(?:(?:auf|an)?blink\w*|(?:auf)?flacker\w*|aufleucht\w*|aufblitz\w*)\b", _I)


def words(text: str) -> str:
    """„mehrfach an und ausgehen“ → „blinken“"""
    return _ONOFF.sub(lambda m: f"{m['n'] + ' mal ' if m['n'] else ''}blinken", text)


def wanted(text: str) -> bool:
    return bool(_WORD.search(text))


def count(text: str) -> int:
    m = re.search(rf"\b{_COUNT}\b", text, _I)
    n = (_NUM.get(m["n"].lower()) or int(m["n"])) if m else TIMES
    return max(1, min(MOST, n))


def find(text: str) -> tuple[list[dict[str, Any]], str]:
    """(Lampen, Ablehnung)"""
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha = HomeAssistantProvider()
    lights = ha.get_lights()
    rest = re.sub(rf"\b{_COUNT}\b|\b(?:lass\w*|soll\w*|bitte|dann|mal|mehrfach|mehrmals|kurz|erika)\b", " ", _WORD.sub(" ", text), flags=_I).lower()
    hits = ha._find_lights(rest, lights)
    if not hits:
        return [], "Welche Lampe soll blinken? Sag mir bitte den Namen oder den Raum dazu."
    lamps = [x for x in hits if str(x["entity_id"]).startswith("light.")]
    if not lamps:
        return [], f"{' '.join(str(hits[0]['name']).split())} hängt an einer Steckdose, die lasse ich nicht blinken. Das könnte dem Gerät dahinter schaden."
    return lamps, ""


def names(lamps: list[dict[str, Any]]) -> str:
    return " und ".join(dict.fromkeys(" ".join(str(x["name"]).split()) for x in lamps))


def _before(x: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if str(x.get("state")).lower() != "on":
        return "turn_off", {}
    data: dict[str, Any] = {}
    if x.get("brightness_pct"):
        data["brightness_pct"] = x["brightness_pct"]
    if x.get("color_mode") == "color_temp" and x.get("color_temp_kelvin"):
        data["color_temp_kelvin"] = x["color_temp_kelvin"]
    elif x.get("color_mode") in ("hs", "rgb", "xy", "rgbw", "rgbww") and x.get("rgb_color"):
        data["rgb_color"] = list(x["rgb_color"])
    return "turn_on", data


def run(entity_ids: list[str], times: int = TIMES, wait: bool = False) -> bool:
    """Der erste Schaltvorgang läuft sofort, damit Erika weiß, ob die Lampe reagiert; der Rest im Hintergrund."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    ha = HomeAssistantProvider()
    lights = {x["entity_id"]: x for x in ha.get_lights()}
    with _lock:
        mine = [e for e in entity_ids if e.startswith("light.") and str((lights.get(e) or {}).get("state")).lower() in ("on", "off") and e not in _busy]
        _busy.update(mine)
    if not mine:
        return any(e in _busy for e in entity_ids)
    was_on = {e: str(lights[e]["state"]).lower() == "on" for e in mine}

    def put(on: bool) -> list[bool]:
        return [ha.call_service("light", "turn_on" if on else "turn_off", {"entity_id": e, **({"brightness_pct": 100} if on and lights[e].get("supports_brightness") else {})}) is not False for e in mine]

    first = not all(was_on.values())                     # ist sie an, geht sie zuerst aus, sonst sähe man das erste Blinken nicht
    try:
        ok = any(put(first))
    except BaseException:
        with _lock:
            _busy.difference_update(mine)
        raise

    def rest() -> None:
        try:
            on = first
            for _ in range(times * 2 - 1 if ok else 0):
                time.sleep(PAUSE_S)
                on = not on
                put(on)
            time.sleep(PAUSE_S if ok else 0)
        finally:
            for e in mine:
                service, data = _before(lights[e])
                ha.call_service("light", service, {"entity_id": e, **data})
            with _lock:
                _busy.difference_update(mine)

    if wait:
        rest()
    else:
        threading.Thread(target=rest, daemon=True, name="light-blink").start()
    return ok
