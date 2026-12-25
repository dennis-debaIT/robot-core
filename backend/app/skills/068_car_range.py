"""„Reicht das bis Flensburg?“, „Muss ich tanken?“ — das Modell erfand dafür Entfernungen."""
from __future__ import annotations

import re
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_REACH = re.compile(r"\b(?:reicht|langt|schaff\w*|genug)\b.*\b(?:bis|nach)\s+(?!hause\b)\w+|\bkomm\w*\s+(?:ich|wir)\b.*\bnoch\b.*\b(?:bis|nach)\s+(?!hause\b)\w+", _I)
_FUEL = re.compile(r"\b(?:muss|müssen|soll\w*)\s+(?:ich|wir)\s+(?:(?:bald|noch|heute|mal|schon|wieder|das\s+auto)\s+)*(?:tanken|voll\s*tanken)\b", _I)
_COST = re.compile(r"\bwie\s+teuer\s+war\b.*\b(?:laden|ladung|aufladen)\b|\b(?:was|wie\s*viel)\b.*\b(?:laden|ladung|aufladen|strom\s+(?:für|fürs)\b.*\bauto)\b.*\b(?:gekostet|kostet|kosten)\b|\b(?:was|wie\s*viel)\s+(?:hat|haben|kostet|kosten)\b.*\b(?:laden|ladung|aufladen)\b(?!.*\b(?:gebracht|gedauert)\b).*\b(?:gekostet|diesen\s+monat)\b", _I)
_NOT = re.compile(r"\b(?:geld|zeit|essen|brot|milch|zug|bus|flug|diesel|benzin|sprit\w*|preis\w*|wenn|erinner\w*|bescheid)\b", _I)


def _num(entry: Any) -> float | None:
    try:
        return float((entry or {}).get("state"))
    except (TypeError, ValueError):
        return None


def _cars(text: str) -> list[dict[str, Any]]:
    from app.modules.vehicles.service import VehicleService
    from app.services import equipment
    cfg = equipment.config()
    if not equipment.vehicles(cfg):
        return []
    cars = VehicleService().list_vehicles(cfg).get("vehicles") or []
    low = text.lower()
    named = [v for v in cars if any(len(w) > 2 and re.search(rf"\b{re.escape(w)}\b", low) for w in str(v.get("label") or "").lower().split())]
    return named or cars


def reach(text: str) -> str | None:
    from app.search.providers.weather import _get_device_location
    from app.services import drive_time, equipment
    cars = [v for v in _cars(text) if _num(v.get("range")) is not None]
    trip = drive_time.trip(text, _get_device_location()) if cars else None
    if not trip:
        return None
    both = bool(re.search(r"\b(?:zurück|hin\s+und)\b", text, _I))
    need, out = trip[1] * (2 if both else 1), []
    way = f"Hin und zurück nach {trip[0]}" if both else f"Bis {trip[0]}"
    for v in cars[:2]:
        have, label = _num(v["range"]), v.get("label") or "Auto"
        head = "Ja, das reicht. " if have >= need * 1.2 else "Das wird knapp. " if have >= need else "Nein, das reicht nicht. "
        out.append(equipment.car_grammar(f"{head}{way} sind es geschätzt {need} Kilometer, der {label} kommt noch rund {round(have)} weit.", [label]))
    return " ".join(out)


def refuel(text: str) -> str | None:
    from app.services import equipment
    out, cars = [], _cars(text)
    cars = [v for v in cars if v.get("fuel_level")] or cars       # beim E-Auto daneben fragt keiner nach dem Tank
    for v in cars[:3]:
        label = v.get("label") or "Auto"
        level, have = _num(v.get("fuel_level")), _num(v.get("range"))
        if level is not None:
            far = f", das reicht für etwa {round(have)} Kilometer" if have is not None and not v.get("battery") else ""
            head = "Ja, bald" if level <= 15 else "Demnächst" if level <= 30 else "Nein"
            out.append(equipment.car_grammar(f"{head}: Der {label} ist noch zu {round(level)} Prozent voll{far}.", [label]))
        elif (akku := _num(v.get("battery"))) is not None:
            out.append(equipment.car_grammar(f"Der {label} fährt elektrisch, tanken musst du nicht. Der Akku steht bei {round(akku)} Prozent.", [label]))
    return " ".join(out) or None


def charging_cost(text: str) -> str | None:
    """Aus Ladeverlauf, Akkugröße und hinterlegtem Strompreis; fehlt etwas davon, wird es genannt."""
    from datetime import date
    from app.database.db import get_connection
    from app.services import equipment
    cfg = equipment.config()
    if not equipment.electric_cars(cfg):
        return "Ein E-Auto ist bei mir nicht eingerichtet, deshalb kenne ich keine Ladekosten."
    try:
        price = float(((cfg.get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
    except (TypeError, ValueError):
        price = 0.0
    car = next((v for v in _cars(text) if v.get("ev_profile_enabled")), None)
    if car is None:
        return None
    label, size = car.get("label") or "Auto", float(car.get("battery_capacity_kwh") or 0)
    if not size or not price:
        lack = " und ".join(x for x in ("die Akkugröße" if not size else "", "der Strompreis" if not price else "") if x)
        return f"Das kann ich nicht ausrechnen, im Admin {'fehlen' if not size and not price else 'fehlt'} {lack}."
    month = bool(re.search(r"\bmonat\b", text, _I))
    with get_connection() as conn:
        rows = conn.execute("SELECT day, charged_pct FROM vehicle_charging_daily WHERE vehicle_id=? AND charged_pct>=3 ORDER BY day DESC LIMIT 62", (car["id"],)).fetchall()
    if month:
        rows = [r for r in rows if str(r["day"])[:7] == date.today().isoformat()[:7]]
    if not rows:
        return "In diesem Monat habe ich noch keine Ladung aufgezeichnet." if month else "Ich habe noch keine Ladung aufgezeichnet."
    pct = sum(float(r["charged_pct"]) for r in (rows if month else rows[:1]))
    kwh = pct / 100 * size
    de = lambda x, n: f"{x:.{n}f}".replace(".", ",")  # noqa: E731
    day = date.fromisoformat(str(rows[0]["day"]))
    head = "Diesen Monat waren es" if month else f"Die letzte Ladung am {day.day}.{day.month}. waren"
    solar = " Mit eigenem Sonnenstrom entsprechend weniger." if equipment.solar(cfg) else ""
    return equipment.car_grammar(f"{head} beim {label} etwa {de(kwh, 0)} Kilowattstunden. Aus dem Netz kostet das zu Hause rund {de(kwh * price / 100, 2)} Euro.{solar}", [label])


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if _COST.search(text) and not re.search(r"\b(?:handy|unterwegs|säule|schnelllad\w*|wallbox|eine?|volle\w*)\b", text, _I):
        try:
            return charging_cost(text), None
        except Exception:  # noqa: BLE001
            return None, None
    if _NOT.search(text):
        return None, None
    try:
        if _REACH.search(text):
            return reach(text), None
        if _FUEL.search(text):
            return refuel(text), None
    except Exception:  # noqa: BLE001
        pass
    return None, None


SKILL = Skill(name="car_range", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
