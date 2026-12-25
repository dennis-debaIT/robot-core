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


def _span(text: str) -> tuple[Any, Any, str] | None:
    """(erster Tag, letzter Tag, „Diesen Monat“) aus der Frage; None ohne Zeitraum."""
    from datetime import timedelta
    from app.services.situation_service import now_local
    today = now_local().date()
    old = bool(re.search(r"\b(?:letzte|vorige|vergangene)[nmrs]?\s+(?:woche|monat|jahr)\b", text, _I))
    if re.search(r"\bgestern\b", text, _I):
        return today - timedelta(days=1), today - timedelta(days=1), "Gestern"
    if re.search(r"\bheute\b", text, _I):
        return today, today, "Heute"
    if re.search(r"\bwoche\b", text, _I):
        first = today - timedelta(days=today.weekday() + (7 if old else 0))
        return first, first + timedelta(days=6), "Letzte Woche" if old else "Diese Woche"
    if re.search(r"\bmonat\b", text, _I):
        first = today.replace(day=1)
        return ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1), "Letzten Monat") if old else (first, today, "Diesen Monat")
    if re.search(r"\bjahr\b", text, _I):
        first = today.replace(month=1, day=1)
        return (first.replace(year=first.year - 1), first - timedelta(days=1), "Letztes Jahr") if old else (first, today, "Dieses Jahr")
    return None


_OFTEN = re.compile(r"\bwie\s+oft\b.*\b(?:geladen|aufgeladen|an\s+der\s+(?:lade)?säule)\b", _I)
_LAST = re.compile(r"\bwann\b.*\b(?:zuletzt|letzte\w*\s+mal)\b.*\b(?:geladen|aufgeladen|(?:lade)?säule|steckdose)\b", _I)


def charging_log(text: str) -> str | None:
    """„Wie oft haben wir diesen Monat geladen?“, „Wann war das Auto zuletzt an der Säule?“"""
    from datetime import date
    from app.database.db import get_connection
    from app.services import equipment, premium
    from app.services.situation_service import now_local, relative_day
    if not equipment.electric_cars(equipment.config()):
        return None
    if not premium.has("vehicle_history"):
        return premium.refusal("vehicle_history")
    span, out = _span(text), []
    for car in [v for v in _cars(text) if v.get("battery")][:3]:
        label = car.get("label") or "Auto"
        with get_connection() as conn:
            rows = conn.execute("SELECT day, charged_pct FROM vehicle_charging_daily WHERE vehicle_id=? AND charged_pct>=3 ORDER BY day DESC", (car["id"],)).fetchall()
        if span and not _LAST.search(text):
            rows = [r for r in rows if span[0].isoformat() <= str(r["day"]) <= span[1].isoformat()]
            pct = sum(float(r["charged_pct"]) for r in rows)
            many = "einem Tag" if len(rows) == 1 else f"{len(rows)} Tagen"
            out.append(f"{span[2]} hat der {label} an {many} geladen, zusammen {round(pct)} Prozent einer Akkufüllung." if rows else f"{span[2]} habe ich beim {label} keine Ladung aufgezeichnet.")
        elif rows:
            day = date.fromisoformat(str(rows[0]["day"]))
            today = now_local().date()
            when = {0: "heute", 1: "gestern", 2: "vorgestern"}.get((today - day).days, f"am {day.day}.{day.month}.")
            out.append(f"Zuletzt geladen hat der {label} {when}, etwa {round(float(rows[0]['charged_pct']))} Prozent.")
        else:
            out.append(f"Beim {label} habe ich noch keine Ladung aufgezeichnet.")
    return equipment.car_grammar(" ".join(out), [str(v.get("label") or "") for v in _cars(text)]) if out else None


def solar_share(ctx: SkillContext, text: str) -> str | None:
    """„Wie viel davon kam von der Sonne?“ nach den Ladekosten: Das Modell nannte dafür erfundene Kilowattstunden."""
    from importlib import import_module
    if not re.match(r"\W*(?:und\s+)?wie\s*viel\w*\b.*\b(?:sonne|solar\w*|pv\w*|photovoltaik|dach|sonnenstrom)\b", text, _I) or re.search(r"\b(?:heute|gestern|gerade)\b", text, _I):
        return None
    if "Aus dem Netz kostet das" not in import_module("app.skills.004_never_mind").last_reply(ctx.person_name):
        return None
    return "Das kann ich nicht trennen, ich zeichne nur auf, wie viel das Auto geladen hat. Der genannte Betrag gilt für reinen Netzstrom, mit Sonne war es also höchstens so viel."


