"""Abläufe per Sprache: „Wenn es kälter ist als 3 Grad, schalte um 7 Uhr die Klimaanlage vom Auto an.“

Steht ganz vorn, denn Licht-, Auto- und Roboter-Skills lesen sonst nur Uhrzeit und Befehl und überhören die Bedingung. Fehlt die Angabe, wie
oft es gelten soll, fragt Erika nach. Zuständig nur für Sätze mit Bedingung (Wetter, Dunkelheit, jemand zu Hause), mit Klingel, mit
Wiederholung bei Auto, Roboter oder Sonnenstand und für die Auto-Klimaanlage zu einer Uhrzeit. Alles andere läuft wie bisher.
Gespeichert wird in ``modules/watches/routine.py``."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from importlib import import_module
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
WAIT_S = 180
_IF = r"(?:(?:aber\s+)?(?:nur\s+)?(?:immer\s+|jedes\s+mal,?\s+)?(?:wenn|falls|sobald|sofern)|und)"
_FILL = r"(?:(?:draußen|dann|morgens|abends|nachts|früh|gerade|schon|noch|mal|wieder|richtig|um\s+diese\s+zeit|in\s+der\s+früh)\s+)*"
_BE = r"(?:ist|sind|hat|haben|wird|werden|liegt|fällt|sinkt|steigt|beträgt|waren?|gibt)"
_N = r"(?P<m>minus\s+)?(?P<n>\d{1,2}(?:[.,]\d)?|null|ein(?:em|en)?|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|fünfzehn|zwanzig|fünfundzwanzig|dreißig)"
_OP = r"(?P<op>kälter|kühler|niedriger|weniger|unter|höchstens|wärmer|höher|heißer|mehr|über|mindestens)"
_TEMP = re.compile(rf"\b(?:{_IF}\s+(?:(?:es|die\s+(?:außen)?temperatur(?:en)?|das\s+thermometer)\s+)?{_FILL}(?:{_BE}\s+)?{_FILL}{_OP}\s+(?:{_BE}\s+)?(?:als\s+)?"
                   rf"|(?:(?:aber\s+)?nur\s+(?:bei\s+)?|bei\s+)(?:temperaturen\s+)?(?:von\s+)?(?P<op2>unter|über|weniger\s+als|mehr\s+als)\s+){_N}\s*(?:°|grad\b|(?=\s+(?:ist|hat|sind|wird|fällt|sinkt|steigt)\b))(?:\s*c\b)?(?:\s+(?:celsius|minus|kalt|warm|plus))*(?:\s+{_BE}\b)?", _I)
_FROST = re.compile(rf"\b(?:{_IF}\s+(?:es\s+)?{_FILL}(?:friert|gefriert|frost\s+{_BE}|frostig\s+{_BE}|unter\s+(?:dem\s+gefrierpunkt|null)\s+{_BE})|(?:aber\s+)?(?:nur\s+)?bei\s+(?:frost|minusgraden|minustemperaturen))\b", _I)
_WET = re.compile(rf"\b(?:{_IF}\s+es\s+{_FILL}(?P<no>nicht\s+)?{_FILL}(?P<w>regnet|schneit)|{_IF}\s+es\s+{_FILL}(?P<dry>trocken)\s+{_BE}|(?:aber\s+)?(?:nur\s+)?bei\s+(?P<b>regen(?:wetter)?|schnee(?:fall)?|trockenem\s+wetter|trockenheit))\b", _I)
_DARK = re.compile(rf"\b(?:{_IF}\s+(?:es\s+)?{_FILL}(?P<no>nicht\s+(?:mehr\s+)?)?(?P<w>dunkel|hell)(?:\s+{_BE}|(?=\s*(?:,|und\b|$)))|(?:aber\s+)?(?:nur\s+)?im\s+(?P<d>dunkeln))\b", _I)
_HOME = re.compile(rf"\b{_IF}\s+(?P<who>niemand|keiner|jemand|wir|alle|ich|[A-ZÄÖÜa-zäöü][\wäöüß-]+)\s+{_FILL}(?P<no>nicht\s+)?(?:mehr\s+)?(?:zu\s?hause|daheim|da|im\s+haus)\s+(?:bin|ist|sind)\b", _I)
_RING = re.compile(rf"\b{_IF}\s+(?:es|jemand)\s+{_FILL}(?:an\s+der\s+(?:haus)?tür\s+)?klingelt\b", _I)
_SINGLE = re.compile(r"\b(?:nur\s+)?(?:ein\s?mal(?:ig)?|ein\s+einziges\s+mal|heute(?:\s+(?:morgen|früh|mittag|abend|nacht))?|(?<!jeden )(?<!am )(?<!zum )(?:über)?morgen(?:\s+(?:früh|mittag|abend))?|gleich|nachher|(?:beim|das|nur\s+beim)\s+nächsten?\s+mal)\b", _I)
_ALWAYS = re.compile(r"\b(?:für\s+)?immer\b|\bjedes\s?mal\b|\bdauerhaft\b|\bbis\s+auf\s+weiteres\b|\bregelmäßig\b", _I)
_WEEK = re.compile(r"\b(?:für\s+)?(?:die(?:se)?(?:\s+ganze)?|die\s+ganze)\s+woche(?:\s+(?:lang|über))?\b", _I)
_SPAN = re.compile(r"\b(?:für\s+|die\s+nächsten\s+|in\s+den\s+nächsten\s+)?(?P<n>\d{1,2}|ein(?:e|en)?|zwei|drei|vier|fünf|sechs|sieben|acht|zehn|vierzehn)\s+(?P<u>tage?|wochen?|monate?)(?P<l>\s+lang)?\b", _I)
_WINTER = re.compile(r"\b(?:den|diesen|über\s+den)\s+(?:ganzen\s+)?winter(?:\s+(?:über|lang))?\b|\bim\s+winter\b", _I)
_MON = r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember"
_WD = r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
_UNTIL = re.compile(rf"\bbis\s+(?:einschließlich\s+|zum\s+|ende\s+(?P<e>der\s+woche|des\s+monats|{_MON})|(?:nächsten\s+|kommenden\s+)?(?P<wd>{_WD})\b|(?P<mon>{_MON})\b)?(?:(?P<d>\d{{1,2}})\.\s*(?:(?P<dm>{_MON})|(?P<dn>\d{{1,2}})\.?)?)?", _I)
_ORDER = re.compile(r"\b(?:\w*schalten|(?:an|aus|warm|kalt|sauber)machen|\w*heizen|\w*wärmen|\w*klimatisieren|laden|stopp\w*|beende\w*|spiel\w*|schalt\w*|mach\w*|stell\w*|dreh\w*|dimm\w*|heiz\w*|wärm\w*|kühl\w*|start\w*|lad|lade|lass|\w*blink\w*|flacker\w*|saug\w*|wisch\w*|putz\w*|reinig\w*|staubsaug\w*|schick\w*|soll\w*|fahr\w*|öffne|schließ\w*)\b", _I)
_PCT = (r"(?:(?P<op>unter|weniger\s+als|über|mehr\s+als|mindestens|bei|auf|zu|wieder|schon)\s+)*(?:(?P<n>\d{1,3})\s*(?:%|prozent\b)|(?P<full>voll|vollgeladen|fertig\s+geladen))"
        r"(?P<t>(?:\s+(?:akku\w*|batterie|ladung|voll|geladen|aufgeladen|erreicht|hat|ist|steht|liegt|fällt|sinkt|gefallen|gesunken|kommt|anzeigt)\b)*)")
_ELSE = re.compile(r"\b(?:erinner\w*|weck\w*|bescheid|benachrichtig\w*|meld\w*|sag|sagst|termin\w*|kalender|notier\w*|merk\w*|einkaufsliste|liste|timer|stell\s+dir\s+vor)\b", _I)
_DAY = re.compile(rf"\b(?:(?:über)?morgen|am\s+(?:{_WD})|(?:{_WD}))\b", _I)
_IN = re.compile(r"\bin\s+(?P<n>\d{1,3}|ein(?:er|em)?|zwei|drei|vier|fünf|sechs|zehn|fünfzehn|zwanzig|dreißig)\s+(?P<u>minuten?|stunden?)\b", _I)
_ASKING = re.compile(r"^\W*(?:erika\W+)?(?:wer|was|wie|wo|wann|warum|wieso|weshalb|welche\w*|ist|sind|war|hat|haben|gibt|geht|muss|soll\s+ich|lohnt)\b", _I)
_POLITE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest|würdest|magst)\s+du\s+(?:bitte\s+|mal\s+)*|(?:kann|könnte|darf)\s+ich\s+(?:dir\s+|auch\s+|eigentlich\s+)*(?:sagen|einstellen|festlegen),?\s+dass?\s+)?", _I)
_LIGHT = re.compile(r"\b(?:\w*licht\w*|\w*lampen?|\w*leuchten?|beleuchtung)\b", _I)
_RADIO = re.compile(r"\b(?:radio|musik)\b", _I)
_OFF, _ON = re.compile(r"\b(?:aus|ab)(?:schalten|machen)?\b", _I), re.compile(r"\b(?:an|ein)(?:schalten|machen)?\b|\b\d+\s*(?:%|prozent)", _I)
_CANCEL = re.compile(r"^\W*(?:nein|nee|abbrechen|stopp?|vergiss\s+(?:es|das)|(?:doch\s+|lieber\s+)?nicht|gar\s+nicht|lass\s+(?:es|mal|gut\s+sein))\b[\w\s,]{0,20}\W*$", _I)
_PAUSE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:pausier\w*|(?:setz\w*|lass\w*)\s+(?=.*\b(?:aus|ruhen|ausfallen)\b))\s*(?P<x>.*)$", _I)
_RESUME = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:setz\w*\s+(?P<a>.+?)\s+(?:wieder\s+)?fort|(?:aktivier\w*|start\w*)\s+(?P<b>(?:den\s+)?(?:auftrag|ablauf).*?)(?:\s+wieder)?)\W*$", _I)
_NOT_THEN = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?P<x>.*?)\b(?P<w>heute|morgen|übermorgen|diese\s+woche)\s+(?:bitte\s+|mal\s+)*(?P<z>[^,]{0,40}?)\bnicht\b(?P<y>.*)$", _I)
_FILLER = {"den", "die", "das", "der", "dem", "auftrag", "ablauf", "bitte", "mit", "vom", "von", "im", "am", "für", "und", "mal", "aus", "ein", "an", "einschalten", "schalte", "schalt", "mach", "ruhen", "ausfallen", "wieder", "automatisch", "regel"}
_VAGUE = re.compile(rf"\b{_IF}\s+(?:es\s+)?{_FILL}(?:(?:sehr|so|zu)\s+)?(?P<w>kalt|warm|heiß|kühl|eisig)\s+{_BE}\b", _I)
_UNKNOWN = re.compile(r"\b(?:wenn|falls|sofern)\b(?!.*\b(?:kabel|\w*steck\w*|prozent|akku|fertig|voll|sonne|sonnen\w*|strom\w*|überschuss|solar\w*|pv|preis|günstig\w*|tank\w*)\b)", _I)
NOT_KNOWN = "Diese Bedingung verstehe ich noch nicht. Ich kann auf die Temperatur draußen, Regen, Schnee, Dunkelheit, den Akkustand vom Auto und die Klingel achten und darauf, ob jemand zu Hause ist."
HELP = "Das geht in so einem Ablauf noch nicht. Ich kann dann Licht schalten oder blinken lassen, Saugroboter losschicken, das Radio ausschalten und beim Auto laden oder die Klimaanlage einschalten."
_pending: dict[str, tuple[str, float, str, bool]] = {}         # Person → (Satz, Zeit, worauf gewartet wird, schon einmal nachgefragt)


@dataclass
class Often:
    """Wie oft: ``once``, Regel, bis wann. Alles leer = nicht gesagt."""
    rest: str
    once: bool = False
    rule: str | None = None
    always: bool = False
    until: date | None = None

    @property
    def said(self) -> bool:
        return self.once or self.always or bool(self.rule) or self.until is not None


@dataclass
class Parsed:
    often: Often
    cond: list[dict[str, Any]] = field(default_factory=list)
    event: dict[str, Any] | None = None
    problem: str = ""


def _number(word: str) -> float:
    w = word.lower().replace(",", ".")
    if re.fullmatch(r"\d+(?:\.\d)?", w):
        return float(w)
    from app.services.time_parse_de import number_from_word
    return {"null": 0.0, "ein": 1.0, "eine": 1.0, "einen": 1.0, "einem": 1.0, "einer": 1.0, "vierzehn": 14.0, "fünfundzwanzig": 25.0}.get(w) if w in ("null", "ein", "eine", "einen", "einem", "einer", "vierzehn", "fünfundzwanzig") else float(number_from_word(w) or 0)


def _cut(text: str, m: re.Match[str]) -> str:
    return " ".join(f"{text[:m.start()]} {text[m.end():]}".split())


def _month_end(year: int, month: int) -> date:
    return (date(year, month, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _until(m: re.Match[str], today: date) -> date | None:
    months = _MON.split("|")
    name = (m["mon"] or (m["e"] if m["e"] and m["e"].lower() in months else "") or "").lower()
    if name:
        month = months.index(name) + 1
        return _month_end(today.year + (month < today.month), month)
    if m["e"]:
        return today + timedelta(days=6 - today.weekday()) if "woche" in m["e"].lower() else _month_end(today.year, today.month)
    if m["wd"]:
        ahead = (_WD.split("|").index(m["wd"].lower()) - today.weekday()) % 7
        return today + timedelta(days=ahead or 7)
    if m["d"]:
        month = months.index(m["dm"].lower()) + 1 if m["dm"] else int(m["dn"]) if m["dn"] else today.month
        try:
            d = date(today.year, month, int(m["d"]))
        except ValueError:
            return None
        if d < today:
            d = d.replace(year=today.year + 1) if m["dm"] or m["dn"] else (_month_end(today.year, today.month) + timedelta(days=int(m["d"])))
        return d
    return None


def often(text: str, today: date) -> Often:
    """Zieht „werktags“, „drei Tage lang“, „bis März“, „nur morgen“ aus dem Satz."""
    from app.services import repeating
    o = Often(" ".join(text.split()))
    if (m := _UNTIL.search(o.rest)) and (d := _until(m, today)):
        o.until, o.rest = d, _cut(o.rest, m)
    elif m := _WEEK.search(o.rest):
        o.until, o.rest = today + timedelta(days=6 - today.weekday()), _cut(o.rest, m)
    elif m := _WINTER.search(o.rest):
        o.until, o.rest = _month_end(today.year + (today.month > 3), 3), _cut(o.rest, m)
    elif (m := _SPAN.search(o.rest)) and (m["l"] or re.match(r"für|die\s+näch|in\s+den", m[0], _I)):
        n = int(_number(m["n"]))
        days = n * (7 if m["u"].lower().startswith("woche") else 30 if m["u"].lower().startswith("monat") else 1)
        o.until, o.rest = today + timedelta(days=days), _cut(o.rest, m)       # ``make`` rechnet ab dem ersten Mal
    if hit := repeating.parse(o.rest):
        rule, rest = hit
        if rule[0] in "dwmo":
            o.rule, o.rest = rule, rest
    if m := _ALWAYS.search(o.rest):
        o.always, o.rest = True, _cut(o.rest, m)
    if not o.rule and not o.always and o.until is None and _SINGLE.search(re.sub(r"\bmorgens\b", " ", o.rest)):
        o.once = True
        o.rest = re.sub(r"\b(?:nur\s+)?(?:ein\s?mal(?:ig)?|ein\s+einziges\s+mal|(?:nur\s+)?(?:beim|das)\s+nächsten?\s+mal)\b", " ", o.rest, flags=_I)
        o.rest = " ".join(re.sub(r"\bnur\s+(?=heute|morgen|übermorgen)", " ", o.rest, flags=_I).split())
    return o


def _car_level(text: str) -> tuple[re.Match[str], dict[str, Any] | None, str] | None:
    """„wenn der Akku vom Auto 80 Prozent hat“ → (Fund, Bedingung, Ablehnung)"""
    if not re.search(r"\d\s*(?:%|prozent)|\bvoll|\bgeladen\b", text, _I):
        return None
    from app.services import equipment
    items = equipment.cars(equipment.config())
    labels = [str(v.get("label") or "") for v in items if v.get("label")]
    own = "|".join(re.escape(w) for w in sorted({*labels, *(w for x in labels for w in x.split() if len(w) >= 3)}, key=len, reverse=True))
    rx = re.compile(rf"\b{_IF}\s+(?:(?:der|die|das|mein\w*|unser\w*)\s+)?(?:(?:auto-?\s?)?(?:akku(?:stand)?|batterie|ladestand)\s+(?:vom|von|des|im|beim|bei)\s+(?:(?:dem|der|meinem|unserem)\s+)?)?"
                    rf"(?P<car>(?:e-?|elektro)?autos?|wagens?|autoakku|auto-akku{'|' + own if own else ''})\s+(?:(?:der|den|einen|akku(?:stand)?|von)\s+)*{_FILL}{_PCT}", _I)
    if not (m := rx.search(text)):
        return None
    if not items:
        return m, None, "Ein Auto ist bei mir nicht eingerichtet."
    said = m["car"].lower()
    named = [v for v in items if said == str(v.get("label") or "").lower()] or [v for v in items if said in str(v.get("label") or "").lower().split()]
    pick = [v for v in named or items if v.get("battery_entity")]
    if not pick:
        return m, None, f"Beim {(named or items)[0].get('label') or 'Auto'} kenne ich den Akkustand nicht."
    if len(pick) > 1:
        return m, None, f"Welches Auto meinst du: {' oder '.join(str(v.get('label')) for v in pick)}? Sag den Satz bitte noch einmal mit dem Namen."
    value = 99 if m["full"] else int(m["n"])
    if not 1 <= value <= 100:
        return m, None, "Der Akkustand geht nur von 1 bis 100 Prozent."
    low = re.search(r"\b(?:unter|weniger)\b", m[0], _I) or re.search(r"\b(?:fällt|sinkt|gefallen|gesunken)\b", m[0], _I)
    return m, {"type": "car", "op": "lt" if low else "ge", "value": value, "entity_id": v["battery_entity"], "label": str(v.get("label") or "Auto")} if (v := pick[0]) else None, ""


def parse(text: str, names: dict[str, str], me: str | None, today: date) -> Parsed:
    """Bedingungen und Auslöser herauslösen; in ``often.rest`` bleibt Uhrzeit und Befehl."""
    text = re.sub(r"\b(wenn|falls|sobald)['’`]?s\b", r"\1 es", text, flags=_I)
    if m := re.search(rf"\b(?P<if>wenn|falls)\s+es\s+(?P<day>(?:heute|(?:über)?morgen)(?:\s+(?:früh|mittag|abend|nacht))?)\s+", text, _I):
        text = f"{text[:m.start()]}{m['if']} es {text[m.end():].rstrip(' .!')} {m['day']}"       # der Tag gehört zur Uhrzeit, nicht zur Bedingung
    p = Parsed(Often(text))
    rest = text
    if re.search(rf"\b{_IF}\b.*\b(?:immer|jedes\s+mal)\b|\b(?:immer|jedes\s+mal),?\s+(?:wenn|sobald)\b", rest, _I):
        p.often.always = True
    always = p.often.always
    if got := _car_level(rest):
        if got[1]:
            p.cond.append(got[1])
        p.problem, rest = got[2], _cut(rest, got[0])
    if m := _RING.search(rest):
        p.event, rest = {"type": "ring"}, _cut(rest, m)
    while m := _TEMP.search(rest):
        value = _number(m["n"]) * (-1 if m["m"] or re.search(r"\d\s*grad\s+minus", m[0], _I) else 1)
        low = re.match(r"kälter|kühler|niedriger|weniger|unter|höchstens", (m["op"] or m["op2"]).lower()) is not None
        p.cond.append({"type": "temp", "op": "lt" if low else "gt", "value": value})
        rest = _cut(rest, m)
        if len(p.cond) > 3:
            break
    if m := _FROST.search(rest):
        p.cond.append({"type": "temp", "op": "lt", "value": 0.0})
        rest = _cut(rest, m)
    if m := _WET.search(rest):
        word = (m["w"] or m["b"] or "").lower()
        p.cond.append({"type": "snow" if word.startswith("schne") else "rain", "is": not (m["no"] or m["dry"] or word.startswith("trocken"))})
        rest = _cut(rest, m)
    if m := _DARK.search(rest):
        p.cond.append({"type": "dark", "is": ((m["w"] or "dunkel").lower() == "dunkel") is not bool(m["no"])})
        rest = _cut(rest, m)
    if (m := _HOME.search(rest)) and ((who := m["who"].lower()) in ("niemand", "keiner", "jemand", "wir", "alle", "ich") or who in names):
        away = who in ("niemand", "keiner") or bool(m["no"])
        if who in ("ich", *names):
            person = me if who == "ich" else names[who]
            if not person:
                p.problem = "Dafür muss ich wissen, wer du bist. Sag es mir am besten in der App auf deinem Handy."
            c = {"type": "home", "event": "away" if away else "home", "who": (person or "").lower(), "name": person or ""}
        else:
            c = {"type": "home", "event": "away" if away else "all_home" if who == "alle" else "any_home", "who": "*", "name": "alle"}
        p.cond.append(c)
        rest = _cut(rest, m)
    o = often(rest, today)
    o.always = o.always or always
    o.rest = re.sub(r"\s*,(?:\s*,)*", ",", o.rest).strip(" ,.!")
    p.often = o
    return p


# ── Was soll passieren ──────────────────────────────────────────────────────

def _car(ctx: SkillContext, rest: str) -> tuple[dict[str, Any] | None, str, str] | None:
    """(Aktion, Kurztext, Ablehnung) oder None: kein Auto-Befehl. ``Aktion`` passt zu ``_run_action``."""
    from app.services import equipment
    core, q = ctx.core, rest.lower()
    items = equipment.cars(equipment.config())
    words = {w for v in items for w in str(v.get("label") or "").lower().split() if len(w) >= 3}
    m = q
    for w in words:
        m = re.sub(rf"\b{re.escape(w)}\b", "auto", m)
    if core._VEHICLE_STOP_PATTERN.search(m):
        key, label = "stop_charging_button_entity", "Laden stoppen"
    elif core._VEHICLE_CLIMATE_PATTERN.search(m) or re.search(r"\b(?:auto|wagen)\w*\b", m) and re.search(r"\bklima\w*|\bstandheizung\b|\b(?:vor)?heiz\w*", m) and not _OFF.search(m):
        key, label = "climate_button_entity", "Klimaanlage einschalten"
    elif core._VEHICLE_START_PATTERN.search(m):
        key, label = "start_charging_button_entity", "Laden"
    else:
        return None
    if not items:
        return None, "", "Ein Auto ist bei mir nicht eingerichtet."
    named = [v for v in items if any(len(w) >= 3 and re.search(rf"\b{re.escape(w)}\b", q) for w in str(v.get("label") or "").lower().split())]
    able = [v for v in named or items if str(v.get(key) or "").startswith("button.")]
    if not able:
        return None, "", f"Beim {(named or items)[0].get('label') or 'Auto'} ist dafür im Admin unter Fahrzeuge keine Taste hinterlegt."
    if len(able) > 1:
        return None, "", f"Welches Auto meinst du: {' oder '.join(str(v.get('label')) for v in able)}? Sag den Satz bitte noch einmal mit dem Namen."
    v, name = able[0], str(able[0].get("label") or "Auto")
    if label == "Laden":
        pct = re.search(r"(\d{1,3})\s*(?:%|prozent)", q)
        n = int(pct[1]) if pct and 0 < int(pct[1]) < 100 else None
        if n and not (str(v.get("stop_charging_button_entity") or "").startswith("button.") and v.get("battery_entity")):
            return None, "", f"Beim {name} kann ich nicht bei einem bestimmten Akkustand aufhören."
        return {"type": "car_charge", "vehicle_id": v.get("id"), "pct": n, "label": "Laden", "name": name,
                "said": f"lade ich den {name}" + (f" bis {n} Prozent" if n else "")}, f"{name} laden" + (f" bis {n} %" if n else ""), ""
    said = f"schalte ich im {name} die Klimaanlage ein" if "climate" in key else f"stoppe ich beim {name} das Laden"
    return {"type": "button", "entity_id": str(v[key]), "label": label, "said": said, "climate": "climate" in key}, f"{name}: {label}", ""


def action(ctx: SkillContext, rest: str) -> tuple[list[dict[str, Any]], str, str]:
    """(Aktionen, Kurztext, Ablehnung)."""
    from app.modules.lights import blink
    rules = import_module("app.skills.002_presence_rules")
    if re.search(r"\bnicht\b|\bkein\w*\b", rest, _I):
        return [], "", "Sag mir bitte, was ich tun soll, nicht was ich lassen soll."
    if blink.wanted(rest):
        lamps, problem = blink.find(rest)
        if problem:
            return [], "", problem
        name = blink.names(lamps)
        return [{"type": "blink", "label": "Blinken", "object": name, "entities": [x["entity_id"] for x in lamps], "times": blink.count(rest), "said": f"lasse ich {name} blinken"}], f"{name} blinkt", ""
    if got := _car(ctx, rest):
        return ([got[0]] if got[0] else []), got[1], got[2]
    if _RADIO.search(rest):
        if not _OFF.search(rest):
            return [], "", "Das Radio kann ich in so einem Ablauf nur ausschalten."
        import json
        return [{"type": "radio", "label": "Radio", "object": "das Radio", "act": "aus", "said": "schalte ich das Radio aus",
                 "command": "radio:" + json.dumps({"do": "stop", "station": None, "player": None, "client": None})}], "Radio aus", ""
    if _LIGHT.search(rest) and (_OFF.search(rest) or _ON.search(rest)):
        job, problem = rules._light(ctx, rest)
        if not job:
            return [], "", problem or HELP
        short = re.sub(r"^(?:das|die|den)\s+", "", job["object"])
        if "rozent" in short:
            return [{**job, "said": f"stelle ich {job['object']}"}], f"{short[:1].upper()}{short[1:]}", ""
        return [{**job, "said": f"schalte ich {job['object']} {job['act']}"}], f"{short[:1].upper()}{short[1:]} {job['act']}{'schalten' if job['act'] in ('ein', 'aus') else ''}", ""
    from app.services import robot_speech
    if robot_speech.wants_cleaning(rest):
        jobs, problem = rules._robot_jobs(ctx, rest)
        if problem:
            return [], "", problem
        return [{**j, "said": f"schicke ich {j['name']} los"} for j in jobs], "", ""
    return [], "", HELP


# ── Anlegen ─────────────────────────────────────────────────────────────────

def _clean(text: str) -> str:
    from app.services.time_parse_de import strip_time_expressions
    rest = strip_time_expressions(text)
    rest = re.sub(r"\s*,(?:\s*,)*", ",", rest).strip(" ,.!")
    rest = re.sub(r"^(?:(?:und|dann|bitte|aber|nur)\W+)+|(?:\W+(?:und|aber|nur))+$", "", rest, flags=_I)
    return " ".join(rest.split()).strip(" ,")


def _at(text: str, now: datetime) -> datetime | None:
    from app.services.time_parse_de import parse_when
    w = parse_when(text, now)
    return None if w.unsupported else w.at


def _hour_as_said(rest: str, at: datetime, now: datetime, repeated: bool, car: bool) -> datetime:
    """„Um 7 Uhr“, abends gesagt: Für das Auto und für Wiederholungen ist 7 Uhr früh gemeint, nicht 19 Uhr."""
    plain = _at(rest, now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1))
    if plain is None or plain.hour == at.hour or not (repeated or car and plain.hour >= 6) or re.search(r"\bheute\b", rest, _I):
        return at
    at = at.replace(hour=plain.hour)
    return at if at > now else at + timedelta(days=1)


def _question(event: bool, at: datetime | None, now: datetime) -> str:
    if event:
        return "Nur beim nächsten Mal oder jedes Mal?"
    from app.modules.watches import routine
    day = {0: "heute", 1: "morgen"}.get((at.date() - now.date()).days, "einmal") if at else "heute"
    clock = f" {routine._clock(at)}" if at else ""
    return f"Soll das nur {day}{clock} gelten, werktags oder jeden Tag? Du kannst auch sagen: drei Tage lang oder bis März."


def _premium_cond(conds: list[dict[str, Any]], names: dict[str, str]) -> str:
    """Ohne Zustimmung weiß Erika nicht, wer zu Hause ist."""
    home = [c for c in conds if c["type"] == "home"]
    if not home:
        return ""
    from app.modules.presence import service as P
    from app.services import premium
    if not premium.has(P.FEATURE):
        return premium.refusal(P.FEATURE)
    if any(c["who"] != "*" and not P.consented(c["name"]) for c in home) or not P.people():
        return "Dafür muss ich merken dürfen, wer zu Hause ist. Das schaltet jede Person selbst in der App ein, unter Einstellungen, Für dich."
    return ""


def make(ctx: SkillContext, text: str, answer: Often | None = None) -> str | None:
    """Ablauf anlegen, nachfragen oder ablehnen. None: nicht zuständig."""
    from app.modules.watches import routine, service as ws
    from app.services import equipment, premium
    from app.services.repeating import first
    from app.services.time_parse_de import now_local
    from app.modules.lights import blink
    now, me = now_local(), ctx.person_name
    text = blink.words(text)
    plain = _POLITE.sub("", text, count=1)
    if (_ASKING.search(text) and plain == text) or _ELSE.search(text) or not _ORDER.search(plain):
        return None
    polite = plain != re.sub(r"^\W*(?:erika\W+)?(?:bitte\s+)?", "", text, flags=_I)
    if text.rstrip().endswith("?") and not polite:
        return None
    names = {n.lower(): n for n in ctx.core._person_names()}
    sun_rx = import_module("app.skills.030_light_schedule")._SUN
    sun = None
    if m := sun_rx.search(plain):
        sun, plain = m, _cut(plain, m)
    p = parse(plain.rstrip("?! "), names, me, now.date())
    if p.problem and not p.cond and not p.event and _ORDER.search(p.often.rest):
        return p.problem                          # Auto nicht eingerichtet oder nicht eindeutig
    o = answer or p.often
    rest = p.often.rest
    at = _at(rest, now)
    if not at and (m := _IN.search(rest)) and p.cond:
        at, rest, o.once = now + timedelta(minutes=_number(m["n"]) * (60 if m["u"].lower().startswith("stunde") else 1)), _cut(rest, m), True
    if not o.said and _DAY.search(rest):
        o.once = True
    event = p.event is not None or not at and not sun and bool(p.cond)
    if event and not p.event and any(c["type"] == "home" for c in p.cond):
        return None                               # „Wenn niemand zu Hause ist, …“ gehört ``002_presence_rules``
    if (at or sun) and (_VAGUE.search(rest) or _UNKNOWN.search(rest)):
        # Sonst würde ein anderer Skill zur Uhrzeit schalten und die Bedingung verschweigen
        if _LIGHT.search(rest) or _RADIO.search(rest) or _car(ctx, re.sub(r"\bwenn\b.*$", "", rest, flags=_I) + " " + rest):
            m = _VAGUE.search(rest)
            return f"Ab wie viel Grad soll das gelten? Sag zum Beispiel: wenn es {'unter 3' if not m or m['w'].lower() in ('kalt', 'kühl', 'eisig') else 'über 25'} Grad ist." if m else NOT_KNOWN
        return None
    if re.search(r"\b(?:wenn|falls|sobald|sofern|nachdem|solange|bevor)\b|(?:^|,)\W*und\b[^,]*\b(?:ist|sind|hat|haben|wird|werden|kommt|kommen|geht|gehen|steht|läuft|fertig|bin)\b", rest, _I):
        return None                               # eine zweite Bedingung, die andere Skills kennen: nie nur die halbe anlegen
    if (p.cond or p.event or o.rule) and sun and at:
        return "Bitte sag mir das in zwei Sätzen, für jede Uhrzeit einen."
    if (p.cond or p.event or o.rule) and len(re.findall(r"\bum\s+(?:\d|halb|viertel|sieben|acht|neun|zehn|elf|zwölf|eins|zwei|drei|vier|fünf|sechs)", rest, _I)) > 1:
        return "Bitte sag mir das in zwei Sätzen, für jede Uhrzeit einen." if p.cond or p.event else None
    command = _clean(rest)
    if not _ORDER.search(command):
        return None

    # Zuständig? Alles ohne Bedingung und Wiederholung läuft wie bisher
    car = _car(ctx, command)
    repeated = bool(o.rule or o.always or o.until)
    if at:
        at = _hour_as_said(rest, at, now, repeated and answer is None, bool(car) or not _LIGHT.search(rest) and not _RADIO.search(rest))
    if not p.cond and not p.event:
        climate = bool(car and car[0] and car[0].get("climate"))
        from app.services import robot_speech
        robot = not car and not _LIGHT.search(command) and not _RADIO.search(command) and robot_speech.wants_cleaning(command)
        if not (at and blink.wanted(command) or sun and repeated or repeated and (car or robot) or at and climate and not o.once):
            return None
        if repeated and not at and not sun and not car and not robot:
            return None
    if not (equipment.config().get("watches") or {}).get("enabled", True):
        return "Aufträge sind im Admin ausgeschaltet, deshalb kann ich mir das nicht merken."
    if p.problem:
        return p.problem
    if problem := _premium_cond(p.cond, names):
        return problem
    jobs, label, problem = action(ctx, command)
    if problem:
        if problem.endswith("?") and not car and answer is None:     # welcher Flur, welcher Roboter
            _pending[(me or "").lower()] = (text, time.monotonic(), "where", False)
        return problem
    if p.event:
        if not _bell():
            return "Dafür brauche ich eine Türklingel mit Kamera, deren Meldungen im Admin unter Kameras eingeschaltet sind. Die habe ich hier nicht."
    key = (me or "").lower()
    # Auto: eine Uhrzeit gehört dazu, sonst liefe die Klimaanlage, sobald es nachts kalt wird
    robot = jobs[0]["type"] == "robot_clean"
    day = not at and not sun and not p.event and (bool(o.rule) and not p.cond or bool(_DAY.search(rest)))
    level = any(c["type"] == "car" for c in p.cond)
    if not at and not sun and (jobs[0]["type"] in ("button", "car_charge") and not p.event and not level or day):
        _pending[key] = (text, time.monotonic(), "time", False)
        return "Um wie viel Uhr soll ich das machen?"
    plus = premium.has("routines")
    if not o.said:
        if plus and not robot:                    # Roboter fahren ohne „jedes Mal“ nur einmal, das war so gewünscht
            _pending[key] = (text, time.monotonic(), "often", False)
            return f"{_question(event, at, now)}"
        o.once = True
    if not o.once and not plus:
        return premium.refusal("routines")
    if sun and o.rule and (o.rule[0] not in "dw" or o.rule[1] != "1"):
        return "Nach der Sonne geht es jeden Tag oder an festen Wochentagen."

    params: dict[str, Any] = {"cond": p.cond}
    rule = None if o.once else o.rule or (None if event else "d1")
    if at and not event:
        start = at
        if rule:
            rule, start = first(rule, at.hour, at.minute, now)
            params["trigger"] = {"type": "time", "rule": rule, "next": start.isoformat()}
        else:
            params["trigger"] = {"type": "time", "next": at.isoformat()}
    elif sun:
        up = "aufgang" in (sun["s"] or "").lower() or (sun["d"] or "").lower() == "hell" or (sun["g"] or "").lower() == "auf"
        if rule and rule.endswith(":"):
            rule = f"{rule}{now.weekday()}"
        start, params["trigger"] = now, {"type": "sun", "up": up, "shift": _shift(sun), **({"rule": rule} if rule else {})}
    else:
        if o.rule and o.rule != "d1":
            return "An bestimmten Tagen geht das nur mit einer Uhrzeit. Sag zum Beispiel: werktags um 7 Uhr."
        start, params["trigger"] = now, p.event or {"type": "cond"}
        params["always"] = not o.once
    if event and not p.event and o.once and re.search(r"\bheute\b", rest, _I):
        params["until"] = now.date().isoformat()
    if o.until:
        # „drei Tage lang“ zählt ab dem ersten Mal
        spoken = _SPAN.search(text if answer is None else answer.__dict__.get("raw", "")) and not _UNTIL.search(text)
        until = start.date() + (o.until - now.date()) - timedelta(days=1) if spoken else o.until
        if until < start.date():
            return f"Bis dahin kommt es gar nicht mehr dazu, denn das erste Mal wäre am {start.day}.{start.month}."
        params["until"] = until.isoformat()
    days = 365.0 if not o.once and not o.until else (date.fromisoformat(params["until"]) - now.date()).days + 1.1 if o.until else 30.0 if event or sun else (at - now).total_seconds() / 86400 + 0.1
    try:
        for job in jobs:
            said = job.pop("said", "")
            job.pop("climate", None)
            ws.create(routine.KIND, {**params, "action": job}, label or job["label"], me, days=days, repeat=not o.once)
    except ValueError as exc:
        return str(exc)
    if event and not p.event and routine.conditions(p.cond, fresh=False)[0]:
        now_true = " Gerade ist das schon so, es gilt also ab dem nächsten Mal."
        for w in ws.active()[-len(jobs):]:
            ws._note(w, None, state={"met": True})
    else:
        now_true = ""
    from app.modules.plus import discover
    discover.note("routines")
    names_said = " und ".join(dict.fromkeys(j["name"] for j in jobs)) if jobs[0]["type"] == "robot_clean" else ""
    doing = f"schicke ich {names_said} los" if names_said else said
    when = routine.said_when(params, now.date())
    only = f", aber nur, wenn {routine._joined(p.cond)}" if p.cond and not event else ""
    return f"Okay, {when} {doing}{only}.{now_true} Du findest das unter Aufträge."


def _bell() -> bool:
    """Nur die Melder der Kameras kommen sofort an; die minütliche Prüfung käme für Licht an der Tür zu spät."""
    from app.modules.cameras import watch
    return any("ring" in c["sensors"].values() for c in (watch._setup() or {}).get("cams") or [])


def _shift(m: re.Match[str]) -> int:
    if not m["n"]:
        return 0
    n = 0.5 if "halbe" in m["n"].lower() else _number(m["n"])
    unit = m["u"].lower()
    minutes = int(n * (15 if unit.startswith("viertel") else 60 if unit.startswith("stunde") else 1))
    return -minutes if m["w"].lower() == "vor" else minutes


# ── Antworten, Pause ────────────────────────────────────────────────────────

def _answered(ctx: SkillContext, text: str, asked: str, what: str, again: bool) -> str | None:
    from app.services.time_parse_de import now_local
    key = (ctx.person_name or "").lower()
    if _CANCEL.match(text):
        return "In Ordnung, dann lege ich nichts an."
    if len(text) > 80 or text.rstrip().endswith("?"):
        return None
    now = now_local()
    if what == "where":
        if _ORDER.search(text) or _ASKING.search(text):
            return None
        from app.services import equipment
        said = re.sub(r"^\W*(?:(?:der|die|das|den|im|ganz|bitte|nur)\s+)+", "", text.strip(" .!"), flags=_I)
        named = any(said.lower() in str(r["name"]).lower() for r in equipment.robots(equipment.config())) if len(said) > 2 else False
        said, asked = f" {'mit ' if named else ''}{said}", asked.rstrip(" .!?")
        tail = re.search(r",?\s+(?:aber\s+)?(?:nur\s+)?(?:wenn|falls|sofern)\b", asked, _I)
        cut = tail.start() if tail and _ORDER.search(asked[:tail.start()]) else len(asked)      # vor die Bedingung, nicht hinein
        return make(ctx, asked[:cut] + said + asked[cut:])
    if what == "time":
        o = often(text, now.date())
        text, extra = o.rest or text, text
        at = _at(text if re.search(r"\buhr\b|\bum\b", text, _I) else f"um {text.strip(' .!')} Uhr", now)
        if at is None:
            return None
        at = _hour_as_said(text, at, now, True, True)
        if o.said:
            o.__dict__["raw"] = extra
        return make(ctx, f"{asked.rstrip(' .!?')} um {at:%H:%M} Uhr", o if o.said else None)
    word = text.strip(" .!").lower()
    o = often({"werktag": "werktags", "wochentags": "werktags", "täglich bitte": "täglich", "wochenende": "am wochenende", "am wochenende": "jedes wochenende"}.get(word, text), now.date())
    o.__dict__["raw"] = text
    if re.search(r"\bnächste[ns]?\s+mal\b|\bdieses\s+(?:eine\s+)?mal\b", text, _I):
        o.once = True
    if o.said and not _ORDER.search(o.rest):
        return make(ctx, asked, o)
    if again or not re.match(r"^\W*(?:ja|okay|ok|genau|gern\w*|klar|weiß\s+nicht|egal)\b", text, _I):
        return None
    _pending[key] = (asked, time.monotonic(), what, True)
    return "Wie oft denn: nur einmal, werktags oder jeden Tag?"


def _find(words_in: str) -> list[dict[str, Any]]:
    from app.modules.watches import routine, service as ws
    rows = [w for w in ws.active() if w["kind"] == routine.KIND and w.get("repeat")]
    words = [w for w in re.findall(r"[\wäöüß]+", words_in.lower()) if w not in _FILLER and len(w) > 2]
    if not words:
        return rows
    return [w for w in rows if any(x in ws._norm(f"{w['text']} {ws.describe(w['kind'], w['params'])}") for x in words)]


def _rest_or_skip(text: str) -> str | None:
    from app.modules.watches import routine
    from app.services.time_parse_de import now_local
    today = now_local().date()
    pause, resume, skip = _PAUSE.match(text), _RESUME.match(text), _NOT_THEN.match(text)
    if not (pause or resume or skip) or len(text) > 120:
        return None
    o = often(text, today)
    if pause and not skip and re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?lass", text, _I) and not o.until and not re.search(r"\b(?:heute|morgen|übermorgen|auftrag|ablauf|ruhen)\b", text, _I):
        return None                               # „Lass das Licht im Flur aus“ meint die Lampe, nicht den Ablauf
    what = re.sub(r"\b(?:heute|morgen|übermorgen|diese\s+woche|bis\s+\S+)\b", " ", (pause["x"] if pause else (resume["a"] or resume["b"]) if resume else f"{skip['x']} {skip['z']} {skip['y']}"), flags=_I)
    hit = _find(what)
    if not hit:
        return None                               # „mach morgen nicht das Licht an“ kann etwas anderes meinen
    if skip and not re.search(r"[\wäöüß]{3,}", re.sub(r"\b(?:bitte|mal|doch)\b", "", what, flags=_I)):
        return None
    if len(hit) > 1:
        return "Welchen Ablauf meinst du: " + "; ".join(w["text"] for w in hit[:5]) + "?"
    w = hit[0]
    if resume:
        routine.pause(w["id"], False)
        return f"Okay, „{w['text']}“ läuft wieder."
    word = (skip["w"] if skip else (re.search(r"\b(?:heute|übermorgen|morgen)\b", text, _I) or [""])[0]).lower()
    until = o.until or {"heute": today, "morgen": today + timedelta(days=1), "übermorgen": today + timedelta(days=2)}.get(word)
    if "woche" in word:
        until = today + timedelta(days=6 - today.weekday())
    routine.pause(w["id"], until is None, until)
    if until is None:
        return f"Okay, „{w['text']}“ ruht, bis du sagst: Setz den Auftrag fort."
    if word in ("heute", "morgen", "übermorgen"):
        return f"Okay, „{w['text']}“ lasse ich {word} aus, danach läuft es weiter."
    return f"Okay, „{w['text']}“ setze ich bis einschließlich {until.day}.{until.month}. aus."


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    key = (ctx.person_name or "").lower()
    asked = _pending.pop(key, None)
    if not text or len(text) > 240:
        return None, None
    if asked and time.monotonic() - asked[1] < WAIT_S and (said := _answered(ctx, text, asked[0], asked[2], asked[3])):
        return said, None
    if said := _rest_or_skip(text):
        return said, None
    return make(ctx, text), None


SKILL = Skill(name="routines", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
