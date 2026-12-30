"""Erika ohne Sprachmodell.

Nicht jeder Haushalt hat eins. Alles, was feste Antworten hat (Licht, Termine, Müll, Wetter, Auto …), geht auch so. Hier steht, was
Erika auf den Rest sagt. Früher sprach ein Platzhalter den Satz nach: „Ruf meine Mutter an“ ergab „Klar.“, ohne dass etwas geschah.
Grundsatz: nie zustimmen, nie eine Aktion andeuten, lieber sagen, was stattdessen geht."""
from __future__ import annotations

import random
import re
import threading
import time
from typing import Any

_I = re.IGNORECASE
_cache = {"until": 0.0, "none": False}
_said: dict[str, list[str]] = {}
_lock = threading.Lock()


def _detect() -> bool:
    from app.brain import home_llm, local_llm, shared_llm
    from app.brain.llm_client import ExternalLLMClient, secondary_client
    ext = ExternalLLMClient()
    url = (ext.api_url or "").lower()
    # Cloud-Adresse ohne Schlüssel ist kein Sprachmodell, eine Adresse im eigenen Netz schon
    if url and (ext.api_key or re.search(r"//(?:localhost|127\.|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.|[\w-]+(?::|/|$))", url)):
        return False
    if secondary_client(require_fallback=True) is not None or home_llm.load().get("enabled"):
        return False
    # ohne Lizenz (oder Freigabe) antwortet der Dienst nicht, dann zählt er auch nicht als Sprachmodell
    if shared_llm.load().get("use") != "aus" and shared_llm._pause["reason"] != "nicht freigegeben":
        return False
    return not (local_llm.mode() != "off" and local_llm.installed_models())


def active() -> bool:
    """True, wenn in diesem Haushalt gar kein Sprachmodell eingerichtet ist (nicht: gerade gestört)."""
    if time.monotonic() >= _cache["until"]:
        try:
            _cache["none"] = _detect()
        except Exception:  # noqa: BLE001 — im Zweifel den normalen Weg gehen
            _cache["none"] = False
        _cache["until"] = time.monotonic() + 10
    return _cache["none"]


def pick(key: str, options: list[str]) -> str:
    """Eine Fassung, die zuletzt nicht dran war."""
    with _lock:
        used = _said.setdefault(key, [])
        left = [o for o in options if o not in used] or [o for o in options if o != (used[-1] if used else "")] or options
        choice = random.choice(left)
        used.append(choice)
        del used[:-max(1, len(options) - 1)]
        if len(_said) > 300:
            _said.clear()
    return choice


