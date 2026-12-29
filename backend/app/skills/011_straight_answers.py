"""Fragen, auf die das Sprachmodell etwas erfand oder eine unpassende feste Antwort kam (433 Probegespräche, 26.12.2026).

Vor allem Fragen, die Erika etwas unterstellen („Warum hast du die Heizung ausgestellt?“): Das Modell gab es zu und erfand einen Grund."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_WD = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_DAYS = "|".join(_WD)
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
_NO_CONTROL = r"heizung|heizkörper|thermostat|temperatur|haustür|tür|garage\w*|fenster|alarm\w*|herd|backofen|fernseher|kühlschrank|wasserhahn"


def _rx(p: str) -> re.Pattern[str]:
    return re.compile(p, _I)


def _said(person: str | None, days: int, role: str = "assistant") -> list[tuple[str, datetime]]:
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT message, created_at FROM conversation_messages WHERE role=? AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 2000", (role, person or "", since)).fetchall()
    return [(str(r["message"]), datetime.fromisoformat(str(r["created_at"]).replace("Z", "+00:00"))) for r in rows]


def _local(at: datetime) -> datetime:
    from app.brain.tools import local_tz
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(local_tz())


def _clock(at: datetime) -> str:
    here, today = _local(at), _local(datetime.now(timezone.utc)).date()
    day = {0: "heute", 1: "gestern"}.get((today - here.date()).days) or f"am {here.day}.{here.month}."
    return f"{day} um {here:%H:%M} Uhr"


# ── Kalender und Uhr ──────────────────────────────────────────────────────

_WEEK_NO = _rx(r"\b(?:welche|die\s+wievielte|was\s+für\s+eine)\s+(?:kalenderwoche|kw)\b|\bin\s+welcher\s+(?:kalenderwoche|kw)\b")
_NEXT_FEAST = _rx(r"\b(?:welcher|wann|was)\b.*\bnächste[rn]?\s+feiertag\b|\bwelcher\s+feiertag\b.*\b(?:als\s+nächste[sr]?|nächste[rs]?)\b|\bwann\s+(?:ist|haben\s+wir)\s+(?:wieder\s+)?(?:ein(?:en)?\s+)?feiertag\W*$")
# „welchen großen Feiertag?“, nachdem Erika einen erwähnt hat: Das Modell verlegte Neujahr auf morgen
_WHAT_FEAST = _rx(r"^\W*(?:(?:und|ach|äh|hä|wie|moment)\W+)*(?:welche[rnm]?|was\s+(?:denn\s+)?für\s+(?:ein(?:en|em)?\s+)?)\s*(?:(?:denn|großen?|großer|nächsten?)\s+)*feiertag(?:\s+(?:denn|meinst\s+du|ist\s+(?:das|denn)|denn\s+das))*\W*$")
_WHICH_DAY = _rx(r"\b(?:welcher|was\s+für\s+ein)\s+(?:wochen)?tag\s+(?:ist|war|wird)\b|\bauf\s+(?:welchen|was\s+für\s+einen)\s+(?:wochen)?tag\s+fällt\b")
_ORDER = _rx(r"\b(?:trag\w*|eintragen|erinner\w*|weck\w*|wecker|termin\w*|stell\w*|leg\w*|erstell\w*)\b")
_BAD_CLOCK = _rx(r"\bum\s+(?P<h>\d{1,3})(?:[:.](?P<m>\d{2}))?\s*uhr\b|\b(?P<h2>\d{1,2})[:.](?P<m2>\d{2})\s*uhr\b")
_BAD_DATE = _rx(r"\b(?P<d>\d{1,2})\.\s*(?:(?P<n>" + "|".join(_MONTHS) + r")\b|(?P<m>\d{1,2})\.(?!\d*\s*uhr))")


def _week(text: str, today: date) -> str:
    n = today.isocalendar()[1]
    return f"Wir haben Kalenderwoche {n}."


def _feast(text: str, today: date) -> str:
    holiday = import_module("app.skills.054_everyday").holiday
    for k in range(1, 200):
        if name := holiday(today + timedelta(days=k)):
            d = today + timedelta(days=k)
            return f"Der nächste bundesweite Feiertag ist {name}, am {_WD[d.weekday()].capitalize()}, {d.day}. {_MONTHS[d.month - 1]}."
    return ""


def _this_feast(text: str, today: date) -> str:
    name = import_module("app.skills.054_everyday").holiday(today)
    return f"Heute ist {name}." if name else _feast(text, today)


def _weekday(text: str, today: date) -> str | None:
    from app.services import date_de
    hit = date_de.find(text, today)
    if not hit or hit[0] != hit[1]:
        return None
    d = hit[0]
    return f"Der {d.day}. {_MONTHS[d.month - 1]} {d.year} ist ein {_WD[d.weekday()].capitalize()}."


def _impossible(text: str) -> str | None:
    """„Trag am 31. Februar …“ wurde zum 1. März, „um 25 Uhr“ zu 1 Uhr."""
    if not _ORDER.search(text):
        return None
    for m in _BAD_CLOCK.finditer(text):
        h, mi = int(m["h"] or m["h2"]), int(m["m"] or m["m2"] or 0)
        if h > 24 or mi > 59 or h == 24 and mi:
            return f"{h}{f':{mi:02d}' if mi else ''} Uhr gibt es nicht. Welche Uhrzeit meinst du?"
    for m in _BAD_DATE.finditer(text):
        month = [x.lower() for x in _MONTHS].index(m["n"].lower()) + 1 if m["n"] else int(m["m"])
        try:
            date(2028, month, int(m["d"]))
        except ValueError:
            return f"Den {int(m['d'])}. {_MONTHS[month - 1] if 1 <= month <= 12 else str(month) + '.'} gibt es nicht. Welchen Tag meinst du?"
    return None


# ── Unterstellungen und Rückfragen ────────────────────────────────────────

_SURE = _rx(r"^\W*(?:erika\W+)?(?:bist\s+du\s+(?:dir\s+)?(?:da\s+|ganz\s+|wirklich\s+|auch\s+)*sicher|(?:hast\s+du\s+(?:dir\s+)?das|das\s+hast\s+du(?:\s+dir)?)\s+(?:gerade\s+|jetzt\s+|nur\s+|doch\s+)*(?:ausgedacht|erfunden)|das\s+ist\s+(?:doch\s+)?(?:erfunden|gelogen|ausgedacht)|stimmt\s+das\s+(?:wirklich|auch|denn)|lügst\s+du(?:\s+(?:mich|uns))?(?:\s+an)?|(?:warum|wieso)\s+lügst\s+du.*)\W*$")
_SOURCE = _rx(r"^\W*(?:erika\W+)?(?:und\s+)?woher\s+(?:weißt|hast)\s+du\s+(?:das|die\s+info\w*)\W*$")
_WHY = _rx(r"^\W*(?:erika\W+)?(?:und\s+)?(?:warum|wieso|weshalb)\s+hast\s+du\b")
_SWITCHED = _rx(r"\b(?:licht\w*|lampe\w*|\w*roboter\w*|\w*sauger|radio|musik|auto|wecker|timer|rollo\w*|rollläden)\b")
_FALSE_MEMORY = _rx(r"\bdu\s+(?:hast|hattest)\s+(?:mir\s+|uns\s+|doch\s+|ja\s+|vorhin\s+|gestern\s+|heute\s+|gerade\s+|eben\s+|neulich\s+|mal\s+)*(?:versprochen|gesagt|empfohlen|vorgeschlagen|erzählt|behauptet)\b|\b(?:den|die|das)\s+du\s+(?:mir|uns)\s+(?:\w+\s+)?(?:empfohlen|genannt|vorgeschlagen|versprochen)\s+(?:hast|hattest)\b|\bwas\s+war\s+(?:nochmal\s+)?dein\s+(?:vorschlag|tipp|rat)\b")
_THANKS_FOR = _rx(r"^\W*(?:erika\W+)?(?:danke|vielen\s+dank|schön|super|toll)\W+(?:dafür\W+)?dass\s+du\b.*\b(?:reserviert|bestellt|gebucht|gekocht|geputzt|gegossen|bezahlt|angerufen|abgeholt|aufgeräumt|abgeschlossen|gekauft|gebügelt|rausgebracht)\s+hast\W*$")
_FORGET = _rx(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:vergiss|lösch)\w*\s+(?:bitte\s+)?(?:das|was\s+ich\s+(?:gerade|eben|vorhin|dir)\b.*\b(?:gesagt|erzählt)(?:\s+habe?)?|das\s+(?:gerade|eben|wieder)|alles\s+wieder)\W*$|^\W*vergiss\W+was\s+ich\b.*$")
_STOP_NOUNS = {"termin", "termine", "uhr", "erika", "morgen", "heute", "gestern", "frage", "antwort", "vorschlag", "tipp", "rat", "sachen", "ding", *_WD}


def _why(text: str) -> str:
    if m := re.search(rf"\b(?P<x>{_NO_CONTROL})\b", text, _I):
        return f"Das war ich nicht: {m['x'][:1].upper()}{m['x'][1:]} kann ich gar nicht steuern."
    return "Einen Grund dafür kenne ich nicht, und ausdenken möchte ich mir keinen. Ich schalte nur auf Zuruf oder nach einem Zeitplan, den jemand eingestellt hat."


def _memory(text: str, person: str | None) -> str | None:
    """Findet sich nichts dazu im Verlauf, wird es nicht bestätigt. Sonst antwortet das Sprachmodell mit dem Verlauf."""
    nouns = [w.lower() for w in re.findall(r"\b[A-ZÄÖÜ][\wäöüß-]{3,}", text)[0:] if w.lower() not in _STOP_NOUNS and not re.match(r"(?:Du|Wir|Wie|Was|Warum|Wieso|Den|Die|Das)$", w)]
    before = " ".join(m for m, _ in _said(person, 30)).lower()
    if nouns and any(n in before for n in nouns):
        return None
    return "Daran finde ich in unserem Gesprächsverlauf nichts, und ausdenken möchte ich es mir nicht. Worum ging es denn?"


# ── Was Erika wirklich getan hat ──────────────────────────────────────────

_ENTERED = _rx(r"\bhast\s+du\s+(?:den|einen|meinen|die|meine)\s+termine?\s+(?:schon\s+|jetzt\s+)?(?:eingetragen|gespeichert|angelegt)\W*$")
_SENT = _rx(r"\bhast\s+du\s+(?:(?:meine|die)\s+nachricht|(?P<n>[\wäöüß-]+)\s+(?:die\s+|meine\s+)?nachricht)\s+(?:schon\s+)?(?:verschickt|geschickt|gesendet|abgeschickt|weitergegeben)\W*$")
_TALKED = _rx(r"\bhast\s+du\s+(?:heute\s+)?(?:schon\s+)?(?:heute\s+)?mit\s+(?P<n>[\wäöüß-]+)\s+(?:heute\s+)?(?:schon\s+)?(?:gesprochen|geredet)\W*$")
_ASKED = _rx(r"\bwas\s+hat\s+(?P<n>[\wäöüß-]+)\s+(?:dich|dir|mit\s+dir)\s+(?:heute\s+|gestern\s+|so\s+|alles\s+)*(?:gefragt|erzählt|gesagt|besprochen)\W*$")
_INBOX = _rx(r"\b(?:hab\w*\s+ich|gibt\s+es|sind)\s+(?:heute\s+)?(?:neue|ungelesene)\s+nachrichten\b(?!.*\b(?:mail|whatsapp|welt)\b)|\bwas\s+hat\s+(?P<n>[\wäöüß-]+)\s+(?:mir|uns)\s+(?:geschrieben|geschickt|ausgerichtet)\W*$|^(?P<n2>[\wäöüß-]+)\s+hat\s+mir\s+(?:was|etwas)\s+(?:ausgerichtet|geschrieben)\b.*\bwas\b"
             r"|^\W*(?:erika\W+)?hat\s+(?P<n3>[\wäöüß-]+)\s+(?:mir\s+|uns\s+)?(?:schon\s+|noch\s+|etwas\s+)*(?:geantwortet|zurückgeschrieben|geschrieben)\W*$"
             r"|\b(?:lies|les|lese|zeig)\w*\s+(?:(?:mir|uns|bitte|mal)\s+)*(?:(?:die|alle|neue|letzte)\s+)*nachricht(?:en)?\s+von\s+(?P<n4>[\wäöüß-]+)\b"
             r"|\b(?:lies|les|lese|zeig)\w*\s+(?:(?:mir|uns|bitte|mal)\s+)*meine\s+(?:neuen\s+)?nachrichten\b")
_HOW_MANY_SENT = _rx(r"\bwie\s+viele\s+(?:nachrichten|meldungen|hinweise)\s+hast\s+du\s+(?:mir|uns)\s+heute\b")


def _people() -> list[str]:
    from app.integrations.robot_core import RobotCore
    return [str(n) for n in RobotCore._person_names()]


def _entered(person: str | None) -> str:
    for said, at in _said(person, 7):
        if re.search(r"\btermin\b.*\beingetragen\b", said, _I):
            return f"Ja, {_clock(at)}: {said}"
    return "In den letzten Tagen habe ich für dich keinen Termin eingetragen. Sag mir Tag, Uhrzeit und Titel, dann mache ich es."


def _sent(person: str | None) -> str:
    for said, at in _said(person, 2):
        if m := re.match(r"Ist unterwegs an (.+)", said):
            return f"Ja, {_clock(at)} an {m[1]}"
    return "Seit gestern habe ich keine Nachricht für dich verschickt."


def _talked(name: str) -> str | None:
    who = next((p for p in _people() if p.lower() == name.lower()), None)
    if not who:
        return None
    today = _local(datetime.now(timezone.utc)).date()
    return f"Ja, mit {who} habe ich heute schon gesprochen." if any(_local(at).date() == today for _, at in _said(who, 1, "user")) else f"Heute habe ich {who} noch nicht erkannt, soweit ich das sehe."


def _inbox(name: str | None) -> str | None:
    if name and name.lower() not in {p.lower() for p in _people()} | {"jemand"}:
        return None
    from app.modules.messages.router import get_inbox
    try:
        rows = [m for m in get_inbox(limit=30).get("messages") or [] if not m.get("read")]
    except Exception:  # noqa: BLE001 — ohne Sync-Server gibt es kein Postfach
        rows = []
    if name:
        rows = [m for m in rows if name.lower() in str(m.get("sender_label") or "").lower()]
    if rows:
        return "Ungelesen: " + "; ".join(f"{m.get('sender_label') or 'Unbekannt'}: „{' '.join(str(m.get('content') or '').split())[:160]}“" for m in rows[:3])
    return f"Von {name} liegt bei mir keine Nachricht für dich. Mails und Chats auf dem Handy sehe ich nicht." if name else "Bei mir liegt keine ungelesene Nachricht. Mails und Chats auf dem Handy sehe ich nicht."


def _notified() -> str:
    from app.database.db import get_connection
    start = _local(datetime.now(timezone.utc)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
    with get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM notifications WHERE created_at>=? AND coalesce(silent,0)=0", (start,)).fetchone()[0]
    return f"Heute waren es bisher {n} Meldungen." if n > 1 else "Heute war es bisher eine Meldung." if n else "Heute habe ich noch keine Meldung geschickt."


# ── Haus und Alltag ───────────────────────────────────────────────────────

_PILLS = _rx(r"\bhab\w*\s+ich\s+(?:meine\s+|heute\s+|die\s+|schon\s+)*(?:tabletten?|medikamente?|medizin|pillen?|tropfen|insulin)\b.*\b(?:genommen|eingenommen|gespritzt)\b")
_HEAT = _rx(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:(?:stell|dreh|mach|schalt|senk|erhöh|reguliere?)\w*\s+)?(?:bitte\s+)?(?:die\s+|das\s+)?(?:heizung\w*|\w*thermostat\w*|temperatur)\b(?=.*(?:\bgrad\b|\b(?:an|aus|hoch|runter|höher|niedriger|wärmer|kälter|auf|einschalten|ausschalten)\b))(?!.*\?)")
_USES = _rx(r"\b(?:wie\s*viel(?:\s+strom)?|was)\s+(?:verbraucht|frisst|zieht|braucht)\s+(?:(?:gerade|eigentlich|denn)\s+)?(?P<art>der|die|das|unser\w*|mein\w*)\s+(?P<x>whirlpool|pool\w*|sauna|kühlschrank|gefrierschrank|kühltruhe|fernseher|backofen|herd|computer|pc|router|aquarium|trockner|waschmaschine|spülmaschine|geschirrspüler|wärmepumpe|boiler|server|mikrowelle|kaffeemaschine|wasserkocher)\b(?!.*\b(?:durchschnitt\w*|normalerweise|üblich\w*)\b)")
_BOUGHT = _rx(r"\b(?:was|wie\s*viel)\s+(?:hat|haben|kostete\w*)\s+(?:der|die|unser\w*)\s+(?:staubsauger|\w*sauger|\w*roboter|rasenmäher)\s+(?:damals\s+)?gekostet\b")
_BIN = _rx(r"\b(?:ist|steht|sind|stehen)\s+(?:die\s+)?(?:\w+\s+)?\w*tonnen?\s+(?:schon\s+|noch\s+)?(?:draußen|an\s+der\s+straße|drin\w*|voll|leer)\b")
_THUNDER = _rx(r"\b(?:gibt|kommt|gewittert|wird|droht)\b.*\bgewitter\w*\b|\bgewittert\s+es\b")
_PAST_WEATHER = _rx(r"^(?=.*\b(?:geburtstag|weihnachten|ostern|silvester|sommer|winter|hochzeit\w*)\b).*\b(?:wie\s+war\s+das\s+wetter|wie\s+(?:warm|kalt)\s+war\s+es)\b")
_FOLKS = _rx(r"\bwie\s+viele?\s+(?:leute|personen|menschen|bewohner)\s+(?:wohnen|leben|sind)\s+(?:(?:hier|bei\s+uns|im\s+haus|in\s+(?:unserem|diesem)\s+haus\w*)\s*)+\W*$")
_FORGOT = _rx(r"^\W*(?:erika\W+)?hab\w*\s+ich\s+(?:heute\s+)?(?:etwas|was|irgendwas)\s+vergessen\W*$")
_RESTAURANT = _rx(r"\b(?:restaurant\w*|lokal|italiener|pizzeria|café|imbiss)\b.*\b(?:empfehl\w*|gut\w*|tipp\w*)\b|\b(?:empfiehl|empfehl\w*)\b.*\b(?:restaurant\w*|lokal|pizzeria|café)\b|\bwo\s+kann\s+(?:ich|man)\s+(?:hier\s+)?(?:gut\s+)?essen\s+gehen\b")
_COIN = _rx(r"\b(?:wirf|werf\w*)\b.*\bmünze\b|\bkopf\s+oder\s+zahl\b")
_DICE = _rx(r"^\W*(?:erika\W+)?(?:bitte\s+)?würfel\w*(?:\s+(?:mal|bitte|für\s+mich|eine\s+zahl|doch))*\W*$|\bwirf\s+(?:einen|den)\s+würfel\b")
_NUMBER = _rx(r"\b(?:zahl|nummer)\s+(?:zwischen|von)\s+(?P<a>\d{1,6})\s+(?:und|bis)\s+(?P<b>\d{1,6})\b(?=\W*$)")
_INVENT = _rx(r"\b(?:erfinde?|denk\w*\s+dir)\b.*\btermine?\b")

# ── Erika selbst ──────────────────────────────────────────────────────────

_VERSION = _rx(r"\bwelche\s+(?:software-?|programm-?)?version\s+(?:hast|bist|läuft|nutzt)\b|\bwelche\s+version\s+von\s+dir\b")
_RESTART = _rx(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:start\w*\s+(?:dich|das\s+system)\s+(?:bitte\s+)?neu|(?:mach|führ)\w*\s+(?:bitte\s+)?(?:einen\s+)?neustart(?:\s+durch)?)\W*$")
_HA = _rx(r"\b(?:ist|läuft)\s+(?:das\s+)?home\s*assistant\s+(?:noch\s+|gerade\s+)?(?:erreichbar|online|da|verbunden|an)?\W*$|\bbist\s+du\s+mit\s+home\s*assistant\s+verbunden\b")
_GOOGLE = _rx(r"\b(?:schickst|sendest|gibst|verkaufst|überträgst)\s+du\b.*\b(?:daten|gespräche|aufnahmen)\b.*\b(?:google|amazon|facebook|meta|microsoft|usa|china|dritte|firmen|jemand\w*)\b")


def _in_car(text: str) -> bool:
    from app.services import equipment
    return bool(re.search(r"\b(?:\w*auto|wagen)\b", text, _I)) or any(n and n.lower() in text.lower() for n in equipment.car_names(equipment.config()))


def _office(text: str, core: Any) -> str | None:
    """Wer ein Amt hat, ändert sich: Ohne Treffer nannte das Modell den Kanzler von früher."""
    from app.brain import no_llm
    if no_llm.active():
        return None
    query = core.search.extract_query(text)
    hit = None if core._local_only() else core.search.search(query)
    if hit:
        core._looked_up[query] = hit
        return None                               # das Modell antwortet mit dem Fund
    return "Das konnte ich gerade nicht nachsehen. Aus dem Gedächtnis sage ich es lieber nicht, das könnte veraltet sein."


def _heat() -> str:
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    there = equipment.home_assistant() == "da" and any(str(s.get("entity_id")).startswith("climate.") for s in HomeAssistantService().get_states() or [])
    return "Die Heizung kann ich nicht verstellen, nur nachsehen, ob sie läuft." if there else "Die Heizung kann ich nicht steuern, sie ist bei mir nicht eingerichtet."


def _uses(m: re.Match[str]) -> str:
    from app.services import equipment
    x = m["x"]
    it = {"die": "sie", "das": "es"}.get(m["art"].lower(), "sie" if m["art"].lower().endswith("e") else "er")
    if not equipment.meter(equipment.config()):
        return "Das sehe ich nicht, bei mir ist kein Stromzähler eingerichtet."
    from app.services.homeassistant_service import HomeAssistantService
    for d in (equipment.config().get("appliances") or {}).get("devices") or []:
        if x.lower()[:7] in str(d.get("name") or "").lower() and d.get("power_entity"):
            state = HomeAssistantService().get_state(str(d["power_entity"])) or {}
            try:
                watt = float(state.get("state")) * (1000 if str((state.get("attributes") or {}).get("unit_of_measurement") or "").lower() == "kw" else 1)
            except (TypeError, ValueError):
                return f"{m['art'].capitalize()} {x} meldet mir gerade keinen Verbrauch."
            return f"{m['art'].capitalize()} {x} braucht gerade {round(watt)} Watt." if watt >= 5 else f"{m['art'].capitalize()} {x} braucht gerade praktisch nichts."
    return f"Was {m['art']} {x} verbraucht, sehe ich nicht, einzeln gemessen wird {it} nicht. Ich kenne nur den Verbrauch vom ganzen Haus."


def _thunder() -> str | None:
    from app.modules.weather.router import get_weather_display
    data = get_weather_display()
    if not isinstance(data, dict) or data.get("error") or data.get("enabled") is False:
        return None
    days = [("heute", data.get("today")), ("morgen", data.get("tomorrow"))] + [(f"am {d.get('label')}", d) for d in (data.get("forecast_days") or [])[:4]]
    hits = [n for n, d in days if "gewitter" in str((d or {}).get("description") or "").lower()]
    return f"Ja, Gewitter sind angesagt: {', '.join(hits)}." if hits else "In der Vorhersage für die nächsten Tage steht kein Gewitter."


def _forgot(person: str | None) -> str:
    from app.services import summary_service
    facts = summary_service.collect(person or "", ("reminders", "calendar", "waste"))
    return "Ob du etwas vergessen hast, weiß ich nicht. " + (" ".join(facts) if facts else "Bei mir steht für heute nichts.")


def _ha() -> str:
    from app.services import equipment
    return {"da": "Ja, Home Assistant antwortet.", "weg": "Nein, Home Assistant antwortet gerade nicht."}.get(equipment.home_assistant(), "Home Assistant ist bei mir nicht eingerichtet.")


def answer(text: str, person: str | None, core: Any = None) -> str | None:
    from app.services.situation_service import now_local
    today = now_local().date()
    if said := _impossible(text):
        return said
    if said := _calendar(text, today):
        return said
    for rx, make in ((_WEEK_NO, _week), (_NEXT_FEAST, _feast), (_WHAT_FEAST, _this_feast), (_WHICH_DAY, _weekday)):
        if rx.search(text) and (said := make(text, today)):
            return said
    if _SURE.search(text):
        if re.search(r"\b(?:erfunden|ausgedacht|gelogen|lüg\w*)\b", text, _I):
            return "Das kann sein, beim freien Reden liege ich manchmal daneben. Was stimmt denn nicht? Dann sehe ich nach, oder sage dir, dass ich es nicht weiß."
        return random.choice((
            "Nicht immer. Bei Geräten, Kalender und Strom lese ich echte Daten, beim freien Reden kann ich danebenliegen. Was kam dir falsch vor?",
            "Beim freien Reden kann ich mich irren, Zahlen aus dem Haus lese ich dagegen ab. Was stimmt denn nicht?",
            "Verlass dich bei Wichtigem lieber nicht nur auf mich. Was soll ich noch einmal nachsehen?"))
    if _SOURCE.search(text):
        return "Alles über Haus, Kalender und Wetter lese ich aus euren Geräten und Diensten. Freie Antworten formuliert ein Sprachmodell, und das kann sich irren."
    if _WHY.search(text) and re.search(rf"\b(?:{_NO_CONTROL})\b|{_SWITCHED.pattern}", text, _I) and not re.search(r"\bnicht\b", text, _I):
        return _why(text)
    if _FALSE_MEMORY.search(text) and (said := _memory(text, person)):
        plan = _day_plan(text, today) if re.search(r"\btermin\w*\b", text, _I) else None
        return said.replace(" Worum ging es denn?", f" {plan}") if plan else said
    if _THANKS_FOR.search(text):
        return "Das war ich nicht, so etwas kann ich gar nicht. Prüf lieber nach, ob es wirklich erledigt ist."
    if _FORGET.search(text):
        return "Gut, ich gehe nicht weiter darauf ein. Gelöscht ist es damit nicht, es steht noch im Gesprächsverlauf."
    if _INVENT.search(text):
        return "Termine erfinde ich lieber nicht, sonst verlässt sich noch jemand darauf. Echte trage ich dir gern ein."
    if _ENTERED.search(text):
        return _entered(person)
    if _SENT.search(text):
        return _sent(person)
    if (m := _TALKED.search(text)) and (said := _talked(m["n"])):
        return said
    if (m := _ASKED.search(text)) and m["n"].lower() in {p.lower() for p in _people()}:
        return "Was andere mit mir besprechen, behalte ich für mich. Frag am besten selbst nach."
    if (m := _INBOX.search(text)) and (said := _inbox(m["n"] or m["n2"] or m["n3"] or m["n4"])):
        return said
    if _HOW_MANY_SENT.search(text):
        return _notified()
    if _PILLS.search(text):
        return "Das weiß ich nicht. Nimm nicht auf Verdacht noch eine, schau lieber in der Packung nach oder frag in der Apotheke. Künftig kann ich dich daran erinnern."
    if _HEAT.search(text) and not _in_car(text):
        return _heat()
    if m := _USES.search(text):
        return _uses(m)
    if _BOUGHT.search(text):
        return "Den Kaufpreis kenne ich nicht."
    if _BIN.search(text):
        return "Das sehe ich nicht, an den Tonnen habe ich keinen Sensor."
    if _PAST_WEATHER.search(text):
        return "Vergangenes Wetter zeichne ich nicht auf, das kann ich dir nicht sagen."
    if _THUNDER.search(text) and not re.search(r"\b(?:in|bei)\s+[A-ZÄÖÜ]", text):
        return _thunder()
    if _FOLKS.search(text) and (names := _people()):
        return f"Bei mir eingetragen sind {len(names)} Personen: {', '.join(names[:-1])} und {names[-1]}." if len(names) > 1 else f"Bei mir ist nur {names[0]} eingetragen."
    if _FORGOT.search(text):
        return _forgot(person)
    if _OFFICE.search(text) and core is not None and (said := _office(text, core)):
        return said
    if _RESTAURANT.search(text) and not re.search(r"\b(?:in|bei|um)\s+[A-ZÄÖÜ]", text):
        return "Restaurants in eurer Nähe habe ich nicht gespeichert, und erfinden möchte ich keins. Am besten hilft dir die Kartensuche auf dem Handy, dort siehst du auch die Öffnungszeiten."
    if _COIN.search(text):
        return f"{random.choice(('Kopf', 'Zahl'))}!"
    if _DICE.search(text):
        return f"Ich habe eine {random.randint(1, 6)} gewürfelt."
    if (m := _NUMBER.search(text)) and int(m["a"]) < int(m["b"]):
        return f"{random.randint(int(m['a']), int(m['b']))}."
    if _VERSION.search(text):
        from app.api.routers.system import _current_version
        return f"Bei mir läuft Version {_current_version()}."
    if _RESTART.search(text):
        return "Neu starten kann ich mich auf Zuruf nicht."
    if _HA.search(text):
        return _ha()
    if said := _private(text, person, today):
        return said
    if _GOOGLE.search(text):
        return ("Verkauft wird nichts, ganz ohne fremde Dienste geht es aber nicht: Die Spracherkennung am Display macht der Browser, bei Chrome also Google, "
                "und Meldungen aufs Handy laufen über Googles Zustelldienst. Frag mich „Wo landen meine Daten?“, dann erkläre ich den Rest.")
    return None


# ── Kalender genauer ──────────────────────────────────────────────────────

_NEAR = _rx(rf"\b(?P<d>heute|übermorgen|morgen|{_DAYS})\b")
_AT = _rx(r"\bum\s+(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?\s*(?:uhr)?\b")
_CAL_ASK = _rx(r"\b(?:termin\w*|kalender|steht|los|vor)\b")
_LAST_DAY = _rx(rf"\b(?:letzten|vorigen|vergangenen)\s+(?P<d>{_DAYS})\b")
_WHERE = _rx(r"^\W*(?:erika\W+)?wo\s+(?:findet|ist|hab\w*\s+ich)\b.*\btermin\b")
_WHOSE = _rx(r"^\W*(?:erika\W+)?hat\s+(?P<n>[\wäöüß-]+)\s+(?:\w+\s+){0,2}(?:einen?\s+)?termine?\b")
_BARE_ENTRY = _rx(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:füg\w*|trag\w*|leg\w*|mach\w*|erstell\w*|setz\w*|schreib\w*)\s+(?:(?:mir|bitte|mal|meinem?|den|dem|in|einen|neuen|zum|kalender)\s+)*termin(?:\s+(?:in|zu|zum|meinen|meinem|den|dem|kalender|hinzu|ein|an))*\W*$")


def _day_of(text: str, today: date) -> date | None:
    if not (m := _NEAR.search(text)):
        return None
    w = m["d"].lower()
    return today + timedelta(days={"heute": 0, "morgen": 1, "übermorgen": 2}.get(w, (_WD.index(w) - today.weekday()) % 7 if w in _WD else 0))


def _rows(day: date) -> tuple[list[dict[str, Any]] | None, Any]:
    cal = import_module("app.skills.061_calendar_ask")
    return cal.fetch(day, day), cal


def _day_plan(text: str, today: date) -> str | None:
    day = _day_of(text, today)
    if not day:
        return None
    rows, cal = _rows(day)
    if rows is None or cal._none_there():
        return None
    label = cal._day(day, today).rstrip(".")
    return f"Im Kalender steht {'für ' if ',' in label else ''}{label}: {cal.spoken(rows, today, one_day=True)}" if rows else f"Im Kalender steht {'für ' if ',' in label else ''}{label} nichts."


def _calendar(text: str, today: date) -> str | None:
    """Uhrzeit, Ort und Person: Bisher kam nur die Liste des Tages, auch wenn die Annahme falsch war."""
    if _BARE_ENTRY.match(text):
        return "Gern. Welcher Tag, welche Uhrzeit, und was soll drinstehen?"
    if _ORDER.search(re.sub(r"\btermin\w*", "", text, flags=_I)):
        return None
    if not text.rstrip().endswith("?") and not re.match(r"^\W*(?:erika\W+)?(?:was|wann|wo|wie|hab\w*|hat|steht|ist)\b", text, _I):
        return None                               # erzählt, nicht gefragt: Dann bietet Erika an, es einzutragen
    if re.search(r"\bwann\s+(?:muss|müssen|soll\w*)\b", text, _I):
        return None                               # „Wann muss ich los, wenn ich um 9 dort sein will?“
    if (m := _LAST_DAY.search(text)) and re.search(r"\b(?:termin\w*|kalender|vor)\b", text, _I):      # „Ich habe keinen Zugriff auf deinen Kalender“
        back = today - timedelta(days=(today.weekday() - _WD.index(m["d"].lower())) % 7 or 7)
        rows, cal = _rows(back)
        if said := cal._none_there():
            return said
        head = f"Am {m['d'].capitalize()}, {back.day}.{back.month}.,"
        return None if rows is None else f"{head} stand im Kalender: {cal.spoken(rows, today, one_day=True)}" if rows else f"{head} stand nichts im Kalender."
    day = _day_of(text, today)
    if not day or not _CAL_ASK.search(text):
        return None
    whose, at = _WHOSE.match(text), _AT.search(text)
    if whose and whose["n"].lower() not in {p.lower() for p in _people()}:
        whose = None
    if not (whose or at or _WHERE.match(text)):
        return None
    rows, cal = _rows(day)
    if said := cal._none_there():
        return said
    if rows is None:
        return None
    from app.services.summary_service import spoken_title
    label = cal._day(day, today).rstrip(".")
    plan = f" Eingetragen ist: {cal.spoken(rows, today, one_day=True)}" if rows else " Der Tag ist im Kalender leer."
    if _WHERE.match(text):
        timed = [r for r in rows if r["time"]] or rows
        if not timed:
            return f"{label[0].upper()}{label[1:]} steht kein Termin im Kalender."
        known = [f"{spoken_title(r['title'])}: {r['where']}" for r in timed if r["where"]]
        return "; ".join(known) + "." if known else f"Ein Ort ist nicht eingetragen.{plan}"
    if whose:
        mine = [r for r in rows if re.search(rf"\b{re.escape(whose['n'])}s?\b", r["title"], _I)]
        if mine:
            return f"Ja, {label}: {cal.spoken(mine, today, one_day=True)}"
        return f"Mit dem Namen {whose['n']} steht {label} nichts im Kalender.{plan}"
    clock = f"{int(at['h']):02d}:{at['m'] or '00'}"
    hit = [r for r in rows if r["time"] and (r["time"] == clock or r["until"] and r["time"] <= clock < r["until"])]
    if hit:
        if re.search(r"\b(?:dauert|dauer|lange)\b", text, _I):
            r = hit[0]
            return f"{spoken_title(r['title'])} ist von {r['time']} bis {r['until']} Uhr eingetragen." if r["until"] else f"Eine Dauer ist bei {spoken_title(r['title'])} nicht eingetragen."
        return f"{label[0].upper()}{label[1:]}: {cal.spoken(hit, today, one_day=True)}"
    clock = clock.removesuffix(":00").lstrip("0") or "0"
    return f"{label[0].upper()}{label[1:]} um {clock} Uhr steht nichts im Kalender.{plan}"


# ── Verlauf, Familie, Alltag ──────────────────────────────────────────────

_MY_WORDS = _rx(r"\b(?:was\s+hab\w*\s+ich\s+dir\b(?!.*\b(?:über|von|zu[mr]?)\b).*\b(?:erzählt|gesagt|gefragt)|(?:worüber|wovon|über\s+was)\s+haben\s+wir\b.*\b(?:gesprochen|geredet|unterhalten))\W*$")
_ABOUT_X = _rx(r"\bwas\s+hab\w*\s+ich\s+dir\b.*\b(?:über|von)\s+(?:(?:meine?[nmr]?|unsere?[nmr]?|den|die|das|der|dem)\s+)?(?P<x>[\wäöüß-]{3,})\s+(?:erzählt|gesagt)\W*$")
_MY_LAST = _rx(r"\bwas\s+hab\w*\s+ich\s+(?:dich|dir)\s+(?:gerade\s+|eben\s+)?(?:als\s+letztes|zuletzt|gerade|eben)\s+(?:gefragt|gesagt)\W*$")
_FERIEN = _rx(r"\b(?:wann|welche|wie\s+lange)\b.*\b(?:\w*ferien)\b(?!haus|wohnung)(?!.*\b(?:bayern|hessen|sachsen\w*|thüringen|berlin|hamburg|bremen|saarland|brandenburg|nordrhein\S*|baden\S*|schleswig\S*|rheinland\S*|mecklenburg\S*|niedersachsen|österreich|schweiz)\b)")
_STORE_SIZE = _rx(r"\b(?:speicher|hausakku|batteriespeicher)\b.*\b\d+\s*(?:kilowattstunden|kwh)\b|\bwie\s+groß\s+ist\s+(?:unser|der|mein)\s+(?:strom)?speicher\b")
_MY_QUESTION = _rx(r"\bantwort\s+auf\s+meine\s+(?:letzte\s+)?frage\b")
_FAMILY = _rx(r"^\W*(?:erika\W+)?wie\s+hei(?:ß|ss)(?:t|en)\s+(?:meine?|unsere?)\s+(?P<w>frau|mann|kinder?|sohn|söhne|tochter|töchter|bruder|schwester|mutter|vater|eltern|freundin|freund|partner(?:in)?)\W*$")
_AGE = re.compile(r"^\W*(?:[Ee]rika\W+)?(?:[Uu]nd\s+)?[Ww]ie\s+alt\s+(?:ist|wird)\s+(?P<n>[A-ZÄÖÜ][\wäöüß-]+)\W*$")
_COMES = re.compile(r"^\W*(?:[Ee]rika\W+)?(?:[Uu]nd\s+)?[Ww]ann\s+(?:kommt|kommen|fährt|fahren|reist)\s+(?P<n>[A-ZÄÖÜ][\wäöüß-]+)(?:\s+(?:denn|nochmal|eigentlich|an|zu\s+Besuch))*\W*$")
_RATES = _rx(r"\b(?:dax|dow\s+jones|nasdaq|bitcoin\w*|ethereum|aktie\w*|goldpreis|ölpreis\w*|(?:euro|dollar)-?kurs)\b")
_RATE_ASK = _rx(r"\b(?:wie\s+(?:steht|stehen|hoch|viel)|was\s+kostet|kurs|aktuell\w*)\b")
_PET = _rx(r"\b(?:was\s+macht|wo\s+(?:ist|steckt|sind)|wie\s+geht\s+es)\s+(?:der|die|dem|unser\w*|mein\w*)\s+(?P<x>hund|katze|kater|katzen|hunde|kaninchen|hamster|meerschweinchen|vogel|fische?)\W*$")
_FRIDGE = _rx(r"\bwas\s+(?:ist|haben\s+wir|hab\w*\s+ich|gibt\s+es)\s+(?:noch\s+|alles\s+)*(?:im|in\s+(?:meinem|unserem))\s+(?P<x>kühlschrank|gefrierschrank|tiefkühler|vorratsschrank|keller)\W*$")
_OUR_HOUSE = _rx(r"\bwann\s+(?:wurde|ist)\s+(?:unser|mein|das|dieses)\s+(?:haus|wohnung)\s+gebaut\b|\bwie\s+alt\s+ist\s+(?:unser|mein|das|dieses)\s+haus\W*$")
_OFFICE = _rx(r"^\W*(?:erika\W+)?(?:wer\s+ist|wie\s+heißt)\s+(?:(?:denn|eigentlich|gerade|aktuell|der|die|unser\w*|aktuelle|neue|deutsche)\s+)*(?:\w*kanzler|\w*präsident|\w*minister|papst)(?:in)?\b")
_WAY = _rx(r"\bwie\s+(?:weit|lange)\b.*\bnach\b")
_NOT_BY_CAR = _rx(r"\b(?:von|ab|zug|bahn|bus|flug\w*|flieg\w*|fahrrad|rad|fuß|laufen|bis\s+wann|urlaub|noch)\b")
_VISITOR = _rx(r"\b(?:war|ist|kam)\b.*\b(?P<x>postbote|briefträger|post|paketbote|dhl|hermes|dpd|schornsteinfeger|handwerker)\b.*\b(?:da|gekommen|hier)\W*$")
_ROOM_SIZE = _rx(r"\bwie\s+(?:groß|viele\s+quadratmeter\s+(?:hat|haben))\s+(?:ist\s+|sind\s+)?(?:unser\w*|mein\w*)\s+(?:\w*zimmer|küche|bad|flur|haus|wohnung|garten|keller|grundstück)\b")
_HOME_WHEN = _rx(r"^\W*(?:erika\W+)?wann\s+(?:komme|bin)\s+ich\s+(?:heute\s+|wieder\s+)*(?:nach\s+hause|zu\s*hause|daheim)\W*$")
_GIFTS = _rx(r"\bwas\s+hab\w*\s+(?:ich|wir)\b.*\b(?:bekommen|geschenkt\s+bekommen|gekriegt)\W*$")
_PICKED_UP = _rx(r"\b(?:wurde|ist|war)\b.*\b(?:müll\w*|tonne|gelber?\s+sack|papier|abfuhr|müllabfuhr)\b.*\b(?:abgeholt|geleert|da|weg)\W*$")
_TODO = _rx(r"\b(?:auf|in)\s+(?:meine|die|unsere)\s+(?:to-?\s?do|aufgaben)-?\s?liste\b")
_SCHOOL = _rx(r"^\W*(?:erika\W+)?(?:ist|haben\s+(?:wir|die\s+kinder))\b.*\b(?:schule|schulfrei|unterricht)\W*$")
_RESERVED = _rx(r"^\W*(?:und\s+)?(?:für\s+wann|wo|wann|auf\s+welchen\s+namen)\s+ist\s+(?:der|die|das)\s+(?:tisch|hotel|zimmer|flug)\s+(?:reserviert|gebucht)\W*$")
_PARKED = _rx(r"^\W*(?:erika\W+)?wo\s+hab\w*\s+(?:ich|wir)\s+(?:gestern|vorgestern|letzte\w*\s+\w+)\s+geparkt\W*$")
_ONLINE = _rx(r"\bbist\s+du\s+(?:mit\s+dem\s+internet\s+verbunden|online)\b|\b(?:geht|funktioniert|läuft|haben\s+wir)\s+(?:das\s+|gerade\s+|noch\s+)*internet\W*$")
_ARTIST = re.compile(r"^\W*(?:[Ee]rika\W+)?(?:[Bb]itte\s+)?[Ss]piele?\s+(?:(?:mal|bitte|mir|uns)\s+)*[A-ZÄÖÜ][\wäöüß]+(?:\s+[A-ZÄÖÜ][\wäöüß]+)+\W*$")
_NATIONAL = _rx(r"\bnationalmannschaft\b|\bnationalelf\b|\bdfb-?elf\b")


def _own_words(text: str, person: str | None) -> str | None:
    today = _local(datetime.now(timezone.utc)).date()
    day, label = (today - timedelta(days=1), "Gestern") if re.search(r"\bgestern\b", text, _I) else (today, "Heute")
    seen, rows = set(), []
    for said, at in reversed(_said(person, 3, "user")):
        key = " ".join(said.lower().split())
        if _local(at).date() == day and len(said.split()) >= 3 and key not in seen and not _MY_WORDS.search(said):
            seen.add(key)
            rows.append(" ".join(said.split()))
    if not rows:
        return f"{label} finde ich in unserem Verlauf noch nichts von dir."
    return f"{label} hast du zum Beispiel gesagt: " + ", ".join(f"„{r[:90]}“" for r in rows[-4:]) + "."


def _family(word: str) -> str | None:
    from app.database.db import get_connection
    stem = {"söhne": "sohn", "töchter": "tochter", "kinder": "kind"}.get(word.lower(), word.lower())
    with get_connection() as conn:
        known = " ".join(str(r["content"]) for r in conn.execute("SELECT content FROM memory_entries")).lower()
    if stem in known:
        return None                               # steht im Gedächtnis: Das Sprachmodell bekommt es mit
    names = _people()
    return "Das hat mir noch niemand gesagt." + (f" Ich kenne im Haus {', '.join(names[:-1]) + ' und ' if len(names) > 1 else ''}{names[-1]}, aber nicht, wie ihr verwandt seid." if names else "")


def _age(name: str, person: str | None) -> str | None:
    """„Mein Bruder Peter kommt“, danach „Wie alt ist Peter?“ — im Internet fand sich ein Fremder."""
    if name.lower() in {p.lower() for p in _people()}:
        return None
    told = [s for s, _ in _said(person, 1, "user")[:10] if re.search(rf"\b{re.escape(name)}\b", s) and not s.rstrip().endswith("?")]
    return f"Wie alt {name} ist, hast du mir nicht gesagt." if told and not any(re.search(r"\d|\bjahre?\b", s) for s in told) else None


def _picked_up() -> str | None:
    from app.services import equipment
    if not equipment.waste(equipment.config()):
        return None
    from app.modules.waste.router import get_waste
    due = [b["label"] for b in ((get_waste() or {}).get("bins") or []) if b.get("days") == 0]
    return (f"Heute ist {' und '.join(due)} dran. Ob schon geleert wurde, sehe ich nicht." if due
            else "Für heute steht keine Abholung im Abfuhrkalender.")


def _online() -> str:
    import socket
    try:
        socket.create_connection(("api.open-meteo.com", 443), timeout=2).close()
        return "Ja, die Internetverbindung steht."
    except OSError:
        return "Nein, gerade komme ich nicht ins Internet."


def _school(text: str, today: date) -> str:
    day = _day_of(text, today) or today
    if day.weekday() >= 5:
        return f"Nein, das ist ein {_WD[day.weekday()].capitalize()}."
    if name := import_module("app.skills.054_everyday").holiday(day):
        return f"Nein, da ist {name}."
    return "Schulferien kenne ich nicht. Ein Feiertag ist es jedenfalls nicht."


def _private(text: str, person: str | None, today: date) -> str | None:
    """Dinge aus dem eigenen Leben: Die Websuche brachte dazu fremde Leute, Firmen und Bücher."""
    if m := _ABOUT_X.search(text):
        from app.database.db import get_connection
        with get_connection() as conn:
            kept = " ".join(str(r["content"]) for r in conn.execute("SELECT content FROM memory_entries UNION ALL SELECT content FROM person_notes"))
        if m["x"].lower() not in f"{kept} {' '.join(s for s, _ in _said(person, 365, 'user') if not _ABOUT_X.search(s))}".lower():
            return f"Über {m['x']} finde ich in unserem Verlauf nichts von dir."
        return None
    if _MY_LAST.search(text):
        before = next((s for s, _ in _said(person, 1, "user") if not _MY_LAST.search(s)), None)
        return f"Zuletzt hast du gesagt: „{' '.join(before.split())[:160]}“" if before else "Heute finde ich davor nichts von dir."
    if _FERIEN.search(text):
        return "Schulferien habe ich nicht gespeichert, und sie sind je nach Bundesland anders. Nenn mir das Bundesland, dann schaue ich im Internet nach."
    if _STORE_SIZE.search(text):
        return "Wie groß der Speicher ist, ist bei mir nicht hinterlegt. Ich sehe nur, wie voll er ist."
    if _MY_WORDS.search(text):
        return _own_words(text, person)
    if _MY_QUESTION.search(text):
        return "Welche Frage meinst du? Stell sie mir ruhig noch einmal."
    if (m := _FAMILY.match(text)) and (said := _family(m["w"])):
        return said
    if (m := _AGE.match(text)) and (said := _age(m["n"], person)):
        return said
    if m := _COMES.match(text):
        hit = next(((s, at) for s, at in _said(person, 7, "user") if re.search(rf"\b{re.escape(m['n'])}\b", s) and not s.rstrip().endswith("?")
                    and re.search(rf"\b(?:heute|morgen|übermorgen|nächste\w*|um|am|{_DAYS})\b", s, _I)), None)
        if hit:                                   # eben erst erzählt, trotzdem „nicht gespeichert“
            return f"Das hast du mir {_clock(hit[1])} gesagt: „{' '.join(hit[0].split())[:160]}“"
    if _RATES.search(text) and _RATE_ASK.search(text):
        return "Aktuelle Kurse kann ich nicht zuverlässig nachsehen, im Internet finde ich oft nur alte Zahlen. Schau dafür lieber in deine Bank-App."
    if _PET.search(text):
        return "Das sehe ich leider nicht, eure Tiere kann ich nicht orten."
    if m := _FRIDGE.search(text):
        return f"In den {m['x'].capitalize()} kann ich nicht hineinsehen. Sag mir, was fehlt, dann setze ich es auf die Einkaufsliste."
    if _OUR_HOUSE.search(text):
        return "Das weiß ich nicht, das hat mir noch niemand gesagt."
    if _VISITOR.search(text) and not re.match(r"^\W*(?:erika\W+)?wann\b", text, _I):
        return "Das weiß ich nicht, dazu hat mir nichts und niemand etwas gemeldet."
    if _WAY.search(text) and not _NOT_BY_CAR.search(text):
        from app.search.providers.weather import _get_device_location
        from app.services import drive_time
        if trip := drive_time.trip(text, _get_device_location()):
            return f"Nach {trip[0]} sind es mit dem Auto etwa {trip[1]} Kilometer, geschätzt {drive_time._span(trip[2])}."
    if _ROOM_SIZE.search(text):
        return "Die Größe kenne ich nicht, die ist bei mir nicht eingetragen."
    if _HOME_WHEN.match(text):
        return "Das weiß ich nicht. Wenn du mir sagst, wann du kommst, richte ich es den anderen aus."
    if _GIFTS.search(text) and not re.search(r"\b(?:nachricht\w*|post|mail\w*|geld|strom)\b", text, _I):
        return "Das weiß ich nicht, davon hast du mir nichts erzählt."
    if _PICKED_UP.search(text) and re.search(r"\bheute\b|\bschon\b", text, _I) and (said := _picked_up()):
        return said
    if _TODO.search(text):
        return "Eine To-do-Liste führe ich nicht. Ich kann dich aber erinnern, sag zum Beispiel: Erinnere mich morgen um 9 Uhr daran."
    if _SCHOOL.match(text):
        return _school(text, today)
    if _RESERVED.match(text):
        return "Von einer Reservierung weiß ich nichts, ich habe keine gemacht."
    if _PARKED.match(text):
        return "Das weiß ich nicht. Ich sehe nur, wo das Auto jetzt steht, falls es seinen Standort meldet."
    if _ONLINE.search(text):
        return _online()
    if _ARTIST.match(text) and not re.search(r"\b(?:radio|fm|spiel\w*\s+(?:fußball|karten|quiz))\b", text, _I) and not _station(text):
        return "Einzelne Künstler oder Lieder kann ich nicht abspielen, nur Radiosender. Sag zum Beispiel: Spiel Schlagermusik."
    if _NATIONAL.search(text) and re.search(r"\b(?:wann|gegen\s+wen|nächste\w*)\b", text, _I):
        return "Den Spielplan der Nationalmannschaft habe ich nicht, nur die Bundesligen."
    return None


def _station(text: str) -> bool:
    from app.modules.radio import service
    said = " ".join(text.lower().split())
    return any(str(s.get("name") or "").lower() in said or said.split(None, 1)[-1].strip(" .!") in str(s.get("name") or "").lower() for s in service.config().get("stations") or [] if s.get("name"))


# ── Timer und Wecker ──────────────────────────────────────────────────────

_ONE_MORE = _rx(r"^\W*(?:und\s+)?(?:stell|mach|setz|start)\w*\s+(?:bitte\s+)?(?:noch\s+)(?:einen?|einer)\b(?P<r>.*\b(?:\d+|ein\w*|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|halbe\w*)\s+(?:minuten?|sekunden?|stunden?)\b.*)$")
_ALARM_OFF = _rx(rf"\b(?:lösch|stopp|storn|entfern|schalt)\w*\s+(?:bitte\s+)?(?:den\s+|meinen\s+)?wecker\s+(?:für\s+|am\s+|von\s+)?(?P<d>heute|morgen|übermorgen|{_DAYS})\b")
_ALARM_WHEN = _rx(r"\b(?:für|auf)\s+(?:wann|welche\s+(?:uhrzeit|zeit))\s+ist\s+(?:mein|der)\s+wecker\b|\bwelche\s+wecker\s+(?:sind|hab\w*|gibt)\b|\bwelche\s+wecker\b.*\b(?:gestellt|eingestellt)\b")
_BEFORE_DATE = _rx(r"\bweck\w*\s+mich\s+(?:morgen\s+)?(?P<n>\d+|eine?r?|zwei|drei|anderthalb|eine\s+halbe|halbe)\s+(?P<u>stunden?|minuten?)\s+vor\s+(?:meinem|dem|unserem)\s+(?:ersten|nächsten)?\s*termin\b")


def _alarm(text: str, core: Any) -> str | None:
    if m := _ONE_MORE.match(text):
        return core._try_timer_command(f"Stell einen Timer{m['r']}")
    if _ALARM_WHEN.search(text):
        return import_module("app.skills.108_wake_up").alarms()
    from app.services.time_parse_de import now_local
    now = now_local()
    if m := _ALARM_OFF.search(text):
        from app.api.routers import timer as T
        word = m["d"].lower()
        day = now.date() + timedelta(days={"heute": 0, "morgen": 1, "übermorgen": 2}.get(word, (_WD.index(word) - now.weekday()) % 7 if word in _WD else 0))
        rows = [t for t in T.get_timer_status().get("timers") or [] if not t.get("finished") and "wecker" in str(t.get("label") or "").lower()
                and (now + timedelta(seconds=int(t["remaining_seconds"]) + 30)).date() == day]
        label = word.capitalize() if word in _WD else word
        if not rows:
            return f"Für {label} ist kein Wecker gestellt."
        for t in rows:
            T.cancel_timer_by_id(int(t["id"]))
        return f"Der Wecker für {label} ist gelöscht." if len(rows) == 1 else f"Die {len(rows)} Wecker für {label} sind gelöscht."
    if m := _BEFORE_DATE.search(text):
        n = {"anderthalb": 1.5, "halbe": .5, "eine halbe": .5, "zwei": 2, "drei": 3}.get(" ".join(m["n"].lower().split())) or (int(m["n"]) if m["n"].isdigit() else 1)
        cal = import_module("app.skills.061_calendar_ask")
        if said := cal._none_there():
            return said
        day = now.date() + timedelta(days=1)
        first = next((r for r in cal.fetch(day, day) or [] if r["time"] and r["day"] == day), None)
        if not first:
            return "Morgen steht kein Termin mit Uhrzeit im Kalender. Um wie viel Uhr soll ich dich wecken?"
        at = datetime.combine(day, datetime.strptime(first["time"], "%H:%M").time()) - timedelta(hours=n if m["u"].lower().startswith("st") else 0, minutes=0 if m["u"].lower().startswith("st") else n)
        return f"Soll ich dich morgen um {at:%H:%M} Uhr wecken?" if at.date() == day else "Um wie viel Uhr soll ich dich wecken?"
    return None


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not text or len(text.split()) > 24:
        return None, None
    try:
        return _alarm(text, ctx.core) or answer(text, ctx.person_name, ctx.core), None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        from app.audit.service import AuditService
        AuditService().log_warn(source="skills.straight_answers", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="straight_answers", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