def charging_cost(text: str) -> str | None:
    """Aus Ladeverlauf, Akkugröße und hinterlegtem Strompreis; fehlt etwas davon, wird es genannt."""
    from datetime import date
    from app.database.db import get_connection
    from app.services import equipment, premium
    cfg = equipment.config()
    if not equipment.electric_cars(cfg):
        return "Ein E-Auto ist bei mir nicht eingerichtet, deshalb kenne ich keine Ladekosten."
    if not premium.has("vehicle_history"):
        return premium.refusal("vehicle_history")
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
    span = _span(text)
    with get_connection() as conn:
        rows = conn.execute("SELECT day, charged_pct FROM vehicle_charging_daily WHERE vehicle_id=? AND charged_pct>=3 ORDER BY day DESC", (car["id"],)).fetchall()
    if span:
        rows = [r for r in rows if span[0].isoformat() <= str(r["day"]) <= span[1].isoformat()]
    if not rows:
        return f"{span[2]} habe ich keine Ladung aufgezeichnet." if span else "Ich habe noch keine Ladung aufgezeichnet."
    pct = sum(float(r["charged_pct"]) for r in (rows if span else rows[:1]))
    kwh = pct / 100 * size
    de = lambda x, n: f"{x:.{n}f}".replace(".", ",")  # noqa: E731
    day = date.fromisoformat(str(rows[0]["day"]))
    head = f"{span[2]} waren es" if span else f"Die letzte Ladung am {day.day}.{day.month}. waren"
    solar = " Mit eigenem Sonnenstrom entsprechend weniger." if equipment.solar(cfg) else ""
    return equipment.car_grammar(f"{head} beim {label} etwa {de(kwh, 0)} Kilowattstunden. Aus dem Netz kostet das zu Hause rund {de(kwh * price / 100, 2)} Euro.{solar}", [label])


# Fragen zur Fahrt: das Ziel steht im Satz oder in der Frage davor („Wie weit ist es nach Hamburg?“)
_STOPS = re.compile(r"\bwie\s+(?:oft|häufig)\b.*\b(?:laden|aufladen|ladestopps?|tanken|anhalten|zwischenladen)\b|\bwie\s*viele\s+(?:lade)?(?:stopps?|pausen|ladungen)\b|\b(?:muss|müssen)\s+(?:ich|wir)\b.*\b(?:unterwegs|zwischendurch|auf\s+(?:dem\s+weg|der\s+strecke))\b.*\b(?:laden|aufladen|tanken)\b", _I)
_ENOUGH = re.compile(r"^\W*(?:und\s+)?(?:reicht|langt|schaff\w*|komm\w*)\b(?=.*\b(?:das|dafür|damit|dahin|hin|dorthin|die\s+strecke|auto|akku|ladung)\b)[^,]{3,60}\?*\W*$|\b(?:schaff\w*|komm\w*)\b.*\bohne\s+(?:zu\s+)?laden\b", _I)
_TRIP_COST = re.compile(r"\b(?:was|wie\s*viel|wie\s+teuer)\b.*\b(?:kostet|kosten|ist)\b.*\b(?:die\s+)?(?:fahrt|strecke|tour)\b|\bwie\s*viel\s+strom\b.*\b(?:fahrt|strecke|tour)\b", _I)
_BUS = re.compile(r"\b(?:zug|bahn|bus|taxi|flug|fähre|ticket|maut)\b", _I)


def _route(ctx: SkillContext, text: str) -> tuple[str, int] | None:
    """(Ziel, Kilometer) aus dem Satz, sonst aus dem Gespräch der letzten zehn Minuten."""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    from app.search.providers.weather import _get_device_location
    from app.services import drive_time
    home = _get_device_location()
    if trip := drive_time.trip(text, home):
        return trip[0], trip[1]
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 6", (ctx.person_name or "", since)).fetchall()
    for r in rows:
        if trip := drive_time.trip(str(r["message"]), home):
            return trip[0], trip[1]
    return None


