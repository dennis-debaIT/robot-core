"""Prognosen (Erika Plus): Wann reicht die Sonne für Auto, Waschmaschine und Trockner, und wann ist Tanken günstig?

Sonne: Open-Meteo liefert die Einstrahlung je Stunde. Wie viel Strom die eigene Anlage daraus macht, lernt Erika aus den letzten
30 Tagen, für jede Tagesstunde einzeln (Ausrichtung, Schatten). Davon geht ab, was das Haus um diese Zeit üblicherweise braucht.
Rücktest an 70 Tagen einer Anlage mit den echten Vorhersagen vom Vortag: im Mittel 5,7 kWh am Tag daneben, „wie gestern“ 10.
Alles fester Code, ohne Sprachmodell. Unsichere Aussagen sagen das dazu, und „es reicht nicht“ ist eine erlaubte Antwort.
Spritpreise: ``app/modules/fuel/history.py``."""
from __future__ import annotations

import math
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any

from app.services import power_history, premium
from app.services.period import DAYS

_I = re.IGNORECASE
FEATURE = "forecast"
KEY = "plus_forecast"
LEARN_DAYS = 30
AHEAD = 3                       # heute und drei weitere Tage
FIRST_HOUR, LAST_HOUR = 6, 21
SMOOTH = 200.0                  # W/m²·h: bei wenig Sonne zählt eher der Tagesfaktor als die einzelne Stunde
DEFAULT_HOUSE = 0.4             # kW, wenn kein Zähler den Verbrauch kennt
URL = "https://api.open-meteo.com/v1/forecast"
_lock = threading.Lock()
_rad: dict[str, Any] = {"at": 0.0, "key": None, "data": None}
_hist: dict[str, Any] = {"at": 0.0, "key": None, "data": None}
_tried = {"score": -1e9, "rad": -1e9}

# Übliche Werte je Lauf; genannt wird immer „etwa“
MACHINES = (("wash", "Waschmaschine", "die", 1.0, 2), ("dryer", "Trockner", "der", 1.8, 2), ("dish", "Geschirrspüler", "der", 1.0, 3))
OTHER = (("ofen", 1.2, 1), ("herd", 1.0, 1), ("drucker", 0.6, 4))      # Annahmen, bis genug Läufe gemessen sind
CAR_KW = 3.7
CAR_TARGET = 80


def _tz() -> Any:
    from app.services.situation_service import local_tz
    return local_tz()


def _state() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        kept = read_state(conn, KEY, {}) or {}
    return kept if isinstance(kept, dict) else {}


def _save(state: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, KEY, state)


# ── Daten ───────────────────────────────────────────────────────────────────

def radiation() -> dict[datetime, float] | None:
    """Einstrahlung je Stunde (UTC) für die letzten 31 und die nächsten Tage; eine Abfrage je Stunde, Ort auf etwa 1 km gerundet."""
    from app.services.integration_config_service import IntegrationConfigService
    coords = IntegrationConfigService().get_site_coords()
    if not coords:
        return None
    key = (round(coords[0], 2), round(coords[1], 2))
    if _rad["key"] == key and _rad["data"] and time.monotonic() - _rad["at"] < 3600:
        return _rad["data"]
    old = _rad["data"] if _rad["key"] == key and time.monotonic() - _rad["at"] < 12 * 3600 else None
    if time.monotonic() - _tried["rad"] < 300:          # gerade erst gescheitert: nicht jede Minute anklopfen
        return old
    import urllib.parse
    from app.services.web_json import get_json
    query = urllib.parse.urlencode({"latitude": key[0], "longitude": key[1], "hourly": "shortwave_radiation", "past_days": LEARN_DAYS + 1, "forecast_days": AHEAD + 2, "timezone": "UTC"})
    try:
        hourly = get_json(f"{URL}?{query}", {"User-Agent": "erika"})["hourly"]
        data = {datetime.fromisoformat(t).replace(tzinfo=timezone.utc): float(v) for t, v in zip(hourly["time"], hourly["shortwave_radiation"]) if v is not None}
    except Exception as exc:  # noqa: BLE001
        from app.audit.service import AuditService
        AuditService().log_warn(source="forecast", message=f"Sonnenprognose nicht abrufbar: {type(exc).__name__}: {exc}")
        _tried["rad"] = time.monotonic()
        return old
    _rad.update(at=time.monotonic(), key=key, data=data)
    return data


