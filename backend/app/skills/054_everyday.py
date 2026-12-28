"""Alltagsfragen, bei denen das Modell riet: Geschäfte am Sonntag, Fernsehprogramm, Kleidung, Abfahrtszeit, Tassen in Gramm, laufende Geräte."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from importlib import import_module

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_NOT = re.compile(r"\b(?:erinner\w*|bescheid|sobald|notier\w*|trag\w*|liste|witz|geschichte)\b", _I)

# ── Geschäfte ───────────────────────────────────────────────────────────────
_SHOP = (r"(?:geschäfte?|läden|laden|supermarkt|supermärkte|discounter|baumarkt|drogerie|rewe|edeka|aldi|lidl|penny|netto|kaufland|famila|rossmann|dm|obi|hornbach|bauhaus|toom|ikea|bäcker\w*|metzger\w*|mediamarkt|media\s+markt|saturn)")
_OPEN = re.compile(rf"\b{_SHOP}\b.*\b(?:auf|offen|geöffnet|zu|geschlossen)\b|\b(?:auf|offen|geöffnet|geschlossen)\b.*\b{_SHOP}\b|\bkann\s+(?:ich|man)\b.*\b(?:einkaufen|einkaufen\s+gehen)\b", _I)


def holiday(day: date) -> str | None:
    """Feiertage, die in ganz Deutschland gelten."""
    easter = import_module("app.skills.056_countdown").easter(day.year)
    fixed = {(1, 1): "Neujahr", (1, 5): "der 1. Mai", (3, 10): "der Tag der Deutschen Einheit", (25, 12): "der erste Weihnachtstag", (26, 12): "der zweite Weihnachtstag"}
    moving = {-2: "Karfreitag", 1: "Ostermontag", 39: "Christi Himmelfahrt", 50: "Pfingstmontag"}
    return fixed.get((day.day, day.month)) or moving.get((day - easter).days)


def _day(text: str, today: date) -> tuple[date, str]:
    from app.services.period import DAYS
    if re.search(r"\b(?:neujahr|silvester|heiligabend|weihnacht\w*|oster\w*)\b", text, _I) and (hit := import_module("app.skills.056_countdown").find_day(text, today)):
        return hit[1] + timedelta(days=1 if hit[0] in ("Ostern", "Weihnachten") else 0), f"{'An ' if hit[0] != 'Neujahr' else 'An '}{hit[0]}"
    if re.search(r"\bübermorgen\b", text, _I):
        return today + timedelta(days=2), "Übermorgen"
    if re.search(r"\bmorgen\b(?!s)", text, _I) and not re.search(r"\bheute\s+morgen\b", text, _I):
        return today + timedelta(days=1), "Morgen"
    for i, name in enumerate(DAYS):
        if re.search(rf"\b{name}\b", text, _I):
            return today + timedelta(days=(i - today.weekday()) % 7), f"Am {name}"
    return today, "Heute"


def shops(text: str, today: date, before: str = "") -> str | None:
    if not _OPEN.search(text) or re.match(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:mach\w*|schließ\w*|öffne\w*|hör\w*|ich|wir)\b", text, _I):
        return None
    day, word = _day(text, today)
    if word == "Heute" and not re.search(r"\b(?:heute|jetzt|noch|gerade)\b", text, _I) and before:
        day, word = _day(before, today)                    # „Ist morgen Feiertag?“ — „Haben die Geschäfte offen?“
    why = holiday(day) or ("Sonntag" if day.weekday() == 6 else None)
    if why and re.search(r"\bbäcker", text, _I):
        return f"{'Sonntags haben viele Bäcker nur vormittags' if why == 'Sonntag' else 'An Feiertagen haben die meisten Bäcker zu, manche öffnen kurz am Vormittag'}{' auf' if why == 'Sonntag' else ''}. Sicher weiß ich es nur, wenn du mir den Namen sagst, dann sehe ich nach."
    if why and word.startswith("An "):
        return f"{word} haben die Geschäfte in der Regel zu, das ist ein Feiertag. Offen sind meist nur Tankstellen und Bahnhofsläden."
    if why:
        return f"{word} ist {why}, da haben die Geschäfte in der Regel zu. Offen sind meist nur Tankstellen, Bahnhofsläden und manche Bäcker."
    if (day.day, day.month) in ((24, 12), (31, 12)):
        return f"{word} ist {'Heiligabend' if day.month == 12 and day.day == 24 else 'Silvester'}, da schließen die meisten Geschäfte schon mittags, spätestens am frühen Nachmittag."
    if re.search(rf"\b(?:geschäfte|läden|supermärkte)\b", text, _I):
        return f"{word} ist kein Sonntag und kein bundesweiter Feiertag, die Geschäfte haben also normal geöffnet. Die genauen Zeiten hängen vom Laden ab."
    return None                                            # einzelner Laden an einem Werktag: Websuche


_HOLIDAY = re.compile(r"^\W*(?:erika\W+)?(?:ist|haben\s+wir)\s+(?:denn\s+|eigentlich\s+)*(?P<d>heute|morgen|übermorgen|(?:am\s+)?(?:nächsten\s+|kommenden\s+)?(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag))\s+(?:ein\s+|einen\s+)?feiertag\W*$", _I)


def feast(text: str, today: date) -> str | None:
    if not _HOLIDAY.match(text):
        return None
    day, word = _day(text, today)
    if why := holiday(day):
        return f"Ja, {word[:1].lower() + word[1:]} ist {why}."
    after = next((today + timedelta(days=i) for i in range(1, 370) if holiday(today + timedelta(days=i))), None)
    more = f" Der nächste bundesweite Feiertag ist {holiday(after)} am {after.day}.{after.month}." if after else ""
    return f"Nein, {word[:1].lower() + word[1:]} ist kein bundesweiter Feiertag.{more}"


# ── Fernsehen ───────────────────────────────────────────────────────────────
_TV = re.compile(r"\b(?:was|welcher\s+film|gibt\s+es|gibt's|läuft|kommt)\b.*\b(?:im\s+(?:fernseh\w*|tv)|(?:im|auf\s+dem|auf|in\s+der)\s+(?:ersten|ard|zdf|rtl\s?2?|sat\s?\.?1|pro\s?(?:7|sieben)|vox|kabel\s+eins|arte|3sat|dritten|ndr\s+fernsehen|super\s?rtl|kika))\b"
                 r"|\bfernsehprogramm\b|\btatort\b.*\bheute\b|\bwas\s+(?:läuft|kommt)\s+(?:heute\s+|heut\s+)?(?:um\s+)?(?:20[:.]15|viertel\s+nach\s+acht)\b", _I)
_TV_NOT = re.compile(r"\b(?:radio|mach|schalt\w*|fußball|bundesliga|spiel|spielt|gestern|empfiehl\w*|serie|netflix|mediathek)\b", _I)

# ── Kleidung ────────────────────────────────────────────────────────────────
_WEAR = re.compile(r"\bwas\s+(?:soll|sollte|kann|muss|ziehe?|zieht)\s+(?:ich|man|wir)\b.*\b(?:anziehen|an)\W*$|\bwie\s+(?:soll|muss)\s+ich\s+mich\s+(?:heute\s+|morgen\s+)?anziehen\b", _I)
_WEAR_NOT = re.compile(r"\b(?:hochzeit|party|feier|beerdigung|vorstellungsgespräch|bewerbung|date|theater|oper|taufe|büro|sport|joggen)\b", _I)


def wear(text: str, now: datetime) -> str | None:
    ahead = 1 if re.search(r"\bmorgen\b", text, _I) and not re.search(r"\bheute\s+morgen\b", text, _I) or now.hour >= 20 else 0
    hours = import_module("app.skills.062_dry_hours").fetch(now + timedelta(days=ahead), now)
    if len(hours) < 2:
        return None
    low, high, rain = min(h[1] for h in hours), max(h[1] for h in hours), sum(h[3] for h in hours)
    what = "eine dicke Winterjacke, Mütze und Handschuhe" if high < 4 else "eine warme Jacke und einen Pullover" if high < 11 else "eine Übergangsjacke" if high < 17 else "einen dünnen Pullover oder eine leichte Jacke" if high < 22 else "etwas Leichtes und Luftiges"
    wet = " Nimm etwas Regenfestes, es soll nass werden." if rain >= 1 else " Ein Schirm kann nicht schaden." if rain >= 0.2 else ""
    grad = lambda x: f"{'minus ' if round(x) < 0 else ''}{abs(round(x))}"  # noqa: E731
    return f"{'Morgen' if ahead else 'Heute'} sind es {grad(low)} bis {grad(high)} Grad, ich würde {what} nehmen.{wet}" if round(low) != round(high) else f"{'Morgen' if ahead else 'Heute'} sind es etwa {grad(high)} Grad, ich würde {what} nehmen.{wet}"


# ── Wann losfahren? ─────────────────────────────────────────────────────────
_LEAVE = re.compile(r"\bwann\s+(?:muss|müssen|sollte\w*|soll\w*)\s+(?:ich|wir)\b.*\blos\w*\b", _I)


def leave(text: str) -> str | None:
    if not _LEAVE.search(text) or re.search(r"\b(?:bus|bahn|zug|flug\w*|rad|fahrrad|fuß|termin)\b", text, _I):
        return None
    from app.search.providers.weather import _get_device_location
    from app.services import drive_time, time_parse_de as T
    trip = drive_time.trip(text, _get_device_location())
    when = T.parse_when(text)
    if not trip or when.at is None or when.unsupported or not when.has_time:
        return None
    start = when.at - timedelta(minutes=trip[2] + 10)
    start -= timedelta(minutes=start.minute % 5)
    if start <= T.now_local():
        return f"Nach {trip[0]} brauchst du mit dem Auto geschätzt {drive_time._span(trip[2])}. Bis {when.at:%H:%M} Uhr wird das knapp, fahr am besten sofort los."
    return f"Nach {trip[0]} brauchst du mit dem Auto geschätzt {drive_time._span(trip[2])}. Mit etwas Puffer solltest du gegen {start:%H:%M} Uhr losfahren. Staus kenne ich nicht."


# ── Tassen in Gramm ─────────────────────────────────────────────────────────
_CUP_G = {"mehl": 150, "zucker": 220, "puderzucker": 130, "milch": 250, "wasser": 250, "reis": 200, "haferflocken": 100, "öl": 230, "butter": 240, "grieß": 180, "kakao": 120, "sahne": 250, "honig": 350, "nüsse": 130, "mandeln": 130}
_CUP = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:wie\s*viel\w*\s+(?:gramm\s+)?(?:sind|ist|wiegt|wiegen|hat|haben)\s+|was\s+wiegt\s+)?(?P<n>eine[r]?|einer|zwei|drei|vier|fünf|\d+|eine\s+halbe|halbe)\s+tassen?\s+(?P<x>[\wäöüß]+)(?P<g>\s+in\s+gramm)?\W*$", _I)


def cups(text: str, before: str) -> str | None:
    m = _CUP.match(text)
    if not m or m["x"].lower() not in _CUP_G or not re.search(r"gramm|wieg", f"{text} {before}", _I):
        return None
    word = m["n"].lower()
    n = 0.5 if "halbe" in word else float(word) if word.isdigit() else {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5}.get(word, 1)
    grams, name = round(_CUP_G[m["x"].lower()] * n), m["x"][:1].upper() + m["x"][1:]
    label = "Eine halbe Tasse" if n == 0.5 else "Eine Tasse" if n == 1 else f"{word.capitalize()} Tassen"
    return f"{label} {name} {'wiegt' if n <= 1 else 'wiegen'} etwa {grams} Gramm, gerechnet mit 250 Millilitern je Tasse."


# ── Was Erika nicht messen kann ─────────────────────────────────────────────
_NIGHT_USE = re.compile(r"^(?=.*\b(?:strom\w*|kwh|kilowattstunden|energie)\b)(?=.*(?:verbrauch\w*|brauch\w*))(?=.*\b(?:nachts|in\s+der\s+nacht|über\s+nacht|tagsüber)\b).*$", _I)
_LOCKED = re.compile(r"^\W*(?:erika\W+)?(?:ist|sind)\b.*\b(?:auto|wagen|autos)\b.*\babgeschlossen\b", _I)
_NIGHT_NOT = re.compile(r"\b(?:reicht|speicher|akku|waschmaschine|laden|günstig\w*|solar\w*|lohnt)\b", _I)


def unknown(text: str) -> str | None:
    if _NIGHT_USE.search(text) and not _NIGHT_NOT.search(text):          # das Modell nannte den Tageswert als Nachtverbrauch
        try:
            from app.modules.plus import power_check
            if said := power_check.handle("Wie hoch ist die Grundlast nachts?"):
                return said[0]
        except Exception:  # noqa: BLE001
            pass
        return "Nach Tageszeit kann ich den Verbrauch nicht aufteilen, ich zähle nur ganze Tage. Frag mich zum Beispiel, wie viel Strom ihr gestern verbraucht habt."
    if _LOCKED.search(text):
        return "Ob das Auto abgeschlossen ist, wird mir nicht gemeldet. Das zeigt dir die App des Herstellers."
    return None


# ── Läuft die Waschmaschine noch? ───────────────────────────────────────────
_MACHINE = re.compile(r"\b(?P<m>waschmaschine|trockner|wäschetrockner|geschirrspüler|spülmaschine)\b", _I)
_RUNS = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:läuft|ist|wäscht|wann\s+(?:ist|wird)|wie\s+lange\s+(?:läuft|braucht|dauert))\b.*\b(?:noch|fertig|an|durch|aus)?\W*$", _I)
_RUNS_NOT = re.compile(r"\b(?:laut|kaputt|defekt|voll|leer|undicht|warum|teuer|gut|alt|neu|sonne|solar\w*|strom|lohnt|soll|beste\w*|programm)\b", _I)


def _watts(device: str) -> float | None:
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    dev = next((x for x in (equipment.config().get("appliances") or {}).get("devices") or [] if x.get("id") == device), {})
    if not dev.get("power_entity"):
        return None
    state = HomeAssistantService().get_state(str(dev["power_entity"])) or {}
    try:
        return float(state.get("state")) * (1000 if str((state.get("attributes") or {}).get("unit_of_measurement") or "").lower() == "kw" else 1)
    except (TypeError, ValueError):
        return None


def machine(text: str) -> str | None:
    m = _MACHINE.search(text)
    if not m or not _RUNS.match(text) or _RUNS_NOT.search(text) or len(text.split()) > 9:
        return None
    from app.modules.appliances import service
    from app.services import equipment
    said = m["m"][:1].upper() + m["m"][1:]
    word = {"trockner": "Trockner", "wäschetrockner": "Trockner", "geschirrspüler": "Geschirrspüler", "spülmaschine": "Spülmaschine"}.get(m["m"].lower(), "Waschmaschine")
    alike = ("spül", "geschirr") if word in ("Geschirrspüler", "Spülmaschine") else (word.lower()[:7],)
    hits = [d for d in service.live_status(equipment.config()) if any(a in str(d["name"]).lower() for a in alike)]
    der = "Der" if word in ("Trockner", "Geschirrspüler") else "Die"
    if not hits:
        return f"Das sehe ich nicht, {der.lower()} {said} ist bei mir nicht eingerichtet. Mit einer messenden Steckdose könnte ich Bescheid sagen, wenn {'sie' if der == 'Die' else 'er'} fertig ist."
    d = hits[0]
    watts = _watts(d["id"]) if str(d["phase"]) not in ("running", "ending") else None
    if watts is not None and watts >= 50:         # gerade erst angelaufen, die Erkennung wartet noch ab
        it = "sie" if der == "Die" else "er"
        if re.search(r"\b(?:wie\s+lange|wann)\b", text, _I):
            return f"{der} {said} läuft noch. Wie lange {it} braucht, sehe ich nicht, gerade zieht {it} {round(watts)} Watt."
        return f"Ja, {der.lower()} {said} läuft, {it} zieht gerade {round(watts)} Watt."
    if str(d["phase"]) not in ("running", "ending"):
        return f"{der} {said} läuft gerade nicht."
    return f"{der} {said} läuft noch. Wie lange sie braucht, sehe ich nicht, ich melde mich, wenn sie fertig ist." if der == "Die" else f"{der} {said} läuft noch. Wie lange er braucht, sehe ich nicht, ich melde mich, wenn er fertig ist."


# ── Etwas ist alle ──────────────────────────────────────────────────────────
_GONE = re.compile(r"^\W*(?:erika\W+)?(?:oh\s+|ach\s+)?(?:wir\s+haben|ich\s+hab\w*|es\s+ist)\s+(?:gar\s+)?kein\w*\s+(?P<x>[\wäöüß-]{3,30})\s+mehr(?:\s+da)?\W*$|^\W*(?:erika\W+)?(?:oh\s+|ach\s+)?(?:das|die|der|unser\w*)?\s*(?P<y>[\wäöüß-]{3,30})\s+(?:ist|sind)\s+(?:fast\s+)?(?:alle|aufgebraucht|ausgegangen)\W*$", _I)
_NO_ITEM = re.compile(r"^(?:lust|zeit|geld|kraft|hunger|durst|ahnung|idee\w*|strom|netz|internet|empfang|wlan|fragen?|kinder|platz|nerven|geduld|schmerzen|termine?|urlaub|akku|batterie|das|es|die|wir|wasser|sie|heizung|licht|energie|bock|interesse|freunde)$", _I)


def _asked_before(ctx: SkillContext) -> str:
    from app.services import followup
    said = followup._earlier(ctx.person_name)[0]
    return said[0] if said else ""


_USES = re.compile(r"^\W*(?:erika\W+)?(?:wie\s*viel|was)\b(?=.*\b(?:strom|kilowattstunden|kwh|kostet|verbraucht|braucht)\b).*\b(?P<m>waschmaschine|(?:wäsche)?trockner|geschirrspüler|spülmaschine|kühlschrank|gefrierschrank|gefriertruhe|fernseher|backofen|herd|computer)\b", _I)


_EGG = re.compile(r"\bwie\s+lange\b.*\b(?:ei|eier|frühstücksei\w*)\b.*\b(?:koch\w*|gekocht)\b|\bwie\s+lange\b.*\bkoch\w*\b.*\b(?:ei|eier)\b", _I)
_VOLUME = re.compile(r"\bwie\s*viele?\s+(?:ml|milliliter)\b.*\b(?P<x>tasse|esslöffel|teelöffel)\b", _I)


def measure(text: str) -> str | None:
    if _EGG.search(text) and not re.search(r"\btimer\b", text, _I):
        return "Weich nach etwa 5 Minuten, wachsweich nach 7, hart nach 10. Das gilt für mittelgroße Eier in kochendem Wasser. Soll ich mitzählen, sag zum Beispiel: Timer 7 Minuten für die Eier."
    if m := _VOLUME.search(text):
        return {"tasse": "Als Maß in Rezepten meist 250 Milliliter. Eine Kaffeetasse fasst eher 150.", "esslöffel": "Ein Esslöffel fasst etwa 15 Milliliter.", "teelöffel": "Ein Teelöffel fasst etwa 5 Milliliter."}[m["x"].lower()]
    return None


def device_use(text: str) -> str | None:
    """„Wie viel Strom hat der Trockner gestern gebraucht?“ nannte den Verbrauch vom ganzen Haus."""
    if not (m := _USES.search(text)) or not re.search(r"\b(?:gestern|heute|woche|monat|jahr|letzte\w*)\b", text, _I) or re.search(r"\bkaufen|angebot|\bneue\w?\b", text, _I):
        return None
    word = m["m"][:1].upper() + m["m"][1:].lower()
    return f"{'Der' if re.search('(?:er|schrank|ofen|herd)$', word) else 'Die'} {word} wird bei mir nicht einzeln gemessen. Ich kenne nur den Verbrauch vom ganzen Haus."


def _handle(ctx: SkillContext):
    plain = " ".join((ctx.message or "").split())
    if said := device_use(plain) or measure(plain):
        return said, None
    text = " ".join((ctx.message or "").split())
    if not text or len(text) > 140 or _NOT.search(text):
        return None, None
    try:
        from app.services.time_parse_de import now_local
        now = now_local()
        before = _asked_before(ctx)
        if (m := _GONE.match(text)) and not _NO_ITEM.match(item := m["x"] or m["y"]):
            from app.services.sync_service import create_item, list_items
            item = item[:1].upper() + item[1:]
            if any(str(i.get("text") or "").strip().casefold() == item.casefold() and not i.get("checked") for i in list_items() or []):
                return f"{item} steht schon auf der Einkaufsliste.", None
            create_item(item)
            ctx.core._set_shopping_display_intent()
            return f"Auf die Einkaufsliste gesetzt: {item}.", None
        if _TV.search(text) and not _TV_NOT.search(text):
            return "Das Fernsehprogramm kann ich leider nicht zuverlässig nachsehen, und raten möchte ich nicht. Am schnellsten hilft der Videotext oder die Programmseite des Senders.", None
        if said := feast(text, now.date()) or shops(text, now.date(), before):
            return said, None
        if _WEAR.search(text) and not _WEAR_NOT.search(text):
            return wear(text, now), None
        return unknown(text) or leave(text) or cups(text, before) or machine(text), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="everyday", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="everyday", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
