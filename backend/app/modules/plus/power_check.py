"""Stromcheck (Erika Plus): Reicht der Abschlag? Was zieht nachts dauernd Strom? Was wird der Monat kosten?

Alles rechnet fester Code aus Zählerwerten und Stundenmitteln von Home Assistant, das Sprachmodell ist nicht beteiligt. Geschätztes
heißt auch so, und was nicht reicht (zu wenige Tage, kein Preis, kein Zähler), wird gesagt statt geraten."""
from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

from app.services import power_history, premium
from app.services.period import DAYS, MONTHS

_I = re.IGNORECASE
FEATURE = "energy_costs"
CACHE_S = 20 * 60
MIN_DAYS = 21                    # vorher keine Hochrechnung
# Netzbezug je Monat, 1,0 = Durchschnitt. Ohne Solaranlage schwankt er wenig, mit großer Anlage kommt fast alles im Winter aus dem Netz.
PLAIN = (1.15, 1.05, 1.05, 0.95, 0.93, 0.90, 0.90, 0.90, 0.93, 1.00, 1.10, 1.14)
SOLAR = (2.40, 1.85, 1.15, 0.50, 0.20, 0.12, 0.12, 0.15, 0.40, 1.05, 1.95, 2.25)
SUN = (0.30, 0.55, 0.95, 1.30, 1.55, 1.60, 1.60, 1.45, 1.10, 0.75, 0.40, 0.25)
_cache: dict[str, Any] = {"at": -1e9, "key": None, "data": None}
_lock = threading.Lock()


def _n(x: float, digits: int = 0) -> str:
    whole, _, rest = f"{abs(x):,.{digits}f}".partition(".")
    return f"{'-' if x < 0 and round(abs(x), digits) else ''}{whole.replace(',', '.')}{',' + rest if rest else ''}"


def _month(d: date) -> str:
    return MONTHS[d.month - 1]