def history(cfg: dict[str, Any]) -> dict[str, dict[datetime, float]]:
    """Stundenmittel in kW aus der Langzeitstatistik: pv, grid (+ = Einspeisung), batt (+ = laden)."""
    import asyncio
    from app.search.providers.homeassistant import HomeAssistantProvider
    sensors = (cfg.get("pv") or {}).get("sensors") or {}
    ids = {"pv": sensors.get("power"), "grid": sensors.get("grid"), "batt": sensors.get("battery_power")}
    key = tuple(ids.values())
    if _hist["key"] == key and _hist["data"] and time.monotonic() - _hist["at"] < 3 * 3600:
        return _hist["data"]
    ha, now, box = HomeAssistantProvider(), datetime.now(timezone.utc), {}

    def scale(entity: str) -> float:
        unit = str(((ha.get_state(entity) or {}).get("attributes") or {}).get("unit_of_measurement") or "W")
        return 1.0 if unit.strip().lower() == "kw" else 0.001

    def run() -> None:
        try:
            wanted = [e for e in ids.values() if e]
            box["rows"] = asyncio.run(ha.get_pv_statistics(wanted, now - timedelta(days=LEARN_DAYS + 1), now, "hour", ["mean"]))
            counters = [c for c in (power_history.counter(cfg), power_history.counter(cfg, export=True)) if c]
            if counters and sum(isinstance(r.get("mean"), (int, float)) for r in (box["rows"] or {}).get(ids["grid"]) or []) < 48:
                # Vorlagen-Sensoren führen oft keine Stundenmittel, der Zählerstand schon
                box["sums"] = asyncio.run(ha.get_pv_statistics(counters, now - timedelta(days=LEARN_DAYS + 1), now, "hour", ["sum"]))
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(20)
    out: dict[str, dict[datetime, float]] = {"pv": {}, "grid": {}, "batt": {}}
    for name, entity in ids.items():
        if not entity:
            continue
        factor = scale(entity)
        for r in (box.get("rows") or {}).get(entity) or []:
            at, mean = _stamp(r.get("start")), r.get("mean")
            if at and isinstance(mean, (int, float)):
                out[name][at] = float(mean) * factor
    for export, sign in ((False, -1.0), (True, 1.0)):
        entity = power_history.counter(cfg, export)
        for at, kwh in power_history.hourly_growth((box.get("sums") or {}).get(entity) or [], ha, entity).items():
            out["grid"][at] = out["grid"].get(at, 0.0) + sign * kwh          # kWh in einer Stunde = mittlere kW
    if out["pv"]:
        _hist.update(at=time.monotonic(), key=key, data=out)
    return out


def _stamp(raw: Any) -> datetime | None:
    try:
        at = datetime.fromtimestamp(raw / 1000, timezone.utc) if isinstance(raw, (int, float)) else datetime.fromisoformat(str(raw))
    except (TypeError, ValueError, OSError):
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


# ── Rechnen ─────────────────────────────────────────────────────────────────

def learn(hist: dict[str, dict[datetime, float]], rad: dict[datetime, float], today: date, tz: Any) -> dict[str, Any] | None:
    """Faktor kW je W/m² für jede Tagesstunde und üblicher Hausverbrauch je Stunde. None bei weniger als sieben Tagen."""
    made, sun, days = defaultdict(float), defaultdict(float), set()
    house: dict[int, list[float]] = defaultdict(list)
    for at, kw in hist["pv"].items():
        here = at.astimezone(tz)
        if not today - timedelta(days=LEARN_DAYS) <= here.date() < today:
            continue
        days.add(here.date())
        if at in rad:
            made[here.hour] += max(0.0, kw)
            sun[here.hour] += rad[at]
        if at in hist["grid"] and (not hist["batt"] or at in hist["batt"]) and here.date() >= today - timedelta(days=14):
            house[here.hour].append(max(0.0, kw - hist["grid"][at] - hist["batt"].get(at, 0.0)))
    if len(days) < 7 or sum(sun.values()) <= 0:
        return None
    overall = sum(made.values()) / sum(sun.values())
    return {"factor": {h: (made[h] + overall * SMOOTH) / (sun[h] + SMOOTH) for h in range(24)}, "peak": max((v for v in hist["pv"].values()), default=0.0),
            "house": {h: median(v) for h, v in house.items() if len(v) >= 3}, "known_house": len(house) >= 20, "days": len(days)}


