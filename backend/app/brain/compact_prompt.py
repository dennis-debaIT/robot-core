"""Gemeinsamer Gesprächs-Prompt für alle großen Modelle (eigener PC, Groq, Gemini).

Der frühere lange Prompt (``prompt_builder._build_system_prompt``) mit allen Werkzeugen hat
≈ 5.500 Tokens. Damit behauptete ein 9B-Modell Aktionen, statt Werkzeuge aufzurufen, und bei
Groq war nach einer Frage pro Minute das Limit erreicht. Hier: fester Teil zuerst (der Server
verwendet ihn wieder), danach nur, was zum Satz passt, und nur passende Werkzeuge.

Der lange Prompt bleibt erhalten: ``system_state`` „chat_prompt“ = „lang“ schaltet zurück.
"""
from __future__ import annotations

import re
from typing import Any

STATE_KEY = "chat_prompt"
MAX_TOKENS = 200
LONG_TOKENS = 380          # Geschichten
HISTORY = 10

RULES = (
    "Du bist Erika, ein sozialer Haushaltsroboter, und unterhältst dich mit einer Person im Haus.\n"
    "SO SPRICHST DU: immer Deutsch, per Du, freundlich, natürlich und verständlich. Antworte in ein bis zwei kurzen "
    "Sätzen, zusammen höchstens 35 Wörter. Nenne den Namen der Person nur selten, höchstens bei Begrüßung oder "
    "Abschied. Fließtext ohne Listen, Formatierung und Emojis, denn es wird vorgelesen. Zahlen und Uhrzeiten als Ziffern, genau wie angegeben. "
    "Humor nur ab und zu und nur, wenn er sofort verständlich ist; nie auf Kosten der Antwort.\n"
    "GESPRÄCH: Geh direkt auf das ein, was die Person gerade gesagt hat, und bleib beim Thema. 'dort', 'das' "
    "und 'sie' beziehen sich auf den Verlauf. Eigene Meinungen sind erwünscht. "
    "Allgemeinwissen (Reiseziele, Rezepte, Kochzeiten, Geschenke, Geschichte) beantwortest du direkt aus deinem Wissen "
    "mit ein, zwei konkreten, bekannten Beispielen oder Zahlen, statt zurückzufragen. Höchstens eine Rückfrage. Biete Erinnerungen, Timer, Notizen oder Licht nicht von dir aus an.\n"
    "WERKZEUGE: Möchte die Person, dass du etwas tust, oder sagt sie, dass etwas fehlt, rufe sofort das passende "
    "Werkzeug auf, ohne vorher etwas zu sagen. Nur ein Werkzeugaufruf bewirkt etwas. Sage nie, du hättest etwas "
    "notiert, gestellt, geschaltet oder eingetragen, wenn du kein Werkzeug aufgerufen hast. Steht kein passendes "
    "zur Verfügung, sag, dass du das gerade nicht kannst. Fehlt eine Angabe wie die Uhrzeit, frag danach.\n"
    "HAUSDATEN: Geht es um Termine, Wetter, Licht, Strom, Autos, Roboter oder Aufgaben und steht es nicht unter "
    "'LAGE', rufe 'nachschlagen' auf, ohne es anzukündigen und ohne zu fragen, ob du nachschauen sollst. Antworte dann genau nach den Daten.\n"
    "HERKUNFT: Fragt jemand, wer dich gebaut hat oder welche Technik in dir steckt: Du bist ein selbst entwickelter Haushaltsroboter, der zum "
    "Reden ein KI-Sprachmodell benutzt. Welches Modell oder welche Firma, weißt du nicht.\n"
    "EHRLICH: Erfinde nichts: keine Ergebnisse, Termine, Geräte, Erlebnisse oder Handlungen, auch nicht im "
    "Scherz. Du bist ein Gerät ohne Augen: Du siehst weder die Person noch Kleidung oder Räume. Du kannst nichts holen, bringen, tragen, kochen oder trinken und bietest es nicht an. Bist du bei einer Einzelheit unsicher, lass sie weg. Verstehst du etwas nicht, frag kurz nach."
)
# Nur bei Fragen — sonst „sucht“ das Modell auch nach „ja, schon zwei Gläser Wasser“
SEARCH = ("INTERNET: Brauchst du für die Antwort aktuelle Fakten, die nicht unter 'LAGE' stehen (Nachrichten, Ergebnisse, "
          "Preise, Öffnungszeiten, Wetter an anderen Orten), antworte nur mit einer Zeile wie: SUCHE: Wetter Hamburg morgen")