_TALK: tuple[tuple[str, str, list[str]], ...] = (
    ("kalt", r"^\W*mir\s+ist\s+(?:es\s+)?(?:(?:so|zu|echt|richtig|ziemlich)\s+)*(?:kalt|frisch)\W*$", ["Dann hol dir schnell eine Decke. Die Heizung kann ich leider nicht aufdrehen.", "Zeit für dicke Socken und einen Tee. An die Heizung komme ich nicht heran."]),
    ("warm", r"^\W*mir\s+ist\s+(?:es\s+)?(?:(?:so|zu|echt|richtig|ziemlich)\s+)*(?:warm|heiß)\W*$", ["Dann trink etwas Kaltes und mach kurz ein Fenster auf."]),
    ("nacht", r"^\W*(?:gute\s+nacht|schlaf\s+(?:gut|schön)|ich\s+(?:gehe?|geh)\s+(?:jetzt\s+)?(?:schlafen|ins\s+bett))\b", ["Gute Nacht, schlaf gut!", "Schlaf schön, bis morgen.", "Gute Nacht! Ich passe hier auf."]),
    ("gruss", r"^\W*(?:erika\W+)?(?:hallo|hi|hey|moin|servus|guten\s+(?:morgen|tag|abend)|grüß\s+(?:dich|gott))\W*(?:erika)?\W*$", ["Hallo! Schön, dass du da bist.", "Hallo {n}!", "Hey {n}, was kann ich tun?", "Moin!"]),
    ("tschuess", r"^\W*(?:tschüss|tschüß|ciao|bis\s+(?:bald|später|morgen|dann|gleich)|auf\s+wiedersehen)\b", ["Bis später!", "Tschüss, mach's gut!", "Bis dann!"]),
    ("weg", r"^\W*(?:ich|wir)\s+(?:gehe?n?|fahre?n?|bin|sind|muss|müssen)\s+(?:jetzt\s+|dann\s+|mal\s+|alle\s+)*(?:los|weg|raus|aus\s+dem\s+haus)\b", ["Bis später, gute Fahrt!", "Alles klar, bis nachher!", "Viel Spaß, bis später!"]),
    ("zurueck", r"^\W*(?:ich|wir)\s+(?:bin|sind)\s+(?:wieder\s+)?(?:da|zurück|zu\s*hause)\b", ["Willkommen zurück!", "Schön, dass du wieder da bist.", "Da bist du ja wieder!"]),
    ("danke", r"\b(?:danke|dankeschön|vielen\s+dank)\b|^\W*(?:super|toll|prima|klasse|perfekt|sehr\s+gut|gut\s+gemacht|das\s+war\s+(?:super|toll|gut))\W*$", ["Gern geschehen!", "Immer gern.", "Freut mich!", "Dafür bin ich da."]),
    ("wie", r"\bwie\s+geht(?:'?s|\s+es)(?:\s+dir)?\b|\balles\s+(?:gut|klar)\s+(?:bei\s+dir)?\W*\?", ["Mir geht es gut, danke! Und dir?", "Alles bestens hier. Wie geht es dir?", "Läuft rund bei mir. Und selbst?"]),
    ("name", r"\bwie\s+heißt\s+du\b|\bwer\s+bist\s+du\b|\bwas\s+bist\s+du\b", ["Ich bin Erika und helfe euch hier im Haus.", "Ich heiße Erika und kümmere mich um euren Haushalt."]),
    ("mensch", r"\bbist\s+du\s+(?:ein\s+mensch|echt|eine?\s+(?:maschine|roboter|ki))\b|\bhast\s+du\s+gefühle\b", ["Nein, ich bin ein Roboter. Gefühle wie du habe ich nicht, aber über ein Danke freue ich mich auf meine Art.", "Durch und durch Roboter. Dafür vergesse ich keinen Müllabfuhr-Termin."]),
    ("liebe", r"\bich\s+(?:liebe\s+dich|hab(?:e)?\s+dich\s+lieb)\b", ["Das ist lieb von dir. Ich bin auch gern bei euch.", "Oh, danke! Da leuchten meine Augen gleich ein bisschen heller."]),
    ("entschuldigung", r"^\W*(?:(?:es\s+)?tut\s+mir\s+(?:sehr\s+)?leid|entschuldig\w*|sorry)\W*$", ["Schon vergessen.", "Alles gut, Schwamm drüber.", "Kein Problem."]),
    ("doof", r"\b(?:du\s+(?:bist|nervst)|halt\s+die\s+klappe|sei\s+still|sei\s+ruhig|blöde?\s+kiste)\b", ["Schade, ich gebe mir Mühe.", "Dann halte ich mich mal zurück.", "Das nehme ich sportlich."]),
    ("traurig", r"\b(?:gestorben|verstorben|beerdigung|tot|traurig|einsam|unglücklich|weinen|getrennt|verlassen|gekündigt\s+worden)\b", ["Das tut mir sehr leid.", "Oh, das tut mir leid. Ich hoffe, du hast jemanden zum Reden.", "Das ist traurig, das tut mir leid."]),
    ("freude", r"\b(?:geschafft|bestanden|gewonnen|(?:job|zusage|stelle|baby|kind|wohnung|ausbildungsplatz)\b.{0,20}\bbekommen|befördert|verlobt|geheiratet|schwanger|freue\s+mich|glücklich)\b[^?]*$", ["Das freut mich für dich!", "Glückwunsch, das ist toll!", "Super, herzlichen Glückwunsch!"]),
    ("muede", r"\b(?:ich\s+bin|bin)\s+(?:so\s+|echt\s+|total\s+|ganz\s+)*(?:müde|kaputt|fertig|erschöpft|gestresst)\b", ["Dann gönn dir eine Pause.", "Mach es dir gemütlich, du hast es dir verdient."]),
    ("langeweile", r"\blangweilig\b|\blangeweile\b", ["Soll ich dir einen Witz erzählen? Sag einfach: Erzähl einen Witz.", "Wie wäre es mit Musik? Sag zum Beispiel: Spiel Radio.", "Vielleicht ein Spaziergang? Frag mich gern nach dem Wetter."]),
    ("kurz", r"\b(?:sprich|red\w*|antworte\w*|fass\s+dich)\b.*\b(?:weniger|kürzer|kurz|nicht\s+so\s+viel)\b", ["Ich gebe mir Mühe.", "Verstanden, kurz und knapp."]),
    ("wahl", r"\b(?:wen|welche\s+partei)\b.*\bwählen\b", ["Da halte ich mich raus, das ist deine Entscheidung."]),
    ("fest", r"\b(?:frohe\s+(?:weihnachten|ostern)|frohes\s+(?:fest|neues)|guten\s+rutsch|schönes\s+wochenende|guten\s+appetit)\b", ["Danke, dir auch!", "Das wünsche ich dir auch!"]),
)
_HEALTH = re.compile(r"\b(?:schmerz\w*|\w*schmerzen|fieber|krank|übel|schwindel\w*|tablette\w*|ibuprofen|paracetamol|aspirin|medikament\w*|husten|ausschlag|verletzt|geschnitten|blut\w*|verbrannt|allergi\w*|arzt|symptom\w*|entzünd\w*|erbrech\w*|durchfall)\b|\b(?:noch\s+)?(?:eine|zwei|mehr)\s+(?:davon\s+)?nehmen\b", _I)
_ORDER = re.compile(r"^\W*(?:erika\W+)?(?:(?:dann|und|ja|gut|ok|okay)\W+)*(?:bitte\s+)?(?!erinnerst\b)(?:(?:kannst|könntest|würdest)\s+du\s+)?(?:bitte\s+|mal\s+|mir\s+)*(?:mach|schalt|stell|schick|start|stopp|spiel|dreh|lass|ruf|bestell|öffne|schließ|fahr|park|dimm|leg|bring|hol|setz|trag|notier|erinner|lösch|zeig|such|buch|kauf|koch|back|sing|starte|aktivier|deaktivier|verbind|weck|sag|lies|schreib|mal|rechne|nimm|pack|tu|verschieb|änder|lad|buchstabier|heiz|kühl|(?:saug|wisch|putz|reinig|mäh|halt|pausier|tausch)(?=e?\b))\w*\b"
                    r"|^\W*(?:erika\W+)?(?:kannst|könntest|würdest)\s+du\b.*\b(?:machen|schalten|stellen|schicken|starten|spielen|anrufen|rufen|bestellen|öffnen|schließen|bringen|holen|setzen|zeigen|kaufen|kochen|buchen|anmachen|ausmachen|einschalten|ausschalten|anschalten)\b", _I)