def hours(model: dict[str, Any], rad: dict[datetime, float], now: datetime) -> list[dict[str, Any]]:
    """Je Stunde ab jetzt: erwarteter Sonnenstrom und was davon übrig bleibt (kWh)."""
    out = []
    start = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for at in sorted(t for t in rad if t >= start):
        here = at.astimezone(now.tzinfo)
        if here.date() > now.date() + timedelta(days=AHEAD):
            break
        pv = min(rad[at] * model["factor"][here.hour], model["peak"] * 1.15 if model["peak"] else 99.0)
        used = model["house"].get(here.hour, DEFAULT_HOUSE)
        out.append({"at": here, "pv": pv, "over": max(0.0, pv - used)})
    return out


def _day_name(day: date, today: date) -> str:
    return {0: "heute", 1: "morgen", 2: "übermorgen"}.get((day - today).days) or f"am {DAYS[day.weekday()]}"


def window(rows: list[dict[str, Any]], kwh: float, length: int) -> dict[str, Any] | None:
    """Bestes zusammenhängendes Zeitfenster. Bei fast gleichen gewinnt das frühere: Wäsche soll nicht drei Tage warten."""
    per_hour, best = kwh / length, None
    for i in range(len(rows) - length + 1):
        part = rows[i:i + length]
        first, last = part[0]["at"], part[-1]["at"]
        if first.date() != last.date() or first.hour < FIRST_HOUR or last.hour > LAST_HOUR:
            continue
        share = sum(min(per_hour, r["over"]) for r in part) / kwh
        if best is None or share > best["share"] + 0.08:
            best = {"start": first, "end": last + timedelta(hours=1), "share": share}
    return best


def _money(cfg: dict[str, Any], kwh: float) -> float:
    """Was eigener Strom statt Netzstrom bringt, abzüglich der entgangenen Einspeisung."""
    tariffs = (cfg.get("energy") or {}).get("tariffs") or {}
    try:
        return max(0.0, kwh * (float(tariffs.get("grid_price_ct") or 0) - float(tariffs.get("feed_in_ct") or 0)) / 100)
    except (TypeError, ValueError):
        return 0.0


def _tip(cfg: dict[str, Any], rows: list[dict[str, Any]], today: date, ident: str, name: str, article: str, kwh: float, length: int) -> dict[str, Any] | None:
    best = window(rows, kwh, length)
    if best is None:
        return None
    share = min(1.0, best["share"])
    pronoun = {"die": "sie", "der": "ihn", "das": "es"}[article]
    when = f"{_day_name(best['start'].date(), today)} zwischen {best['start'].hour} und {best['end'].hour} Uhr"
    out = {"id": ident, "name": name, "share": round(share * 100), "saved": round(_money(cfg, kwh * share), 2), "level": "good" if share >= 0.8 else "some" if share >= 0.4 else "none",
           "when": when, "start": best["start"].isoformat(), "end": best["end"].isoformat()}
    if out["level"] == "good":
        out["text"] = f"Am besten {when}. Da reicht die Sonne voraussichtlich ganz."
    elif out["level"] == "some":
        out["text"] = f"Am ehesten {when}. Die Sonne deckt dann etwa {out['share']} Prozent."
    else:
        out["when"], out["saved"] = "", 0.0
        out["text"] = f"Bis {DAYS[(today + timedelta(days=AHEAD)).weekday()]} reicht die Sonne dafür nicht. Du kannst {pronoun} laufen lassen, wann es dir passt." if ident != "car" \
            else f"Bis {DAYS[(today + timedelta(days=AHEAD)).weekday()]} reicht die Sonne dafür nicht. Du kannst laden, wann es dir passt."
    return out