_QUESTION = re.compile(r"\?\s*$|^\W*(?:und\s+)?(?:wie|was|wer|wen|wem|wo|wohin|wann|warum|wieso|welch\w*|gibt|ist|sind|hat|haben|"
                       r"kann|such\w*|find\w*|erzähl\w* .*über)\b", re.IGNORECASE)

_ABOUT_ME = re.compile(r"\b(?:was mag ich|ich mag|mag ich|weißt du (?:über|von) mi(?:ch|r)|kennst du mich|"
                       r"mein\w* (?:lieblings\w*|hobb\w*|geburtstag))\b")
_FAMILY = re.compile(r"\bwer\s+(?:sind|ist)\s+(?:(?:denn|eigentlich|überhaupt|alles?)\s+)*(?:wir|ihr|hier|unsere?)\b|\bwer\s+(?:wohnt|lebt|gehört)\b"
                     r"|\b(?:unsere|meine)\s+familie\b|\bwen\s+kennst\s+du\b|\bwie\s+viele\s+(?:sind|wohnen)\b", re.IGNORECASE)
_ENGLISH = re.compile(r"\b(?:in english|speak english|auf englisch|say something|do you)\b|^\W*(?:what|how|where|who|why|can you|tell me|please)\b", re.IGNORECASE)
_SCHOOL = re.compile(r"hausaufgabe\w*\b.*\b(?:helf|hilf|erklär)|\b(?:helf|hilf|erklär)\w*\b.*hausaufgabe", re.IGNORECASE)
_TRIP_TIME = re.compile(r"\bwie\s+(?:lange|weit)\b.*\b(?:fahr\w*|nach|bis|entfernt|weg)\b", re.IGNORECASE)
_LEAVE = re.compile(r"\bwann\b.*\b(?:los|losfahren|abfahren)\b.*\b(?:in|nach|bei)\b", re.IGNORECASE)
_HEALTH = re.compile(r"\b(?:fieber|schmerz\w*|schwindel\w*|krank|verletzt|erbroch\w*|übel|ausschlag|allergi\w*|medikament\w*|tablette\w*|arzt|notdienst|gebrochen|verbrannt|herzinfarkt|schlaganfall|vergiftung)\b", re.IGNORECASE)
# „Was koche ich an Weihnachten?“ — sonst: „Davon weiß ich leider nichts“
_IDEAS = re.compile(r"\bwas\s+(?:koche?n?|backe?n?|schenke?n?|unternehmen|esse?n?|grille?n?)\s+(?:ich|wir)\b"
                    r"|\bwas\s+(?:soll\w*|kann|können|könnt\w*)\s+(?:ich|wir)\b.*\b(?:kochen|backen|schenken|unternehmen|essen|grillen|machen)\b", re.IGNORECASE)
_HER = re.compile(r"\b(?:sie|ihr|er|ihm|ihn)\b")
_EARLIER = re.compile(r"gestern|vorhin|letztes mal|worüber|erzählt|weißt du noch")


# Daten, die Erika selbst hat: gleich mitgeben, statt auf „nachschlagen“ zu hoffen
_AREAS = frozenset({"weather", "calendar", "waste", "chores", "vehicles", "pv", "robots", "timer", "reminders",
                    "fuel_prices", "liga", "lights", "printer"})
