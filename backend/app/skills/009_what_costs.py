"""„Was hat der Trockner gerade gekostet?“, „Was kostet eine Ladung Wäsche?“, „Was kostet ein Heizlüfter mit 2000 Watt am Tag?“

Der letzte Lauf kommt aus der Messung, eine Ladung aus den bisherigen Läufen, ohne Messung aus üblichen Werten (und das wird gesagt).
Das Rechnen mit Watt und Stunden geht in jedem Haushalt. Verbrauch über Tage und Jahre beantwortet weiter ``010_device_power.py``."""
from __future__ import annotations

import re
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_MONEY = re.compile(r"\b(?:was|wie\s*viel|wie\s+teuer)\b.*\b(?:kostet|kosten|gekostet|koste|teuer|bezahl\w*|zahl\w*)\b|\bkosten\s+(?:von|vom|für)\b|\bwie\s+teuer\s+(?:war|ist|wird|sind|wäre)\b", _I)
_BUY = re.compile(r"\b(?:neue[nrs]?|kaufen|anschaff\w*|angebot\w*|erinner\w*|notier\w*|liste|termin\w*|repar\w*|garantie|beleg|gekauft|amazon|laden\s+gehen|waschsalon|reinigung|waschanlage|autowäsche|hund\w*|haare\w*)\b", _I)
_SPAN = re.compile(r"\b(?:gestern|vorgestern|heute|woche|monat\w*|jahr\w*|\d{4}|januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)\b", _I)
_NUM = {"ein": 1, "eine": 1, "einer": 1, "einen": 1, "einem": 1, "halbe": .5, "halben": .5, "anderthalb": 1.5, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "zwölf": 12}
_N = r"(?P<{0}>\d+(?:[.,]\d+)?|" + "|".join(sorted(_NUM, key=len, reverse=True)) + r")"
_WATT = re.compile(r"(?P<w>\d{1,3}(?:\.\d{3})+|\d+(?:,\d+)?|\d+\.\d{1,2})\s*-?\s*(?P<u>kilowatt|kw|watt|w)\b(?!\s*-?\s*(?:stunde|h\b))", _I)
_KWH = re.compile(r"\b(?:was|wie\s*viel)\s+(?:kosten|kostet|zahl\w*|bezahl\w*)\b.*?" + _N.format("n") + r"\s*(?:kilowattstunden?|kwh)\b", _I)
_TIME = re.compile(r"(?<!\bpro\s)\b(?:(?P<half>(?:einer?\s+)?(?:halben?|dreiviertel)\s+stunde)|" + _N.format("n") + r"\s+(?P<u>stunden?|minuten?|tage?n?|wochen?|monate?n?|jahre?n?))\b", _I)
_ALWAYS = re.compile(r"\b(?:rund\s+um\s+die\s+uhr|dauernd|ständig|durchgehend|durchläuft|dauerhaft|immer\s+an|den\s+ganzen\s+tag|dauerbetrieb)\b", _I)
_PER_DAY = re.compile(r"\b(?:am|pro|jeden|täglich|je)\s*tag\b|\btäglich\b", _I)
_PER = re.compile(r"\b(?:im|pro|am|je|aufs)\s+(?P<u>stunde|tag|woche|monat|jahr)\b", _I)
_LAST = re.compile(r"\b(?:gerade|eben|grad|vorhin|zuletzt|letzte[nrs]?|hat)\b.*\bgekostet\b|\bwas\s+hab\w*\b.*\b(?:gekostet|bezahlt|gezahlt)\b|\bwie\s+teuer\s+war\b", _I)
_RUNS_NOW = re.compile(r"\b(?:gerade|jetzt|aktuell|momentan|im\s+moment|pro\s+stunde|bisher|bis\s+jetzt)\b", _I)
_ONE = re.compile(r"\b(?:eine?n?|pro|je|einmal)\s+(?:\w+\s+)?(?:ladung|maschine|waschladung|waschgang|spülgang|trocken\w*gang|durchgang|lauf|programm|durchlauf|mal|wäsche|geschirr|back\w*|druck|waschen|trocknen|spülen)\b|\bladung\s+wäsche\b"
                  r"|\b(?:das|beim|fürs|für\s+das|zum|einmal)\s+(?:wäsche\s*)?(?:waschen|trocknen|spülen|geschirrspülen|wäschewaschen|backen|drucken)\b|\bkostet\s+(?:mich|uns)\s+(?:die|eine)\s+wäsche\b"
                  r"|\bwenn\s+(?:ich|wir)\b.*\b(?:wasche\w*|trockne\w*|spüle\w*|backe\w*|waschmaschine|trockner|spülmaschine|geschirrspüler|backofen)\b|\b(?:waschmaschine|trockner|spülmaschine|geschirrspüler|backofen)\s+(?:laufen\s+(?:lasse|zu\s+lassen)|anzumachen|anzustellen)\b", _I)
