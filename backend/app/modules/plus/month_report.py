"""Monatsbericht in Euro (Erika Plus): eine Ansicht für Display, Admin und App, dazu eine kurze gesprochene Fassung.

Alle Zahlen kommen aus festem Code (Langzeitstatistik von Home Assistant und Erikas eigene Aufzeichnungen); das Sprachmodell
ist nicht beteiligt. Was es im Haus nicht gibt, fehlt im Bericht: ohne Solaranlage keine Ersparnis, ohne Zähler keine Kosten.
Fertige Monate werden einmal gerechnet und gemerkt."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta
from typing import Any

from app.services import premium
from app.services.period import DAYS, MONTHS

_I = re.IGNORECASE
FEATURE = "month_report"
KEY = "plus_month_reports"
VERSION = 4                    # 4: Ausfall am Monatsende; 3: Kosten ohne PV-Miete und Einspeisevergütung, Zählerwerte
KEEP = 24


def _state() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        kept = read_state(conn, KEY, {}) or {}
    return kept if isinstance(kept, dict) else {}


def _save(state: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, KEY, state)


def _bounds(month: str) -> tuple[date, date]:
    first = date(int(month[:4]), int(month[5:7]), 1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _before(month: str) -> str:
    return f"{_bounds(month)[0] - timedelta(days=1):%Y-%m}"


def _de(x: float, digits: int = 0) -> str:
    whole, _, rest = f"{abs(x):,.{digits}f}".partition(".")
    return f"{'-' if x < 0 and round(abs(x), digits) else ''}{whole.replace(',', '.')}{',' + rest if rest else ''}"


def _euro(x: float) -> str:
    return f"{_de(x, 2)} €"


def _today() -> date:
    from app.services.situation_service import now_local
    return now_local().date()


def valid(month: Any, today: date | None = None) -> str:
    """„2026-11“ geprüft; leer oder Unsinn → der letzte volle Monat."""
    today = today or _today()
    text = str(month or "")
    if re.fullmatch(r"20\d\d-(?:0[1-9]|1[0-2])", text) and text <= f"{today:%Y-%m}":
        return text
    return _before(f"{today:%Y-%m}")


def _change(now: float, old: float, less_is_good: bool, what: str = "") -> dict[str, Any] | None:
    if old < 0.5:
        return None
    pct = round((now / old - 1) * 100)
    if abs(pct) < 3:
        return {"text": f"{what}wie im Vormonat", "good": None}
    if pct >= 150:
        return {"text": f"{what}{_de(now / old, 1)}-mal so viel wie im Vormonat", "good": not less_is_good}
    if 95 <= pct <= 105:
        return {"text": f"{what}doppelt so viel wie im Vormonat", "good": not less_is_good}
    return {"text": f"{what}{abs(pct)} % {'mehr' if pct > 0 else 'weniger'} als im Vormonat", "good": (pct < 0) == less_is_good}


def _sum(values: dict[str, float], month: str) -> float:
    return sum(v for d, v in values.items() if d.startswith(month))


def _energy(cfg: dict[str, Any], month: str, last: date, out: dict[str, Any]) -> None:
    from app.modules.energy.router import _energy_tariffs, _fixed_costs
    from app.modules.pv import past
    from app.services import equipment as E
    if not (E.meter(cfg) or E.solar(cfg)):
        return
    prev = _before(month)
    data = past.load(cfg, _bounds(prev)[0], last)
    if not data:
        out["missing"] = "Die Stromdaten waren gerade nicht erreichbar."
        return
    first = _bounds(month)[0]
    feed_ct, price_ct, base, extra = _energy_tariffs(cfg)
    now = {k: _sum(v, month) for k, v in data.items()}
    old = {k: _sum(v, prev) for k, v in data.items()}
    days = {d: v for d, v in data["imp"].items() if d.startswith(month)}
    sunny = {d: v for d, v in data["pv"].items() if d.startswith(month)}
    if not days and not sunny:
        return
    full_before = len([d for d in (data["imp"] or data["pv"]) if d.startswith(prev)]) >= 25 and out["complete"]
    began = date.fromisoformat(min([*days, *sunny]))
    if (began - first).days >= 2:
        out["note"] = f"Aufgezeichnet ist dieser Monat erst ab dem {began.day}. {MONTHS[began.month - 1]}."
    noon = lambda d: datetime(d.year, d.month, d.day, 12)  # noqa: E731
    solar, both = E.solar(cfg), E.feeds_in(cfg)
    if days:
        fixed = _fixed_costs(noon(began), noon(last), base + extra) if price_ct else 0.0
        bought, credit = now["imp"] * price_ct / 100, now["exp"] * feed_ct / 100 if both else 0.0
        if price_ct:
            lines = [f"{_de(now['imp'])} kWh aus dem Netz: {_euro(bought)}"]
            if fixed >= 0.01:
                lines.append(f"Grundpreis und feste Gebühren: {_euro(fixed)}")
            if credit >= 0.01:
                lines.append(f"Einspeisevergütung, kommt getrennt vom Netzbetreiber: {_euro(credit)}")
            out["kpis"].append({"id": "cost", "label": "Strom hat gekostet", "value": _euro(bought + fixed), "hint": f"davon Verbrauch {_euro(bought)}" if fixed >= 0.01 else "",
                                "change": _change(now["imp"], old["imp"], True, "Verbrauch ") if full_before else None})
            out["sections"].append({"title": "Stromrechnung", "lines": lines})
        else:
            out["kpis"].append({"id": "use", "label": "Strom aus dem Netz", "value": f"{_de(now['imp'])} kWh", "hint": "Strompreis fehlt im Admin", "change": _change(now["imp"], old["imp"], True) if full_before else None})
        top = max(days, key=lambda d: days[d])
        day = date.fromisoformat(top)
        mean = now["imp"] / max(1, len(days))
        if days[top] >= mean * 1.4 and days[top] - mean >= 6:
            more = f", etwa {_euro((days[top] - mean) * price_ct / 100)} mehr als an einem normalen Tag" if price_ct else ""
            out["tips"].append(f"Am meisten Netzstrom floss am {DAYS[day.weekday()]}, dem {day.day}. {MONTHS[day.month - 1]}: {_de(days[top])} kWh{more}.")
    if solar and sunny:
        lines = [f"Erzeugt: {_de(now['pv'])} kWh"]
        best = max(sunny, key=lambda d: sunny[d])
        if sunny[best] > 0.5:
            at = date.fromisoformat(best)
            lines.append(f"Bester Tag: {at.day}. {MONTHS[at.month - 1]} mit {_de(sunny[best], 1)} kWh")
        if both and days:
            own = max(0.0, now["pv"] - now["exp"])
            used = own + now["imp"]
            lines.append(f"Selbst genutzt: {_de(own)} kWh, eingespeist: {_de(now['exp'])} kWh")
            if used > 0.5:
                lines.append(f"Vom eigenen Dach kamen {_de(own / used * 100)} % eures Stroms")
            if price_ct:
                saved = own * price_ct / 100 + now["exp"] * feed_ct / 100
                before = max(0.0, old["pv"] - old["exp"]) * price_ct / 100 + old["exp"] * feed_ct / 100
                out["kpis"].append({"id": "saved", "label": "Solaranlage hat gespart", "value": _euro(saved), "hint": f"{_de(own)} kWh mussten nicht gekauft werden", "change": _change(saved, before, False) if full_before else None})
                lost = now["exp"] * (price_ct - feed_ct) / 100
                if now["exp"] >= 20 and lost >= 3:
                    out["tips"].append(f"{_de(now['exp'])} kWh gingen ins Netz. Selbst verbraucht hätten sie bis zu {_euro(lost)} mehr gebracht, zum Beispiel mit Waschmaschine oder Auto am Mittag.")
        else:
            out["kpis"].append({"id": "sun", "label": "Solaranlage", "value": f"{_de(now['pv'])} kWh", "hint": "", "change": _change(now["pv"], old["pv"], False) if full_before else None})
        out["sections"].append({"title": "Solaranlage", "lines": lines})
    marks = sorted({*days, *(sunny if solar else {})})
    if len(marks) >= 3:
        out["chart"] = {"unit": "kWh", "days": [int(d[8:]) for d in marks], "grid": [round(days.get(d, 0.0), 1) for d in marks] if days else [],
                        "solar": [round(sunny.get(d, 0.0), 1) for d in marks] if solar and sunny else []}


def _cars(cfg: dict[str, Any], month: str, last: date, out: dict[str, Any]) -> None:
    from app.database.db import get_connection
    from app.modules.energy.router import _energy_tariffs
    from app.services import equipment as E
    price_ct = _energy_tariffs(cfg)[1]
    lines = []
    with get_connection() as conn:
        for car in E.cars(cfg):
            if not car.get("battery_entity"):
                continue
            row = conn.execute("SELECT SUM(charged_pct) AS pct, COUNT(*) AS n FROM vehicle_charging_daily WHERE vehicle_id=? AND day >= ? AND day <= ? AND charged_pct >= 3",
                               (str(car.get("id")), f"{month}-01", last.isoformat())).fetchone()
            if not row or not row["n"]:
                continue
            label, size = car.get("label") or "Auto", float(car.get("battery_capacity_kwh") or 0)
            kwh = float(row["pct"] or 0) / 100 * size
            text = f"{label}: an {'einem Tag' if row['n'] == 1 else str(row['n']) + ' Tagen'} geladen"
            if size:
                text += f", zusammen etwa {_de(kwh)} kWh" + (f". Aus dem Netz wären das {_euro(kwh * price_ct / 100)}" if price_ct else "")
            lines.append(text)
    if lines:
        out["sections"].append({"title": "Auto", "lines": lines})


def refresh_cars(cfg: dict[str, Any]) -> None:
    """Nur den Abschnitt „Auto“ in den gespeicherten Berichten neu rechnen, alles andere bleibt, wie es war."""
    state = _state()
    for month, report in (state.get("done") or {}).items():
        old = [s for s in report.get("sections") or [] if s.get("title") == "Auto"]
        if not old:
            continue
        fresh: dict[str, Any] = {"sections": []}
        _cars(cfg, month, _bounds(month)[1], fresh)
        at = report["sections"].index(old[0])
        report["sections"][at:at + 1] = fresh["sections"]
    _save(state)


def _home(cfg: dict[str, Any], first: date, last: date, tz: Any, out: dict[str, Any]) -> None:
    from . import week_review as W
    lines = W.collect((W._robots, W._machines, W._chores, W._talks), cfg, first, last, tz)
    if lines:
        out["sections"].append({"title": "Im Haus", "lines": [x.rstrip(".") for x in lines]})


def _compute(cfg: dict[str, Any], month: str, today: date, tz: Any) -> dict[str, Any]:
    first, end = _bounds(month)
    last = min(end, today)
    out: dict[str, Any] = {"v": VERSION, "month": month, "title": f"{MONTHS[first.month - 1]} {first.year}", "complete": end < today, "kpis": [], "sections": [], "tips": [], "note": ""}
    if not out["complete"]:
        out["note"] = f"Der Monat läuft noch, Stand {today.day}. {MONTHS[today.month - 1]}."
    for part, args in ((_energy, (month, last, out)), (_cars, (month, last, out)), (_home, (first, last, tz, out))):
        try:
            part(cfg, *args)
        except Exception as exc:  # noqa: BLE001 — ein fehlender Teil kürzt nur den Bericht
            out["missing"] = "Ein Teil der Daten war gerade nicht erreichbar."
            from app.audit.service import AuditService
            AuditService().log_warn(source="month_report", message=f"Monatsbericht ohne {part.__name__.strip('_')}: {type(exc).__name__}: {exc}")
    return out


def _first_month(cfg: dict[str, Any], today: date) -> str:
    """Ab wann es Daten gibt; einmal am Tag nachgesehen."""
    state = _state()
    kept = state.get("first") or {}
    if kept.get("on") == today.isoformat():
        return str(kept["month"])
    from app.database.db import get_connection
    marks: list[str] = []
    try:
        from app.modules.pv import past
        from app.services import equipment as E
        if E.meter(cfg) or E.solar(cfg):
            data = past.load(cfg, today - timedelta(days=400), today) or {}
            marks += [min(v)[:7] for v in data.values() if v]
    except Exception:  # noqa: BLE001
        pass
    with get_connection() as conn:
        for sql in ("SELECT MIN(started_at) AS a FROM robot_runs", "SELECT MIN(day) AS a FROM vehicle_charging_daily"):
            try:
                row = conn.execute(sql).fetchone()
            except Exception:  # noqa: BLE001 — Tabelle gibt es noch nicht
                continue
            if row and row["a"]:
                marks.append(str(row["a"])[:7])
    month = min(marks, default=f"{today:%Y-%m}")
    _save({**_state(), "first": {"on": today.isoformat(), "month": month}})
    return month


def months(cfg: dict[str, Any], today: date) -> list[dict[str, str]]:
    first, m, out = _first_month(cfg, today), f"{today:%Y-%m}", []
    while m >= first and len(out) < KEEP:
        d = _bounds(m)[0]
        out.append({"month": m, "title": f"{MONTHS[d.month - 1]} {d.year}"})
        m = _before(m)
    return out


def report(month: Any = None, cfg: dict[str, Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Der Bericht als Daten für die Ansichten. Prüft die Lizenz selbst, damit kein Weg daran vorbeiführt."""
    if not premium.has(FEATURE):
        return {"licensed": False, "message": premium.refusal(FEATURE)}
    from app.services import equipment
    from app.services.situation_service import now_local
    cfg, now = cfg if cfg is not None else equipment.config(), now or now_local()
    today = now.date()
    month = valid(month, today)
    kept = (_state().get("done") or {}).get(month)
    if not kept or kept.get("v") != VERSION:
        kept = _compute(cfg, month, today, now.tzinfo)
        if kept["complete"] and not kept.get("missing") and (kept["kpis"] or kept["sections"]):
            state = _state()
            done = {**(state.get("done") or {}), month: kept}
            _save({**state, "done": {m: done[m] for m in sorted(done)[-KEEP:]}})
    return {"licensed": True, **kept, "empty": not (kept["kpis"] or kept["sections"]), "months": months(cfg, today)}