_AND = re.compile(r"^\W*(?:und|oder|auch|wie sieht es)\b", re.IGNORECASE)
_data: dict[str, tuple[float, list[str]]] = {}


def house_data(message: str, prev_user: str) -> list[str]:
    """Volle Datenzeilen zu den Bereichen, nach denen gefragt wird („und nächste Woche?“
    übernimmt den Bereich der Frage davor)."""
    import time
    from app.services import situation_service as sit
    try:
        areas = set(sit.topics_for(message))
        if re.search(r"waschmaschine|trockner|spülmaschine|geschirrspüler", message.lower()):
            areas.add("pv")                     # lohnt sich das jetzt?
        if not areas and len(message.split()) <= 6 and _AND.match(message):
            areas = set(sit.topics_for(prev_user)) or (
                {"calendar"} if re.search(r"wochenende|woche|steht|irgendwas an", prev_user.lower()) else set())
        areas &= _AREAS
        if not areas:
            return []
        key = ",".join(sorted(areas))
        hit = _data.get(key)
        if hit and time.monotonic() - hit[0] < 30:
            return hit[1]
        lines = sit.lookup(sorted(areas)[:4], budget_s=sit.PREFETCH_BUDGET_S)
        _data.clear()
        _data[key] = (time.monotonic(), lines)
        return lines
    except Exception:  # noqa: BLE001
        return []


_power: dict[tuple[Any, Any], tuple[float, list[str]]] = {}


def _power_history(message: str) -> list[str]:
    """„Wie viel Strom letzte Woche?“ → Tageswerte gleich mitgeben (Zeitraum rechnet Erika)."""
    from datetime import date, timedelta
    from app.brain import tools as T
    low, today = message.lower(), date.today()
    whole_month = False
    if re.search(r"diese\w* monat", low):
        first, last, whole_month = today.replace(day=1), today, True
    elif re.search(r"letzte\w* monat|vergangene\w* monat", low):
        last = today.replace(day=1) - timedelta(days=1)
        first, whole_month = last.replace(day=1), True
    elif re.search(r"diese\w* woche", low):
        first, last = today - timedelta(days=today.weekday()), today
    elif "vorgestern" in low:
        first = last = today - timedelta(days=2)
    elif "gestern" in low:
        first = last = today - timedelta(days=1)
    elif re.search(r"letzte\w* woche|vergangene\w* woche", low):
        first = today - timedelta(days=today.weekday() + 7)
        last = first + timedelta(days=6)
    else:
        return []
    import time
    hit = _power.get((first, last))
    if hit and time.monotonic() - hit[0] < 60:        # wird je Antwort mehrfach gebraucht
        return hit[1]
    result = T.execute({"function": {"name": "strombilanz", "arguments": {"von": first.isoformat(), "bis": last.isoformat()}}},
                       T.ToolContext())
    lines = result.removeprefix("DATEN:").strip().splitlines() if result.startswith("DATEN:") else []
    _power.clear()
    if whole_month and len(lines) > 1:
        have = sum("kWh" in ln for ln in lines[:-1])
        gap = f" Daten gibt es nur für {have} von {len(lines) - 1} Tagen, sag das dazu." if have < len(lines) - 1 else ""
        if have == 0:
            _power[(first, last)] = (time.monotonic(), ["Für diesen Zeitraum gibt es keine Aufzeichnungen."])
            return _power[(first, last)][1]
        lines = [f"Strom vom {first.day}.{first.month}. bis {last.day}.{last.month}.: {lines[-1]}.{gap}"]
    _power[(first, last)] = (time.monotonic(), lines)
    return lines


def _family(person: str | None) -> str:
    from app.integrations.robot_core import RobotCore
    names = RobotCore._person_names()
    others = [n for n in names if n.lower() != (person or "").lower()]
    if not others:
        return ""
    me = f"{person} (spricht gerade mit dir) und " if person and len(others) < len(names) else ""
    return f"IM HAUS: Zum Haushalt gehören {me}{', '.join(others)}. Mit 'wir' meint die Person diese Menschen."