# (Kennung, was gemeint sein kann, wie das Gerät heißt, Name ohne Messung, kWh eines üblichen Laufs, wie ein Lauf heißt)
_THINGS = (
    ("dryer", r"\bwäschetrockner\b|\btrockner\w*|trocknen\b|\btrockne\b|\btrocken\w*gang\b", r"trockner|dryer", "Trockner", 1.8, "Ein Trocknergang"),
    ("dish", r"\bspülmaschine\b|\bgeschirr\w*|\bspül(?:en|gang|e)\b", r"spül|spuel|geschirr|dishwasher", "Geschirrspüler", 1.0, "Ein Spülgang"),
    ("wash", r"\bwasch\w*|\bwäsche\b|\bwaschen\b", r"wasch(?!becken)|washer", "Waschmaschine", 0.9, "Eine Ladung Wäsche"),
    ("oven", r"\bbacken\b|\bbackofen\b|\bofen\b|\bbacke\b", r"ofen|\bherd\b", "Backofen", 1.2, "Eine Stunde Backen"),
    ("print", r"\b(?:3d-?\s?)?druck(?:er|en|e)?\b", r"druck", "", 0.0, "Ein Druck"),
)


def _num(x: str) -> float:
    return float(_NUM.get(x.lower(), 0) or x.replace(",", "."))


def _de(x: float, n: int = 1) -> str:
    return f"{x:,.{n}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _ct(x: float) -> str:
    from app.modules.plugs.runs import euro
    return euro(x) if x < 20 else f"{_de(x, 0)} Euro"


def _kwh(x: float) -> str:
    n = 0 if x >= 20 or abs(x - round(x)) < 0.005 else 1 if x >= 0.995 else 2
    said = _de(x, n).rstrip("0").rstrip(",") if n else _de(x, 0)
    return f"{said} Kilowattstunde{'' if said == '1' else 'n'}"


NO_PRICE = "Für die Kosten fehlt mir noch euer Strompreis, den trägst du im Admin unter Energie ein."


def _watts(text: str) -> float | None:
    if not (m := _WATT.search(text)):
        return None
    raw = m["w"].replace(".", "") if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", m["w"]) else m["w"].replace(",", ".")
    w = float(raw) * (1000 if m["u"].lower() in ("kilowatt", "kw") else 1)
    return w if 0 < w <= 50_000 else None


