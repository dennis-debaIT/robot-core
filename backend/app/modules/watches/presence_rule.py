"""Regeln, die an Gehen und Heimkommen hängen (``kind = "presence"``).

``params``: {event: away|home|all_home|any_home, who: Name klein oder "*", name, action?, dark?, daily?, from_h?, to_h?}"""
from __future__ import annotations

from datetime import datetime
from typing import Any

_WHAT = {"away": "nicht zu Hause", "home": "wieder zu Hause"}


def describe(p: dict[str, Any]) -> str:
    who, event = p.get("name"), p.get("event")
    if event == "all_home":
        text = "alle zu Hause sind"
    elif event == "any_home":
        text = "jemand nach Hause kommt"
    elif p.get("who") == "*":
        text = "niemand zu Hause ist"
    else:
        text = f"{who} {'nicht zu Hause ist' if event == 'away' else 'nach Hause kommt'}"
    return text + (" und es dunkel ist" if p.get("dark") else "")


def met(p: dict[str, Any]) -> bool | None:
    """Trifft die Bedingung gerade zu? ``None``: weiß ich nicht, dann passiert nichts."""
    from app.modules.presence import service as P
    known = P.people()
    event = p.get("event")
    if p.get("who") != "*":
        at = known.get(str(p.get("who")))
        return None if at is None else at is (event != "away")
    if not known or any(v is None for v in known.values()):
        return None
    if event == "any_home":
        return any(known.values())
    if event == "all_home":
        return all(known.values())
    return not any(known.values())


def someone_else_home() -> bool:
    """Wer keine App hat, zählt wenigstens dann, wenn Home Assistant die Person zu Hause sieht."""
    from importlib import import_module

    from app.modules.presence import service as P
    try:
        ha = import_module("app.skills.016_presence").ha_people()
    except Exception:  # noqa: BLE001
        return False
    mine = P.people()
    return any(at for name, at in ha.items() if name not in mine)


def dark() -> bool:
    from app.services.homeassistant_service import HomeAssistantService
    try:
        return str((HomeAssistantService().get_state("sun.sun") or {}).get("state") or "") != "above_horizon"
    except Exception:  # noqa: BLE001
        return True


def reason(p: dict[str, Any]) -> str:
    if p.get("who") == "*":
        return {"away": "Es ist niemand mehr zu Hause", "any_home": "Es ist jemand nach Hause gekommen"}.get(str(p.get("event")), "Alle sind zu Hause")
    return f"{p.get('name')} ist {_WHAT['away' if p.get('event') == 'away' else 'home']}"


def check(w: dict[str, Any], local: datetime) -> bool:
    """Einmal pro Minute. → ausgelöst?"""
    from . import service as ws
    p, armed = w["params"], bool(w.get("armed", 1))
    now = met(p)
    if now is None:
        return False
    if not now:
        if not armed:
            ws._note(w, None, rearm=True)
        return False
    if not armed:
        return False
    if p.get("from_h") is not None and not int(p["from_h"]) <= local.hour < int(p["to_h"]):
        return False
    day = local.date().isoformat()
    skip = p.get("daily") and (w.get("state") or {}).get("day") == day or p.get("dark") and not dark()
    if skip:
        ws.disarm(w["id"])
        return False
    if p.get("who") == "*" and p.get("event") == "away" and someone_else_home():
        return False
    if p.get("daily"):
        ws._note(w, None, state={"day": day})
    if w.get("repeat"):
        ws.extend(w["id"])
    return ws._fire(w, reason(p))