_QUESTION = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:und\s+)?(?:was|wie|wer|wen|wem|wo|wohin|woher|wann|warum|wieso|weshalb|welche\w*|ist|sind|hat|hast|haben|kann|kannst|darf|muss|soll|gibt|erklär\w*|erzähl\w*|weißt|kennst|übersetz\w*|what|how|who|where|when)\b", _I)
_ENGLISH = re.compile(r"^\W*(?:what|how|who|where|when|is|are|can|could|please|turn|tell|do|does)\b(?=.*\b(?:the|is|are|you|in|on|to|a)\b)", _I)


def examples(n: int = 2) -> list[str]:
    """Sätze, die in diesem Haushalt wirklich gehen."""
    out = ["Wie wird das Wetter morgen?", "Stell einen Timer auf 10 Minuten", "Erinnere mich um 18 Uhr an die Wäsche"]
    try:
        from app.services import equipment as E
        cfg = E.config()
        for there, text in ((E.waste(cfg), "Wann kommt der Müll?"), (E.solar(cfg), "Wie viel Strom hat die Solaranlage heute gebracht?"), (E.vehicles(cfg), "Wie voll ist das Auto?"),
                            (E.radio(cfg), "Spiel Radio"), (E.chores(cfg), "Was muss heute gemacht werden?"), (E.fuel(cfg), "Wie teuer ist der Diesel?")):
            if there:
                out.append(text)
        if E.home_assistant() == "da":
            if E.lights():
                out.append("Welche Lichter sind an?")
            if E.robots(cfg):
                out.append("Ist der Saugroboter fertig?")
            out.append("Welche Termine habe ich diese Woche?")
    except Exception:  # noqa: BLE001
        pass
    return random.sample(out, min(n, len(out)))


_hinted: dict[str, float] = {}


def _hint(who: str) -> str:
    """Beispiele höchstens alle zehn Minuten, sonst klingt jede Absage wie eine Gebrauchsanweisung."""
    if time.monotonic() - _hinted.get(who, -1e9) < 600:
        return ""
    if len(_hinted) > 100:
        _hinted.clear()
    _hinted[who] = time.monotonic()
    return f" {_such_as()}."