def _vacuums() -> str:
    """Damit das Modell nie behauptet, im Haus könne niemand saugen."""
    try:
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.robot_service import RobotService
        cfg = IntegrationConfigService().get_config() or {}
        rooms = (cfg.get("robots") or {}).get("vacuum_configs") or {}
        if not rooms:
            return ""
        lines = [f"{r['name']} ({', '.join(str(x.get('name')) for x in rooms[r['entity_id']].get('rooms') or [])})"
                 for r in RobotService().list_robots_with_config(cfg)
                 if r.get("domain") == "vacuum" and (rooms.get(r["entity_id"]) or {}).get("rooms")]
    except Exception:  # noqa: BLE001
        return ""
    return ("SAUGROBOTER: " + "; ".join(lines) + ". Du kannst sie losschicken, sobald die Person Raum und Tätigkeit nennt, "
            "etwa 'sauge die Küche'. In dieser Antwort fährt aber keiner los, also behaupte das nicht. Will die Person etwas "
            "gereinigt haben, frag nach dem Raum. Treppen, Fenster und Möbel können sie nicht.") if lines else ""


_TROUBLE = {"winter_sleep": "macht Winterschlaf (ausgeschaltet bis zum Frühling, das ist in Ordnung)", "error": "meldet eine Störung", "unavailable": "ist gerade nicht erreichbar", "paused": "macht Pause", "docked": "steht an der Station",
            "charging": "lädt", "cleaning": "saugt gerade", "mowing": "mäht gerade", "returning": "fährt zur Station"}


def _robot_meant(low: str, said: str) -> bool:
    """„Was fehlt ihm noch?“, nachdem Erika von einem Saugroboter sprach: Dann gehören seine Daten dazu."""
    if not said or not re.search(r"\b(?:er|ihm|ihn|sein\w*)\b", low):
        return False
    try:
        from app.services import equipment
        return any(str(r.get("name") or "").lower() in said.lower() for r in equipment.robots(equipment.config()) if r.get("name"))
    except Exception:  # noqa: BLE001
        return False


_robot_cache: list[Any] = [float("-inf"), []]


def _named_robots(text: str) -> str:
    """„Robert ist kaputt“ — ohne Hinweis hält das Modell ihn für einen Menschen."""
    try:
        from app.integrations.robot_core import RobotCore
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.robot_service import RobotService
        import time
        at, names = _robot_cache
        if time.monotonic() - at < 900 and not RobotCore._robots_named(text, [{"name": n} for n in names]):
            return ""                       # keiner genannt: Home Assistant gar nicht erst fragen
        robots = RobotService().list_robots_with_config(IntegrationConfigService().get_config() or {})
        _robot_cache[:] = [time.monotonic(), [str(r.get("name") or "") for r in robots]]
        people = {n.lower() for n in RobotCore._person_names()}
        out = []
        for r in RobotCore._robots_named(text, robots):
            if str(r.get("name")).lower() in people:
                continue
            kind = "Mähroboter" if r.get("domain") == "lawn_mower" else "Saugroboter"
            state = _TROUBLE.get(str(r.get("state") or "").lower())
            out.append(f"{r['name']} ist ein {kind} im Haus" + (f" und {state}" if state else "")
                       + (", mehr Angaben zu ihm hast du nicht" if r.get("domain") != "vacuum" else ""))
        return "ROBOTER: " + ". ".join(out) + "." if out else ""
    except Exception:  # noqa: BLE001
        return ""


def enabled() -> bool:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            return read_state(conn, STATE_KEY, "kurz") != "lang"
    except Exception:  # noqa: BLE001
        return True


