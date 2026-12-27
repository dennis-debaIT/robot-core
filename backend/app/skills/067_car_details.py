"""Fragen zum Auto, auf die bisher nur Akku und Reichweite kamen: Wo war es, seit wann steht es da, wie viele Kilometer,
wie lange dauert das Laden, wie groß ist der Akku, wie alt sind die Werte."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from importlib import import_module
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE


def _rx(p: str) -> re.Pattern[str]:
    return re.compile(p, _I)


# „Auto“ steht hier auch für die eingetragenen Namen, siehe answer()
_CAR = _rx(r"\b(?:auto|wagen|e-?auto|fahrzeug)\b")
_NOT = _rx(r"\b(?:erinner\w*|bescheid|sobald|falls|handy|roller|fahrrad|e-?bike|zug|bus|bahn|\w*roboter|mäher|sauger|termin\w*|notier\w*|spielzeug\w*|kaufen|verkauf\w*|leasing|versicherung|steuer|tüv|werkstatt)\b")
_SINCE = _rx(r"\bseit\s+wann\b.*\b(?:zu\s*hause|daheim|da|zurück|steht)\b|\bwann\b.*\b(?:(?:nach\s+hause|heim)\s*(?:gekommen|gefahren)|zurück(?:gekommen)?|angekommen|heimgekommen)\b|\bwie\s+lange\s+steht\b")
_LEFT = _rx(r"\bwann\b.*\b(?:losgefahren|weggefahren|abgefahren|los)\b|\bseit\s+wann\b.*\b(?:weg|unterwegs)\b")
_WAS = _rx(r"\bwo\s+(?:war|waren|ist|sind)\b.*\b(?:heute|gestern|vorgestern|gewesen|überall|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch)\b|\bwo\s+(?:war|stand)\b")
_DRIVEN = _rx(r"\bwie\s*viele?\s+(?:kilometer|km)\b(?!.*\bnoch\b).*\b(?:gefahren|unterwegs|zurückgelegt|gemacht)\b|\bwie\s+weit\b.*\bgefahren\b|\b(?:ist|sind|wurde)\b.*\bgefahren(?:\s+worden)?\b.*\?")
_WHO = _rx(r"^\W*(?:erika\W+)?wer\s+(?:ist|fährt|hat|war)\b")
_AGE = _rx(r"\bwie\s+(?:alt|aktuell)\b.*\b(?:wert\w*|stand|daten|akkustand|angabe\w*)\b|\bwann\b.*\b(?:gemeldet|aktualisiert|letzte\w*\s+(?:mal|meldung|stand|update))\b|\bvon\s+wann\s+(?:ist|sind)\b")
_SIZE = _rx(r"\bwie\s+(?:groß|viel\s+(?:kwh|kilowattstunden))\b.*\b(?:akku|batterie|auto)\b")
_USE = _rx(r"\bverbrauch\w*\b|\bauf\s+(?:100|hundert)\b")
_LONG = _rx(r"^(?!.*\b(?:zuletzt|letzte\w*|haben|habe|hat|hatte\w*|war|wurde)\b).*(?:\bwie\s+lange\b.*\b(?:lädt|laden|lade|geladen|voll|braucht|dauert|prozent|%)|\bwann\b.*\b(?:voll|geladen|fertig|\d+\s*(?:prozent|%)))")
_NEED = _rx(r"\b(?:muss|müssen|soll(?:te)?n?)\s+(?:ich|wir)\b.*\b(?:laden|aufladen|anstecken)\b|\bgenug\s+(?:strom|akku|saft|reichweite|sprit|tank)\b")
_CABLE = _rx(r"\b(?:steckt|ist|hängt)\b.*\b(?:lade)?(?:kabel|stecker)\b(?:.*\b(?:dran|drin|drinnen|gesteckt|eingesteckt|angesteckt|angeschlossen|im\s+auto)\b)?\W*$")
_LOADS = _rx(r"^\W*(?:erika\W+)?(?:und\s+)?(?:lädt\s+(?:das|der|die|mein|unser)\s+auto|(?:wird|ist)\s+(?:das|der|die|mein|unser)\s+auto\s+(?:gerade\s+)?(?:geladen|am\s+laden))(?:\s+(?:gerade|jetzt|schon|noch|eigentlich))*\W*$")
_INSIDE = _rx(r"\b(?:fenster|türen?|kofferraum|verriegelt|abgeschlossen|reifendruck|innentemperatur|motorhaube|licht)\b|\bwie\s+(?:warm|kalt)\s+ist\s+es\s+im\b")
_HE = _rx(r"^\W*(?:und\s+)?(?:(?P<far>wie\s+weit\s+komm\w*\s+(?:ich|wir)\s+(?:noch\s+)?(?:damit|noch|dann))\W*$|(?P<a>lädt|ist|steht|wo\s+(?:ist|steht|war)|seit\s+wann\s+(?:ist|steht)|wann\s+ist|wie\s+alt\s+ist)\s+(?:er|sie|es)\b(?P<b>.*)$)")
_WEAK = _rx(r"\b(?:warum|wieso|weshalb|woran)\b.*\b(?:reichweite|akku|batterie|weit|verbrauch\w*)\b.*\b(?:wenig\w*|gering\w*|schlecht\w*|schwach|schwächer|weniger|kurz|kürzer|klein\w*|weit|leer|viel|hoch|mehr)\b|\b(?:warum|wieso|weshalb)\b.*\b(?:so\s+wenig|weniger|nicht\s+(?:mehr\s+)?so)\b.*\b(?:reichweite|weit)\b")
_MONTHLY = _rx(r"\bwas\s+kostet\b.*\bauto\b.*\b(?:monat|jahr|woche)\b")
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def _num(x: Any) -> float | None:
    return import_module("app.skills.068_car_range")._num(x)


def _on(d: date, today: date) -> str:
    n = (today - d).days
    return {0: "heute", 1: "gestern", 2: "vorgestern"}.get(n) or (f"{_DAYS[d.weekday()]}" if 0 < n < 7 else f"dem {d.day}.{d.month}.")


def _at(t: datetime, today: date) -> str:
    word = _on(t.date(), today)
    return f"{'am ' if word in _DAYS else 'am ' if word.startswith('dem') else ''}{word.removeprefix('dem ')} um {t:%H:%M} Uhr"


def _de(x: float, n: int = 0) -> str:
    return f"{x:.{n}f}".replace(".", ",")


def _span(minutes: float) -> str:
    h, m = divmod(int(round(minutes / 5) * 5), 60)
    return " ".join(x for x in ((f"{h} Stunde{'n' if h != 1 else ''}" if h else ""), (f"{m} Minuten" if m else "")) if x) or "ein paar Minuten"


def since(v: dict[str, Any], today: date) -> str:
    from app.modules.vehicles import logbook as L
    label, at = v["label"], L.home_since(v["id"])
    if str((v.get("location") or {}).get("state") or "") != "home":
        return f"Der {label} ist gerade nicht zu Hause."
    if not at:
        return f"Der {label} steht zu Hause. Wann er gekommen ist, habe ich nicht aufgezeichnet."
    word = _on(at.date(), today)
    return f"Der {label} steht seit {word} um {at:%H:%M} Uhr zu Hause."


def left(v: dict[str, Any], today: date) -> str | None:
    from app.modules.vehicles import logbook as L
    for back in range(0, 14):
        trips = L.away(v["id"], today - timedelta(days=back))
        if trips:
            t = trips[-1]
            start = next((p["at"] for p in t["points"]), t["from"])
            gone = str((v.get("location") or {}).get("state") or "") != "home"
            return f"Der {v['label']} ist {_at(start, today)} losgefahren{'' if gone else f' und war {_at(t['to'], today)} wieder da'}."
    return f"Eine Fahrt vom {v['label']} habe ich in den letzten zwei Wochen nicht aufgezeichnet."


def was(v: dict[str, Any], text: str, today: date) -> str | None:
    from app.modules.vehicles import logbook as L
    from app.services.period import parse
    p = parse(text, today)
    day = p.first if p and p.first == p.last else today if re.search(r"\bheute\b", text, _I) or not p else None
    label = v["label"]
    if day is None:
        return "Das kann ich dir nur für einzelne Tage sagen, zum Beispiel für gestern."
    word = "am " + _on(day, today).removeprefix("dem ") if (today - day).days > 2 else _on(day, today)
    trips = L.away(v["id"], day)
    if trips is None:
        return f"Wo der {label} {word} war, habe ich nicht aufgezeichnet. Ich merke mir zwei Wochen."
    if not trips:
        return f"Der {label} stand {word} den ganzen Tag zu Hause."
    said, seen = [], []
    for t in trips[:3]:
        names = []
        for x in t["points"][-3:]:
            if (name := L.place(x)) and name not in names + seen:
                names.append(name)
        seen += names
        now = t["to"] >= datetime.now(t["to"].tzinfo) - timedelta(minutes=5)
        said.append(f"{'seit' if now else 'von'} {t['from']:%H:%M}{'' if now else f' bis {t['to']:%H:%M}'} Uhr" + (f" ({'; '.join(names)})" if names else ""))
    more = f" und {len(trips) - 3} weitere Male" if len(trips) > 3 else ""
    return f"Der {label} war {word} unterwegs: {', '.join(said)}{more}."


def driven(v: dict[str, Any], text: str, today: date) -> str | None:
    from app.modules.vehicles import logbook as L
    from app.services.period import parse
    p = parse(text, today)
    if re.search(r"\bheute\b", text, _I):
        first, last, name = today, today, "Heute"
    elif p:
        first, last, name = p.first, p.last, p.label
    else:
        return None                               # ohne Zeitraum ist der Kilometerstand gemeint
    label, hit = v["label"], L.driven(v["id"], first, last)
    if not hit:
        return f"{name} habe ich den Kilometerstand vom {label} noch nicht aufgezeichnet."
    km, began = hit
    if round(km) < 1:
        return f"{name} ist der {label} nicht gefahren."
    if (began - first).days >= 1:
        return f"{name} ist der {label} {round(km)} Kilometer gefahren, aufgezeichnet habe ich das aber erst ab dem {began.day}.{began.month}."
    return f"{name} ist der {label} {round(km)} Kilometer gefahren."


def _winter() -> bool:
    from app.services.situation_service import now_local
    return now_local().month in (11, 12, 1, 2, 3)


def weak(v: dict[str, Any]) -> str | None:
    """„Warum kommt das Auto nicht mehr so weit?“"""
    level, km = _num(v.get("battery")), _num(v.get("range"))
    if not v.get("battery"):
        return None
    now = f" Gerade sind es {round(km)} Kilometer bei {round(level)} Prozent." if km is not None and level is not None else ""
    if _winter():
        return f"Das liegt am Winter und ist normal: Kälte schwächt den Akku, und die Heizung braucht zusätzlich Strom. Im Frühjahr kommt der {v['label']} wieder weiter.{now}"
    return f"An der Kälte liegt es gerade nicht. Schnelles Fahren, Klimaanlage und volle Beladung kosten Reichweite.{now} Bleibt das so, lass den Akku in der Werkstatt prüfen."


def usage(v: dict[str, Any], cfg: dict[str, Any]) -> str | None:
    level, km, size = _num(v.get("battery")), _num(v.get("range")), float(v.get("battery_capacity_kwh") or 0)
    if not v.get("battery"):
        return f"Den Verbrauch vom {v['label']} meldet mir das Auto nicht."
    if not size or not level or not km or level < 10:
        return f"Das kann ich nicht ausrechnen, {'im Admin fehlt die Akkugröße' if not size else 'dafür ist der Akku zu leer'}."
    kwh = size * level / 100 / km * 100
    price = import_module("app.skills.063_power_advice")._price(cfg)
    cost = f" Zu Hause geladen kostet das etwa {_de(kwh * price / 100, 2)} Euro." if price else ""
    cold = " Im Winter ist das normal, bei Kälte braucht jedes Elektroauto mehr als im Sommer." if _winter() else ""
    return f"Nach Akkustand und Reichweite rechnet der {v['label']} gerade mit etwa {_de(kwh)} Kilowattstunden auf 100 Kilometer.{cost}{cold}"


def duration(v: dict[str, Any], text: str) -> str | None:
    """„Wie lange dauert es, bis das Auto voll ist?“ auch ohne laufende Ladung, aus dem üblichen Ladetempo."""
    from app.modules.vehicles import logbook as L
    from app.modules.vehicles.service import is_unplugged
    from app.services.situation_service import now_local
    Q = import_module("app.skills.069_car_questions")
    label, level = v["label"], _num(v.get("battery"))
    m = re.search(r"\b(\d{2,3})\s*(?:%|prozent)", text, _I)
    target = min(100, int(m[1])) if m else 100
    if level is None:
        return None
    goal = "voll" if target == 100 else f"bei {target} Prozent"
    if level >= target:
        return f"Der {label} steht schon bei {round(level)} Prozent."
    charging, remaining = Q._charging(v), _num(v.get("remaining_charge_time"))
    if charging and target == 100 and remaining and remaining > 0:
        return Q.full(v, None)
    rate = L.charge_rate(v["id"])
    if not rate:
        return None
    minutes = (target - level) / rate * 60
    if charging:
        return f"Der {label} lädt, steht bei {round(level)} Prozent und ist voraussichtlich gegen {now_local() + timedelta(minutes=minutes):%H:%M} Uhr {goal}."
    plug = " und ist nicht angesteckt" if is_unplugged((v.get("plug") or {}).get("state")) else ""
    return f"Der {label} lädt gerade nicht{plug}. Von {round(level)} auf {target} Prozent dauert es bei euch erfahrungsgemäß etwa {_span(minutes)}."


def need(v: dict[str, Any], ctx: SkillContext, text: str) -> str | None:
    R = import_module("app.skills.068_car_range")
    label, level, km = v["label"], _num(v.get("battery")), _num(v.get("range"))
    if not v.get("battery"):
        return None
    if level is None:
        return f"Den Akkustand vom {label} kenne ich gerade nicht."
    if re.search(r"\b(?:nach|bis)\s+[A-ZÄÖÜ]", text) and (said := R.journey(ctx, text)):
        return said
    if R._charging(v) if hasattr(R, "_charging") else import_module("app.skills.069_car_questions")._charging(v):
        return f"Der {label} lädt schon und steht bei {round(level)} Prozent."
    far = f", das reicht für etwa {round(km)} Kilometer" if km is not None else ""
    head = "Ja, besser schon" if level <= 25 else "Für kurze Wege nicht" if level < 60 else "Nein"
    if re.search(r"\bgenug\b", text, _I):
        head = "Eher nicht" if level <= 25 else "Für kurze Wege ja" if level < 60 else "Ja"
    return f"{head}: Der {label} steht bei {round(level)} Prozent{far}.{' Sag mir das Ziel, dann rechne ich genauer.' if level < 90 else ''}"


def answer(ctx: SkillContext) -> str | None:
    from app.services import equipment, premium
    from app.services.situation_service import now_local
    raw = " ".join((ctx.message or "").split())
    if not raw or len(raw) > 120 or _NOT.search(raw):
        return None
    cfg = equipment.config()
    if not equipment.vehicles(cfg):
        return None                               # 008 sagt, dass kein Auto eingerichtet ist
    labels, text = equipment.car_names(cfg), raw
    for label in labels:
        if len(label) > 2:
            text = re.sub(rf"\b{re.escape(label)}\b", "Auto", text, flags=_I)
    R, today = import_module("app.skills.068_car_range"), now_local().date()
    marked = text
    if not _CAR.search(text) and (m := _HE.match(text)) and any(l.lower() in import_module("app.skills.004_never_mind").last_reply(ctx.person_name).lower() for l in labels):
        # „Wo ist der Golf?“ — „Lädt er?“, „und wie weit komme ich damit?“
        marked = text = "Wie voll ist das Auto?" if m["far"] else f"{m['a']} das Auto{m['b']}"
        if m["far"]:
            return ctx.core._try_vehicle_query(text)
    if not _CAR.search(text):
        if _CABLE.search(text) and not re.search(r"\b(?:netzwerk|hdmi|usb|antennen|strom)\w*", text, _I) and equipment.electric_cars(cfg) or \
                _DRIVEN.search(text) and re.search(r"\b(?:wir|ich)\b", text, _I) and re.match(r"\W*(?:erika\W+)?wie\b", text, _I) and not re.search(r"\b(?:rad|fahrrad|e-?bike|zug|bus|bahn)\b", text, _I) and labels or \
                _NEED.search(text) and re.search(r"\bladen\b.*\b(?:nach|bis)\s+[A-ZÄÖÜ]|\b(?:nach|bis)\s+[A-ZÄÖÜ].*\bladen\b", text) and equipment.electric_cars(cfg):
            pass
        else:
            return None
    kind = next((k for k, rx in (("weak", _WEAK), ("who", _WHO), ("inside", _INSIDE), ("since", _SINCE), ("left", _LEFT), ("age", _AGE), ("driven", _DRIVEN), ("was", _WAS), ("cable", _CABLE), ("loads", _LOADS), ("size", _SIZE),
                                 ("need", _NEED), ("long", _LONG), ("monthly", _MONTHLY), ("use", _USE)) if rx.search(marked)), None)
    if not kind or kind == "use" and re.search(r"\b(?:geladen|heute|gestern|woche|monat|jahr)\b", text, _I):
        return None
    if kind == "loads" and re.search(r"\bwenn\b", text, _I) or kind == "need" and re.search(r"\b(?:jetzt|wann|lohnt|warten|sonne)\b", text, _I):
        return None                               # Rat zu Sonne und Preis gibt 063
    cars = R._cars(raw)[:2]
    if not cars:
        return None
    if kind == "inside":
        return "Fenster, Türen, Reifendruck und Temperatur im Auto werden mir nicht gemeldet. Das zeigt dir die App des Herstellers."
    if kind == "monthly":
        said = R.charging_cost("Was hat das Laden diesen Monat gekostet?")
        return f"Vom Auto kenne ich nur die Ladekosten. {said}" if said and any(v.get("battery") for v in cars) else None
    if kind in ("since", "left", "was", "driven") and not premium.has("vehicle_history"):
        return premium.refusal("vehicle_history") if kind != "driven" or R._span(raw) or re.search(r"\bheute\b", raw, _I) else None
    Q, out = import_module("app.skills.069_car_questions"), []
    for v in cars:
        v = {**v, "label": v.get("label") or "Auto"}
        if kind == "who":
            home = str((v.get("location") or {}).get("state") or "") == "home"
            said = f"Der {v['label']} steht zu Hause." if home else f"Wer mit dem {v['label']} unterwegs ist, weiß ich nicht."
        elif kind == "since":
            said = since(v, today)
        elif kind == "left":
            said = left(v, today)
        elif kind == "was":
            said = was(v, raw, today)
        elif kind == "driven":
            said = driven(v, raw, today)
        elif kind == "age":
            from app.modules.vehicles import logbook as L
            from app.modules.vehicles.service import VehicleService
            item = next((c for c in VehicleService()._vehicle_configs(cfg) if c["id"] == v["id"]), {})
            at = L.reported_at(item, v)
            said = f"Zuletzt gemeldet hat sich der {v['label']} {_at(at, today)}. Solange er steht, ändert sich meist nichts." if at else None
        elif kind in ("cable", "loads"):
            said = Q.plugged(v, loads=kind == "loads") if v.get("battery") else None
            from app.modules.watches import car_charge
            if said and (job := car_charge.pending(v["id"])) and (job.get("state") or {}).get("phase") != "charge":
                said += f" Vorgemerkt ist: {car_charge.goal(job['params'])} laden, sobald {car_charge.describe(job['params'])}."
        elif kind == "size":
            size, level = float(v.get("battery_capacity_kwh") or 0), _num(v.get("battery"))
            said = None if not v.get("battery") else (f"Der Akku vom {v['label']} fasst {_de(size, 1).removesuffix(',0')} Kilowattstunden"
                                                      + (f", gerade sind etwa {_de(size * level / 100)} drin." if level is not None else ".") if size else f"Die Akkugröße vom {v['label']} ist im Admin nicht eingetragen.")
        elif kind == "weak":
            said = weak(v)
        elif kind == "need":
            said = need(v, ctx, raw)
        elif kind == "long":
            said = duration(v, raw) if v.get("battery") else None
        else:
            said = usage(v, cfg)
        if said:
            out.append(said + R.stale_note(v))
    return equipment.car_grammar(" ".join(out), labels) if out else None


def _handle(ctx: SkillContext):
    try:
        return answer(ctx), None
    except Exception as exc:  # noqa: BLE001 — dann der bisherige Weg
        ctx.core.audit.log_warn(source="vehicles", message=f"Autoantwort fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="car_details", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