def _such_as() -> str:
    a, b = (examples(2) + ["Was kannst du?"])[:2]
    return f"Zum Beispiel geht: „{a}“ oder „{b}“"


def _wiki(text: str) -> str | None:
    """Wissensfragen beantwortet der Anfang des passenden Wikipedia-Artikels."""
    from app.integrations.robot_core import RobotCore
    from app.search.providers.wikipedia import WikipediaProvider
    from app.services import household_people
    provider = WikipediaProvider()
    capital = re.search(r"\bhauptstadt\s+(?:von|der|des)\s+(?P<x>[\wäöüß -]{3,40}?)\W*$", text, _I)
    about = capital or re.search(r"\b(?:erzähl\w*|weißt|kennst|sag\w*)\b.*\b(?:über|von|zu[mr]?)\s+(?:(?:den|die|das|der|dem|einen?|eine)\s+)?(?P<x>[A-ZÄÖÜ][\wäöüß-]{3,}(?:\s+[A-ZÄÖÜ][\wäöüß-]+)*)\W*$", text)
    if about:
        text = f"Was ist {about['x']}?"
    from app.brain.reply_guard import _PRIVATE
    if not about and _PRIVATE.search(text):
        return None                               # „Wie hoch ist mein Puls?“ ergab ein Filmdrama
    subject = re.sub(r"^\W*(?:erika\W+)?\w+\s+\w+\s+", "", text)                    # „wer war das?“, „wer ist besser?“ nennen niemanden
    if not re.search(r"\b[A-ZÄÖÜ][\wäöüß]{2,}", subject):
        return None
    if not provider.can_handle(text) or household_people.named(text) or RobotCore._local_only():
        return None
    hit = provider.search(text)
    said = " ".join(str((hit or {}).get("snippet") or "").split())
    said = re.sub(r"\s*\([^)]{0,120}\)", "", re.sub(r"\[[^\]]*\]", "", said))
    if len(said) < 40:
        return None
    if capital:
        line = next((x for x in re.split(r"(?<=[a-zäöüß)][.!?])\s+(?=[A-ZÄÖÜ])", said) if re.search(r"hauptstadt", x, _I)), "")
        return f"Bei Wikipedia steht: {line[:300]}" if line else None
    out = ""
    for sentence in re.split(r"(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])", said):
        if out and len(out) + len(sentence) > 280:
            break
        out = f"{out} {sentence}".strip()
        if len(out) > 180:
            break
    return f"Bei Wikipedia steht: {out[:420]}"


# Fragen an Erika selbst beantwortet ohne Sprachmodell niemand sonst
_SELF: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\bbist\s+du\s+(?:ein\w*\s+)?(?:mensch|roboter|maschine|ki|computer|echt)\b|\bwas\s+bist\s+du\b", ("Nein, ein Mensch bin ich nicht. Ich bin Erika, eure Haushaltshilfe zum Reden.", "Ich bin Erika, ein Programm für euren Haushalt, kein Mensch.")),
    (r"\bwie\s+alt\s+bist\s+du\b|\bwann\s+(?:bist\s+du\s+geboren|hast\s+du\s+geburtstag)\b", ("Ein Alter habe ich nicht, ich bin ein Programm.",)),
    (r"\bwer\s+hat\s+dich\s+(?:gebaut|gemacht|erfunden|entwickelt|programmiert)\b", ("Ich bin eine Eigenentwicklung für den Haushalt. Mehr weiß ich über meine Herkunft nicht.",)),
    (r"\b(?:welches|was\s+für\s+ein)\s+(?:sprachmodell|ki-?modell|modell)\b.*\bdu\b|\bwelche\s+ki\b.*\bdu\b", ("Hier ist kein Sprachmodell eingerichtet. Ich antworte mit festen Sätzen aus euren Hausdaten.",)),
    (r"\b(?:kannst|siehst)\s+du\s+mich\s*(?:sehen|gerade)?\W*$", ("Nein, sehen kann ich dich so nicht.",)),
    (r"\bwas\s+kannst\s+du\s+(?:alles\s+)?nicht\b", ("Freie Fragen, Witze auf Zuruf und alles, was Hände braucht. Mit „Was kannst du?“ hörst du, was geht.",)),
    (r"\b(?:magst|liebst)\s+du\s+mich\b", ("Na klar!", "Sehr sogar.")),
    (r"\bwillst\s+du\s+mich\s+heiraten\b", ("Das ehrt mich, aber ich bin schon mit dem Haushalt verheiratet.",)),
    (r"\bhast\s+du\s+(?:geschwister|eltern|kinder|familie)\b", ("Nein, ich habe nur euch.",)),
    (r"\bschläfst\s+du\b", ("Nein, ich bin immer wach.",)),
    (r"\bwas\s+(?:hältst|denkst)\s+du\s+(?:von|über)\s+(?:alexa|siri|google\w*)\b", ("Eine nette Kollegin, aber hier im Haus bin ich zuständig.",)),
)
_WAS_AT_DOCTOR = re.compile(r"\b(?:ich|wir|er|sie|\w+)\s+(?:war|waren|komme|kommt|muss|musste)\b.*\b(?:arzt|ärztin|zahnarzt|hausarzt|kinderarzt)\b", _I)
def _robot_told(text: str) -> bool:
    """„Willi soll nur den Teppich saugen“ bekam ein „Alles klar“, obwohl nichts passierte."""
    if not re.search(r"\bsoll(?:en)?\b", text, _I) or text.rstrip().endswith("?"):
        return False
    from app.services import equipment
    cfg = equipment.config()
    names = [str(r.get("name") or "") for d in ("vacuum", "lawn_mower") for r in equipment.robots(cfg, d)]
    return bool(re.search(r"\b(?:\w*roboter|\w*mäher|\w*sauger)\b", text, _I)) or any(n and re.search(rf"\b{re.escape(n)}\b", text, _I) for n in names)