def calculate(text: str, ct: float) -> str | None:
    """Watt mal Stunden mal Strompreis. Geht ohne Messung und ohne Lizenz."""
    if (m := _KWH.search(text)) and not _WATT.search(text):
        n = _num(m["n"])
        if n == 1:
            return None                                          # „Was kostet eine Kilowattstunde?“ beantwortet 063_power_advice.py
        return f"{_kwh(n)} kosten {_ct(n * ct / 100)}, gerechnet mit {_de(ct)} Cent." if ct else NO_PRICE
    watt = _watts(text)
    if watt is None:
        return None
    hours, daily, said = 1.0, bool(_PER_DAY.search(text)), "in der Stunde"
    unit = {"s": 1.0, "m": 1 / 60, "t": 24.0, "w": 168.0, "j": 8760.0}
    if m := _TIME.search(text):
        if m["half"]:
            hours, said = (0.75, "in einer Dreiviertelstunde") if "dreiviertel" in m["half"].lower() else (0.5, "in einer halben Stunde")
        else:
            u = m["u"].lower()
            hours = _num(m["n"]) * (730.0 if u.startswith("monat") else unit[u[0]])
            said = f"in {m['n'].lower()} {m['u']}" if m["n"].lower() not in ("ein", "eine", "einer", "einen", "einem") else f"in {'einer' if u[0] in 'sw' or u.startswith('minute') else 'einem'} {m['u']}"
            if m["u"].lower() in ("tage", "monate", "jahre"):
                said += "n"
        if daily and hours <= 24:
            return _regular(watt, hours, ct)
    elif _ALWAYS.search(text):
        return _regular(watt, 24.0, ct)
    elif p := _PER.search(text):
        if p["u"].lower() != "stunde":
            return _regular(watt, 24.0, ct)
    elif daily:
        return _regular(watt, 24.0, ct)
    used = watt * hours / 1000
    return f"Mit {_de(watt, 0)} Watt sind das {said} {_kwh(used)}" + (f", also etwa {_ct(used * ct / 100)}." if ct else f". {NO_PRICE}")


def _regular(watt: float, hours: float, ct: float) -> str:
    day = watt * hours / 1000
    how = "rund um die Uhr" if hours == 24 else f"bei {_de(hours, 0 if hours == int(hours) else 1)} Stunde{'' if hours == 1 else 'n'} am Tag"
    head = f"Mit {_de(watt, 0)} Watt sind das {how} {_kwh(day)} am Tag"
    return f"{head}, also etwa {_ct(day * ct / 100)}. Im Monat wären es {_ct(day * ct / 100 * 30.4)}, im Jahr {_ct(day * ct / 100 * 365)}." if ct else f"{head}. {NO_PRICE}"


def _thing(text: str) -> tuple[Any, ...] | None:
    return next((t for t in _THINGS if re.search(t[1], text, _I)), None)


def _tip(ident: str, cfg: dict[str, Any]) -> str:
    """Wann es mit Sonne günstiger wäre. Nur, wenn es sich lohnt."""
    from app.modules.plus import forecast
    from app.services import equipment, premium
    from app.services.situation_service import now_local
    if not equipment.solar(cfg) or not premium.has(forecast.FEATURE):
        return ""
    tip = next((t for t in (forecast.solar(cfg, now_local()) or {}).get("tips") or [] if t["id"] == ident), None)
    return f" Günstiger wird es {tip['when']}, dann {'kommt fast alles von der Sonne' if tip['share'] >= 95 else f"deckt die Sonne etwa {tip['share']} Prozent"}." if tip and tip["level"] in ("good", "some") and tip.get("when") else ""


def _when(run: dict[str, Any]) -> str:
    from app.services.situation_service import local_tz, now_local
    end, now = run["end"].astimezone(local_tz()), now_local()
    days = (now.date() - end.date()).days
    return f"{ {0: 'heute', 1: 'gestern', 2: 'vorgestern'}.get(days, f'am {end.day}.{end.month}.')} bis {end:%H:%M} Uhr"


