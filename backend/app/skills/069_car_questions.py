"""Genaue Fragen zum Auto: zu Hause, angesteckt, wann voll, welches kommt weiter, was kostet eine volle Ladung.

Bisher kam auf alles der Akkustand, und „Was kostet eine volle Ladung?“ beantwortete das Modell für einen Lkw."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_CAR = r"(?:auto|wagen|fahrzeug)"
_HOME = re.compile(rf"\b(?:ist|steht)\s+(?:das|mein|unser|der|die)\s+{_CAR}\b.*\b(?:zu\s*hause|daheim|da|weg|unterwegs|halteverbot|parkverbot|garage|einfahrt)\b|\bwo\s+(?:ist|steht|parkt)\s+(?:das|mein|unser|der|die)\s+{_CAR}\b", _I)
_PLUG = re.compile(rf"\b{_CAR}\b.*\b(?:angeschlossen|angesteckt|eingesteckt|eingestöpselt|am\s+(?:kabel|strom|stecker))\b|\b(?:warum|wieso)\s+(?:lädt|wird)\b.*\b{_CAR}\b", _I)
_FULL = re.compile(rf"\bwann\b.*\b{_CAR}\b.*\b(?:voll|geladen|aufgeladen|fertig)\b|\bwie\s+lange\b.*\b{_CAR}\b.*\b(?:lädt|laden|lade)\b|\bwann\b.*\bvolle\w*\s+{_CAR}\b|\bwie\s+lange\s+lädt\b.*\b{_CAR}\b", _I)
_MORE = re.compile(r"\b(?:welches|welcher|welche)\s+(?:auto|wagen|von\s+den\s+autos)\b.*\b(?:weiter|weitesten|mehr|meisten?|größte\w*|voller|nehmen)\b", _I)
_PRICE = re.compile(r"\b(?:was|wie\s*viel)\s+kostet\b.*\b(?:volle\w*\s+(?:akku)?ladung|einmal\s+(?:voll\s*)?(?:laden|aufladen)|voll\s*(?:zu\s*)?laden|vollzuladen|akkuladung)\b", _I)
_STATION = re.compile(r"\b(?:wo|welche)\b.*\b(?:ladesäulen?|ladestation(?:en)?|schnelllader|ladepunkte?)\b|\bwo\s+kann\s+(?:ich|man)\b.*\b(?:laden|aufladen)\b", _I)
_BATTERY = re.compile(r"^\W*(?:erika\W+)?wie\s+(?:voll|leer|viel\s+prozent)\s+(?:ist|hat)\s+(?:gerade\s+|noch\s+)?(?:die|der|unser\w*)\s+(?:batterie|akku|speicher)(?:\s+(?:gerade|noch|jetzt))?\W*$|^\W*(?:warum|wieso)\s+ist\s+(?:die|der|unser\w*)\s+(?:batterie|akku|speicher)\s+(?:so\s+|schon\s+|wieder\s+)*leer\W*$", _I)
_NOT = re.compile(r"\b(?:gestern|letzte\w*|damals|wenn|sobald|erinner\w*|bescheid|lkw|handy|roller|fahrrad|e-?bike)\b", _I)


def _num(entry: Any) -> float | None:
    return import_module("app.skills.068_car_range")._num(entry)


def _join(parts: list[str], labels: list[str]) -> str | None:
    from app.services import equipment
    return equipment.car_grammar(" ".join(p for p in parts if p), labels) or None


def _charging(v: dict[str, Any]) -> bool:
    from app.modules.vehicles.service import VehicleService
    return bool(VehicleService._is_charging_state((v.get("charging") or {}).get("state") or ""))


def _where(core: Any, cars: list[dict[str, Any]]) -> list[str]:
    status = import_module("app.skills.160_home_status")
    return [status.vehicle_answer(f"Wo ist {v.get('label')}?", core) or f"Wo der {v.get('label')} gerade ist, weiß ich nicht." for v in cars]


def plugged(v: dict[str, Any], loads: bool = False) -> str:
    """``loads``: gefragt ist nach dem Laden, nicht nach dem Kabel."""
    from app.modules.vehicles.service import VehicleService
    label, level = v.get("label"), _num(v.get("battery"))
    at = f" Der Akku steht bei {round(level)} Prozent." if level is not None else ""
    if _charging(v):
        return f"Ja, der {label} lädt gerade.{at}"
    plug = str((v.get("plug") or {}).get("state") or "").lower()
    if plug in ("", "unknown", "unavailable"):
        return f"Der {label} lädt gerade nicht. Ob er angesteckt ist, bekomme ich nicht gemeldet.{at}"
    if VehicleService._is_plug_connected_state(plug):
        return f"{'Nein, der' if loads else 'Der'} {label} ist angesteckt, lädt aber nicht.{at}"
    return f"Nein, der {label} {'lädt gerade nicht, er ' if loads else ''}ist nicht angesteckt.{at}"


def full(v: dict[str, Any], core: Any) -> str:
    label, level = v.get("label"), _num(v.get("battery"))
    at = f"steht bei {round(level)} Prozent" if level is not None else "meldet keinen Akkustand"
    if level is not None and level >= 100:
        return f"Der {label} ist schon voll."
    if not _charging(v):
        return f"Der {label} lädt gerade nicht und {at}."
    left = _num(v.get("remaining_charge_time"))
    if left and left > 0:
        from datetime import timedelta
        from app.services.situation_service import now_local
        return f"Der {label} {at} und ist voraussichtlich gegen {now_local() + timedelta(minutes=left):%H:%M} Uhr voll."
    return f"Der {label} lädt und {at}. Wie lange es noch dauert, meldet das Auto nicht."


def full_price(cars: list[dict[str, Any]], cfg: dict[str, Any]) -> str:
    from app.services import equipment
    if not equipment.electric_cars(cfg):
        return "Ein E-Auto ist bei mir nicht eingerichtet, deshalb kann ich das nicht ausrechnen."
    price = import_module("app.skills.063_power_advice")._price(cfg)
    out = []
    for v in (c for c in cars if c.get("battery")):
        size = float(v.get("battery_capacity_kwh") or 0)
        if not size or not price:
            lack = " und ".join(x for x in ("die Akkugröße" if not size else "", "der Strompreis" if not price else "") if x)
            return f"Das kann ich nicht ausrechnen, im Admin {'fehlen' if not size and not price else 'fehlt'} {lack}."
        euro = f"{size * price / 100:.2f}".replace(".", ",")
        out.append(f"Einmal von leer auf voll sind beim {v.get('label')} {size:g} Kilowattstunden, das kostet zu Hause rund {euro} Euro.".replace(f"{size:g} K", f"{size:g} K".replace(".", ",")))
    return " ".join(out)


def battery(cars: list[dict[str, Any]], cfg: dict[str, Any]) -> str | None:
    """„Wie voll ist die Batterie?“ kann Hausakku oder Auto meinen."""
    from app.services import equipment
    out = []
    if equipment.house_battery(cfg):
        from app.modules.pv.router import get_pv_state
        level = _num({"state": (((get_pv_state() or {}).get("state") or {}).get("battery") or {}).get("value")})
        out.append(f"Der Hausakku ist zu {round(level)} Prozent voll." if level is not None else "Der Hausakku meldet sich gerade nicht.")
    for v in cars:
        if (level := _num(v.get("battery"))) is not None:
            out.append(f"Der {v.get('label')} steht bei {round(level)} Prozent.")
    return " ".join(out) or "Eine Batterie ist bei mir nicht eingerichtet, weder vom Haus noch vom Auto."


def answer(text: str, core: Any) -> str | None:
    from app.services import equipment
    cfg, t = equipment.config(), " ".join((text or "").split())
    if len(t) > 110 or _NOT.search(t):
        return None
    if _STATION.search(t):                      # das Modell nannte eine erfundene Adresse
        return "Ladesäulen in der Umgebung kenne ich nicht. Am schnellsten findest du sie in einer Karten- oder Lade-App."
    if not any(rx.search(t) for rx in (_BATTERY, _PRICE, _HOME, _PLUG, _FULL, _MORE)):
        for label in equipment.car_names(cfg):                 # „Ist die Zoe angesteckt?“
            if len(label) > 2:
                t = re.sub(rf"\b{re.escape(label)}\b", "Auto", t, flags=_I)
    kind = next((k for k, rx in (("battery", _BATTERY), ("price", _PRICE), ("home", _HOME), ("plug", _PLUG), ("full", _FULL), ("more", _MORE)) if rx.search(t)), None)
    if not kind:
        return None
    cars = import_module("app.skills.068_car_range")._cars(text)
    labels = equipment.car_names(cfg)
    if kind == "battery":
        return _join([battery(cars, cfg) or ""], labels)
    if kind == "price":
        return _join([full_price(cars, cfg)], labels)
    if not cars:
        return None                             # 008 sagt, dass kein Auto eingerichtet ist
    if kind == "home":
        extra = "Ob dort Halteverbot ist, weiß ich nicht." if re.search(r"verbot", t, _I) else ""
        return _join([*_where(core, cars[:3]), extra], labels)
    electric = [v for v in cars if v.get("battery")]
    if kind == "more":
        known = sorted(((r, v) for v in cars if (r := _num(v.get("range"))) is not None), key=lambda x: -x[0])
        if len(known) < 2:
            return _join([f"Eine Reichweite kenne ich nur vom {known[0][1]['label']}: {round(known[0][0])} Kilometer." if known else "Eine Reichweite meldet mir kein Auto."], labels)
        return _join([f"Der {known[0][1]['label']} kommt am weitesten, noch etwa {round(known[0][0])} Kilometer. " + " ".join(f"Beim {v['label']} sind es {round(r)}." for r, v in known[1:3])], labels)
    if not electric:
        return None
    said = [plugged(v) if kind == "plug" else full(v, core) for v in electric[:3]]
    if re.match(r"\W*(?:warum|wieso)\b", t, _I):
        said = [re.sub(r"^Nein, der (.+?) ist nicht angesteckt", r"Weil der \1 nicht angesteckt ist", x.replace("Ja, der", "Doch, der", 1)) for x in said]
    return _join(said, labels)


def _handle(ctx: SkillContext):
    try:
        return answer(ctx.message, ctx.core), None
    except Exception:  # noqa: BLE001 — dann der normale Weg
        return None, None


SKILL = Skill(name="car_questions", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