def _machines(cfg: dict[str, Any], rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Was eingerichtet ist, mit dem gemessenen Verbrauch eines Laufs. Die drei üblichen bleiben fürs Fragen dabei, in der Ansicht stehen
    sie nur, solange gar nichts eingerichtet ist (``own``)."""
    from app.modules.plugs import find, service
    try:
        mine = service.machines(cfg)
    except Exception as exc:  # noqa: BLE001 — dann mit den üblichen Annahmen
        from app.audit.service import AuditService
        AuditService().log_warn(source="forecast", message=f"Geräte nicht lesbar: {type(exc).__name__}: {exc}")
        mine = []
    out, seen = [], set()
    for m in mine:
        known = next((d for d, (_k, rx) in zip(MACHINES, _THING) if rx.search(m["name"])), None)
        kwh, length = known[3:] if known else next((x[1:] for x in OTHER if x[0] in m["name"].lower()), (1.0, 2))
        if m["size"]:
            kwh, length = m["size"]
            if length > 6:                          # lange Drucke: gerechnet wird mit den besten sechs Stunden
                kwh, length = kwh * 6 / length, 6
        ident = known[0] if known and known[0] not in seen else m["id"]
        tip = _tip(cfg, rows, today, ident, m["name"], find.article(m["name"]) or "das", max(0.1, kwh), length)
        if tip:
            seen.add(ident)
            if m["size"]:
                tip["text"] += f" Ein Lauf braucht bei euch etwa {_de(m['size'][0], 1 if m['size'][0] >= 0.95 else 2)} Kilowattstunden."
            out.append({**tip, "own": True})
    return out + [{**t, "own": False} for d in MACHINES if d[0] not in seen and (t := _tip(cfg, rows, today, *d))]


def _cars(cfg: dict[str, Any], rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    out = []
    for car in equipment.cars(cfg):
        size = float(car.get("battery_capacity_kwh") or 0)
        if not car.get("battery_entity") or not size:
            continue
        try:
            level = float((HomeAssistantService().get_state(str(car["battery_entity"])) or {}).get("state"))
        except (TypeError, ValueError):
            continue
        label = str(car.get("label") or "Auto")
        need = (CAR_TARGET - level) / 100 * size
        if need < 1.5:
            out.append({"id": "car", "name": label, "share": 0, "saved": 0.0, "level": "full", "when": "", "text": f"Steht bei {round(level)} Prozent und muss noch nicht laden."})
            continue
        length = max(1, min(6, math.ceil(need / CAR_KW)))
        tip = _tip(cfg, rows, today, "car", label, "das", min(need, length * CAR_KW), length)
        if tip:
            tip["text"] += f" Bis {CAR_TARGET} Prozent fehlen etwa {round(need)} Kilowattstunden."
            out.append(tip)
    return out


def solar(cfg: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """None ohne Solaranlage; „missing“, wenn Daten fehlen."""
    from app.services import equipment
    if not equipment.solar(cfg) or not ((cfg.get("pv") or {}).get("sensors") or {}).get("power"):
        return None
    rad = radiation()
    if rad is None:
        return {"missing": "Die Sonnenprognose ist gerade nicht erreichbar, oder der Standort fehlt im Admin."}
    today = now.date()
    model = learn(history(cfg), rad, today, now.tzinfo)
    if model is None:
        return {"missing": "Ich lerne eure Anlage noch kennen. Nach etwa einer Woche Aufzeichnung gibt es hier die Prognose."}
    rows = hours(model, rad, now)
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_day[r["at"].date()].append(r)
    days = []
    for day in sorted(by_day):
        part = by_day[day]
        over = sum(r["over"] for r in part)
        days.append({"date": day.isoformat(), "name": _day_name(day, today).removeprefix("am ").capitalize(), "kwh": round(sum(r["pv"] for r in part), 1), "over": round(over, 1),
                     "level": "good" if over >= 4 else "some" if over >= 1 else "none", "rest": day == today, "hours": [{"h": r["at"].hour, "pv": round(r["pv"], 2), "over": round(r["over"], 2)} for r in part]})
    tips = _cars(cfg, rows, today) + _machines(cfg, rows, today)
    return {"days": days, "tips": tips, "known_house": model["known_house"], "accuracy": accuracy()}


# ── Wie gut war die Prognose? ───────────────────────────────────────────────

def accuracy() -> dict[str, Any] | None:
    rows = [r for r in (_state().get("log") or {}).values() if isinstance(r, dict) and r.get("real") is not None]
    if len(rows) < 5:
        return None
    off = sum(abs(r["said"] - r["real"]) for r in rows) / len(rows)
    return {"days": len(rows), "off": round(off, 1), "text": f"In den letzten {len(rows)} Tagen lag die Prognose im Schnitt {_de(off)} Kilowattstunden daneben."}


def keep_score(cfg: dict[str, Any], now: datetime) -> None:
    """Abends die Prognose für morgen merken, am Tag danach mit der Wirklichkeit vergleichen."""
    if not premium.has(FEATURE) or now.hour < 20:
        return
    tomorrow, today = (now.date() + timedelta(days=1)).isoformat(), now.date().isoformat()
    state = _state()
    log = dict(state.get("log") or {})
    if tomorrow in log or time.monotonic() - _tried["score"] < 900:
        return
    _tried["score"] = time.monotonic()
    data = solar(cfg, now)
    if not data or data.get("missing"):
        return
    said = next((d["kwh"] for d in data["days"] if d["date"] == tomorrow), None)
    if said is None:
        return
    log[tomorrow] = {"said": said, "real": None}
    if today in log and now.hour >= 20:
        from app.modules.pv.today import today_energy
        real = (today_energy(cfg) or {}).get("pv_kwh")
        if real is not None:
            log[today] = {**log[today], "real": round(float(real), 1)}
    _save({**state, "log": {d: log[d] for d in sorted(log)[-31:]}})


# ── Zusammen ────────────────────────────────────────────────────────────────

def report(cfg: dict[str, Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Alles für Display, Admin und App. Prüft die Lizenz selbst."""
    if not premium.has(FEATURE):
        return {"licensed": False, "message": premium.refusal(FEATURE)}
    from app.modules.fuel import history as fuel
    from app.services import equipment
    from app.services.situation_service import now_local
    cfg, now = cfg if cfg is not None else equipment.config(), now or now_local()
    out: dict[str, Any] = {"licensed": True, "solar": None, "fuel": []}
    try:
        out["solar"] = solar(cfg, now)
    except Exception as exc:  # noqa: BLE001 — Tanken soll trotzdem gehen
        from app.audit.service import AuditService
        AuditService().log_warn(source="forecast", message=f"Sonnenprognose fehlgeschlagen: {type(exc).__name__}: {exc}")
        out["solar"] = {"missing": "Die Sonnenprognose ist gerade nicht möglich."}
    if (sun := out["solar"]) and sun.get("days"):
        sun["days"] = [d for d in sun["days"] if not (d["rest"] and d["kwh"] < 0.1)] or sun["days"]
        sun["cards"] = _cards(sun["tips"], now.date())
    if equipment.fuel(cfg):
        out["fuel"] = fuel.advice_all(cfg, now)
    out["empty"] = not out["solar"] and not out["fuel"]
    return out


def _cards(tips: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Für die Ansichten: Geräte, für die es nicht reicht, in einer Karte statt viermal derselbe Satz."""
    if any(t.get("own") for t in tips):              # eigene Geräte eingerichtet: nur die, und die Autos
        tips = [t for t in tips if t.get("own", True)]
    keep = [{k: t[k] for k in ("name", "level", "text", "saved")} for t in tips if t["level"] != "none"]
    poor = [t["name"] for t in tips if t["level"] == "none"]
    if poor:
        names = poor[0] if len(poor) == 1 else f"{', '.join(poor[:-1])} und {poor[-1]}"
        keep.append({"name": names, "level": "none", "saved": 0.0, "text": f"Bis {DAYS[(today + timedelta(days=AHEAD)).weekday()]} reicht die Sonne dafür nicht. Der Zeitpunkt ist also egal."})
    return keep


def _de(x: float, digits: int = 1) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def morning_line(cfg: dict[str, Any], now: datetime) -> str | None:
    """Ein Satz für die Morgensendung, nur wenn sich heute etwas lohnt."""
    if not premium.has(FEATURE) or not (cfg.get("plus") or {}).get("forecast_morning", True):
        return None
    data = solar(cfg, now) or {}
    own = [t for t in data.get("tips") or [] if t.get("own")]
    for want in ("car", "wash"):
        tip = next((t for t in data.get("tips") or [] if (t.get("own") if want == "wash" and own else t["id"] == want) and t["level"] == "good" and t["when"].startswith("heute")), None)
        if tip:
            good = [t["name"] for t in own if t["level"] == "good" and t["when"] == tip["when"]]
            what = f"den {tip['name']}" if want == "car" else " oder ".join(good[:2]) if good else "Waschmaschine oder Geschirrspüler"
            from app.services import equipment
            line = f"{tip['when'][:1].upper()}{tip['when'][1:]} reicht die Sonne voraussichtlich für {what}."
            return equipment.car_grammar(line.replace("den ", "die ", 1) if want == "car" and re.search(equipment._FEMALE_CARS, tip["name"], _I) else line, [tip["name"]])
    return None


# ── Sprache ─────────────────────────────────────────────────────────────────

_WHEN = re.compile(r"\bwann\b.*\b(?:soll\w*|sollte\w*|kann|könnte|lohnt|am\s+besten|günstig\w*|wäre|ist)\b|\b(?:bester?|guter?|günstigster?)\s+(?:zeitpunkt|zeit|moment|tag)\b", _I)
_THING = (("wash", re.compile(r"\bwaschmaschine\b|\bwäsche\b|\bwaschen\b", _I)), ("dryer", re.compile(r"\btrockner\b|\bwäsche\s+trocknen\b", _I)), ("dish", re.compile(r"\b(?:geschirrspüler|spülmaschine)\b", _I)))
_CHARGE = re.compile(r"\b(?:laden|aufladen|lade|geladen)\b", _I)
_FUEL = re.compile(r"\b(?:tanken|tanke|sprit|diesel|benzin|volltanken)\b", _I)
_SUN = re.compile(r"\bwie\s*viel\w*\b.*\b(?:bringt|liefert|schafft|macht|erzeugt|produziert)\b.*\banlage\b.*\b(?:morgen|übermorgen)\b|\b(?:sonnen|solar|pv|ertrags?|strom)-?\s?(?:prognose|vorhersage)\b|\b(?:solaranlage|pv|solarstrom|sonnenstrom|photovoltaik)\b.*\b(?:morgen|übermorgen|die\s+nächsten\s+tage|nächste\w*\s+tage)\b"
                  r"|\b(?:morgen|übermorgen|nächste\w*\s+tage)\b.*\b(?:solaranlage|pv|solarstrom|sonnenstrom|photovoltaik)\b", _I)
# „Wie viel Strom könnte ich heute produzieren?“ — das Modell sah nur die Leistung von jetzt und riet
_MAKE = re.compile(r"\b(?:produzier\w*|erzeug\w*|ernte\w*|einfang\w*)\b", _I)
_BRING = re.compile(r"\b(?:mach(?:t|en)|bring(?:t|en)|liefer(?:t|n)|schaff(?:t|en)|rein\w*|drin|erwarte\w*|rausholen|rechnen)\b", _I)
_MAY = re.compile(r"\b(?:könnt\w*|kann|können|kannst|werden?|wird|dürfte\w*|voraussichtlich|vermutlich|wahrscheinlich|erwarte\w*|noch|möglich|rechnen)\b", _I)
_DAY = re.compile(r"\b(?:heute|morgen|übermorgen|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch)\b", _I)
_SOLAR = re.compile(r"\b(?:solar\w*|pv\S*|photovoltaik\w*|sonnenstrom)\b", _I)
_PAST = re.compile(r"\b(?:verbrauch\w*|gestern|bisher|bis\s+jetzt|schon|gerade|aktuell|momentan|letzte\w*|haben|habe|hatte\w*|wurde\w*|mit\s+(?:dem\s+|unserem\s+)?(?:solar|sonnen|pv|strom)\w*|auto|laden)\b", _I)


def _may_make(t: str) -> bool:
    return bool(re.match(r"^\W*(?:erika\W+)?(?:und\s+)?(?:wie\s*viel\w*|was|mit\s+wie\s*viel)\b", t, _I) and _MAY.search(t) and (_DAY.search(t) or re.search(r"\bnoch\b", t, _I)) and not _PAST.search(t)
                and (_MAKE.search(t) and re.search(r"\b(?:strom|energie|kwh|kilowattstunden|anlage)\b|\bwie\s*viel\s+(?:könn|kann|werd|wird|dürft)|" + _SOLAR.pattern, t, _I) or _SOLAR.search(t) and _BRING.search(t)))


_NOT = re.compile(r"\b(?:erinner\w*|bescheid|sobald|wenn|handy|telefon|laptop|roller|fahrrad|e-?bike|laden\s+(?:auf|zu|offen)|hat|war|zuletzt|haare?|autos?\s+waschen|wagen\s+waschen|hände|termin\w*|reinigung|fertig|kaputt|reparier\w*)\b", _I)


def wanted(text: str, cars: list[str]) -> str | None:
    """„solar“, „fuel“, „car“ oder die Kennung eines Geräts."""
    t = " ".join((text or "").split())
    if len(t) > 110 or _NOT.search(t):
        return None
    if _SUN.search(t) or _may_make(t):
        return "solar"
    if _FUEL.search(t) and (_WHEN.search(t) or re.search(r"\blohnt\b|\b(?:jetzt|heute|lieber|noch)\b.*\btanken\b", t, _I)):
        return "fuel"
    if not _WHEN.search(t):
        return None
    if _CHARGE.search(t) and (re.search(r"\b(?:auto|wagen|e-?auto)\b", t, _I) or any(c and re.search(rf"\b{re.escape(c)}\b", t, _I) for c in cars)):
        return "car"
    # „Wäsche trocknen“ meint den Trockner, sonst zählt die Waschmaschine
    return next((k for k, rx in (_THING[1], _THING[0], _THING[2]) if rx.search(t)), None)


_START = re.compile(r"\b(?:start\w*|an(?:machen|schalten|stellen|werfen)|laufen|drucken|backen|benutz\w*|nutzen|einschalten)\b", _I)


def _own_machine(text: str, cfg: dict[str, Any]) -> str | None:
    """„Wann soll ich den 3D-Drucker starten?“ für Geräte, die nur in diesem Haus eingerichtet sind."""
    from app.services import equipment
    if len(text) > 110 or not _WHEN.search(text) or not _START.search(text) or _NOT.search(text) or not equipment.solar(cfg):
        return None
    from app.modules.plugs.find import head
    from app.modules.plugs.service import machines
    return next((m["id"] for m in machines(cfg) if re.search(rf"\b{re.escape(head(m['name']))}\b", text, _I)), None)


def handle(text: str) -> str | None:
    from app.services import equipment
    from app.services.situation_service import now_local
    cfg = equipment.config()
    what = wanted(text, equipment.car_names(cfg))
    what = what or _own_machine(text, cfg)
    if not what:
        return None
    if what == "fuel":
        if not equipment.fuel(cfg) or not premium.has(FEATURE):
            return None                         # den Preis von jetzt sagt Erika auch ohne Lizenz
        from app.modules.fuel import history as fuel
        said = fuel.advice_all(cfg, now_local())
        if not said or said[0]["level"] == "learning":
            return None                         # noch kein Muster: dann hilft der Wochenvergleich mehr
        _note("fuel_forecast")
        return said[0]["text"]
    if not equipment.solar(cfg):
        return None
    if what == "car" and not equipment.electric_cars(cfg):
        return None
    if not premium.has(FEATURE):
        return premium.refusal(FEATURE)
    _note("forecast")
    data = solar(cfg, now_local())
    if not data:
        return None
    if data.get("missing"):
        return data["missing"]
    if what == "solar":
        if re.search(r"\bheute\b|\bnoch\b", text, _I) and not re.search(r"\bmorgen\s*\W*$|\b(?:übermorgen|nächste\w*|\w+tag|mittwoch)\b|\bund\s+morgen\b", text, _I) and (said := spoken_today(data, cfg, now_local())):
            return said
        return spoken_days(data, text)
    tip = next((t for t in data["tips"] if t["id"] == what), None)
    if not tip:
        return "Dazu fehlt mir gerade der Akkustand oder die Akkugröße des Autos." if what == "car" else None
    money = f" Das spart etwa {_de(tip['saved'], 2)} Euro." if tip["saved"] >= 0.15 else ""
    name = {"wash": "Die Waschmaschine", "dryer": "Den Trockner", "dish": "Den Geschirrspüler"}.get(what)
    if tip.get("own"):
        from app.modules.plugs.find import the
        name = the(tip["name"]).replace("Der ", "Den ", 1)
    return f"{name + ': ' if name else tip['name'] + ': '}{tip['text']}{money}"


def later(kind: str, cfg: dict[str, Any]) -> str | None:
    """Zusatz, wenn es jetzt nicht passt: „warte auf Sonne“ war falsch, wenn tagelang keine kommt."""
    if not premium.has(FEATURE):
        return None
    from app.services.situation_service import now_local
    tip = next((t for t in (solar(cfg, now_local()) or {}).get("tips") or [] if t["id"] == ("car" if kind == "auto" else "wash")), None)
    if not tip or tip["level"] == "full":
        return None
    if tip["level"] == "none":
        return f"Bis {DAYS[(now_local().date() + timedelta(days=AHEAD)).weekday()]} wird das mit Sonne auch nicht besser, du musst also nicht warten."
    return f"Besser {tip['when']}."


def _note(key: str) -> None:
    from . import discover
    discover.note(key)


def spoken_today(data: dict[str, Any], cfg: dict[str, Any], now: datetime) -> str | None:
    """Was heute insgesamt drin ist: schon erzeugt plus erwarteter Rest, dazu der Vergleich mit morgen."""
    today = next((d for d in data["days"] if d["rest"]), None)
    if not today:
        return None
    left = today["kwh"]
    if today["hours"] and today["hours"][0]["h"] == now.hour:
        left = max(0.0, left - today["hours"][0]["pv"] * now.minute / 60)        # von der laufenden Stunde nur der Rest
    try:
        from app.modules.pv.today import today_energy
        done = (today_energy(cfg) or {}).get("pv_kwh")
    except Exception:  # noqa: BLE001 — dann nur der Ausblick
        done = None
    num = lambda x: _de(x, 0 if x >= 10 else 1)  # noqa: E731
    left, done = round(left, 1), None if done is None else round(float(done), 1)        # sonst ergeben 0,3 und 1,9 gesprochen 2,3
    if left < 0.15:
        return f"Heute kommt kaum noch etwas dazu.{f' Bisher waren es {num(done)} Kilowattstunden.' if done is not None else ''}{_tomorrow(data, None)}"
    if done is None:
        return f"Heute erwarte ich noch etwa {num(left)} Kilowattstunden von der Solaranlage.{_tomorrow(data, None)}"
    if done < 0.05:
        return f"Heute dürften etwa {num(left)} Kilowattstunden drin sein.{_tomorrow(data, left)}"
    return f"Heute dürften insgesamt etwa {num(done + left)} Kilowattstunden drin sein. {num(done)} sind schon da, etwa {num(left)} kommen noch dazu.{_tomorrow(data, done + left)}"


def _tomorrow(data: dict[str, Any], today: float | None) -> str:
    d = next((d for d in data["days"] if d["name"] == "Morgen"), None)
    if not d:
        return ""
    kwh = _de(d["kwh"], 0 if d["kwh"] >= 10 else 1)
    if today is None:
        return f" Morgen erwarte ich etwa {kwh}."
    if d["kwh"] > today * 1.3 and d["kwh"] - today >= 1:
        return f" Morgen sieht es mit etwa {kwh} besser aus."
    if d["kwh"] < today * 0.7 and today - d["kwh"] >= 1:
        return f" Morgen wird es mit etwa {kwh} weniger."
    return f" Morgen wird es mit etwa {kwh} ähnlich."


def spoken_days(data: dict[str, Any], text: str) -> str:
    days = data["days"]
    ask = next((i for i, rx in ((2, r"\bübermorgen\b"), (1, r"\bmorgen\b")) if re.search(rx, text, _I)), None)
    if ask is None:
        ask = next((i for i, d in enumerate(days) if d["name"].endswith(("tag", "woch")) and re.search(rf"\b{d['name']}\b", text, _I)), None)
    if ask is not None and ask < len(days):
        d = days[ask]
        word = {"good": "Das reicht gut für Waschmaschine, Trockner oder Auto.", "some": "Etwas davon bleibt übrig, für größere Geräte wird es knapp.", "none": "Das braucht das Haus selbst, übrig bleibt kaum etwas."}[d["level"]]
        return f"{d['name']} erwarte ich etwa {_de(d['kwh'], 0 if d['kwh'] >= 10 else 1)} Kilowattstunden von der Solaranlage. {word}"
    days = [d for d in days if not (d["rest"] and d["kwh"] < 0.3)] or days          # abends zählt heute nicht mehr
    short = lambda n: n.lower() if n in ("Heute", "Morgen", "Übermorgen") else n  # noqa: E731
    parts = [f"{short(d['name'])}{' noch' if d['rest'] else ''} {_de(d['kwh'], 0 if d['kwh'] >= 10 else 1)}" for d in days]
    best = max(days, key=lambda d: d["over"])
    end = f" Am meisten bleibt {best['name'].lower() if best['name'] in ('Heute', 'Morgen', 'Übermorgen') else 'am ' + best['name']} übrig." if best["over"] >= 1 else " Übrig bleibt davon voraussichtlich kaum etwas."
    return f"Erwartete Kilowattstunden: {', '.join(parts[:-1])} und {parts[-1]}.{end}"