def last_run(row: dict[str, Any], cfg: dict[str, Any], ha: Any) -> str:
    from app.modules.plugs import runs
    from app.modules.plugs.find import the
    from app.modules.plugs.service import span
    from app.services import equipment
    who = the(row["name"])
    run = runs.last(cfg, ha, row["id"], row.get("scale", 1.0))
    if run is None:
        return f"{who} ist in den letzten drei Tagen nicht gelaufen, jedenfalls hat die Steckdose nichts gemessen."
    solar, sun = equipment.solar(cfg), run["sun"]
    extra = f" {'Alles davon' if sun >= 95 else f'{sun} Prozent davon'} kam von der Sonne." if sun is not None and sun >= 10 else ""
    if run["cost"] is None:
        return f"{who} hat {'bisher' if run['running'] else 'beim letzten Lauf'} {_kwh(run['kwh'])} gebraucht. {NO_PRICE}"
    money = f"{'bis zu' if solar and sun is None else 'etwa'} {runs.euro(run['cost'])}" if run["cost"] >= 0.005 else "praktisch nichts"
    if run["running"]:
        return f"{who} läuft seit {span(run['start'], run['end'])} und hat bisher {money} gekostet, bei {_kwh(run['kwh'])}.{extra}"
    return f"Der letzte Lauf ({_when(run)}) hat {money} gekostet, bei {_kwh(run['kwh'])}.{extra}"


def one_load(thing: tuple[Any, ...], row: dict[str, Any] | None, cfg: dict[str, Any], ct: float) -> str | None:
    """Ein üblicher Lauf: gemessen, sonst geschätzt."""
    from app.modules.plugs import learn
    from app.modules.plugs.find import the
    ident, _ask, _rx, name, usual, head = thing
    size = learn.run_size(row.get("hours") or {}) if row else None
    if size:
        what = f"{head if ident != 'oven' else 'Einmal Backen'} braucht bei euch etwa {_kwh(size[0])}"
    elif usual:
        what = f"{head} braucht üblicherweise etwa {_kwh(usual)}"
    else:
        return None
    if not ct:
        return f"{what}. {NO_PRICE}"
    cost = f"{what}, das sind etwa {_ct((size[0] if size else usual) * ct / 100)} mit Strom aus dem Netz."
    how = "" if size else " Genau weiß ich es nach ein paar Läufen." if row else f" Genau sagen kann ich es, wenn {the(name)[:1].lower() + the(name)[1:]} an einer Steckdose mit Strommessung hängt."
    return f"{cost}{_tip(ident, cfg)}{how}"


def answer(text: str) -> str | None:
    t = " ".join((text or "").split())
    if not t or len(t) > 140 or not _MONEY.search(t) or _BUY.search(t):
        return None
    from app.modules.plugs import service
    from app.services import equipment, premium
    cfg = equipment.config()
    ct = service.price(cfg)
    if (said := calculate(t, ct)) is not None:
        return said
    if _SPAN.search(t):
        return None                                              # Zeiträume: 010_device_power.py
    thing, past, one = _thing(t), bool(_LAST.search(t)), bool(_ONE.search(t))
    now = not past and bool(_RUNS_NOW.search(t))
    if not (past or one or now):
        return None
    there = service.found(cfg)
    from importlib import import_module
    picked = import_module("app.skills.010_device_power").pick(t, there) or ([r for r in there if r["named"] and re.search(thing[2], r["name"], _I)] if thing else [])
    picked = [r for r in picked if r["kind"] not in ("cool", "always")]
    row = picked[0] if picked else None
    if one and not past and thing:
        plus = premium.has(service.FEATURE)
        rows = {r["id"]: r for r in service.rows(cfg)} if row and plus else {}
        return one_load(thing, rows.get(row["id"]) if row else None, cfg, ct)
    if row is None and past and thing and thing[3]:
        from app.modules.plugs.find import the
        return f"{the(thing[3])} wird bei mir nicht einzeln gemessen, deshalb kenne ich die Kosten vom letzten Lauf nicht. Dafür braucht es eine Steckdose mit Strommessung."
    if row is None or not (past or now):
        return None
    if not premium.has(service.FEATURE):
        return premium.refusal(service.FEATURE)
    from app.modules.plus import discover
    discover.note("device_power")
    from app.services import power_history as ph
    ha = service._ha()
    unit = ((ha.get_state(row["id"]) or {}).get("attributes") or {}).get("unit_of_measurement")
    return last_run({**row, "scale": ph.scale(unit)}, cfg, ha)


def _handle(ctx: SkillContext):
    try:
        return answer(ctx.message), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plugs", message=f"Kostenfrage: {type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="what_costs", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
