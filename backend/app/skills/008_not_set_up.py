"""Fragen und Befehle zu Dingen, die es in diesem Haushalt nicht gibt.

Ohne Müllkalender erfand das Modell eine „verschobene Abfuhr“, ohne Solaranlage schätzte es den Ertrag nach dem
Wetter, und beim Speicher dachte es an Dateien. Ist alles eingerichtet, hält sich dieser Skill heraus."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
# Wissen, Kaufen, Merken und Bedingungen meinen nicht das eigene Gerät
_ELSE = re.compile(r"\b(?:kaufen|kaufe|anschaffen|kostet\s+(?:ein|eine|einen)|lohnt\s+sich\s+(?:ein|eine)|funktionier\w*|erklär\w*|was\s+(?:ist|sind|bedeutet)\s+(?:ein|eine)|erinner\w*|merk\w*|notier\w*|"
                   r"liste|termin\w*|kalender|bescheid|wenn|sobald|falls|witz|geschichte|film|buch|früher|nicht)\b", _I)
_BATTERY = re.compile(r"\bhaus(?:akku|batterie|speicher)\w*|\b(?:akku|batterie|speicher)\s+(?:vom|des|im)\s+haus\w*|\b(?:strom|batterie|solar|pv-?)speicher\w*"
                      r"|\b(?:reicht|hält)\b.{0,20}\b(?:der|unser)\s+(?:speicher|akku)\b.*\b(?:nacht|abend|morgen|früh)\b", _I)
_SOLAR = re.compile(r"\bstrom\b.*\b(?:produzier\w*|erzeug\w*)\b|\b(?:solar\w*|pv(?:-?anlage)?|photovoltaik\w*|sonnenstrom)\b|\bmit\s+der\s+sonne\b.*\b(?:verdien\w*|geld|gemacht)\b|\b(?:geld|verdien\w*)\b.*\bmit\s+der\s+sonne\b", _I)
_FEED = re.compile(r"\bspeis\w*\b.*\b(?:anlage|strom|netz|wir)\b.*\bein\W*$|\b(?:eingespeist|einspeis\w*|speisen\s+wir)\b", _I)
_MONEY = re.compile(r"\b(?:geld|verdien\w*)\b.*\b(?:sonne|solar\w*|pv\w*|einspeis\w*)\b|\b(?:sonne|solar\w*|pv\w*)\b.*\b(?:geld|verdien\w*)\b", _I)
_USE = re.compile(r"\bstrom\w*\b.*\bverbrauch\w*|\bverbrauch\w*\b.*\bstrom\b|\b(?:stromverbrauch|hausverbrauch)\b", _I)
_SAVED = re.compile(r"\b(?:strom|geld|solar\w*|co2|co₂)\b.*\b(?:ein)?gespart\b", _I)
_BILL = re.compile(r"\b(?:was|wie\s*viel)\s+(?:kostet|zahlen|kosten|hat)\b.*\bstrom\b.*\bmonat\b", _I)
_USE_NOT = re.compile(r"\b(?:am\s+meisten|ein|eine|einen|kühlschrank|waschmaschine|trockner|fernseher|herd|computer|auto)\b", _I)
_WORTH = re.compile(r"\b(?:waschmaschine|trockner|spülmaschine|geschirrspüler|zu\s+waschen|auto\b.*\blad\w*|lad\w*\b.*\bauto)\b", _I)
_LIGHT = re.compile(r"^\W*(?:bitte\s+)?alles\s+aus\b|^\W*(?:bitte\s+)?dimm\w*\b|\b(?:mach|schalt|dimm|dreh|knips|stell)\w*\b.*\b(?:licht\w*|lampe\w*)\b|\b(?:licht\w*|lampen?)\b.*\b(?:an|aus|ein|heller|dunkler|\d+\s*(?:%|prozent))\W*$|^\W*mach\w*\s+(?:bitte\s+)?alles\s+aus\b", _I)
_CLEAN = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:(?:schick|lass|starte?)\b.*\b(?:\w*roboter|\w*sauger)\b|(?:staub)?(?:saug|wisch)e?\b|mach\w*\b.*\bsauber\W*$|hör\w*\s+auf\s+(?:zu|mit)\b.*\b(?:saugen|wischen)\b)|\bwie\s+lange\s+(?:saugt|wischt)\s+(?:er|der|die|sie)\b|\bstaubbehälter\b.*\bvoll\b|\b(?:muss|müssen|soll)\b.*\b(?:gesaugt|gewischt)\s+werden\b"
                    r"|\b(?:saug|wisch)?roboter\w*\b.*\b(?:station|gewartet|wartung|fertig|akku|status|zuständig|unterwegs|piept|blinkt|hängt|wischen|saugen|laut)\b", _I)
_CAR = re.compile(r"\b(?:das|mein|unser|dem|den|vom|im)\s+(?:auto|wagen|e-auto)\b", _I)
_CAR_ASK = re.compile(r"\b(?:wo\s+(?:steht|ist)|wie\s+(?:voll|weit|viel\s+(?:prozent|akku|reichweite))|akku|reichweite|abgeschlossen|heiz\w*|vorheiz\w*|klima\w*|lädt|lade|geladen|fertig\s+geladen|angeschlossen|angesteckt|eingesteckt|tank\w*|voll|kilometer|runter)\b", _I)
_CHARGE = re.compile(r"\b(?:lad\w*|lädt|geladen|angesteckt|eingesteckt|ladekabel)\b", _I)
_WHY_LIGHT = re.compile(r"^\W*(?:erika\W+)?(?:warum|wieso)\b.*\b(?:licht\w*|lampe\w*)\b", _I)
_LIGHT_ASK = re.compile(r"^\W*(?:erika\W+)?(?:ist|brennt|welche\w*)\b.*\b(?:licht\w*|lampe\w*)\b.*\b(?:an|aus|brennt|brennen|oben|unten|noch)\W*$", _I)
_ROOF = re.compile(r"\bstrom\b.*\bvom\s+dach\b", _I)
_WHY_MOW = re.compile(r"^\W*(?:erika\W+)?(?:warum|wieso)\s+mäht\b", _I)
_REFUEL = re.compile(r"\bmuss\s+(?:ich|wir)\s+(?:\w+\s+)?(?:tanken|laden)\W*$|^\W*(?:erika\W+)?(?:bitte\s+)?(?:stopp\w*|beende\w*|starte?|unterbrich)\s+(?:das|den)\s+(?:laden|ladevorgang)\W*$|\bohne\s+(?:zu\s+)?(?:laden|tanken)\b.*\bnach\s+\w+", _I)
_MOW = re.compile(r"\bmäh\w*|\brasenmäher\b", _I)
_TODO = re.compile(r"\bwer\s+(?:muss|macht|ist)\b.*\b(?:heute|morgen|dran|machen)\b.*\b(?:machen|tun|dran|aufgaben?)\b|\balle\s+(?:hausaufgaben|aufgaben)\s+erledigt\b|\bwelche\s+(?:hausaufgaben|aufgaben)\b.*\b(?:offen|heute|noch)\b", _I)
_WASTE = re.compile(r"\b(?:\w*müll\w*|\w*tonne|abfuhr|gelbe[rn]?\s+sack|altpapier|sperrmüll)\b.*\b(?:abgeholt|abholung|geleert|abfuhr|raus|dran|rausstellen)\b|\b(?:welche[rs]?|wann)\b.*\b(?:\w*müll\w*|\w*tonne|gelbe[rn]?\s+sack)\b|\bmüllabfuhr\b|\bwas\b.*\b(?:nächste|diese)\s+woche\b.*\b\w*müll\b", _I)
_FUEL = re.compile(r"\b(?:diesel|benzin|sprit|kraftstoff|super|e10)\b.*\b(?:preis\w*|kostet|teuer|billig|tanken|günstig\w*)\b|\b(?:preis\w*|kostet|teuer|tanken|günstig\w*)\b.*\b(?:diesel|benzin|sprit|kraftstoff|e10)\b|\b(?:diesel|benzin|sprit)-?preis\w*|\b(?:billig|günstig)\w*\b.*\btank\w*|\btank\w*\b.*\b(?:billig|günstig)\w*|\b(?:was|wie\s*viel)\s+kostet\s+(?:gerade\s+|der\s+|das\s+)*super\b", _I)
_PRINT = re.compile(r"\b(?:3d-?\s?)?(?:druck|drucker)\b.*\b(?:fertig|weit|status|dauert|läuft)\b|\b(?:wie\s+(?:weit|lange)|ist)\b.*\b3d-?\s?druck\w*", _I)
_NEWS = re.compile(r"^\W*(?:erika\W+)?was\s+gibt\s+es\s+neues(?:\s+(?:in\s+der\s+welt|heute))?\W*$|\b(?:lies|lese|zeig|gib|sag)\w*\b.*\bnachrichten\b(?!.*\bvon\b)", _I)
_POINTS = re.compile(r"\bwie\s*viele?\s+punkte\s+(?:hab\w*|sammel\w*|fehlen)\s+(?:ich|wir|mir)\b|\bwer\s+hat\b.*\b(?:meisten|mehr)\s+punkte\b", _I)
_CAMERA = re.compile(r"\b(?:zeig|öffne)\w*\b.*\b(?:kamera\w*)\b", _I)


def _home_assistant() -> str:
    from app.services import equipment
    state = equipment.home_assistant()
    if state == "weg":
        return "Home Assistant antwortet gerade nicht, deshalb erreiche ich die Geräte im Moment nicht."
    return "Home Assistant ist noch nicht verbunden, deshalb kann ich keine Geräte steuern. Das geht im Admin." if state == "fehlt" else ""


def answer(text: str, names: list[str] | None = None) -> str | None:
    from app.services import equipment as E, premium
    t = " ".join((text or "").split())
    if not t or len(t) > 160 or _ELSE.search(t) and not _WHY_LIGHT.search(t) and not _WHY_MOW.search(t):
        return None
    cfg = E.config()
    if _BATTERY.search(t) and not E.house_battery(cfg):
        return "Zu eurem Speicher bekomme ich keine Daten, er ist bei mir nicht eingerichtet." if E.solar(cfg) and re.search(r"\bunser", t, _I) \
            else "Ein Stromspeicher ist bei mir nicht eingerichtet, dazu kann ich nichts sagen."
    if (_FEED.search(t) or _MONEY.search(t)) and not E.feeds_in(cfg):
        return "Wie viel ihr einspeist, weiß ich nicht, dafür ist kein Stromzähler eingerichtet." if E.solar(cfg) else "Eine Solaranlage ist bei mir nicht eingerichtet."
    if (_SOLAR.search(t) or _ROOF.search(t)) and not E.solar(cfg):
        return "Eine Solaranlage ist bei mir nicht eingerichtet."
    if _SAVED.search(t) and not E.solar(cfg):
        return "Eine Solaranlage ist bei mir nicht eingerichtet, eine Ersparnis kann ich deshalb nicht ausrechnen."
    if _BILL.search(t) and not E.meter(cfg):
        return "Das weiß ich nicht, dafür ist kein Stromzähler eingerichtet."
    if _USE.search(t) and not _USE_NOT.search(t) and not E.meter(cfg) and not (E.solar(cfg) and ((cfg.get("pv") or {}).get("sensors") or {}).get("daily_consumption")):
        return "Euren Stromverbrauch kenne ich nicht, dafür ist kein Stromzähler eingerichtet."
    from importlib import import_module
    if _WORTH.search(t) and not E.solar(cfg) and not (_CAR.search(t) and not E.electric_cars(cfg)):
        power = import_module("app.skills.063_power_advice")
        if power._ASK.search(t):
            return "Das macht keinen Unterschied: Mit einem festen Stromtarif ist die Uhrzeit egal, und eine Solaranlage ist bei mir nicht eingerichtet."
    if _WASTE.search(t) and not premium.has("waste"):
        return premium.refusal("waste")
    if _WASTE.search(t) and not E.waste(cfg):
        return "Einen Abfuhrkalender habe ich nicht, deshalb kenne ich die Termine nicht. Er lässt sich im Admin unter Müll einrichten."
    if _FUEL.search(t) and not E.fuel(cfg):
        return "Eine Tankstelle ist bei mir nicht eingerichtet, deshalb kenne ich die aktuellen Preise nicht."
    if _PRINT.search(t) and not E.printer(cfg):
        return "Ein 3D-Drucker ist bei mir nicht eingerichtet."
    if _POINTS.search(t) and not E.chores(cfg) and not re.search(r"\b(?:liga|verein|tabelle|mannschaft)\b", t, _I):
        return premium.refusal("chores") if not premium.has("chores") else "Hausaufgaben mit Punkten sind bei euch nicht eingeschaltet."
    if _NEWS.search(t) and not E.news(cfg):
        return "Die Nachrichten sind bei mir ausgeschaltet. Einschalten kannst du sie im Admin."
    if _CAMERA.search(t) and not E.cameras(cfg):
        return "Eine Kamera ist bei mir nicht eingerichtet."
    if (_CAR.search(t) and (_CAR_ASK.search(t) or _CHARGE.search(t)) or _REFUEL.search(t)) and not E.vehicles(cfg):
        return "Ein Auto ist bei mir nicht eingerichtet, dazu habe ich keine Daten."
    if (_CAR.search(t) or re.search(r"\bmuss\s+ich\b", t, _I)) and _CHARGE.search(t) and E.vehicles(cfg) and not E.electric_cars(cfg):
        return "Ein E-Auto ist bei mir nicht eingerichtet, zum Laden kann ich nichts sagen."
    if _TODO.search(t) and not E.chores(cfg):
        return premium.refusal("chores") if not premium.has("chores") else "Aufgaben im Haushalt sind bei euch nicht eingeschaltet, einen Plan habe ich deshalb nicht."
    if _MOW.search(t) and not re.search(r"^(?!.*\bzuletzt\b).*\bgemäht\b|\bich\b", t, _I) and not E.robots(cfg, "lawn_mower"):
        return _home_assistant() or "Ein Mähroboter ist bei mir nicht eingerichtet."
    radio = import_module("app.skills.035_radio").parse(t)
    if (radio and radio[0] == "play" or re.search(r"^\W*(?:spiel|mach)\w*\b.*\b(?:radio|\w*musik|n-?joy|ndr\s?\d?|wdr\s?\d?|ffn|antenne)\b", t, _I)) and not E.radio(cfg):
        return "Das Radio ist bei mir ausgeschaltet. Einschalten kannst du es im Admin."
    if (_LIGHT.search(t) and not t.endswith("?") or _LIGHT_ASK.search(t) or _WHY_LIGHT.search(text)) and not E.lights():
        return _home_assistant() or "Es sind keine Lichter eingerichtet, die ich schalten könnte."
    if _CLEAN.search(t) and not E.robots(cfg):
        return _home_assistant() or "Ein Saugroboter ist bei mir nicht eingerichtet."
    return None


def _handle(ctx: SkillContext):
    try:
        return answer(ctx.message), None
    except Exception:  # noqa: BLE001 — im Zweifel den normalen Weg gehen
        return None, None


SKILL = Skill(name="not_set_up", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
