"""Kurze Hausfragen ohne Sprachmodell (Probelauf 21.12.: liefen bisher alle zum LLM).

- Uhrzeit/Datum: „Wie spät ist es?“, „Welches Datum ist heute?“
- Rechnen: „Was ist 12 mal 12?“, „Was ist 21 geteilt durch drei?“, „Wurzel aus 9“
- Spritpreis: „Wie teuer ist der Diesel?“, „Lohnt es sich jetzt zu tanken?“
- Müllabfuhr: „Wann kommt der Müll?“, „Wann wird Papiermüll abgeholt?“
- Fahrzeug: „Was macht der Dacia?“, „Wo steht der Dacia?“
- Roboter beim Namen: „Was macht Robert?“
- Licht-Stand: „Welche Lichter sind an?“

Steht ganz hinten: alles Speziellere (Licht schalten, Roboter schicken, …) hat Vorrang.
Passt etwas nicht eindeutig, antwortet der Skill nicht.
"""
from __future__ import annotations

import ast
import operator
import re
from typing import Any

from app.skills.base import Skill, SkillContext

_WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
           "November", "Dezember"]

_TIME = re.compile(r"\b(?:wie\s+sp(?:ä|ae|a)t\s+(?:ist\s+es|haben\s+wir)|wie\s*viel\s+uhr\s+(?:ist\s+es|haben\s+wir))\b", re.I)
_DATE = re.compile(r"\b(?:welche[sr]?\s+(?:datum|tag|wochentag)\s+(?:ist|haben\s+wir)(?:\s+heute)?"
                   r"|der\s+wievielte\s+ist\s+heute|was\s+ist\s+(?:heute|morgen)\s+für\s+ein\s+(?:wochen)?tag|was\s+für\s+ein(?:en)?\s+tag\s+(?:ist|haben\s+wir)|welches\s+datum\s+haben\s+wir|welcher\s+(?:wochen)?tag\s+war)\b", re.I)


_DATE_IN = re.compile(r"\b(?:welche[rs]?\s+(?:wochen)?(?:tag|datum)|was\s+für\s+ein\s+(?:wochen)?tag|der\s+wievielte)\s+(?:ist|haben\s+wir)\b.*\b(?P<d>in|vor)\s+(?P<n>\d{1,3}|\w+)\s+(?P<u>tag|woche|monat|jahr)\w*\W*$", re.I)


_DATE_ON = re.compile(r"\b(?:welche[rs]?\s+datum|der\s+wievielte)\s+(?:ist|haben\s+wir)\s+(?:denn\s+)?(?:am\s+)?(?:nächste[nr]?\s+|kommende[nr]?\s+)?(?P<w>montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b", re.I)


def date_in(text: str, today: Any) -> str | None:
    from datetime import timedelta
    if on := _DATE_ON.search(text):              # „Welches Datum ist am Dienstag?“ nannte das heutige
        w = [x.lower() for x in _WEEKDAYS].index(on["w"].lower())
        day = today + timedelta(days=(w - today.weekday()) % 7 or 7)
        return f"{_WEEKDAYS[w]} ist der {day.day}. {_MONTHS[day.month - 1]} {day.year}."
    m = _DATE_IN.search(text)
    n = (int(m["n"]) if m["n"].isdigit() else {**_NUM_WORDS, "einem": 1, "einer": 1}.get(m["n"].lower())) if m else None
    if not n or m["u"].lower() in ("monat", "jahr"):
        return None
    day = today + timedelta(days=n * (7 if m["u"].lower() == "woche" else 1) * (1 if m["d"].lower() == "in" else -1))
    return f"Das {'ist' if day > today else 'war'} {_WEEKDAYS[day.weekday()]}, der {day.day}. {_MONTHS[day.month - 1]} {day.year}."