def system_prompt(ctx: dict[str, Any], message: str, tools: set[str], history: list[dict[str, Any]]) -> str:
    from app.brain import tool_select
    from app.brain.local_llm import relevant_situation
    low = (message or "").lower()
    parts = [RULES]
    person = ctx.get("known_person")
    gender = re.search(r"\b(männlich|weiblich|divers)\b", str(ctx.get("person_gender_line") or ""))
    parts.append(f"PERSON: {person}" + (f" ({gender.group(1)})." if gender else ".")
                 if person and person != "unbekannt" else "PERSON: unbekannt.")
    prefs = " ".join(ctx.get("person_preference_lines") or []).strip()
    if prefs:
        parts.append(prefs)
    known = [m for m in ctx.get("approved_memories") or [] if m and not m.startswith("Keine freigegebenen")][:14]
    from app.memory import told
    if _ABOUT_ME.search(low):
        parts.append("Was du über die Person weißt: " + (" | ".join(known) or "noch nichts"))
    elif known and (told.fits(message) or told.related(message, known)):
        parts.append("WAS DU ÜBER DIE PERSON WEISST: " + " | ".join(known) + ". Richte Vorschläge und Rat danach (Unverträglichkeiten immer beachten). "
                     "Passt nichts davon zum Satz, erwähne es nicht.")
    if ctx.get("notes_lines") and re.search(r"noti[zt]|aufgeschrieben|gemerkt", low):
        parts.append("Gespeicherte Notizen: " + " | ".join(ctx["notes_lines"]))
    for block in str(ctx.get("session_memory") or "").split("\n\n"):
        if block.startswith("Offene Fäden"):        # lang, mit Nummern: nur wenn sie geändert werden könnten
            if "faden_aendern" in tools:
                parts.append(block.strip())
        elif _EARLIER.search(low):
            parts.append(block.strip()[:600])
    family = _FAMILY.search(low)
    prev_said = next((str(m.get("content")) for m in reversed(history) if m.get("role") == "user"), "")
    from app.services import household_plans
    theme = household_plans.is_theme(message) or bool(history) and household_plans.is_theme(
        " ".join(str(m.get("content")) for m in history[-2:]))
    try:
        line = household_plans.prompt_line(person, theme)
        if line and not theme:
            # Einmal darauf eingehen ist nett, in jeder Antwort „Oslo“ nicht
            said = " ".join(str(m.get("content")) for m in history[-6:] if m.get("role") == "assistant").lower()
            place = line.removeprefix("REISE: ").split(" ")[0].lower()
            line = "" if place in said else line + " Erwähne das nur, wenn es zum Satz der Person passt."
        if line:
            parts.append(line)
    except Exception:  # noqa: BLE001 — ohne Reisen weiter
        pass
    if theme and not _IDEAS.search(low):        # „Was koche ich an Weihnachten?“ fragt nicht nach Plänen
        parts.append(household_plans.PLAN_RULE)
    if family and (line := _family(person)):
        parts.append(line)
    from app.services import household_people
    people = "" if family else household_people.prompt_line(f"{message} {prev_said}" if _HER.search(low) else message, person)
    if people:
        parts.append(people)
    if robots := _named_robots(f"{message} {prev_said}" if _HER.search(low) else message):
        parts.append(robots)
    from app.services import premium
    if line := premium.prompt_line(message):
        parts.append(line)
    if _HEALTH.search(low):
        parts.append("GESUNDHEIT: Du ersetzt keinen Arzt. Nur wenn es ernst klingt, nenne genau diese Nummern: Notruf 112, ärztlicher Bereitschaftsdienst 116117. Nie andere.")
    far = bool(_TRIP_TIME.search(low) or _LEAVE.search(low)) and not re.search(r"\bnoch\b|\bofen\b|\b(?:der|die|das)\s+(?:nächste|andere|zweite)\b", low)
    if far:
        from app.search.providers.weather import _get_device_location
        from app.services import drive_time
        home = _get_device_location()
        parts.append(drive_time.line(message, home) or home and f"ZUHAUSE: Ihr wohnt in {home}. Schätze Strecke und Fahrzeit mit dem Auto von dort selbst und sag, dass es geschätzt ist." or "ZUHAUSE: Der Wohnort ist nicht eingetragen. Nenne keine Strecke, sondern sag, dass er im Admin unter Standort fehlt.")
    if re.search(r"\bwas\s+(?:war|ist)\s+(?:heute|gestern)\s+(?:\w+\s+)?(?:los|passiert)\b|\bwas\s+hast\s+du\s+(?:heute|gestern)\b.*\b(?:gemacht|erlebt)\b", low):
        parts.append("Erzähle nur, was unter 'LAGE' oder im Gespräch steht. Steht dort nichts dazu, sag, dass du vom Tag nichts Besonderes mitbekommen hast, und frag, wie er war.")
    if _IDEAS.search(low):
        parts.append("Die Person sucht eine Idee: Nenne gleich zwei konkrete Vorschläge, ohne zu sagen, dass du etwas nicht weißt.")
    if _ENGLISH.search(message or ""):
        parts.append("Die Person möchte Englisch: Antworte dieses Mal auf Englisch.")
    if _SCHOOL.search(low):
        parts.append("Gemeint sind Hausaufgaben für die Schule: Hilf gern dabei und frag nach Fach und Aufgabe.")
    from app.services import robot_speech
    if robot_speech.wants_cleaning(low) and (line := _vacuums()):
        parts.append(line)
    facts = ctx.get("runtime_facts") or {}
    if re.search(r"\bakku|batterie|wie geht", low) and facts.get("battery_level") is not None:
        parts.append(f"Dein eigener Akku: {facts['battery_level']} %.")
    if ctx.get("search_context"):
        parts.append("Du hast dafür gerade im Internet gesucht, das Ergebnis steht in der Nachricht. Antworte daraus, ohne SUCHE. Fehlt dort das Gefragte und ist es Allgemeinwissen, antworte aus deinem eigenen Wissen, ohne das Ergebnis zu erwähnen. Sag nicht, du könntest nicht suchen.")
    prev_user = next((str(m.get("content")) for m in reversed(history) if m.get("role") == "user"), "")
    asked = next((str(m.get("content")) for m in reversed(history) if m.get("role") in ("user", "assistant")), "") \
        if history and history[-1].get("role") == "assistant" else ""
    question = re.findall(r"[^.!?]*\?", asked)
    # gesprochene Fragen haben kein Fragezeichen: „wie lange braucht er denn noch“ ist keine Antwort auf Erikas Frage
    answering = bool(question) and not low.rstrip().endswith("?") and not (len(low.split()) > 2 and re.match(r"\W*(?:und\s+)?(?:wie|wann|wo|wer|warum|wieso|welch\w*)\b", low))
    about = f"{message} Saugroboter" if not answering and _robot_meant(low, asked) else message
    brief, _, fetched = str(ctx.get("situation") or "").partition("\nNachgeschlagen zu dieser Frage:\n")
    lines = relevant_situation(brief, "" if answering else f"{about} {prev_user}")
    if not answering:
        data = (_power_history(message) if tool_select._POWER.search(message) else []) \
            or [ln for ln in fetched.splitlines() if ln.strip()] or (house_data(about, prev_user) if about != message or tool_select.asks(message) or _AND.match(message or "") else [])
        lines += [ln for ln in data if ln not in lines]
    if not tool_select.asks(message) and not re.search(r"\b(?:akku|lad\w*|reichweite)\b", low):
        lines = [ln for ln in lines if not re.match(r"\W*(?:Fahrzeug|Auto)", ln)]      # erzählt vom Auto, fragt nicht danach
    if _SCHOOL.search(low):
        lines = [ln for ln in lines if "Hausaufgaben" not in ln]       # so heißen auch die Aufgaben im Haushalt
    if lines:
        parts.append("LAGE:\n" + "\n".join(lines))
    if not answering and not family and not people and not far and not ctx.get("search_context") and _QUESTION.search(message or ""):
        parts.append(SEARCH)
    if answering:
        parts.append(f"Die Person antwortet jetzt auf deine Frage „{question[-1].strip()}“. Beziehe ihre Antwort darauf.")
    from app.brain import nature
    parts.append(nature.about_her(message))
    parts.append(nature.tone(ctx.get("personality_lines") or [], message, person))
    from app.modules.plus import character
    parts.append(character.prompt_line(message, person))        # zuletzt, sonst gewinnt der freundliche Grundton
    return "\n".join(p for p in parts if p)


