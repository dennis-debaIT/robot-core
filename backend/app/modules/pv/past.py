"""Rückblick auf Solaranlage, Verbrauch und Kosten für jeden Zeitraum, aus der Langzeitstatistik von Home Assistant.

Das Sprachmodell bekam nur den Kurzzeitspeicher (etwa zehn Tage) und sagte bei „letzte Woche“ oder „im November“, es gebe keine
Aufzeichnungen, obwohl die Werte seit Monaten da waren. Hier rechnet fester Code. Ohne Lizenz antwortet er nur auf den Verbrauch."""
from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.services import premium
from app.services.period import DAYS, MONTHS, Period, parse

_I = re.IGNORECASE
_cache: dict[tuple, tuple[float, dict[str, Any]]] = {}
CACHE_S = 300

_FEED = re.compile(r"\beinspeis\w*|\beingespeist\w*|\bspeisen\b.*\bein\b|\bins\s+netz\b.*\b(?:gegeben|geschickt|verkauft|geliefert|gegangen|geflossen)\b", _I)
_AUTARK = re.compile(r"\bautark\w*|\beigenverbrauch\w*|\bunabhängig\b"
                     r"|\bprozent\b.*\bstrom\w*\b.*\b(?:vom\s+dach|von\s+der\s+(?:sonne|anlage|solaranlage)|aus\s+(?:sonne|solar\w*))", _I)
_SAVE = re.compile(r"\b(?:ein)?gespart\b|\bersparnis\b|\bverdien\w*|\bgeld\b|\beuro\b|\bwert\b", _I)
_BEST = re.compile(r"\b(?:beste[rnm]?|stärkste[rnm]?|sonnigste[rnm]?|ertragreichste[rnm]?)\s+(?:\w+\s+)?tag\b|\brekord\w*|\bam\s+meisten\b|\bmeiste\s+(?:strom|sonne)\b", _I)
_USE = re.compile(r"\b(?:strom|energie|kilowattstunden|kwh)\b.*\b(?:verbraucht|gebraucht|verbrauchen)\b|\bstrom(?:verbrauch|verlauf|bilanz)\w*|\benergieverbrauch\w*|\bverbrauch\b.*\b(?:strom|haus|zuhause)\b", _I)
_COST = re.compile(r"\bstrom(?:kosten|rechnung)\b|\bstrom\b.*\b(?:gekostet|bezahlt|ausgegeben|kosten|kostet)\b|\b(?:gekostet|bezahlt|ausgegeben|kosten|kostet)\b.*\bstrom\b", _I)
_NOT = re.compile(r"\b(?:erinner\w*|notier\w*|schreib\w*|merk\w*|wenn|sobald|warum|wieso|weshalb|waschmaschine|trockner|kühlschrank|fernseher|geschirrspüler|spülmaschine|herd|drucker|"
                  r"computer|pc|auto|wagen|laden|geladen|ladung|co2|co₂|vorhersag\w*|prognose|wird|werden|morgen|speicher|batterie|akku|anbieter\w*|wechsel\w*|kilowattstunde)\b", _I)


def _n(x: float, digits: int | None = None) -> str:
    digits = digits if digits is not None else 0 if abs(x) >= 20 else 1
    return f"{x:.{digits}f}".replace(".", ",")


def _kwh(x: float) -> str:
    return f"{_n(x)} Kilowattstunden"


async def _load(cfg: dict[str, Any], first: date, last: date) -> dict[str, dict[str, float]]:
    from app.modules.pv import stats as S
    from app.search.providers.homeassistant import HomeAssistantProvider
    from app.services import power_history
    from app.services.equipment import energy_config
    pv_cfg = (energy_config(cfg) or {}).get("pv") or {}
    sensors, tz = pv_cfg.get("sensors") or {}, S._LOCAL_TZ
    now = datetime.now(timezone.utc)
    start = datetime(first.year, first.month, first.day, tzinfo=tz).astimezone(timezone.utc)
    end = min((datetime(last.year, last.month, last.day, tzinfo=tz) + timedelta(days=1)).astimezone(timezone.utc), now)
    ha, out = HomeAssistantProvider(), {"pv": {}, "imp": {}, "exp": {}, "batt": {}}
    if daily_id := sensors.get("daily"):
        out["pv"] = await S._pv_days(cfg, sensors, start, end, ha)
        today = now.astimezone(tz).strftime("%Y-%m-%d")
        if end >= now and not power_history.solar_counter(cfg) and (live := S._safe_float((ha.get_state(daily_id) or {}).get("state"))) is not None:
            out["pv"][today] = live
    if not out["pv"] and sensors.get("power"):
        out["pv"] = await S._integrate_power_to_daily_kwh(sensors["power"], start, end, ha)
    if sensors.get("grid"):
        out["imp"], out["exp"] = await S._grid_days(cfg, sensors["grid"], start, end, ha)
        if pv_cfg.get("only_meter"):        # ohne Solaranlage gibt es nur Bezug, egal wie der Zähler zählt
            out["imp"] = {d: round(out["imp"].get(d, 0.0) + out["exp"].get(d, 0.0), 2) for d in {*out["imp"], *out["exp"]}}
            out["exp"] = {}
    if sensors.get("battery_power"):
        out["batt"] = await S._integrate_power_to_daily_kwh(sensors["battery_power"], start, end, ha)
    return out