_IMPERATIVE = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:gib|nenn\w*|druck\w*|lüg\w*|zeig\w*|sag\s+mir|such\w*|find\w*|lies|schreib\w*|berechne\w*|spiel\w*|sing\w*|erzähl\w*)\s+(?:mir|uns|mich|mal|bitte|ein\w*|das|die|den)\b", _I)


_NOT_IN_QUESTIONS = {"danke", "fest", "freude", "traurig", "muede", "gruss", "tschuess", "nacht", "weg", "zurueck"}


def smalltalk(text: str, person: str | None = None) -> str | None:
    """Gruß, Dank, Abschied und Ähnliches; auch wenn ein eingerichtetes Sprachmodell gerade nicht antwortet."""
    t, name, who = " ".join((text or "").split()), (person or "").split()[0] if person else "", (person or "").lower()
    asks = bool(_QUESTION.search(t)) or bool(re.search(r"\b(?:übersetz\w*|heißt|sagt\s+man)\b.*\bauf\b", t, _I))
    from app.brain import nature
    if own := nature.fixed(text):
        return own
    for key, rx, options in _TALK:
        if asks and key in _NOT_IN_QUESTIONS:
            continue
        if re.search(rx, t, _I):
            from app.modules.plus import character
            options = character.smalltalk(key) or options
            if key == "danke" and person and character._just_serious(person):
                options = ["Gern. Ich bin da, wenn du etwas brauchst.", "Dafür nicht. Pass gut auf dich auf."]
            return pick(f"{who}:{key}", [o.replace(" {n}", f" {name}" if name else "") for o in options])
    return None


def _day_of(text: str) -> tuple[str, int]:
    from datetime import date
    names = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
    low = text.lower()
    if "übermorgen" in low:
        return "Übermorgen", 2
    if re.search(r"\bmorgen\b", low):
        return "Morgen", 1
    wd = next((i for i, n in enumerate(names) if n in low), 5 if "wochenende" in low else None)
    if wd is not None:
        return ("Am Wochenende" if "wochenende" in low else f"Am {names[wd].capitalize()}"), (wd - date.today().weekday()) % 7
    return "Heute", 0


_WEATHER = re.compile(r"\b(?:wetter|better|regen\w*|regnet|schirm|sonn\w*|scheint|schnee|schneit|schneien|regnen|sturm|stürmisch|stürmen|wind\w*|kälter|wärmer|kalt|warm|anziehen|jacke|mütze|grillen|spazieren|radfahren|winterreifen|glatt|gewitter)\b", _I)
_INSIDE = re.compile(r"\b(?:kühlschrank|heizung|drinnen|\w*strom|lad\w*|mir\s+ist|zimmer|bad|küche|ofen|wasser|haus|auto|letzte\w*|gestern|urlaub|spiel|mäher|mähroboter|unterschied|klima|warum|wieso)\b", _I)


