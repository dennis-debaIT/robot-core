"""„Sag Bescheid, wenn der Saugroboter fertig ist / es klingelt / das Auto voll ist“.

Das Modell suchte dafür ein Haushaltsgerät und fand nie eins. Fehlt das Gerät in diesem Haushalt, sagt Erika das."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_TELL = re.compile(r"\b(?:sag\w*|gib)\s+(?:(?:mir|uns)\s+)?(?:bitte\s+|dann\s+)*bescheid\b|\bmeld\w*\s+dich\b|\bbenachrichtig\w*\s+(?:mich|uns)\b|\berinner\w*\s+(?:mich|uns)\b", _I)
_IF = re.compile(r"\b(?:wenn|sobald)\b(?P<c>.*)$", _I)
_DONE = re.compile(r"\b(?:fertig|zurück|durch)\b", _I)
_ROBOT = re.compile(r"\b(?:\w*saugroboter|\w*sauger|roboter|mähroboter|mäher)\b", _I)
_RING = re.compile(r"\b(?:klingelt|geklingelt|klingel)\b|\bjemand\s+(?:an|vor)\s+der\s+(?:haus)?tür\b", _I)
_CAR_FULL = re.compile(r"\b(?:auto|wagen)\b.*\b(?:voll|geladen|aufgeladen)\b", _I)


_CAR_PCT = re.compile(r"\b(\d{1,3})\s*(?:%|prozent)", _I)
_CAR_HOME = re.compile(r"\b(?:nach\s+hause|heim|zu\s*hause|zurück|da)\b", _I)
_CAR_GONE = re.compile(r"\b(?:los|weg|ab)\s*(?:fährt|gefahren|ist)?\b", _I)


def car_watch(cond: str, cfg: dict, who: str | None) -> str | None:
    """„… wenn das Auto bei 80 Prozent ist / nach Hause kommt / losfährt“"""
    from app.modules.vehicles.service import VehicleService
    from app.modules.watches import service as ws
    from app.services import equipment
    if not equipment.vehicles(cfg):
        return None
    svc = VehicleService()
    items = [v for v in svc._vehicle_configs(cfg) if v.get("enabled", True)]
    named = [v for v in items if re.search(rf"\b{re.escape(str(v['label']))}\b", cond, _I)]
    cable = re.search(r"\b(?:lade)?(?:kabel|stecker)\b|\b(?:an|ein)gesteckt\b", cond, _I)
    if not named and not re.search(r"\b(?:auto|wagen|ladekabel)\b", cond, _I) or len(named or items) != 1:
        return None
    v = (named or items)[0]
    label = v["label"]
    try:
        if cable:
            from app.modules.vehicles.service import find_plug_entity
            if not (plug := find_plug_entity(v)):
                return f"Ob beim {label} das Kabel steckt, wird mir nicht gemeldet."
            out = bool(re.search(r"\bnicht\b|\babgesteckt\b|\bgezogen\b|\bab\b|\braus\b", cond, _I))
            ws.create("entity", {"entity_id": plug, "states": ["off", "unplugged", "disconnected", "not_connected"] if out else ["on", "plugged", "plugged_in", "connected", "charging", "plugged_waiting_for_charge"],
                                 "name": f"Kabel vom {label}", "op": "is", "value": "ab" if out else "angesteckt", "value_label": "abgezogen" if out else "angesteckt", "busy_first": True},
                      f"{label} ist {'abgesteckt' if out else 'angesteckt'}", who, days=3)
            return equipment.car_grammar(f"Okay, ich sage Bescheid, sobald der {label} {'abgesteckt' if out else 'angesteckt'} wird.", [label])
        if m := _CAR_PCT.search(cond):
            pct = int(m[1])
            if not v.get("battery_entity") or not 1 <= pct <= 100:
                return None
            below = bool(re.search(r"\bunter\b|weniger|fällt|sinkt", cond, _I))
            now = svc._read_entity(v["battery_entity"])
            level = float(now["state"]) if now else None
            if level is not None and (level < pct if below else level >= pct):
                return equipment.car_grammar(f"Der {label} steht schon bei {round(level)} Prozent.", [label])
            ws.create("entity", {"entity_id": v["battery_entity"], "name": f"Akku vom {label}", "op": "le" if below else "ge", "value": pct, "value_label": f"{pct} %"},
                      f"{label} ist bei {pct} Prozent", who, days=7)
            return equipment.car_grammar(f"Okay, ich melde mich, sobald der {label} {'unter' if below else 'bei'} {pct} Prozent ist{f', gerade sind es {round(level)}' if level is not None else ''}.", [label])
        gone = bool(_CAR_GONE.search(cond))
        if not v.get("location_entity") or not (gone or _CAR_HOME.search(cond)):
            return None
        home = str((svc.ha.get_state(v["location_entity"]) or {}).get("state") or "") == "home"
        ws.create("entity", {"entity_id": v["location_entity"], "states": ["not_home"] if gone else ["home"], "name": label, "op": "is", "value": "unterwegs" if gone else "zu Hause",
                             "value_label": "unterwegs" if gone else "zu Hause", "busy_first": True}, f"{label} ist {'losgefahren' if gone else 'wieder zu Hause'}", who, days=2)
        then = " Gerade steht er da, ich melde mich nach der nächsten Fahrt." if home and not gone else ""
        return equipment.car_grammar(f"Okay, ich sage Bescheid, sobald der {label} {'losfährt' if gone else 'nach Hause kommt'}.{then}", [label])
    except ValueError as exc:
        return str(exc)


_FUEL = re.compile(r"\b(?P<f>diesel|super(?:\s+e\s?(?:5|10))?|e\s?(?:5|10)|benzin|sprit)\b", _I)
_PRICE = re.compile(r"\b(?:unter|höchstens|maximal|weniger\s+als|auf)\s+(?:(?P<e>\d)[.,](?P<c>\d{2,3})|(?P<e2>\d|einen|zwei)\s+euro\s+(?P<c2>\d{2}))\b", _I)


def fuel_watch(cond: str, cfg: dict, who: str | None) -> str | None:
    """„… wenn Diesel unter 1,60 Euro kostet“ — die App schlägt den Satz vor, ohne Sprachmodell lief er ins Leere."""
    f, p = _FUEL.search(cond), _PRICE.search(cond)
    if not f or not p:
        return None
    from app.modules.watches import service as ws
    limit = float(f"{p['e']}.{p['c']}") if p["e"] else {"einen": 1, "zwei": 2}.get(p["e2"].lower(), 0) + int(p["c2"]) / 100 if not p["e2"].isdigit() else int(p["e2"]) + int(p["c2"]) / 100
    prices = ws.fuel_prices(cfg)
    if not prices:
        return "Spritpreise sind bei mir nicht eingerichtet, darauf kann ich nicht achten."
    hit = ws.match_fuel(re.sub(r"\s+", " ", f["f"]), prices)
    if not hit:
        return f"Für {f['f']} habe ich keinen Preis eingerichtet. Ich kenne: {', '.join(x['label'] for x in prices)}."
    if hit["price"] <= limit:
        return f"{hit['label']} kostet schon jetzt {ws._euro(hit['price'])} Euro."
    ws.create("fuel_below", {"fuel": hit["key"], "fuel_label": hit["label"], "max": limit}, f"{hit['label']} kostet höchstens {ws._euro(limit)} Euro", who, days=30)
    return f"Okay, ich melde mich, sobald {hit['label']} höchstens {ws._euro(limit)} Euro kostet. Gerade sind es {ws._euro(hit['price'])}."


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    m = _IF.search(text)
    if not m or not _TELL.search(text) or re.search(r"\bnicht\b", text, _I):
        return None, None
    cond = m["c"]
    from app.modules.watches import service as ws
    from app.services import equipment
    cfg = equipment.config()
    if not (cfg.get("watches") or {}).get("enabled", True):
        return None, None
    who = ctx.person_name
    if _CAR_FULL.search(cond):
        return (None if equipment.electric_cars(cfg) else "Ein E-Auto ist bei mir nicht eingerichtet, deshalb bekomme ich nicht mit, wann es voll ist."), None
    try:
        if fuel := fuel_watch(cond, cfg, who):
            return fuel, None
    except ValueError as exc:
        return str(exc), None
    if car := car_watch(cond, cfg, who):
        return car, None
    if _RING.search(cond):
        from app.services import door_events
        bells = [s for s in door_events.states() if door_events.is_bell(s) and s["entity_id"].startswith("binary_sensor.")]
        if not bells:
            return "Eine Klingel ist bei mir nicht eingerichtet, das bekomme ich nicht mit.", None
        try:
            ws.create("entity", {"entity_id": bells[0]["entity_id"], "name": "Klingel", "op": "is", "value": "an", "value_label": "betätigt", "states": ["on"]},
                      "Es hat geklingelt", who, days=1)
        except ValueError as exc:
            return str(exc), None
        return "Okay, ich melde mich beim nächsten Klingeln, bis morgen um diese Zeit.", None
    if not _DONE.search(cond):
        return None, None
    try:
        robots = equipment.robots(cfg) + equipment.robots(cfg, "lawn_mower")
    except Exception:  # noqa: BLE001
        return None, None
    named = ctx.core._robots_named(cond, robots)
    if not named and not _ROBOT.search(cond):
        return None, None                       # Waschmaschine und anderes: wie bisher
    mower = bool(re.search(r"\bmäh", cond, _I))
    pick = named or [r for r in robots if (r["domain"] == "lawn_mower") == mower]
    if not pick:
        return f"Ein {'Mähroboter' if mower else 'Saugroboter'} ist bei mir nicht eingerichtet.", None
    done = sorted(ctx.core._ROBOT_DONE_STATES)
    busy = [r for r in pick if str(r.get("base_state") or r.get("state") or "").lower() not in {*done, "unavailable", "unknown"}]
    pick = busy or pick
    try:
        for r in pick:
            ws.create("entity", {"entity_id": r["entity_id"], "states": done, "name": r["name"], "op": "is", "value": "fertig", "value_label": "fertig",
                                 "busy_first": True}, f"{r['name']} ist fertig", who, days=1)
    except ValueError as exc:
        return str(exc), None
    if busy:
        return f"Okay, ich melde mich, sobald {' oder '.join(r['name'] for r in pick)} fertig ist.", None
    return (f"{' und '.join(r['name'] for r in pick)} {'fährt' if len(pick) == 1 else 'fahren'} gerade nicht. "
            "Ich melde mich, sobald die nächste Reinigung vorbei ist."), None


SKILL = Skill(name="tell_me_when", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