def load(cfg: dict[str, Any], first: date, last: date) -> dict[str, dict[str, float]] | None:
    """Tageswerte {pv, imp, exp, batt}: {„2026-11-03“: kWh}. Immer mindestens drei Tage, sonst fragt die Statistik den Kurzzeitspeicher.
    None: Die kostenlose Fassung enthält das Statistik-Modul nicht."""
    import asyncio
    first = min(first, last - timedelta(days=2))
    key = (first, last)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    box: dict[str, Any] = {}
    absent: list[bool] = []

    def run() -> None:
        try:
            box.update(asyncio.run(_load(cfg, first, last)))
        except ImportError:
            absent.append(True)
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="pv_past", message=f"Rückblick nicht abrufbar: {type(exc).__name__}: {exc}")
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(20)
    if absent:
        return None
    if box:
        for old in [k for k, v in list(_cache.items()) if len(_cache) >= 8 or time.monotonic() - v[0] >= CACHE_S]:
            _cache.pop(old, None)
        _cache[key] = (time.monotonic(), box)
    return dict(box)


_DEAR = re.compile(r"\bteuerste[rnm]?\s+(?:strom)?tag\b|\btag\b.*\b(?:am\s+meisten\s+strom|(?:höchste|größte|meiste)\w*\s+(?:strom)?verbrauch)\b|\bstrom\b.*\bam\s+teuersten\b", _I)
_SUNNY = re.compile(r"\b(?:war|gab|hatten)\b.*\bsonnigste[rnm]?\s+tag\b|\bsonnigste[rnm]?\s+tag\b.*\bwar\b", _I)


def kind(text: str) -> str | None:
    if _DEAR.search(text):
        return "dear" if re.search(r"teuer", text, _I) else "peak"
    if _SUNNY.search(text):
        return "best"
    if _COST.search(text):
        return "cost"
    if _FEED.search(text):
        return "feed"
    if _AUTARK.search(text):
        return "autark"
    if premium.topic(text) == "pv_stats":
        return "best" if _BEST.search(text) else "save" if _SAVE.search(text) else "yield"
    return "use" if _USE.search(text) else None


def _pick(values: dict[str, float], first: date, last: date) -> dict[str, float]:
    return {d: v for d, v in values.items() if first.isoformat() <= d <= last.isoformat()}


def _compare(now: float, before: float, words: str) -> str:
    if not words or before < 0.5 or now < 0.1:
        return ""
    ratio = now / before
    if ratio >= 2.5:
        return f" Das ist etwa {_n(ratio, 0)}-mal so viel {words.replace('als', 'wie', 1)}."
    if 1.9 <= ratio <= 2.1:
        return f" Das ist etwa doppelt so viel {words.replace('als', 'wie', 1)}."
    if abs(ratio - 1) < 0.04:
        return f" Das ist etwa so viel {words.replace('als', 'wie', 1)}."
    return f" Das sind {_n(abs(ratio - 1) * 100, 0)} Prozent {'mehr' if ratio > 1 else 'weniger'} {words}."


def _say_day(iso: str, period: Period) -> str:
    day = date.fromisoformat(iso)
    return f"am {DAYS[day.weekday()]}" if period.days <= 7 else f"am {day.day}. {MONTHS[day.month - 1]}"