def spoken(data: dict[str, Any]) -> str:
    """Kurz zum Vorlesen; alles Weitere steht in der Ansicht."""
    if data.get("empty"):
        return f"Für {data['title']} habe ich noch nichts aufgezeichnet."
    name = data["title"].split()[0]
    say = lambda v: v.replace(" €", " Euro").replace(" kWh", " Kilowattstunden").replace("%", "Prozent")  # noqa: E731
    lead = f"Euer {name}" if data["complete"] else f"Euer {name} bisher"
    parts = [f"{k['label']}: {say(k['value'])}{', ' + say(k['change']['text']) if k.get('change') else ''}." for k in data["kpis"][:3]]
    if not parts:
        parts = [say(x) + "." for x in data["sections"][0]["lines"][:3]]
    return f"{lead}. {' '.join(parts)} Den ganzen Bericht zeige ich auf dem Display, du findest ihn auch in der App."


_ASK = re.compile(r"\bmonats?(?:bericht|rückblick|übersicht|abrechnung|zusammenfassung)\w*\b|\b(?:wie\s+war|was\s+war)\b.*\b(?:unser|der|im)\w*\s+(?:(?:letzte[rn]?|vergangene[rn]?)\s+)?monat\b"
                  r"|\b(?:bericht|rückblick)\b.*\b(?:für|vom|über|zum)\b.*\b(?:monat|" + "|".join(MONTHS) + r")\b", _I)