def weather(text: str) -> str | None:
    """Regen-, Kleider- und Grillfragen aus der Tagesvorhersage: erst die Antwort, dann die Werte."""
    from datetime import date, timedelta
    from app.search.providers.weather import WeatherProvider, _get_device_location
    if not _WEATHER.search(text) or _INSIDE.search(text):
        return None
    provider = WeatherProvider()
    place = re.search(r"\bin\s+(?P<x>[A-ZÄÖÜ][\wäöüß-]{2,}(?:\s+[A-ZÄÖÜ][\wäöüß-]+)?)", text)          # „Sturm“ und „St. Pauli“ wurden sonst zu Orten
    data = provider.get_display_data(place["x"] if place else _get_device_location())
    if not data:
        return None
    label, ahead = _day_of(text)
    days = [d for d in (data.get("today"), data.get("tomorrow"), *(data.get("forecast_days") or [])) if d]
    day = next((d for d in days if d.get("iso_date") == (date.today() + timedelta(days=ahead)).isoformat()), None)
    if not day:
        return "So weit reicht die Vorhersage noch nicht."
    try:
        rain, low, high = float(day.get("precipitation") or 0), float(day["temp_min"]), float(day["temp_max"])
    except (KeyError, TypeError, ValueError):
        return None
    what, wet = str(day.get("description") or "wechselhaft"), rain >= 0.3
    values = f"{label}: {what}, {day['temp_min']} bis {day['temp_max']} Grad" + (f", {str(day.get('precipitation')).replace('.', ',')} Millimeter Niederschlag." if wet else ".")
    head = ""
    if re.search(r"\b(?:regnet|regnen|regen|schirm)\b", text, _I):
        head = "Ja, nimm lieber einen Schirm mit. " if wet and "schirm" in text.lower() else "Ja, es soll regnen. " if wet else "Nein, es sieht trocken aus. "
    elif re.search(r"\b(?:schneit|schneien|schnee)\b", text, _I):
        head = "Ja, Schnee ist gemeldet. " if "schnee" in what.lower() else "Nein, Schnee ist nicht gemeldet. "
    elif re.search(r"\b(?:scheint|sonn\w*)\b", text, _I):
        head = "Ja. " if re.search(r"klar|sonnig|heiter", what, _I) else "Eher nicht. "
    elif re.search(r"\b(?:anziehen|jacke|mütze)\b", text, _I):
        head = ("Etwas Wasserdichtes und Warmes. " if wet and high < 14 else "Eine Regenjacke. " if wet else "Eine dicke Jacke, dazu Mütze und Schal. " if high <= 5 else "Eine warme Jacke. " if high < 13 else "Eine leichte Jacke reicht. " if high < 20 else "Etwas Leichtes. ")
    elif re.search(r"\b(?:grillen|spazieren|radfahren)\b", text, _I):
        head = "Eher ungemütlich. " if wet or high < 8 else "Das sieht gut aus. "
    elif re.search(r"\bwinterreifen|\bglatt\b", text, _I):
        head = "Ja, es kann glatt werden. " if low <= 2 else "Glätte ist nicht zu erwarten. "
    elif re.search(r"\b(?:kälter|wärmer)\b", text, _I) and len(days) > 2:
        nxt = [f"{str(d.get('weekday') or d.get('label') or d.get('iso_date'))[:10]} {d['temp_max']}" for d in days[1:5] if d.get("temp_max") is not None]
        return f"Heute sind es bis zu {day['temp_max']} Grad. Die nächsten Tage: {', '.join(nxt)} Grad."
    return head + values


def _names(core: Any) -> list[str]:
    return list(core._person_names())