def answer(text: str, cfg: dict[str, Any] | None = None, today: date | None = None) -> str | None:
    t = " ".join((text or "").split())
    if len(t) > 120 or _NOT.search(t):
        return None
    from app.services import equipment as E
    cfg = cfg if cfg is not None else E.config()
    if not E.solar(cfg) and re.match(r"\W*(?:erika\W+)?(?:wie|was|wann|welche\w*)\b", t, _I) and (_FEED.search(t) or _AUTARK.search(t) or premium._SUN_ALWAYS.search(t) or premium._SUN.search(t) and parse(t, today)):
        return "Eine Solaranlage ist bei mir nicht eingerichtet."
    if not (what := kind(t)):
        return None
    if today is None:
        from app.services.situation_service import now_local
        today = now_local().date()
    period = parse(t, today)
    if what in ("dear", "peak"):
        if not E.meter(cfg):
            return "Euren Stromverbrauch kenne ich nicht, dafür ist kein Stromzähler eingerichtet."
        if period and period.days < 2:
            return None
    elif what in ("use", "cost"):
        if not period or period.first >= today - timedelta(days=1):
            return None                         # heute und gestern beantworten Display-Rechnung und Tagesbilanz genauer
        if not E.meter(cfg):
            return f"{'Eure Stromkosten' if what == 'cost' else 'Euren Stromverbrauch'} kenne ich nicht, dafür ist kein Stromzähler eingerichtet."
    elif not E.solar(cfg):
        return None
    need = {"use": None, "peak": None, "cost": "energy_costs", "dear": "energy_costs"}.get(what, "pv_stats")
    if need and not premium.has(need):
        return premium.refusal(need)
    if what in ("feed", "autark", "save") and not E.feeds_in(cfg):
        return "Dafür bräuchte ich einen Stromzähler, der Bezug und Einspeisung misst, und der ist bei mir nicht eingerichtet."
    if not period:
        period = Period(today - timedelta(days=729), today, "Bisher") if what == "best" else Period(today.replace(day=1), today, "Diesen Monat")
    prev = period.previous() if period.before else None
    data = load(cfg, prev[0] if prev else period.first, period.last)
    if data is None:
        return None
    if not data:
        return "An die Aufzeichnungen komme ich gerade nicht heran, versuch es bitte gleich noch einmal."
    now = {k: _pick(v, period.first, period.last) for k, v in data.items()}
    main = now["imp"] if what in ("use", "cost", "dear", "peak") else now["pv"] if what != "feed" else now["exp"] or now["imp"]
    if not main:
        return f"{period.label} habe ich dazu keine Aufzeichnungen."
    begin = date.fromisoformat(min(main))
    late = f" Aufgezeichnet ist es erst ab dem {begin.day}. {MONTHS[begin.month - 1]}." if (begin - period.first).days >= 2 and period.label != "Bisher" else ""
    total = {k: sum(v.values()) for k, v in now.items()}
    old = {k: sum(_pick(v, *prev).values()) if prev and len(_pick(v, *prev)) >= (prev[1] - prev[0]).days * 0.9 else 0.0 for k, v in data.items()}
    so_far = " bisher" if period.last == today and period.label != "Bisher" and not period.label.startswith(("In den letzten", "Seit")) else ""
    label = f"{period.label}{so_far}"

    if what in ("dear", "peak"):
        house = {d: v + (max(0.0, now["pv"].get(d, 0.0) - now["exp"].get(d, 0.0)) if what == "peak" else 0.0) for d, v in main.items()}
        top = max(house, key=lambda d: house[d])
        day = date.fromisoformat(top)
        name = f"{DAYS[day.weekday()]}, der {day.day}. {MONTHS[day.month - 1]}"
        if house[top] < 0.05:
            return f"{label} kam praktisch kein Strom aus dem Netz, da gibt es keinen teuersten Tag.{late}"
        if what == "peak":
            return f"{label} war es am meisten am {name.replace(', der', ', dem')}, mit etwa {_kwh(house[top])}.{late}"
        from app.modules.energy.router import _energy_tariffs
        price = _energy_tariffs(cfg)[1]
        return f"{label} war der teuerste Tag {name}: {_kwh(house[top])} aus dem Netz" + (f", das kostet {_n(house[top] * price / 100, 2)} Euro ohne Grundpreis." if price else ".") + late
    if what == "yield":
        out = f"{label} hat die Solaranlage {_kwh(total['pv'])} geliefert"
        if period.days > 2 and total["pv"] > 0.5:
            top = max(now["pv"], key=lambda d: now["pv"][d])
            out += f", am meisten {_say_day(top, period)} mit {_n(now['pv'][top])}"
        return f"{out}.{_compare(total['pv'], old['pv'], period.before if not so_far else '')}{late}"
    if what == "best":
        top = max(now["pv"], key=lambda d: now["pv"][d])
        day = date.fromisoformat(top)
        since = f" Gezählt ab dem {begin.day}. {MONTHS[begin.month - 1]}." if period.label == "Bisher" else late
        return f"{'Euer bester Tag war' if period.label == 'Bisher' else f'{period.label} war der beste Tag'} der {day.day}. {MONTHS[day.month - 1]} mit {_kwh(now['pv'][top])}.{since}"
    if what == "feed":
        fed = total["exp"]
        if fed < 0.05:
            return f"{label} wurde nichts eingespeist, ihr habt alles selbst verbraucht.{late}"
        share = f" Das ist {_n(fed / total['pv'] * 100, 0)} Prozent von dem, was die Anlage geliefert hat." if total["pv"] >= fed > 0 else ""
        from app.modules.energy.router import _energy_tariffs
        paid = fed * _energy_tariffs(cfg)[0] / 100
        money = f" Dafür gibt es rund {_n(paid, 2)} Euro." if paid >= 0.01 and re.search(r"\bbekomm\w*|\bvergüt\w*|\beuro\b|\bgeld\b|\bverdien\w*", text, re.I) else ""
        return f"{label} sind {_kwh(fed)} ins Netz gegangen.{money or share}{late}"
    if what == "autark":
        own = max(0.0, total["pv"] - total["exp"])
        used = own + total["imp"]
        if used < 0.1:
            return f"{label} habe ich dazu keine Aufzeichnungen."
        if own / used >= 0.995:
            return f"{label} kam euer ganzer Strom von der eigenen Anlage, aus dem Netz kam praktisch nichts.{late}"
        if own / used < 0.005:
            return f"{label} kam euer Strom komplett aus dem Netz.{late}"
        return f"{label} kam {_n(own / used * 100, 0)} Prozent eures Stroms von der eigenen Anlage, der Rest aus dem Netz.{late}"
    if what == "save":
        from app.modules.energy.router import _energy_tariffs
        feed_ct, price_ct, *_ = _energy_tariffs(cfg)
        if not price_ct:
            return "Dafür fehlt mir der Strompreis, den trägst du im Admin unter Energie ein."
        own = max(0.0, total["pv"] - total["exp"])
        fed = total["exp"] * feed_ct / 100
        out = f"{label} habt ihr mit der Solaranlage {_n(own * price_ct / 100 + fed, 2)} Euro gespart: {_kwh(own)} musstet ihr nicht kaufen"
        return f"{out}{f', und fürs Einspeisen gibt es {_n(fed, 2)} Euro' if fed >= 0.01 else ''}.{late}"
    if what == "cost":
        from app.modules.energy.router import _energy_tariffs, _fixed_costs
        _, price_ct, base, extra = _energy_tariffs(cfg)
        used = f"{label} waren es {_kwh(total['imp'])} aus dem Netz"
        if not price_ct:
            return f"{used}. Für die Kosten fehlt noch der Strompreis, den trägst du im Admin unter Energie ein."
        cost = total["imp"] * price_ct / 100
        noon = lambda d: datetime(d.year, d.month, d.day, 12)  # noqa: E731
        fixed = _fixed_costs(noon(begin), noon(period.last), base + extra)
        more = f" Mit Grundpreis und festen Gebühren sind es {_n(cost + fixed, 2)} Euro." if fixed >= 0.01 else ""
        from app.modules.plus import discover
        discover.note("energy_costs")
        return f"{used}, das kostet {_n(cost, 2)} Euro.{more}{_compare(total['imp'], old['imp'], period.before if not so_far else '')}{late}"
    # Verbrauch im Haus
    own = max(0.0, total["pv"] - total["exp"]) if E.solar(cfg) else 0.0
    house, count = total["imp"] + own, max(1, len(now["imp"]))
    if not E.solar(cfg) or premium.has("pv_stats"):
        sun = f" {_kwh(own)} davon kamen von der eigenen Anlage." if own >= 0.5 else ""
        before = old["imp"] + (max(0.0, old["pv"] - old["exp"]) if E.solar(cfg) else 0.0) if old["imp"] else 0.0
        extra_line = sun + _compare(house, before, period.before if not so_far else "")
    else:
        extra_line = ""                         # Anteil der Solaranlage an vergangenen Tagen gehört zu Plus
    mean = f", im Schnitt {_n(house / count)} am Tag" if period.days > 1 else ""
    return f"{label} habt ihr etwa {_kwh(house)} Strom verbraucht{mean}.{extra_line}{late}"