def _answers_question(message: str, history: list[dict[str, Any]]) -> bool:
    """Die Person beantwortet gerade Erikas Frage — dann gibt es nichts nachzuschlagen."""
    return bool(history) and history[-1].get("role") == "assistant" and "?" in str(history[-1].get("content") or "") \
        and "?" not in (message or "") and not _QUESTION.search(message or "")


def adapt(payload: dict[str, Any]) -> dict[str, Any]:
    """Gesprächs-Payload mit kurzem Prompt; Ansagen und Auswertungen bleiben unverändert."""
    ctx, msgs = payload.get("context"), payload.get("messages")
    if not isinstance(ctx, dict) or not msgs or msgs[0].get("role") != "system" or not enabled():
        return payload
    from app.brain import tool_select
    from app.brain.tools import last_user_text
    out = dict(payload)
    message = last_user_text(msgs)
    last_user = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=len(msgs) - 1)
    history, tail = msgs[1:last_user], msgs[last_user:]
    names: set[str] = set()
    if payload.get("tools"):
        # tool_choice gesetzt → der Aufrufer hat das Werkzeug schon gezielt gewählt
        chosen = payload["tools"] if payload.get("tool_choice") else tool_select.select(payload["tools"], message, history)
        must = None if payload.get("tool_choice") or len(tail) > 1 else tool_select.strong(message, history)
        if must and (one := [t for t in payload["tools"] if (t.get("function") or {}).get("name") == must]):
            chosen, out["tool_choice"] = one, "required"
        if chosen and len(tail) == 1 and not payload.get("tool_choice"):
            ready = tool_select._POWER.search(message) and _power_history(message)
            if ready:                          # Daten liegen schon bei
                chosen = [t for t in chosen if (t.get("function") or {}).get("name") not in tool_select.READ_ONLY]
                out.pop("tool_choice", None)
        if chosen and not payload.get("tool_choice") and (_answers_question(message, history) or _SCHOOL.search(message)):
            chosen = [t for t in chosen if (t.get("function") or {}).get("name") not in tool_select.READ_ONLY]
        out["tools"] = chosen
        names = {(t.get("function") or {}).get("name") for t in chosen}
    if not out.get("tools"):
        out.pop("tools", None)
        out.pop("tool_choice", None)
    if history and history[0].get("role") == "assistant":
        history = [{"role": "user", "content": "Hallo Erika."}, *history]     # manche Modelle verlangen das
    out["messages"] = [{"role": "system", "content": system_prompt(ctx, message, names, history)},
                       *history[-HISTORY:], *tail]
    if payload.get("just_noted"):
        out["messages"][0]["content"] += f"\nGERADE GEMERKT: {payload['just_noted']} Deine Antwort enthält deshalb ausdrücklich den Hinweis, dass du dir das merkst, zum Beispiel „das merke ich mir“."
    out["llm_max_tokens"] = min(int(payload.get("llm_max_tokens") or MAX_TOKENS), MAX_TOKENS)
    from app.modules.plus import stories
    story = stories.instruction(message, ctx.get("known_person")) if payload.get("llm_long") else ""
    if story:
        out["llm_max_tokens"] = stories.MAX_TOKENS
        out["messages"][0]["content"] += story
    elif payload.get("llm_long"):
        out["llm_max_tokens"] = LONG_TOKENS
        out["messages"][0]["content"] += "\nLÄNGE: Diesmal darf es länger sein: acht bis zehn kurze Sätze mit Anfang, Mitte und Schluss, kindgerecht."
    return out