def _span(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


# ── Hochrechnung ────────────────────────────────────────────────────────────

def shape(own_share: float) -> tuple[float, ...]:
    """Jahresverlauf des Netzbezugs, je nachdem wie viel vom Verbrauch die eigene Anlage deckt."""
    w = min(1.0, max(0.0, (own_share - 0.10) / 0.45))
    return tuple(a * (1 - w) + b * w for a, b in zip(PLAIN, SOLAR))


def project(values: dict[str, float], days: list[date], curve: tuple[float, ...]) -> tuple[float, int]:
    """(kWh, davon gemessene Tage) für die Tage. Gemessene Tage zählen echt, der Rest über den Jahresverlauf."""
    known = {date.fromisoformat(d): v for d, v in values.items()}
    weight = sum(curve[d.month - 1] for d in known)
    level = sum(known.values()) / weight if weight else 0.0
    # ein vollständig gemessener gleicher Monat aus dem Vorjahr ist besser als jede Kurve
    whole: dict[int, list[float]] = defaultdict(list)
    for d, v in known.items():
        whole[d.month].append(v)
    total, measured = 0.0, 0
    for d in days:
        if d in known:
            total, measured = total + known[d], measured + 1
        else:
            same = whole.get(d.month) or []
            total += sum(same) / len(same) if len(same) >= 25 else level * curve[d.month - 1]
    return total, measured


def billing_year(start: str, today: date) -> tuple[date, date]:
    """Abrechnungsjahr, in dem ``today`` liegt. ``start``: „01.03.“; leer = Kalenderjahr."""
    m = re.match(r"\s*(\d{1,2})\.\s*(\d{1,2})", start or "")
    try:
        first = date(today.year, int(m[2]), min(int(m[1]), 28)) if m else date(today.year, 1, 1)
    except ValueError:
        first = date(today.year, 1, 1)
    if first > today:
        first = first.replace(year=first.year - 1)
    return first, first.replace(year=first.year + 1) - timedelta(days=1)


# ── Stundenwerte: Grundlast, Tagesverlauf, Ausreißer ────────────────────────

def house_hours(cfg: dict[str, Any], tz: Any) -> dict[datetime, float]:
    """Verbrauch des Hauses je Stunde in kW, Ortszeit."""
    from .forecast import history
    hist = history(cfg)
    has_batt = bool(((cfg.get("pv") or {}).get("sensors") or {}).get("battery_power"))
    only_meter = bool((cfg.get("pv") or {}).get("only_meter"))
    out: dict[datetime, float] = {}
    for at, grid in hist["grid"].items():
        if has_batt and at not in hist["batt"]:
            continue
        kw = abs(grid) if only_meter else hist["pv"].get(at, 0.0) - grid - hist["batt"].get(at, 0.0)
        if -0.5 <= kw <= power_history.MAX_W / 1000:
            out[at.astimezone(tz)] = max(0.0, kw)
    return out


def nights(hours: dict[datetime, float]) -> dict[date, float]:
    """Ruhigste Stunde jeder Nacht (0 bis 5 Uhr) in Watt: Das läuft immer."""
    by: dict[date, list[float]] = defaultdict(list)
    for at, kw in hours.items():
        if at.hour < 5:
            by[at.date()].append(kw)
    return {d: min(v) * 1000 for d, v in by.items() if len(v) >= 4}


def baseload(hours: dict[datetime, float], price_ct: float) -> dict[str, Any] | None:
    low = nights(hours)
    if len(low) < 7:
        return None
    days = sorted(low)
    watt = round(median(low[d] for d in days[-14:]) / 5) * 5
    year = watt * 8.766
    level = "low" if watt < 120 else "normal" if watt < 300 else "high"
    word = {"low": "Das ist wenig.", "normal": "Das ist für ein Einfamilienhaus üblich.", "high": "Das ist viel. Oft stecken alte Kühlgeräte, Umwälzpumpen, Server oder Geräte im Standby dahinter, im Winter auch die Heizung."}[level]
    out = {"watt": watt, "kwh_year": round(year), "cost_year": round(year * price_ct / 100, 2), "level": level, "text": word, "change": None}
    if len(days) >= 16:
        now, before = median(low[d] for d in days[-5:]), median(low[d] for d in days[-26:-5])
        if abs(now - before) >= 40 and abs(now - before) >= before * 0.25:
            more = now > before
            diff = round(abs(now - before) / 5) * 5
            euro = f", aufs Jahr etwa {_n(diff * 8.766 * price_ct / 100)} Euro" if price_ct else ""
            out["change"] = {"watt": diff if more else -diff, "text": f"Seit ein paar Nächten sind es etwa {diff} Watt {'mehr' if more else 'weniger'} als davor{euro}." + (" Läuft vielleicht etwas Neues durch?" if more else "")}
    return out


BLOCKS = (("nachts", 0, 6), ("vormittags", 6, 12), ("nachmittags", 12, 18), ("abends", 18, 24))


def profile(hours: dict[datetime, float]) -> dict[str, Any] | None:
    by: dict[int, list[float]] = defaultdict(list)
    for at, kw in hours.items():
        by[at.hour].append(kw)
    if len(by) < 24 or min(len(v) for v in by.values()) < 7:
        return None
    mean = [sum(by[h]) / len(by[h]) for h in range(24)]
    total = sum(mean) or 1.0
    blocks = [{"name": n, "kwh": round(sum(mean[a:b]), 1), "share": round(sum(mean[a:b]) / total * 100)} for n, a, b in BLOCKS]
    top = max(range(24), key=lambda h: mean[h])
    return {"hours": [round(x, 2) for x in mean], "blocks": blocks, "day": round(total, 1), "top": top}


def outliers(hours: dict[datetime, float], price_ct: float, cars: dict[str, float]) -> list[dict[str, Any]]:
    """Tage mit deutlich mehr Verbrauch als üblich. ``cars``: geladene kWh je Tag, damit das Auto nicht als Rätsel dasteht."""
    by: dict[date, list[float]] = defaultdict(list)
    for at, kw in hours.items():
        by[at.date()].append(kw)
    full = {d: sum(v) for d, v in by.items() if len(v) >= 23}
    if len(full) < 10:
        return []
    usual = median(full.values())
    rows = []
    for d, kwh in full.items():
        extra = kwh - usual
        if extra < 5 or kwh < usual * 1.4:
            continue
        car = cars.get(d.isoformat(), 0.0)
        cost = f", rund {_n(extra * price_ct / 100, 2)} € mehr" if price_ct else ""
        why = f" Das Auto hat an dem Tag etwa {_n(car)} kWh geladen." if car >= extra * 0.4 else ""
        rows.append({"date": d.isoformat(), "kwh": round(kwh, 1), "extra": round(extra, 1), "car": bool(why), "text": f"{DAYS[d.weekday()]}, {d.day}. {_month(d)}: {_n(kwh)} statt üblich {_n(usual)} kWh{cost}.{why}"})
    return sorted(rows, key=lambda r: -r["extra"])[:4]


def _car_days(cfg: dict[str, Any], first: date) -> dict[str, float]:
    from app.database.db import get_connection
    size = {str(v.get("id")): float(v.get("battery_capacity_kwh") or 0) for v in (cfg.get("vehicles") or {}).get("items") or [] if isinstance(v, dict)}
    out: dict[str, float] = defaultdict(float)
    try:
        with get_connection() as conn:
            for r in conn.execute("SELECT vehicle_id, day, charged_pct FROM vehicle_charging_daily WHERE day>=?", (first.isoformat(),)):
                out[r["day"]] += max(0.0, float(r["charged_pct"] or 0)) * size.get(str(r["vehicle_id"]), 0.0) / 100
    except Exception:  # noqa: BLE001 — ohne Autos keine Tabelle
        return {}
    return dict(out)


# ── Zusammen ────────────────────────────────────────────────────────────────

def money(cfg: dict[str, Any], data: dict[str, dict[str, float]], today: date) -> dict[str, Any]:
    """Was der Stromanbieter bekommt: Monat, Jahr und Abschlag. Ohne Preis nur Kilowattstunden.

    Die Einspeisevergütung zahlt der Netzbetreiber getrennt aus, sie senkt keine Nachzahlung und zählt deshalb hier nicht mit."""
    from app.modules.energy.router import _energy_tariffs
    feed_ct, price_ct, base, extra = _energy_tariffs(cfg)
    tariffs = (cfg.get("energy") or {}).get("tariffs") or {}
    # Die PV-Miete steht bei den festen Gebühren, wird aber getrennt bezahlt: Mit ihr kamen 1.998 € Nachzahlung heraus (27.12.2026)
    apart = min(float(tariffs.get("extra_fees_eur_year") or 0), float(tariffs.get("separate_eur_month") or 0) * 12)      # in ``extra`` schon abgezogen
    fixed_day = (base + extra) / 365
    done = {k: {d: v for d, v in data.get(k, {}).items() if d < today.isoformat()} for k in ("imp", "exp", "pv")}
    imp, exp = done["imp"], done["exp"]
    out: dict[str, Any] = {"separate": round(apart / 12, 2) or None, "price_ct": price_ct, "days": len(imp), "month": None, "year": None}
    if len(imp) < 7:
        return out
    cost = lambda kwh, days: kwh * price_ct / 100 + fixed_day * days  # noqa: E731
    first = today.replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    recent = [v for _, v in sorted(imp.items())[-14:]]
    pace = sum(recent) / len(recent)
    this = {d: data["imp"][d] for d in data["imp"] if d.startswith(f"{today:%Y-%m}")}
    if (len(this) >= today.day - 2 and len(this) >= 3) or today.day <= 3:
        so_far = sum(this.values())
        left = (last - today).days
        kwh = so_far + max(0.0, pace - this.get(today.isoformat(), 0.0)) + pace * left
        before = {d: v for d, v in imp.items() if d.startswith(f"{first - timedelta(days=1):%Y-%m}")}
        out["month"] = {"name": _month(first), "so_far": round(so_far), "kwh": round(kwh), "cost": round(cost(kwh, last.day), 2), "cost_so_far": round(cost(so_far, today.day), 2),
                        "before": round(cost(sum(before.values()), len(before)), 2) if len(before) >= 27 else None, "before_name": _month(first - timedelta(days=1))}
    if len(imp) < MIN_DAYS:
        return out
    made, common = done["pv"], set(done["pv"]) & set(imp)
    own = max(0.0, sum(made[d] for d in common) - sum(exp.get(d, 0.0) for d in common))
    bought = sum(imp[d] for d in common)
    curve = shape(own / (own + bought) if own + bought else 0.0)
    start, end = billing_year(str(tariffs.get("billing_start") or ""), today)
    days = _span(start, end)
    kwh, measured = project(imp, days, curve)
    fed, _ = project(exp, days, SUN) if sum(exp.values()) >= 5 else (0.0, 0)
    total = cost(kwh, len(days))
    share = measured / len(days)
    advance = float(tariffs.get("advance_eur_month") or 0)
    # je weniger gemessen ist, desto breiter die Spanne
    spread = 0.05 + 0.25 * (1 - share)      # Rücktest: drei Monate voraus 12 %, vier Monate 23 % daneben
    year = {"from": start.isoformat(), "to": end.isoformat(), "kwh": round(kwh), "fed": round(fed), "cost": round(total), "low": round(total * (1 - spread)), "high": round(total * (1 + spread)), "measured": round(share * 100), "fixed": round(base + extra), "credit": round(fed * feed_ct / 100),
            "advance": advance or None, "balance": None, "fair": round(total / 12), "level": "none", "text": ""}
    if price_ct:
        about = f"Voraussichtlich {_n(kwh)} kWh und etwa {_n(total)} € im Abrechnungsjahr ({start.day}.{start.month}.{start.year} bis {end.day}.{end.month}.{end.year}){f', davon {_n(base + extra)} € feste Kosten' if base + extra >= 1 else ''}."
        if advance:
            diff = advance * 12 - total
            year["balance"] = round(diff)
            sure = abs(diff) > total * spread
            year["level"] = "good" if diff >= 0 or not sure else "bad"
            year["text"] = (f"{about} Mit {_n(advance)} € Abschlag " + (f"bekommst du etwa {_n(diff)} € zurück." if diff >= 0 and sure else f"musst du etwa {_n(-diff)} € nachzahlen. Passend wären rund {_n(total / 12)} € im Monat." if sure else f"kommst du ungefähr hin, nach heutigem Stand mit etwa {_n(abs(diff))} € {'Guthaben' if diff >= 0 else 'Nachzahlung'}."))
        else:
            year["text"] = f"{about} Das sind rund {_n(total / 12)} € im Monat. Trag deinen Abschlag im Admin unter Energie ein, dann sage ich dir, ob er reicht."
        other = ([f"{f'{apart / 12:.2f}'.replace('.', ',')} € im Monat, die du getrennt zahlst,"] if apart >= 1 else []) + (["die Einspeisevergütung vom Netzbetreiber"] if year["credit"] >= 5 else [])
        if other:
            year["text"] += f" Nicht mitgerechnet: {' und '.join(other)}."
    else:
        year["text"] = f"Voraussichtlich {_n(kwh)} kWh im Jahr. Für die Kosten fehlt der Strompreis im Admin unter Energie."
    out["year"] = year
    return out


SILENT_DAYS = 14


def solar_fault(pv: dict[str, float], today: date) -> dict[str, Any] | None:
    """Liefert die Anlage zwei Wochen lang fast nichts, obwohl sie es für die Jahreszeit müsste? Einzelne trübe Tage zählen nicht."""
    known = {date.fromisoformat(d): v for d, v in pv.items() if d < today.isoformat()}
    recent = [known.get(today - timedelta(days=i), 0.0) for i in range(1, SILENT_DAYS + 1)]
    earlier = {d: v for d, v in known.items() if d < today - timedelta(days=SILENT_DAYS)}
    good = sorted((v / SUN[d.month - 1] for d, v in earlier.items() if v > 0), reverse=True)
    if len(good) < 40:
        return None
    # üblicher Tag aus der besseren Hälfte: Ein Ausfall, der schon länger läuft, soll das Maß nicht verderben
    usual = median(good[:max(20, len(earlier) // 2)]) * SUN[today.month - 1] * 0.8
    # Eine kleine oder verschattete Anlage liefert im Winterhalbjahr zu Recht nichts: Die Sonne steht zu tief. Dann nur warnen, wenn der
    # gleiche Monat im Vorjahr gut lief. Große Anlagen und die hellen Monate sind eindeutig.
    year_ago = [v for d, v in earlier.items() if d.month == today.month and d.year < today.year]
    proven = len(year_ago) >= 15 and sum(year_ago) / len(year_ago) >= usual * 0.5
    if not proven and SUN[today.month - 1] < 0.9 and median(good[:20]) < 8:
        return None
    mean = sum(recent) / len(recent)
    if usual < 0.1 or mean >= usual * 0.1:
        return None
    last = max((d for d, v in known.items() if v >= usual * 0.5), default=None)
    since = f"seit dem {last.day}. {_month(last)}" if last else "seit Wochen"
    return {"since": last.isoformat() if last else None, "usual": round(usual, 1), "text": f"Die Solaranlage liefert {since} fast nichts, üblich wären um diese Zeit etwa {_n(usual, 1)} kWh am Tag. Schau bitte in die App des Wechselrichters. Zeigt sie Ertrag, ist nur die Verbindung gestört, sonst prüfe Stecker und Sicherung. Auch Schnee auf den Modulen kann der Grund sein."}


def watch_solar(cfg: dict[str, Any], now: datetime) -> bool:
    """Aus der Hintergrundschleife: höchstens eine Meldung im Monat, solange die Störung besteht."""
    from app.database.db import get_connection, read_state, write_state
    from app.modules.pv import past
    from app.services import equipment
    if not premium.has("pv_stats") or not equipment.solar(cfg) or not 9 <= now.hour < 19:
        return False
    with get_connection() as conn:
        state = read_state(conn, "plus_solar_watch", {}) or {}
    if state.get("checked") == now.date().isoformat():
        return False
    data = past.load(cfg, now.date() - timedelta(days=365), now.date())
    if not data or not data.get("pv"):
        return False                            # Home Assistant weg: später noch einmal
    fault = solar_fault(data["pv"], now.date())
    told = state.get("told") if fault else None
    send = bool(fault) and (not told or (now.date() - date.fromisoformat(told)).days >= 30)
    if send:
        from app.services.notification_service import NotificationService
        NotificationService().create_manual_notification(fault["text"], entity_id="solar_fault", title="☀️ Solaranlage prüfen")
    with get_connection() as conn:
        write_state(conn, "plus_solar_watch", {"checked": now.date().isoformat(), "told": now.date().isoformat() if send else told})
    return send


def tips(cfg: dict[str, Any], data: dict[str, dict[str, float]], cash: dict[str, Any], base: dict[str, Any] | None, today: date) -> list[str]:
    from app.modules.energy.router import _energy_tariffs
    feed_ct, price_ct, *_ = _energy_tariffs(cfg)
    out = []
    if base and base["watt"] >= 150 and price_ct:
        out.append(f"50 Watt weniger Dauerverbrauch sparen etwa {_n(50 * 8.766 * price_ct / 100)} € im Jahr. Zum Suchen: nachts Geräte einzeln abschalten und mich fragen, was das Haus gerade braucht.")
    since = (today - timedelta(days=30)).isoformat()
    fed = sum(v for d, v in data.get("exp", {}).items() if d >= since)
    if fed >= 15 and price_ct > feed_ct:
        out.append(f"In den letzten 30 Tagen gingen {_n(fed)} kWh Sonnenstrom ins Netz. Im Haus genutzt wären sie bis zu {_n(fed * (price_ct - feed_ct) / 100)} € mehr wert gewesen. Die Prognose zeigt, wann es sich lohnt.")
    return out


def full_report() -> dict[str, Any]:
    """Für Display und App: dazu die einzeln gemessenen Geräte, auch wenn das Haus keinen Zähler hat."""
    out = dict(report())
    if out.get("licensed"):
        try:
            from app.modules.plugs.service import view
            out["devices"] = view()
        except Exception as exc:  # noqa: BLE001 — der Stromcheck geht auch ohne
            from app.audit.service import AuditService
            AuditService().log_warn(source="plugs", message=f"{type(exc).__name__}: {exc}")
    return out


def report(cfg: dict[str, Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Alles für Display, Admin und Sprache. Prüft die Lizenz selbst."""
    if not premium.has(FEATURE):
        return {"licensed": False, "message": premium.refusal(FEATURE)}
    from app.modules.pv import past
    from app.services import equipment
    from app.services.situation_service import now_local
    cfg, now = cfg if cfg is not None else equipment.config(), now or now_local()
    if not equipment.meter(cfg):
        return {"licensed": True, "empty": True, "missing": "Dafür brauche ich einen Stromzähler. Einrichten kannst du ihn im Admin unter Energie."}
    key = (repr((cfg.get("energy") or {}).get("tariffs")), repr((cfg.get("energy") or {}).get("sensors")), now.date())
    with _lock:
        if _cache["key"] == key and time.monotonic() - _cache["at"] < CACHE_S:
            return _cache["data"]
    full = equipment.energy_config(cfg) or {}
    today = now.date()
    data = past.load(cfg, today - timedelta(days=365), today)
    if not data or not data.get("imp"):
        return {"licensed": True, "empty": True, "missing": "An die Stromdaten komme ich gerade nicht heran, versuch es bitte gleich noch einmal."}
    try:
        hours = house_hours(full, now.tzinfo)
    except Exception as exc:  # noqa: BLE001 — Kosten gehen auch ohne Stundenwerte
        from app.audit.service import AuditService
        AuditService().log_warn(source="power_check", message=f"Stundenwerte nicht abrufbar: {type(exc).__name__}: {exc}")
        hours = {}
    hours = {at: kw for at, kw in hours.items() if at.date() < today}
    cash = money(cfg, data, today)
    base = baseload(hours, cash["price_ct"])
    out = {"licensed": True, "empty": False, "solar": equipment.solar(cfg), "days": cash["days"], "has_price": bool(cash["price_ct"]), "month": cash["month"], "year": cash["year"], "base": base, "profile": profile(hours),
           "fault": solar_fault(data.get("pv") or {}, today) if equipment.solar(cfg) and premium.has("pv_stats") else None, "unusual": outliers(hours, cash["price_ct"], _car_days(cfg, today - timedelta(days=40))), "tips": tips(cfg, data, cash, base, today),
           "learning": None if cash["days"] >= MIN_DAYS else f"Für die Jahresrechnung brauche ich etwa {MIN_DAYS} Tage Aufzeichnung, bisher sind es {cash['days']}."}
    with _lock:
        _cache.update(at=time.monotonic(), key=key, data=out)
    return out


# ── Sprache ─────────────────────────────────────────────────────────────────

_ADVANCE = re.compile(r"\babschlag\w*\b|\bnachzahl\w*\b|\b(?:strom)?guthaben\b.*\bstrom\b|\bstrom\w*\b.*\b(?:guthaben|zurück\s*(?:bekomm\w*|erstattet))\b|\bjahresabrechnung\b", _I)
_BASE = re.compile(r"\bgrundlast\b|\bgrundverbrauch\b|\bdauerverbrauch\b|\bstandby\w*\b|\bstand-by\b|\b(?:strom\w*|verbrauch\w*|brauch\w*)\b.*\b(?:nachts|in\s+der\s+nacht)\b|\bnachts\b.*\b(?:strom\w*|verbrauch\w*)\b", _I)
_AHEAD = re.compile(r"(?=.*\bstrom\w*\b)(?=.*\b(?:kost\w*|zahl\w*|stromrechnung|teuer)\b)(?=.*\b(?:voraussichtlich|wohl|ungefähr\s+am\s+ende|am\s+(?:monats|jahres)?ende|wird|werden|dieses\s+jahr\s+insgesamt|hochgerechnet)\b)", _I)
_WHEN = re.compile(r"\b(?:wann|zu\s+welcher\s+(?:uhr|tages)zeit)\b.*\b(?:am\s+meisten|meiste[nr]?)\b.*\bstrom\b|\b(?:wann|zu\s+welcher\s+(?:uhr|tages)zeit)\b.*\bstrom\b.*\bam\s+meisten\b", _I)
_CHECK = re.compile(r"\bstrom-?check\b|\bstrom\w*\b.*\bauswert\w*\b|\bauswertung\b.*\bstrom\w*\b", _I)
_ODD = re.compile(r"\b(?:ungewöhnlich\w*|auffällig\w*|zu\s+viel)\b.*\bstrom\w*\b|\bstrom\w*\b.*\b(?:ungewöhnlich\w*|auffällig\w*|ausreißer)\b", _I)
_NOT = re.compile(r"\b(?:erinner\w*|notier\w*|trag\w*|termin\w*|waschmaschine|trockner|auto|laden|speicher|akku|reicht\s+(?:der|die)\s+(?:speicher|batterie)|gas\w*|wasser\w*|heizung\w*|miete|tabelle|liga)\b", _I)


def wanted(text: str) -> str | None:
    t = " ".join((text or "").split())
    if not t or len(t) > 120 or _NOT.search(t):
        return None
    return next((k for k, rx in (("check", _CHECK), ("year", _ADVANCE), ("base", _BASE), ("odd", _ODD), ("when", _WHEN), ("ahead", _AHEAD)) if rx.search(t)), None)


_RENT = re.compile(r"\b(?:pv|solar|photovoltaik|anlagen)\w*-?\s*miete\b|\bmiete\b.*\b(?:pv|solar\w*|photovoltaik\w*|anlage)\b", _I)


_BASE_FEE = re.compile(r"\bwie\s+hoch\b.*\bgrund(?:preis|gebühr)\b|\bwas\s+(?:kostet|ist)\b.*\bgrund(?:preis|gebühr)\b", _I)
_FEED_RATE = re.compile(r"\bwie\s+hoch\s+ist\s+(?:(?:die|meine|unsere|eigentlich)\s+)*einspeisevergütung\W*$|\bwie\s*viel\b.*\bfür\s+(?:eine|die|jede)\s+eingespeiste\s+kilowattstunde\b", _I)
_PER_DAY = re.compile(r"\b(?:was|wie\s*viel)\b.*\bstrom\b.*\b(?:am\s+tag|pro\s+tag|täglich)\b|\b(?:was|wie\s*viel)\b.*\b(?:am\s+tag|pro\s+tag|täglich)\b.*\bstrom\b", _I)


def _tariff_answer(text: str, cfg: dict[str, Any]) -> str | None:
    from app.modules.pv import past
    from app.services import equipment
    from app.services.situation_service import now_local
    tariffs = (cfg.get("energy") or {}).get("tariffs") or {}
    value = lambda k: float(tariffs.get(k) or 0)  # noqa: E731
    if _BASE_FEE.search(text):
        base = value("base_price_eur_year")
        return f"Der Grundpreis beträgt {_n(base, 2)} Euro im Jahr, das sind {_n(base / 12, 2)} Euro im Monat." if base else "Der Grundpreis ist im Admin unter Energie nicht eingetragen."
    if _FEED_RATE.search(text) and equipment.solar(cfg):
        rate = value("feed_in_ct")
        if not rate:
            return "Die Einspeisevergütung ist im Admin unter Energie nicht eingetragen."
        more = past.answer("Wie viel Geld bekomme ich dieses Jahr für die Einspeisung?", cfg) if premium.has("pv_stats") and equipment.feeds_in(cfg) else ""
        return f"Hinterlegt sind {f'{rate:.2f}'.rstrip('0').rstrip('.').replace('.', ',')} Cent je eingespeister Kilowattstunde. {more or ''}".strip()
    if _PER_DAY.search(text) and re.search(r"kost|zahl|bezahl", text, _I) and equipment.meter(cfg):
        if not premium.has("energy_costs"):
            return premium.refusal("energy_costs")
        today = now_local().date()
        data = past.load(cfg, today - timedelta(days=14), today) or {}
        days = [v for d, v in (data.get("imp") or {}).items() if d < today.isoformat()]
        if len(days) < 3 or not value("grid_price_ct"):
            return None
        mean = sum(days) / len(days)
        return f"In den letzten {len(days)} Tagen im Schnitt {_n(mean * value('grid_price_ct') / 100, 2)} Euro am Tag, für {_n(mean, 1)} Kilowattstunden aus dem Netz."
    return None


def handle(text: str) -> tuple[str, bool] | None:
    """(Antwort, Ansicht öffnen)"""
    from app.services import equipment
    if len(text or "") <= 100 and (said := _tariff_answer(text or "", equipment.config())):
        return said, False
    if _RENT.search(text or "") and re.search(r"\bwie\s*viel\b|\bwie\s+hoch\b|\bwas\b", text, _I):
        rent = float(((equipment.config().get("energy") or {}).get("tariffs") or {}).get("separate_eur_month") or 0)
        return (f"Eingetragen sind {_n(rent, 2)} Euro im Monat, also {_n(rent * 12, 2)} im Jahr. Das zählt nicht zu den Stromkosten." if rent
                else "Eine Miete für die Solaranlage ist im Admin unter Energie nicht eingetragen."), False
    if not (what := wanted(text)):
        return None
    if not equipment.meter(equipment.config()):
        return "Dafür brauche ich einen Stromzähler, und der ist bei mir nicht eingerichtet.", False
    if not premium.has(FEATURE):
        return ("Dauerverbrauch und Tagesverlauf werte ich in Erika Plus aus. Was das Haus gerade braucht, kannst du mich jederzeit fragen." if what in ("base", "when", "odd") else premium.refusal(FEATURE)), False
    r = report()
    if r.get("missing"):
        return r["missing"], False
    from . import discover
    discover.note("power_check")
    say = lambda s: s.replace(" €", " Euro").replace(" kWh", " Kilowattstunden")  # noqa: E731
    month, year, base = r["month"], r["year"], r["base"]
    if what == "check":
        parts = [r["fault"] and r["fault"]["text"], year and year["text"], base and f"Dauernd laufen etwa {base['watt']} Watt."]
        return say(" ".join(p for p in parts if p) or r["learning"] or "Dafür fehlen mir noch Daten."), True
    if what == "ahead" and re.search(r"\bmonat\w*\b", text, _I) and month:
        if not r["has_price"]:
            return f"Diesen Monat werden es voraussichtlich {_n(month['kwh'])} Kilowattstunden aus dem Netz. Für die Kosten fehlt der Strompreis im Admin.", False
        old = f" Im {month['before_name']} waren es {_n(month['before'])} Euro." if month["before"] else ""
        return f"Im {month['name']} werden es voraussichtlich etwa {_n(month['cost'])} Euro, bisher sind es {_n(month['cost_so_far'])}.{old}", False
    if what in ("year", "ahead"):
        return say(year["text"] if year else r["learning"] or "Dafür fehlen mir noch Daten."), False
    if what == "base":
        if not base:
            return "Dafür brauche ich Stundenwerte von mindestens sieben Nächten, die fehlen mir noch.", False
        cost = f" Das kostet im Jahr {'bis zu' if r['solar'] else 'rund'} {_n(base['cost_year'])} Euro." if base["cost_year"] else ""
        return f"Nachts laufen dauernd etwa {base['watt']} Watt.{cost} {base['text']}{' ' + base['change']['text'] if base['change'] else ''}", False
    if what == "odd":
        rows = [x for x in r["unusual"] if not x["car"]] or r["unusual"]
        return say(f"Aufgefallen ist mir {rows[0]['text']}") if rows else "In den letzten vier Wochen war kein Tag auffällig.", False
    p = r["profile"]
    if not p:
        return "Dafür brauche ich Stundenwerte von mindestens einer Woche, die fehlen mir noch.", False
    top = max(p["blocks"], key=lambda b: b["share"])
    return f"Am meisten braucht ihr {top['name']}, das sind {top['share']} Prozent vom Tag. Die stärkste Stunde beginnt meist um {p['top']} Uhr.", False