# ── Brüche: „ein Drittel plus ein Viertel“ (das Modell: drei Siebzehntel) ──
_PARTS = {"halbe": 2, "halbes": 2, "halb": 2, "hälfte": 2, "drittel": 3, "viertel": 4, "fünftel": 5, "sechstel": 6, "siebtel": 7, "achtel": 8, "neuntel": 9, "zehntel": 10, "zwölftel": 12, "zwanzigstel": 20, "hundertstel": 100}
_FRACTION = re.compile(r"\b(?:(\d+|" + "|".join(["ein", "eine", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"]) + r")\s+)?(" + "|".join(_PARTS) + r")\b", re.I)


def fraction_answer(text: str) -> str | None:
    from fractions import Fraction
    m = _MATH_START.search(text)
    if not m or not (_FRACTION.search(m["expr"]) or re.search(r"\d\s*/\s*\d.*[+*−-]|[+*−-].*\d\s*/\s*\d", m["expr"])):
        return None
    t = " ".join(re.sub(r"\b(?:die|der|das|den|denn|eigentlich)\b", " ", m["expr"].lower()).split())
    t = _FRACTION.sub(lambda x: f"({int(x[1]) if x[1] and x[1].isdigit() else _NUM_WORDS.get((x[1] or 'ein').lower(), 1)}/{_PARTS[x[2].lower()]})", t)
    for word, sym in ((r"plus|\bund\b", "+"), (r"minus|weniger|−", "-"), (r"geteilt\s+durch|durch", "/"), (r"\bmal\b|\bvon\b|×", "*")):
        t = re.sub(rf"\s*(?:{word})\s*", f" {sym} ", t)
    t = re.sub(r"\b(" + "|".join(_NUM_WORDS) + r")\b", lambda x: str(_NUM_WORDS[x.group(1)]), t)
    if not re.fullmatch(r"[\d\s+\-*/()]+", t) or not re.search(r"[)\d]\s*[+\-*/]\s*[(\d]", re.sub(r"\(\d+/\d+\)", "(1)", t)):
        return None

    def run(node: Any) -> Fraction:
        if isinstance(node, ast.Expression):
            return run(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return Fraction(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            return _BINOPS[type(node.op)](run(node.left), run(node.right))
        raise ValueError("nicht erlaubt")
    try:
        value = run(ast.parse(t, mode="eval"))
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError):
        return None
    if value.denominator == 1:
        return f"Das ergibt {_fmt(float(value))}."
    return f"Das ergibt {value.numerator}/{value.denominator}, also {'' if value.denominator in (2, 4, 5, 8, 10, 20, 25, 50, 100) else 'ungefähr '}{f'{float(value):.3f}'.rstrip('0').rstrip('.').replace('.', ',')}."


# ── Rechnen ───────────────────────────────────────────────────────────────
_NUM_WORDS = {"null": 0, "eins": 1, "ein": 1, "eine": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
              "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "zwanzig": 20, "hundert": 100}
_MATH_START = re.compile(r"^\s*(?:(?:und\s+)?was\s+(?:ist|sind|ergibt|macht|gibt)|wie\s*viel\s+(?:ist|sind|ergibt|macht)"
                         r"|rechne(?:\s+(?:mir|mal|bitte))*|berechne)\s+(?P<expr>.+?)(?:\s+aus)?\s*[?.!]*\s*$", re.I)
_PERCENT = re.compile(r"^(\d+(?:,\d+)?)\s*(?:%|prozent)\s+(?:von|aus)\s+(\d+(?:,\d+)?)(?:\s*(?:euro|€))?$", re.I)
_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.Pow: operator.pow}


def _to_expr(text: str) -> str | None:
    t = text.lower().replace(",", ".")
    t = re.sub(r"\b(?:denn|eigentlich|nochmal|mal\s+eben|bitte|genau)\b", " ", t)
    t = re.sub(r"(?:die\s+)?(?:quadrat)?wurzel\s+(?:aus|von)\s+(\d+(?:\.\d+)?)", r" W\1 ", t)
    for word, sym in ((r"geteilt\s+durch|durch", "/"), (r"\bmal\b|\bx\b|×|\*", "*"), (r"plus|\+", "+"),
                      (r"minus|−|-", "-"), (r"\bhoch\b", "^"), (r"÷|:", "/")):
        t = re.sub(rf"\s*(?:{word})\s*", f" {sym} ", t)
    t = t.replace("^", "**")
    t = re.sub(r"W(\d+(?:\.\d+)?)", r"(\1)**0.5", t)
    t = re.sub(r"\b(" + "|".join(_NUM_WORDS) + r")\b", lambda m: str(_NUM_WORDS[m.group(1)]), t)
    t = " ".join(t.split())
    if not re.fullmatch(r"[\d.\s+\-*/()]+", t) or not re.search(r"\d\s*(?:\*\*|[+\-*/])\s*[\d(]|\*\*\s*0\.5", t):
        return None
    return t


def _eval(node: Any) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 10 or abs(left) > 1e6):
            raise ValueError("zu groß")
        return _BINOPS[type(node.op)](left, right)
    raise ValueError("nicht erlaubt")


def _fmt(v: float) -> str:
    if abs(v - round(v)) < 1e-9:
        return f"{int(round(v)):,}".replace(",", ".")
    return f"{v:,.4f}".rstrip("0").rstrip(".").replace(",", "X").replace(".", ",").replace("X", ".")


def math_answer(text: str) -> str | None:
    m = _MATH_START.search(text)
    if not m:
        return None
    if (pct := _PERCENT.match(m.group("expr"))):
        share, whole = (float(x.replace(",", ".")) for x in pct.groups())
        return f"Das ergibt {_fmt(share * whole / 100)}."
    expr = _to_expr(m.group("expr"))
    if not expr:
        return None
    try:
        value = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        return "Durch null kann man nicht teilen."
    except (SyntaxError, ValueError, TypeError, OverflowError):
        return None
    return f"Das ergibt {_fmt(value)}."


# ── Sprit, Müll ───────────────────────────────────────────────────────────
_FUEL = re.compile(r"\b(?:diesel|benzin|super|e\s?5|e\s?10|sprit\w*|tanken|tankstelle)\b", re.I)
_FUEL_ASK = re.compile(r"\b(?:wie\s+teuer|was\s+kostet|kostet|preis\w*|lohnt|sollte\s+ich|wann|günstig\w*|billig\w*)\b", re.I)
_WASTE = re.compile(r"\b(?:müll\w*|\w*müll|\w*tonne|abfall\w*|gelbe[rn]?\s+sack|papier|alt(?:papier|glas)|glas(?=\s+(?:dran|abgeholt|geleert|raus))|(?:weihnachts|tannen)baum|grünschnitt|schadstoffmobil)\b", re.I)
_WASTE_ASK = re.compile(r"\b(?:wann|abgeholt|abholung|kommt|geleert|rausstellen|raus|dran)\b", re.I)
# „In welche Tonne kommt der Pizzakarton?“ ist eine Wissensfrage
_WASTE_SORT = re.compile(r"\b(?:in\s+welche\w*|wohin|wo)\b.*\b(?:kommt|kommen|gehört|gehören|werf\w*|entsorg\w*|mit)\b", re.I)
_WASTE_KIND = {"papier": ("papier", "blau", "grün"), "bio": ("bio", "braun"), "rest": ("rest", "grau", "schwarz"),
               "gelb": ("gelb", "wertstoff", "plastik"), "glas": ("glas",), "sperrmüll": ("sperr",), "weihnachtsb": ("baum", "tanne"), "tannenb": ("baum", "tanne"),
               "grünschnitt": ("grünschnitt", "garten"), "schadstoff": ("schadstoff",)}
_WASTE_NAME = {"papier": "Altpapier", "bio": "Bioabfall", "rest": "Restmüll", "gelb": "Die gelbe Tonne", "glas": "Altglas", "sperrmüll": "Sperrmüll", "weihnachtsb": "Die Abholung der Weihnachtsbäume",
               "tannenb": "Die Abholung der Weihnachtsbäume", "grünschnitt": "Grünschnitt", "schadstoff": "Das Schadstoffmobil"}


def fuel_answer(text: str) -> str | None:
    if not (_FUEL.search(text) and _FUEL_ASK.search(text)):
        return None
    from app.modules.fuel.context import situation_line
    from app.services.integration_config_service import IntegrationConfigService
    line = situation_line(IntegrationConfigService().get_config() or {})
    if not line:
        return line
    asked = re.search(r"\b(diesel|super|benzin|e\s?10|e\s?5)\b", text, re.I)
    if asked:
        word = asked[1].lower().replace(" ", "")
        names = {"diesel": ("diesel",), "e10": ("e10",)}.get(word, ("super", "benzin", "e5", "e10"))
        if not any(n in line.lower() for n in names):
            return f"Für {asked[1]} habe ich keinen Preis eingerichtet. {line}"
    if re.search(r"\b(?:morgen|später|nächste\w*|übermorgen)\b.*\b(?:günstiger|billiger|teurer)\b", text, re.I):
        return f"Das kann ich nicht vorhersagen. {line}"
    return line


def _waste_on(day: str, bins: list, today, put_out: bool) -> str:
    """„Welche Tonne muss heute raus?“ — nur, was an dem Tag zählt, sonst der nächste Termin."""
    from datetime import date, timedelta
    from app.services.situation_service import relative_day
    due = []
    for b in bins:
        try:
            due.append((date.fromisoformat(str(b.get("date"))[:10]), str(b.get("label") or "Tonne")))
        except (TypeError, ValueError):
            continue
    want = today + timedelta(days=1 if day == "morgen" else 0)
    hits = [n for d, n in due if d == want]
    eve = [n for d, n in due if d == want + timedelta(days=1)] if put_out else []       # rausgestellt wird am Abend vorher
    if hits:
        return f"{day.capitalize()} {'wird' if len(hits) == 1 else 'werden'} abgeholt: {', '.join(hits)}."
    if eve:
        return f"{day.capitalize()} Abend raus: {', '.join(eve)}. Abgeholt wird {'morgen' if day == 'heute' else 'übermorgen'}."
    later = sorted(x for x in due if x[0] > want)
    if not later:
        return f"{day.capitalize()} keine, und auch danach finde ich keinen Termin im Abfallkalender."
    first = [n for d, n in later if d == later[0][0]]
    return f"{day.capitalize()} keine. Als Nächstes {relative_day(later[0][0], today)}: {', '.join(first)}."


def _waste_weekday(wd: int, bins: list, today) -> str:
    """„Welche Tonne muss ich am Montag rausstellen?“ — am Abend davor oder an dem Tag für den nächsten."""
    from datetime import date, timedelta
    want = today + timedelta(days=(wd - today.weekday()) % 7)
    on = lambda d: ", ".join(str(b.get("label")) for b in bins if str(b.get("date"))[:10] == d.isoformat())  # noqa: E731
    name, eve = _WEEKDAYS[wd], _WEEKDAYS[(wd - 1) % 7]
    hit, after = on(want), on(want + timedelta(days=1))
    out = [f"Am {name} abgeholt: {hit}. Raus also schon am {eve}abend."] if hit else []
    if after:
        out.append(f"Am {name}abend raus: {after}.")
    return " ".join(out) or f"Am {name} muss keine Tonne raus."


_TREE = re.compile(r"\b(?:weihnachts|tannen)baum\w*\b", re.I)


def waste_answer(text: str) -> str | None:
    if _TREE.search(text) and re.search(r"\b(?:wohin|entsorg\w*|loswerden|wo\s+kann|wegbringen)\b", text, re.I):
        return "Viele Gemeinden sammeln die Bäume Anfang Januar ein, sonst nimmt ihn meist der Wertstoffhof. Schmuck und Lametta müssen vorher ab."
    if not (_WASTE.search(text) and _WASTE_ASK.search(text)) or _WASTE_SORT.search(text) or re.search(r"\b(?:erledigt|rausgebracht|habe|hab)\b", text, re.I):
        return None
    from datetime import date
    from app.modules.waste.service import WasteService
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.situation_service import now_local, relative_day
    config = IntegrationConfigService().get_config() or {}
    if not (config.get("waste") or {}).get("enabled", False):
        return None
    from app.services import premium
    if not premium.has("waste"):
        return premium.refusal("waste")
    bins = (WasteService().get_display_data(config) or {}).get("bins") or []
    low = text.lower()
    # „Wann wird die grüne Tonne / der Papiermüll abgeholt?“ → nur passende Tonnen
    said = set(re.findall(r"[a-zäöüß]{3,}", low))
    picked = [b for b in bins if any(tok[:4] in w for tok in re.findall(r"[a-zäöüß]{3,}", str(b.get("label") or "").lower())
                                     if tok not in ("tonne", "müll", "sack") for w in said)]
    if not picked:
        kind = next((k for k in _WASTE_KIND if k in low), None)
        if kind:
            picked = [b for b in bins if any(w in str(b.get("label") or "").lower() for w in _WASTE_KIND[kind])]
            if not picked:              # das Modell erfand dafür einen Abholtermin
                there = ", ".join(dict.fromkeys(str(b.get("label")) for b in bins if b.get("label")))
                return f"{_WASTE_NAME[kind]} steht nicht im Abfallkalender." + (f" Eingetragen sind: {there}." if there else "")
    bins = picked or bins
    today = now_local().date()
    if day := re.search(r"\b(heute|morgen)\b", low):
        return _waste_on(day[1], bins, today, bool(re.search(r"\braus|\bstell", low)))
    if (wd := next((i for i, n in enumerate(_WEEKDAYS) if re.search(rf"\bam\s+(?:nächsten\s+)?{n}\b", low, re.I)), None)) is not None and re.search(r"\braus|\bstell|\babgeholt|\bgeleert|\bkommt", low):
        return _waste_weekday(wd, bins, today)
    week = re.search(r"\b(diese|nächste|kommende|übernächste)\w*\s+woche\b", low)
    from datetime import timedelta
    monday = today - timedelta(days=today.weekday()) + timedelta(days=7 * {"diese": 0, "übernächste": 2}.get(week[1], 1) if week else 0)
    parts = []
    for b in bins if week else bins[:4]:
        try:
            d = date.fromisoformat(str(b.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        if week and not monday <= d < monday + timedelta(days=7):
            continue
        parts.append(f"{b.get('label') or 'Tonne'} {relative_day(d, today)}")
    if not parts and week:
        return f"{week[0].capitalize()} finde ich dazu keine Abholung im Abfallkalender."
    if not parts:
        return "Dazu finde ich im Abfallkalender keinen Termin in den nächsten Wochen."
    return "Müllabfuhr: " + ", ".join(parts).rstrip(".") + "."


# ── Fahrzeug, Roboter, Licht ─────────────────────────────────────────────
_STATUS_ASK = re.compile(r"\b(?:was\s+mach(?:t|en)|wie\s+geht\s+es|(?:der\s+)?stand\s+(?:beim|vom|von)|status)\b", re.I)
_WHERE_ASK = re.compile(r"\b(?:wo\s+(?:ist|steht|befindet\s+sich|parkt|steckt)|wo\s+(?:\w+\s+){0,2}gerade)\b", re.I)


def vehicle_answer(text: str, core: Any) -> str | None:
    status, where = _STATUS_ASK.search(text), _WHERE_ASK.search(text)
    if not (status or where):
        return None
    from app.modules.vehicles.service import VehicleService
    from app.services.integration_config_service import IntegrationConfigService
    config = IntegrationConfigService().get_config() or {}
    from app.services import equipment
    if not equipment.vehicles(config):
        return None
    svc = VehicleService()
    items = svc._vehicle_configs(config)
    low = text.lower()
    hit = [v for v in items if any(len(w) > 2 and re.search(rf"\b{re.escape(w)}\b", low)
                                   for w in str(v.get("label") or "").lower().split())]
    if not hit and re.search(r"\b(?:mein\w*|das|unser\w*)\s+(?:auto|fahrzeug|wagen)\b", low) and len(items) == 1:
        hit = items
    if len(hit) != 1:
        return None
    cfg = hit[0]
    label = cfg.get("label") or "Das Auto"
    if where:
        loc = svc._read_location(cfg)
        if not loc and cfg.get("location_entity"):
            # Anwesenheit über den Router oder Bluetooth kennt keine Koordinaten
            raw = (svc.ha.get_state(cfg["location_entity"]) or {}).get("state")
            if not raw or raw in ("unknown", "unavailable"):
                return f"Wo der {label} gerade ist, weiß ich nicht, der Standort meldet sich im Moment nicht."
            loc = {"state": raw}
        if not loc:
            return f"Wo der {label} gerade ist, weiß ich nicht — es ist kein Standort-Sensor eingerichtet."
        state = str(loc.get("state") or "").lower()
        if state == "home":
            return f"Der {label} steht zu Hause."
        if state and state not in ("not_home", "unknown", "unavailable"):
            return f"Der {label} ist gerade bei {loc['state']}."
        speed = loc.get("speed")
        moving = " und fährt gerade" if speed and speed > 3 else ""
        if loc.get("latitude") is not None:
            from app.modules.vehicles import logbook
            if spot := logbook.place(loc):
                return f"Der {label} ist nicht zu Hause{moving}. Zuletzt geortet: {spot}."
        return f"Der {label} ist nicht zu Hause{moving}. Den genauen Ort siehst du in der App unter Fahrzeuge."
    v = next((x for x in (svc.list_vehicles(config).get("vehicles") or []) if x.get("id") == cfg.get("id")), None)
    return core._format_vehicle_reply(v) if v else None


_BUSY_ASK = re.compile(r"\b(?:ist|sind|wird|wann)\b.*\b(?:fertig|unterwegs|geladen|voll)\b|\b(?:saugt|wischt|putzt|fährt|läuft|lädt|arbeitet)\b.*\?\s*$|\bwie\s+(?:lange|weit)\b.*\b(?:noch|ist)\b", re.I)


def robot_answer(text: str, core: Any) -> str | None:
    if not _STATUS_ASK.search(text) and not _WHERE_ASK.search(text) and not _BUSY_ASK.search(text):
        return None
    from app.services.integration_config_service import IntegrationConfigService
    from app.services.robot_service import RobotService
    robots = RobotService().list_robots_with_config(IntegrationConfigService().get_config() or {})
    named = core._robots_named(text, robots)
    if len(named) != 1:
        return None
    if _BUSY_ASK.search(text):
        try:                                            # „noch ca. 20 Min (fertig gegen 14:10 Uhr)“
            from app.modules.robots.context import situation_line
            line = situation_line(IntegrationConfigService().get_config() or {}) or ""
            if m := re.search(rf"{re.escape(str(named[0]['name']))} putzt gerade(?:\([^)]*\)|[^;()])*", line):
                return m.group(0).strip(" .") + "."
        except Exception:  # noqa: BLE001 — dann der einfache Stand
            pass
    return core._try_robot_query(f"was macht der roboter {named[0]['name']}")


_LIGHTS_ON_ASK = re.compile(r"\b(?:welche\s+(?:lichter|lampen)\s+(?:sind|brennen)(?:\s+\w+)?\s*(?:an|eingeschaltet|aus)?"
                            r"|(?:brennt|ist)\s+(?:(?:noch|irgendwo|überall|gerade|denn|hier)\s+)*licht(?:\s+an|(?=\W*$)))\b", re.I)


_EXTREME = re.compile(r"\b(?:welche[srn]?|wo)\b.*\b(?:lampe|licht|lichter)\b.*\bam\s+(?P<w>hell|dunkel|dunkl)sten\b", re.I)


def extreme(text: str) -> str | None:
    """„Welche Lampe ist am hellsten?“ Gruppen zählen nicht, sonst gewinnt der Raum statt der Lampe."""
    if not (m := _EXTREME.search(text)):
        return None
    from app.search.providers.homeassistant import HomeAssistantProvider
    lights = HomeAssistantProvider().get_lights()
    on = [x for x in ([x for x in lights if not x.get("is_group")] or lights) if str(x.get("state")).lower() == "on" and x.get("brightness_pct")]
    if not on:
        return "Gerade ist kein dimmbares Licht an." if lights else None
    best = (max if m["w"].lower() == "hell" else min)(int(x["brightness_pct"]) for x in on)
    hit = [" ".join(str(x["name"]).split()) for x in on if int(x["brightness_pct"]) == best]
    who = f"{', '.join(hit[:-1])} und {hit[-1]}" if len(hit) > 1 else hit[0]
    return f"Am {'hellsten' if m['w'].lower() == 'hell' else 'dunkelsten'} {'sind' if len(hit) > 1 else 'ist'} gerade {who} mit {'je ' if len(hit) > 1 else ''}{best} Prozent."


def lights_answer(text: str) -> str | None:
    if said := extreme(text):
        return said
    if not _LIGHTS_ON_ASK.search(text):
        return None
    from app.search.providers.homeassistant import HomeAssistantProvider
    lights = HomeAssistantProvider().get_lights()
    if not lights:
        return "Lichter sind bei mir nicht eingerichtet, das kann ich nicht sehen."
    if (said := HomeAssistantProvider().floor_state(text, lights)) is not None:
        return said
    groups = [l for l in lights if l.get("is_group")] or lights
    on = [l["name"] for l in groups if str(l.get("state")).lower() == "on"]
    if not on:
        return "Gerade sind alle Lichter aus."
    return ("Eingeschaltet: " if len(on) > 1 else "Eingeschaltet ist ") + ", ".join(on) + "."


def answer(text: str, core: Any, last: str = "") -> str | None:
    from app.services.situation_service import now_local
    if _TIME.search(text):
        return f"Es ist {now_local():%H:%M} Uhr."
    if said := date_in(text, now_local().date()):
        return said
    if re.search(r"\bwelche[rn]?\s+(?:wochen)?tag\s+(?:ist|war|wäre)\s+(?:das|es\s+dann)\b", text, re.I) and last:
        from app.services import date_de
        if (hit := date_de.find(last, now_local().date())) and hit[0] == hit[1]:      # „Welcher Wochentag ist das?“ meint das Datum davor
            return f"Der {hit[0].day}. {_MONTHS[hit[0].month - 1]} {hit[0].year} ist ein {_WEEKDAYS[hit[0].weekday()]}."
    if _DATE.search(text) and not re.search(r"\b(?:besser|schlechter|wärmer|kälter|sonniger|am\s+besten|der\s+beste)\b", text, re.I):
        n = now_local()
        if other := re.search(r"\b(übermorgen|morgen|vorgestern|gestern)\b", text, re.I):
            from datetime import timedelta
            word = other.group(1).lower()
            n += timedelta(days={"morgen": 1, "übermorgen": 2, "gestern": -1, "vorgestern": -2}[word])
            return f"{word.capitalize()} {'war' if 'gestern' in word else 'ist'} {_WEEKDAYS[n.weekday()]}, der {n.day}. {_MONTHS[n.month - 1]}."
        return f"Heute ist {_WEEKDAYS[n.weekday()]}, der {n.day}. {_MONTHS[n.month - 1]} {n.year}."
    for fn in (fraction_answer, math_answer, lights_answer, fuel_answer, waste_answer):
        reply = fn(text)
        if reply:
            return reply
    for fn in (vehicle_answer, robot_answer):
        reply = fn(text, core)
        if reply:
            from app.services import equipment
            return equipment.car_grammar(reply, equipment.car_names(equipment.config()))
    return None


_THEN = re.compile(r"^\W*(?:und\s+)?(?:wann\s+)?(?:danach|dann)(?:\s+(?:wieder|nochmal|das\s+nächste\s+mal|die\s+nächste))*\W*$|^\W*(?:und\s+)?(?:wann\s+)?(?:das\s+)?(?:übernächste|nächste)\s+mal\W*$", re.I)


def next_after(text: str, person: str | None) -> str | None:
    """„und danach wieder?“ nach „Müllabfuhr: Biotonne Donnerstag, 31.12.“ — das Modell erfand den Termin."""
    from datetime import date
    from importlib import import_module
    if not _THEN.match(text.strip()):
        return None
    said = import_module("app.skills.004_never_mind").last_reply(person)
    if not re.search(r"^Müllabfuhr:|\btonne\b.*\babgeholt|\bAbholung\b", said, re.I):
        return None
    from app.modules.waste.service import DEFAULT_CALENDAR, WasteService
    from app.services import equipment
    from app.services.situation_service import now_local, relative_day
    waste = equipment.config().get("waste") or {}
    named = [b for b in waste.get("bins") or [] if str(b.get("label") or "").strip() and str(b["label"]).lower() in said.lower()]
    if len(named) != 1:
        return None
    match, today, days = str(named[0].get("match") or "").lower().strip(), now_local().date(), set()
    for ev in WasteService().ha.get_events_upcoming(days=62, selected_calendars=[(waste.get("calendar_entity") or DEFAULT_CALENDAR).strip()]) or []:
        start = ev.get("start") or {}
        try:
            day = date.fromisoformat(str(start.get("date") or start.get("dateTime") or "")[:10])
        except ValueError:
            continue
        if match and match in str(ev.get("summary") or "").lower() and day >= today:
            days.add(day)
    later = sorted(days)[1:3]
    if not later:
        return f"Einen weiteren Termin für {named[0]['label']} finde ich im Abfallkalender noch nicht."
    return f"{named[0]['label']} danach: {' und '.join(relative_day(d, today) for d in later).rstrip('.')}."


def _handle(ctx: SkillContext):
    try:
        from importlib import import_module
        said = ctx.captured or ctx.message or ""
        if hit := next_after(said, ctx.person_name):
            return hit, None
        last = import_module("app.skills.004_never_mind").last_reply(ctx.person_name) if re.search(r"tag\b.*\b(?:das|dann)\b", said, re.I) else ""
        return answer(said, ctx.core, last), None
    except Exception as exc:  # noqa: BLE001 — lieber zum Sprachmodell als abstürzen
        from app.audit.service import AuditService
        AuditService().log_warn(source="skills.home_status", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="home_status", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