def journey(ctx: SkillContext, text: str) -> str | None:
    import math
    from app.services import equipment
    from importlib import import_module
    route = _route(ctx, text)
    if not route:
        return None
    if not equipment.vehicles(cfg := equipment.config()):
        return "Ein Auto ist bei mir nicht eingerichtet, das kann ich nicht ausrechnen."
    both = bool(re.search(r"\b(?:zurück|hin\s+und|rückfahrt)\b", text, _I))
    place, km = route[0], route[1] * (2 if both else 1)
    way = f"Hin und zurück nach {place} sind es etwa {km} Kilometer." if both else f"Bis {place} sind es etwa {km} Kilometer."
    out = []
    for v in _cars(text)[:2]:
        label, have, level = v.get("label") or "Auto", _num(v.get("range")), _num(v.get("battery"))
        if level is None:                                       # Verbrenner
            if have is not None and not _TRIP_COST.search(text):
                out.append(f"Der {label} kommt noch rund {round(have)} weit, " + ("das reicht." if have >= km * 1.1 else "du musst also vorher oder unterwegs tanken."))
            continue
        if not have or level < 5:
            continue
        full = have / level * 100
        if _TRIP_COST.search(text):
            size, price = float(v.get("battery_capacity_kwh") or 0), import_module("app.skills.063_power_advice")._price(cfg)
            if not size or not price:
                out.append("Für die Kosten fehlen mir im Admin die Akkugröße oder der Strompreis.")
                continue
            kwh = size / full * km
            out.append(f"Der {label} braucht dafür rund {round(kwh)} Kilowattstunden. Zu Hause geladen kostet das etwa {f'{kwh * price / 100:.2f}'.replace('.', ',')} Euro, an der Schnellladesäule deutlich mehr.")
            continue
        # 10 Prozent Reserve, unterwegs wird bis 80 Prozent geladen
        stops = lambda usable: max(0, math.ceil((km - usable) / (full * 0.7)))  # noqa: E731
        now, charged = stops(full * max(0.0, level - 10) / 100), stops(full * 0.9)
        times = lambda n: {0: "gar nicht", 1: "einmal", 2: "zweimal", 3: "dreimal"}.get(n, f"{n}-mal")  # noqa: E731
        state = f"Der {label} kommt mit {round(level)} Prozent noch rund {round(have)} weit, voll geladen etwa {round(full)}."
        if now == 0:
            out.append(f"{state} Du musst unterwegs nicht laden.")
        elif have >= km:
            out.append(f"{state} Das reicht nur knapp und ohne Reserve. " + ("Lade besser vorher voll, dann kommst du ohne Stopp an." if charged == 0 else f"Plane unterwegs lieber {'einen Ladestopp' if now == 1 else f'{now} Ladestopps'} ein."))
        elif charged == 0:
            out.append(f"{state} Fährst du jetzt los, musst du unterwegs {times(now)} laden. Lädst du vorher voll, kommst du ohne Stopp an.")
        elif charged < now:
            out.append(f"{state} Fährst du jetzt los, musst du unterwegs {times(now)} laden, mit vollem Akku nur {times(charged)}.")
        else:
            short = " Mit vollem Akku reicht ein kurzer Stopp." if now == 1 and km - full * 0.9 < full * 0.35 else ""
            out.append(f"{state} Du musst unterwegs {times(now)} laden.{short}")
    return equipment.car_grammar(f"{way} {' '.join(out)}", [str(v.get("label") or "") for v in _cars(text)]) if out else None


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if len(text) < 110 and not _BUS.search(text) and not _NOT.search(text) and (_STOPS.search(text) or _TRIP_COST.search(text) or _ENOUGH.search(text) and not _REACH.search(text)):
        try:
            if said := journey(ctx, text):
                return said, None
        except Exception:  # noqa: BLE001
            pass
    try:
        if len(text) < 110 and (said := solar_share(ctx, text)):
            return said, None
        if len(text) < 110 and (_OFTEN.search(text) or _LAST.search(text)) and not re.search(r"\b(?:handy|telefon|roller|fahrrad|e-?bike|speicher|batterie|muss|soll\w*)\b", text, _I) and (said := charging_log(text)):
            return said, None
    except Exception:  # noqa: BLE001
        pass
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
        if _FUEL.search(text) and not re.search(r"\bwann\b", text, _I):        # „Wann sollte ich tanken?“ fragt nach dem Preis
            return refuel(text), None
    except Exception:  # noqa: BLE001
        pass
    return None, None


SKILL = Skill(name="car_range", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