_NOT = re.compile(r"\b(?:erinner\w*|termin\w*|schreib\w*|notier\w*|arbeit|firma|schule|wetter\w*)\b", _I)


def wanted(text: str) -> bool:
    t = " ".join((text or "").split())
    return len(t) <= 100 and bool(_ASK.search(t)) and not _NOT.search(t)


def handle(text: str) -> str | None:
    if not wanted(text):
        return None
    if not premium.has(FEATURE):
        return premium.refusal(FEATURE)
    from app.services.period import parse
    from . import discover
    discover.note("month")
    p = parse(text)
    data = report(f"{p.first:%Y-%m}" if p else None)
    show(data["month"])
    return spoken(data)


def show(month: str) -> None:
    """Das Display öffnet den Bericht."""
    import json
    from datetime import timezone
    from app.database.db import get_connection, write_state
    until = (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat()
    with get_connection() as conn:
        write_state(conn, "display_intent", json.dumps({"mode": "month_report", "month": month, "expires_at": until}))


def due(cfg: dict[str, Any], now: datetime) -> bool:
    """Am Monatsersten ab der eingestellten Uhrzeit; war Erika aus, bis zum dritten Tag (tagsüber)."""
    plus = cfg.get("plus") or {}
    if now.day > 3 or not plus.get("month_report", True):
        return False
    h, m = str(plus.get("month_report_time") or "10:00").split(":")
    minutes = now.hour * 60 + now.minute
    return minutes >= int(h) * 60 + int(m) and minutes < 21 * 60 and _state().get("sent") != f"{now:%Y-%m}"


def tick(cfg: dict[str, Any], now: datetime, announce: Any = None) -> str | None:
    if not premium.has(FEATURE) or not due(cfg, now):
        return None
    _save({**_state(), "sent": f"{now:%Y-%m}"})         # vor dem Rechnen merken: lieber keinmal als zweimal
    data = report(None, cfg, now)
    if data.get("empty"):
        return None
    facts = [f"{k['label']} {k['value']}" for k in data["kpis"][:2]]
    lead = random.choice(("ist da", "ist fertig"))
    text = f"Euer Monatsbericht für {data['title'].split()[0]} {lead}{': ' + ', '.join(facts) if facts else ''}. Ihr findet ihn auf dem Display und in der App."
    if announce is None:
        from app.services.notification_service import NotificationService
        announce = lambda t: NotificationService().create_manual_notification(t, entity_id="month_report", title="Monatsbericht")  # noqa: E731
    announce(text)
    return text