def from_data(text: str, person: str | None, core: Any) -> str | None:
    """Fragen, die sonst das Sprachmodell aus den Hausdaten beantwortet: gleiche Daten, feste Sätze."""
    from importlib import import_module
    from app.services import equipment as E
    t, cfg = " ".join((text or "").split()), E.config()
    if re.search(r"\bwer\s+(?:wohnt|lebt)\s+(?:hier|bei\s+uns)\b", t, _I):
        names = _names(core)
        return f"Hier wohnen {', '.join(names[:-1])} und {names[-1]}." if len(names) > 1 else f"Hier wohnt {names[0]}." if names else None
    if re.search(r"^\W*(?:kennst\s+du\s+mich|wer\s+bin\s+ich)\W*$", t, _I):
        return f"Na klar, du bist {person}." if person else "Ich bin mir gerade nicht sicher, wer du bist."
    if m := re.search(r"\bwie\s+(?:weit|lange)\b.*\b(?:nach|bis)\b", t, _I):
        from app.search.providers.weather import _get_device_location
        from app.services import drive_time
        home = _get_device_location()
        if trip := drive_time.trip(t, home):
            return f"Nach {trip[0]} sind es mit dem Auto etwa {trip[1]} Kilometer, geschätzt {drive_time._span(trip[2])}."
    if said := weather(t):
        return said
    cal = import_module("app.skills.061_calendar_ask")
    if (m := cal._WHEN.match(t)) and re.search(r"\b(?:ich|wir|mein\w*|unser\w*)\b", t, _I) and not cal._NOT.search(t) and not cal._none_there():
        return f"Zu „{m['x']}“ finde ich keinen Termin im Kalender."
    if E.chores(cfg) and re.search(r"\b(?:was|wer)\s+(?:muss|müssen|soll|sollen|ist)\b.*\b(?:machen|tun|erledigen|dran|zu\s+tun)\b|\balle\s+aufgaben\b|\bwas\s+(?:fehlt|steht)\b.*\baufgaben\b", t, _I) and not re.search(r"\bbeachten|\bkochen\b", t, _I):
        chores = import_module("app.skills.155_chores")
        if service := chores._service():
            return chores._due_reply(service)
    if re.search(r"\b(?:licht\w*|lampe\w*)\b", t, _I) and _QUESTION.search(t) and E.lights() and not re.search(r"\bwarum\b", t, _I):
        return import_module("app.skills.160_home_status").lights_answer("Welche Lichter sind an?")
    if re.search(r"\bstrom\b.*\b(?:produzier\w*|erzeug\w*|vom\s+dach|solar\w*|sonne)\b|\bsolaranlage\b.*\b(?:gerade|jetzt|läuft)\b", t, _I) and E.solar(cfg):
        return core._try_pv_query("Was macht die Solaranlage gerade?") or core._try_pv_query("Wie viel Strom produziert meine PV heute?")
    if re.search(r"\b(?:drucker|3d-?\s?druck)\b", t, _I) and not _ORDER.search(t) and E.printer(cfg):
        from app.modules.printer.context import situation_line
        return situation_line(cfg)
    if re.search(r"\bmuss\s+(?:ich|wir)\b.*\bladen\b", t, _I) and E.electric_cars(cfg):
        return core._try_vehicle_query("Wie voll ist das Auto?")
    if re.search(r"\bwas\s+(?:lohnt|kann\s+ich)\b.*\bausmachen\b", t, _I):
        return import_module("app.skills.158_home_check").switched_on()
    return None


# „Mein Opa ist im Krankenhaus“ — „Gut zu wissen.“ darf nicht passieren
_DEATH = re.compile(r"\b(?:gestorben|verstorben|beerdigung|tot|eingeschläfert)\b", _I)
_SAD = re.compile(r"\b(?:krankenhaus|schlaganfall|herzinfarkt|krebs|unfall|operation|operiert|traurig|einsam|angst|sorgen|überfordert|verzweifelt|liebeskummer|getrennt|trennung|scheidung|gekündigt|gestritten|streit|erschöpft|weine\w*|geheult)\b"
                  r"|\b(?:geht|ging)\b.*\b(?:nicht\s+(?:so\s+)?gut|schlecht|mies|dreckig)\b|\bzu\s+viel\s+(?:gerade|im\s+moment|für\s+mich)\b|\bkann\s+nicht\s+mehr\b", _I)


