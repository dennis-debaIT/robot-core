"""Verbrauch, Netzbezug und Solarertrag für einzelne Stunden: „in den letzten 2 Stunden“, „zwischen 14 und 18 Uhr“, „gestern Abend“.

Das Modell behauptete „Ich habe keinen Zugriff auf historische Verbrauchsdaten“, obwohl alle Werte in Home Assistant stehen
(27.12.2026). Hier rechnet fester Code aus Zählerstand und Leistung."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

_I = re.IGNORECASE
_WORDS = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "zwölf": 12}
_OLD = r"(?:letzte|vergangene|vorige)[nr]?"
_PARTS = {"früh": (6, 10), "morgen": (6, 10), "vormittag": (6, 12), "mittag": (11, 14), "nachmittag": (12, 18), "abend": (18, 24)}


@dataclass(frozen=True)
class Window:
    first: datetime
    last: datetime
    label: str              # „In den letzten 2 Stunden“
    before: str             # „in den 2 Stunden davor“


def _clock(h: str, m: str | None) -> tuple[int, int] | None:
    hour, minute = int(h), int(m or 0)
    return (hour, minute) if hour <= 24 and minute < 60 else None


def window(text: str, now: datetime) -> Window | None:
    """``now`` in Ortszeit. None: kein Zeitraum unterhalb eines Tages genannt oder er liegt in der Zukunft."""
    t = " ".join((text or "").split())
    has = lambda rx: re.search(rx, t, _I)  # noqa: E731
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    back = 2 if has(r"\bvorgestern\b") else 1 if has(r"(?<!als )\bgestern\b") else 0
    day = midnight - timedelta(days=back)
    name = ("Heute", "Gestern", "Vorgestern")[back]
    at = lambda d, c: d + timedelta(hours=c[0], minutes=c[1])  # noqa: E731
    say = lambda c: f"{c[0]}{f':{c[1]:02d}' if c[1] else ''}"  # noqa: E731
    if m := has(rf"\b{_OLD}\s+(\d{{1,2}}|{'|'.join(_WORDS)})\s+(stunden|minuten)\b"):
        n = int(m[1]) if m[1].isdigit() else _WORDS[m[1].lower()]
        minutes = m[2].lower() == "minuten"
        span = timedelta(minutes=n) if minutes else timedelta(hours=n)
        if span < timedelta(minutes=10) or span > timedelta(hours=48):
            return None
        return Window(now - span, now, f"In den letzten {n} {m[2].capitalize()}", f"in den {n} {m[2].capitalize()} davor")
    if has(r"\bals\s+vor\s+(?:einer|1)\s+stunde\b"):
        return Window(now - timedelta(hours=1), now, "In der letzten Stunde", "in der Stunde davor")
    if m := has(rf"\b{_OLD}\s+(halbe\w*\s+)?stunde\b"):
        half = "halben " if m[1] else ""
        return Window(now - timedelta(minutes=30 if half else 60), now, f"In der letzten {half}Stunde", f"in der {half}Stunde davor")
    if m := has(r"\b(?:zwischen|von)\s+(\d{1,2})(?:[:.](\d\d))?\s*(?:uhr\s+)?(?:und|bis)\s+(\d{1,2})(?:[:.](\d\d))?\s*uhr\b"):
        a, b = _clock(m[1], m[2]), _clock(m[3], m[4])
        if not a or not b:
            return None
        first, last = at(day, a), at(day, b)
        if last <= first:                       # über Mitternacht
            first -= timedelta(days=1)
        if first >= now:
            return None
        return Window(first, min(last, now), f"{name} zwischen {say(a)} und {say(b)} Uhr", "in der gleichen Zeit davor")
    if m := has(r"\b(?:seit|ab)\s+(\d{1,2})(?:[:.](\d\d))?\s*uhr\b"):
        a = _clock(m[1], m[2])
        if not a:
            return None
        first = at(day, a)
        if first >= now:
            first, name = first - timedelta(days=1), "Gestern"
        return Window(first, now, f"Seit {'gestern ' if name == 'Gestern' else ''}{say(a)} Uhr", "in der gleichen Zeit davor")
    if has(rf"\b(?:heute|{_OLD}|diese)\s+nacht\b"):
        first, last = midnight - timedelta(hours=2), midnight + timedelta(hours=6)
        return Window(first, min(last, now), f"{'Letzte Nacht' if now >= last else 'Diese Nacht bisher'} seit 22 Uhr" if now < last else "Letzte Nacht zwischen 22 und 6 Uhr", "in der gleichen Zeit davor")
    if m := has(r"\b(?:heute|(?:vor)?gestern)\s+(früh|morgen|vormittag|mittag|nachmittag|abend)\b"):
        a, b = _PARTS[m[1].lower()]
        first, last = day + timedelta(hours=a), day + timedelta(hours=b)
        if first >= now:
            return None
        part = "früh" if m[1].lower() == "früh" else m[1].capitalize()
        return Window(first, min(last, now), f"{name} {part}{' bisher' if last > now else ''}", "in der gleichen Zeit davor")
    return None


def measure(cfg: dict[str, Any], first: datetime, last: datetime, ha: Any = None, now: datetime | None = None) -> dict[str, float] | None:
    """{house, imp, exp, pv} in kWh. Netz aus dem Zählerstand, wo es einen gibt, sonst aus der Leistung."""
    from app.modules.pv.today import _counter_delta, _integrate_signed, _kwh
    from app.services import power_history
    from app.services.equipment import energy_config
    config = energy_config(cfg) or {}
    pv_cfg = config.get("pv") or {}
    sensors = pv_cfg.get("sensors") or {}
    if not sensors.get("grid"):
        return None
    if ha is None:
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
    now = now or datetime.now(timezone.utc)
    a, b = first.astimezone(timezone.utc), min(last.astimezone(timezone.utc), now)
    grid: dict[bool, float | None] = {}
    for export in (False, True):
        entity = power_history.counter(config, export)
        grid[export] = _counter_delta(ha, entity, a, b, now, _kwh(ha.get_state(entity))) if entity else None
    if grid[False] is None or grid[True] is None:
        rows = ha.get_history(sensors["grid"], a, b, chunk_hours=24) or []
        if not any(power_history.num(r.get("state")) is not None for r in rows):
            if grid[False] is None:
                return None
            neg = pos = 0.0
        else:
            neg, pos = _integrate_signed(ha, sensors["grid"], a, b)
        if pv_cfg.get("only_meter"):
            neg, pos = neg + pos, 0.0
        grid = {False: neg if grid[False] is None else grid[False], True: pos if grid[True] is None else grid[True]}
    pv = _integrate_signed(ha, sensors["power"], a, b)[1] if sensors.get("power") else 0.0
    out_of, into = _integrate_signed(ha, sensors["battery_power"], a, b) if sensors.get("battery_power") else (0.0, 0.0)
    imp, exp = float(grid[False] or 0), float(grid[True] or 0)
    return {"imp": imp, "exp": exp, "pv": pv, "house": max(0.0, pv + imp - exp - into + out_of)}


_USE = re.compile(r"\b(?:strom|energie|kilowattstunden|kwh)\b.*\b(?:verbrauch\w*|gebraucht|brauchten|gezogen|bezogen)\b|\bstromverbrauch\w*|\b(?:verbrauch\w*|gebraucht|brauchen)\b.*\bstrom\b|\bverbrauch\b|\bwie\s*viel\s+(?:haben\s+wir|habe\s+ich)\b.*\bverbraucht\b", _I)
_COST = re.compile(r"\bstromkosten\b|\bstrom\b.*\b(?:gekostet|bezahlt|kostet|kosten)\b|\b(?:gekostet|bezahlt|kostet|kosten)\b.*\bstrom\b", _I)
_SUN = re.compile(r"\b(?:solar\w*|pv\w*(?:-anlage)?|photovoltaik\w*|anlage)\b.*\b(?:geliefert|erzeugt|produziert|gemacht|gebracht)\b|\bsolarstrom\b.*\b(?:erzeugt|geliefert|produziert)\b", _I)
_NOT = re.compile(r"\b(?:erinner\w*|warum|wieso|weshalb|wenn|sobald|wird|werden|auto|wagen|laden|geladen|waschmaschine|trockner|kühlschrank|fernseher|geschirrspüler|spülmaschine|herd|drucker|computer|pc|wasser|gas|benzin|vorhersag\w*|prognose)\b", _I)
_PEAK = re.compile(r"\bwann\b.*\b(?:heute|gestern)\b.*\bmeiste\w*\b|\bwann\b.*\bmeiste\w*\b.*\b(?:heute|gestern)\b", _I)
_DAYS = re.compile(r"\bheute\b.*\b(?:mehr|weniger)\b.*\bals\s+gestern\b|\b(?:mehr|weniger)\b.*\bheute\b.*\bals\s+gestern\b|\bheute\b.*\bso\s*viel\b.*\bwie\s+gestern\b", _I)


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _kwh_say(x: float) -> str:
    return f"{_n(x)} Kilowattstunden"


def _peak(cfg: dict[str, Any], text: str, now: datetime) -> str | None:
    from app.modules.plus.power_check import house_hours
    from app.services.equipment import energy_config
    past = bool(re.search(r"\bgestern\b", text, _I))
    day = now.date() - timedelta(days=int(past))
    hours = {at.hour: kw for at, kw in house_hours(energy_config(cfg) or {}, now.tzinfo).items() if at.date() == day}
    if len(hours) < 3:
        return "Dafür habe ich von dem Tag noch zu wenige Stundenwerte."
    top = max(hours, key=lambda h: hours[h])
    return f"{'Gestern' if past else 'Heute bisher'} am meisten zwischen {top} und {top + 1} Uhr, da waren es {_kwh_say(hours[top])}. Im Schnitt waren es {_n(sum(hours.values()) / len(hours))} in der Stunde."


def answer(text: str, cfg: dict[str, Any], now: datetime, ha: Any = None) -> str | None:
    t = " ".join((text or "").split())
    if len(t) > 160 or _NOT.search(t):
        return None
    cost, sun = bool(_COST.search(t)), bool(_SUN.search(t))
    if not (cost or sun or _USE.search(t)):
        return None
    from app.services import equipment, premium
    peak = bool(_PEAK.search(t)) and not (cost or sun)
    span = window(t, now)
    if span is None and _DAYS.search(t) and not (cost or sun):
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        span = Window(midnight, now, "Heute bisher", "gestern bis zur gleichen Uhrzeit")
    if span is None and re.search(r"\bgestern\b.*\b(?:als|wie)\s+vorgestern\b", t, _I) and not (cost or sun):
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        span = Window(midnight - timedelta(days=1), midnight, "Gestern", "vorgestern")
    if span is None and not peak:
        return None
    if sun and not equipment.solar(cfg):
        return "Eine Solaranlage ist bei mir nicht eingerichtet."
    if not sun and not equipment.meter(cfg):
        return "Euren Stromverbrauch kenne ich nicht, dafür ist kein Stromzähler eingerichtet."
    if cost and not premium.has("energy_costs"):
        return premium.refusal("energy_costs")
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if sun and span and span.first < today and not premium.has("pv_stats"):
        return premium.refusal("pv_stats")
    if peak:
        return _peak(cfg, t, now)
    got = measure(cfg, span.first, span.last, ha, now.astimezone(timezone.utc))
    if got is None:
        return "An diese Stromwerte komme ich gerade nicht heran, versuch es bitte gleich noch einmal."
    key = "pv" if sun else "imp" if cost else "house"
    value = got[key]
    price = float(((cfg.get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
    # Vergleich: mit der Zeit davor oder mit derselben Zeit gestern
    yesterday = bool(re.search(r"\b(?:als|wie)\s+gestern\b", t, _I))
    if yesterday or re.search(r"\b(?:davor|vorher|zuvor|gestiegen|gesunken|gefallen|als\s+vor|(?:als|wie)\s+vorgestern)\b", t, _I):
        length = span.last - span.first
        a, b = (span.first - timedelta(days=1), span.last - timedelta(days=1)) if yesterday else (span.first - length, span.first)
        if sun and a < today and not premium.has("pv_stats"):
            return premium.refusal("pv_stats")
        old = measure(cfg, a, b, ha, now.astimezone(timezone.utc))
        if old is None:
            return f"{span.label} waren es {_kwh_say(value)}. Für den Vergleich fehlen mir die Werte."
        base = old[key]
        words = "gestern bis zur gleichen Uhrzeit" if yesterday and span.first == today else "gestern um die gleiche Zeit" if yesterday else span.before
        diff = value - base
        same = abs(diff) < max(0.1, base * 0.05)
        asked = re.search(r"\b(mehr|weniger)\b", re.sub(r"\bgestiegen\b|\bhöher\b", "mehr", re.sub(r"\bgesunken\b|\bgefallen\b|\bniedriger\b", "weniger", t, flags=_I), flags=_I), _I)
        lead = "Ungefähr gleich viel: " if same else ("Ja, " if (asked[1].lower() == "mehr") == (diff > 0) else "Nein, ") if asked else ""
        label = span.label[0].lower() + span.label[1:] if lead.endswith(", ") else span.label
        more = "" if same else f" Das sind {round(abs(diff) / base * 100)} Prozent {'mehr' if diff > 0 else 'weniger'}." if base >= 0.3 and abs(diff) / base < 3 else f" Das sind {_n(abs(diff))} {'mehr' if diff > 0 else 'weniger'}."
        return f"{lead}{label} waren es {_kwh_say(value)}, {words} {_n(base)}.{more}"
    if sun:
        return f"{span.label} hat die Solaranlage {_kwh_say(value)} geliefert."
    if cost:
        if not price:
            return f"{span.label} waren es {_kwh_say(value)} aus dem Netz. Für die Kosten fehlt noch der Strompreis, den trägst du im Admin unter Energie ein."
        return f"{span.label} waren es {_kwh_say(value)} aus dem Netz, das kostet {f'{value * price / 100:.2f}'.replace('.', ',')} Euro."
    out = f"{span.label} habt ihr etwa {_kwh_say(value)} Strom verbraucht."
    if equipment.solar(cfg) and (span.first >= today or premium.has("pv_stats")):
        own = max(0.0, value - got["imp"])
        out += " Alles davon kam aus dem Netz." if own < 0.05 else f" Davon kamen {_n(min(got['imp'], value))} aus dem Netz, der Rest von der eigenen Anlage."
    return out
