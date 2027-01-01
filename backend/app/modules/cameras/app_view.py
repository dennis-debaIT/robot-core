"""Kameraprotokoll und Push-Wünsche für die Companion-App, zu Hause und unterwegs. Bilder stehen hier nur als Kennung, geholt werden sie über ``pictures.bundle``."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import events as E, live, pictures, push, story, vision


class CameraError(ValueError):
    pass


def _need(person: str | None) -> str:
    if not person:
        from app.services.app_settings import NO_PERSON
        raise CameraError(NO_PERSON)
    return person


def view(person: str | None, camera: str = "", days: Any = 7) -> dict[str, Any]:
    from app.brain.tools import local_tz
    from app.modules.presence import service as presence
    from app.services import door_events, premium
    from app.services.integration_config_service import IntegrationConfigService
    who = _need(person)
    cfg = IntegrationConfigService().get_config()
    states = door_events.states()
    cams = E.cameras(cfg, states)
    if camera and not any(c["entity_id"] == camera for c in cams):
        raise CameraError("Diese Kamera gibt es nicht mehr.")
    now_states = {s.get("entity_id"): s for s in states}
    video = {c["entity_id"]: live.able(now_states.get(c["entity_id"])) for c in cams}
    if not premium.has(E.FEATURE):
        return {"locked": True, "live": True, "message": "Das Protokoll und Meldungen aufs Handy gehören zu Erika Plus.",
                "cameras": [{"entity_id": c["entity_id"], "name": c["name"], "video": video[c["entity_id"]]} for c in cams], "events": []}
    tz = local_tz()
    now = datetime.now(timezone.utc)
    today = now.astimezone(tz).date()
    wish = push.wishes(who)
    out = []
    for c in cams:
        if camera and c["entity_id"] != camera:
            continue
        got = E.rows(c["entity_id"], limit=1)
        can = E.possible(c, states, vision.wanted(cfg, c["entity_id"]), story.able(cfg, c["entity_id"]))
        out.append({"entity_id": c["entity_id"], "name": c["name"], "video": video[c["entity_id"]], "last": E.shown(got[0], tz, today) if got else None,
                    "push": [{"kind": k, "label": {"ring": "Klingeln", "motion": "Jede Bewegung"}.get(k) or E.LABEL[k],
                              "on": k in (wish["cameras"].get(c["entity_id"]) or [])} for k in can]})
    try:
        span = max(1, min(E.KEEP_DAYS, int(days or 7)))
    except (TypeError, ValueError):
        span = 7
    found = E.rows(camera, now - timedelta(days=span)) if camera else []
    events = [E.shown(r, tz, today) for r in found]
    if see_pictures := pictures.wanted(cfg):
        pictures.attach(events, tz)
    first = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return {"locked": False, "live": True, "cameras": out, "events": events, "pictures": see_pictures, "keep_days": E.KEEP_DAYS,
            "recap": story.for_app(cfg, cams, first) if not camera else None,
            "recap_yesterday": story.for_app(cfg, cams, first - timedelta(days=1)) if not camera else None, "recap_push": wish["recap"],
            "away": wish["away"] if presence.available() and presence.consented(who) else None}


def change(person: str | None, args: dict[str, Any]) -> dict[str, Any]:
    from app.services import door_events, premium
    from app.services.integration_config_service import IntegrationConfigService
    who = _need(person)
    if not premium.has(E.FEATURE):
        raise CameraError("Meldungen der Kameras aufs Handy gehören zu Erika Plus.")
    camera, kind = str(args.get("entity_id") or ""), str(args.get("kind") or "")
    if isinstance(args.get("away"), bool):
        push.change(who, away=args["away"])
    elif isinstance(args.get("recap"), bool):
        push.change(who, recap=args["recap"])
    else:
        cam = next((c for c in E.cameras(IntegrationConfigService().get_config(), door_events.states()) if c["entity_id"] == camera), None)
        if not cam or kind not in E.KINDS or not isinstance(args.get("on"), bool):
            raise CameraError("Die Angaben passen nicht.")
        push.change(who, camera, kind, args["on"])
    return view(who, camera)