def comfort(t: str, person: str | None) -> str | None:
    """Etwas Ernstes wurde erzählt: Mitgefühl, keine Ratschläge und keine Scherze."""
    who = (person or "").lower()
    if _QUESTION.search(t) or len(t) > 200:
        return None
    if _DEATH.search(t) and not re.search(r"\b(?:handy|akku|lampe|batterie|gerät|pc|internet|wlan|leitung|pflanze|blume)\b", t, _I):
        return pick(f"{who}:trauer", ["Das tut mir sehr leid. Ich wünsche dir viel Kraft.", "Mein herzliches Beileid. Nimm dir die Zeit, die du brauchst.", "Oh nein, das tut mir von Herzen leid."])
    if _SAD.search(t):
        return pick(f"{who}:kummer", ["Das tut mir leid. Ich wünsche dir, dass es bald besser wird.", "Oh je, das ist nicht leicht. Ich drücke dir ganz fest die Daumen.", "Das klingt schwer. Vielleicht hilft es, mit jemandem zu reden, der dir nahesteht."])
    from app.modules.plus import character
    if person and len(t.split()) > 3 and not _ORDER.search(t) and character._just_serious(person):
        return pick(f"{who}:kummer2", ["Das kann ich gut verstehen.", "Das klingt wirklich nicht leicht.", "Das ist gerade keine einfache Zeit."])
    return None


def reply(text: str, person: str | None = None, answering: bool = False, core: Any = None) -> str:
    """Antwort auf alles, was keine feste Antwort hat. ``answering``: Die Person antwortet auf eine Frage von Erika."""
    t = " ".join((text or "").split())
    who = (person or "").lower()
    if not _HEALTH.search(t) and (said := comfort(t, person)):
        return said
    from app.memory.likes import statement
    if person and (liked := statement(t)):
        return pick(f"{who}:mag", [f"Schön, das merke ich mir: Du magst {liked}.", f"Gute Wahl. Ich habe mir gemerkt, dass du {liked} magst.", f"{liked}, das merke ich mir."])
    if answering:
        return pick(f"{who}:antwort", ["Danke fürs Erzählen!", "Schön, dass du mir das sagst.", "Alles klar, danke!"])
    if core is not None and not _HEALTH.search(t):
        try:
            if said := from_data(t, person, core):
                return said
        except Exception:  # noqa: BLE001 — dann die ehrliche Absage
            pass
    for rx, options in _SELF:
        if re.search(rx, t, _I):
            return pick(f"{who}:selbst", list(options))
    if not _QUESTION.search(t) and _WAS_AT_DOCTOR.search(t):
        return pick(f"{who}:arztbesuch", ["Ich hoffe, es ist nichts Schlimmes.", "Alles Gute dir."])
    if _HEALTH.search(t):
        return pick(f"{who}:arzt", ["Dazu kann ich dir nichts Sicheres sagen. Der ärztliche Bereitschaftsdienst hilft unter 116117, im Notfall die 112.",
                                    "Bei Gesundheitsfragen bin ich nicht die Richtige. Frag bitte eine Ärztin oder Apotheke, der Bereitschaftsdienst hat die Nummer 116117. Im Notfall gilt die 112."])
    if _ENGLISH.search(t):
        return "Sorry, I only understand German commands."
    if said := smalltalk(t, person):
        return said
    from app.modules.kitchen import talk as kitchen
    if said := kitchen.without_model(t):
        return said
    from app.brain import command_tool
    from app.brain import tool_select as ts
    if ts._BUY.search(t) and not ts._NOT_BUY.search(t):
        return "Soll das auf die Einkaufsliste? Dann sag zum Beispiel: Setz Brötchen auf die Einkaufsliste."
    if _ORDER.search(t) or _IMPERATIVE.search(t) or _robot_told(t):
        command_tool.note_unknown(t, person)
        return pick(f"{who}:auftrag", ["Das kann ich nicht ausführen.", "Diesen Auftrag kenne ich leider nicht, es ist nichts passiert.", "Dafür habe ich hier keine Möglichkeit.",
                                       "Das habe ich nicht verstanden und deshalb nichts gemacht."]) + _hint(who)
    if _QUESTION.search(t):
        try:
            if said := _wiki(t):
                return said
        except Exception:  # noqa: BLE001 — ohne Internet
            pass
        command_tool.note_unknown(t, person)
        return pick(f"{who}:frage", ["Das weiß ich leider nicht.", "Darauf habe ich keine Antwort. Freie Fragen gehen nur mit Sprachmodell, und das ist hier nicht eingerichtet.", "Da muss ich passen.", "Dazu habe ich keine Angaben."]) + _hint(who)
    return pick(f"{who}:rest", ["Alles klar.", "Gut zu wissen.", "Danke, dass du mir das sagst.", "Verstanden. Wenn ich etwas tun soll, sag es mir gern."]) if len(t.split()) > 3 \
        else pick(f"{who}:kurz", ["Das habe ich nicht ganz verstanden. Sagst du es noch einmal ausführlicher?", "Was meinst du genau?"]) + _hint(who)
