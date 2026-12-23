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
HISTORY = 10

RULES = (
    "Du bist Erika, ein sozialer Haushaltsroboter, und unterhältst dich mit einer Person im Haus.\n"
    "SO SPRICHST DU: immer Deutsch, per Du, freundlich, natürlich und verständlich. Antworte in ein bis zwei kurzen "
    "Sätzen, zusammen höchstens 35 Wörter. Nenne den Namen der Person nur selten, höchstens bei Begrüßung oder "
    "Abschied. Fließtext ohne Listen, Formatierung und Emojis, denn es wird vorgelesen. "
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
    "'LAGE', rufe 'nachschlagen' auf, ohne es anzukündigen. Antworte dann genau nach den Daten.\n"
    "EHRLICH: Erfinde nichts: keine Ergebnisse, Termine, Geräte, Erlebnisse oder Handlungen, auch nicht im "
    "Scherz. Du bist ein Gerät: Du kannst nichts holen, bringen, tragen, kochen oder trinken und bietest es nicht an. Verstehst du etwas nicht, frag kurz nach."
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


def _power_history(message: str) -> list[str]:
    """„Wie viel Strom letzte Woche?“ → Tageswerte gleich mitgeben (Zeitraum rechnet Erika)."""
    from datetime import date, timedelta
    from app.brain import tools as T
    low, today = message.lower(), date.today()
    if "vorgestern" in low:
        first = last = today - timedelta(days=2)
    elif "gestern" in low:
        first = last = today - timedelta(days=1)
    elif re.search(r"letzte\w* woche|vergangene\w* woche", low):
        first = today - timedelta(days=today.weekday() + 7)
        last = first + timedelta(days=6)
    else:
        return []
    result = T.execute({"function": {"name": "strombilanz", "arguments": {"von": first.isoformat(), "bis": last.isoformat()}}},
                       T.ToolContext())
    return result.removeprefix("DATEN:").strip().splitlines() if result.startswith("DATEN:") else []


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


def enabled() -> bool:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            return read_state(conn, STATE_KEY, "kurz") != "lang"
    except Exception:  # noqa: BLE001
        return True


def system_prompt(ctx: dict[str, Any], message: str, tools: set[str], history: list[dict[str, Any]]) -> str:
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
    if _ABOUT_ME.search(low):
        parts.append("Was du über die Person weißt: " + " | ".join(ctx.get("approved_memories") or []))
    if ctx.get("notes_lines") and re.search(r"noti[zt]|aufgeschrieben|gemerkt", low):
        parts.append("Gespeicherte Notizen: " + " | ".join(ctx["notes_lines"]))
    for block in str(ctx.get("session_memory") or "").split("\n\n"):
        if block.startswith("Offene Fäden"):        # lang, mit Nummern: nur wenn sie geändert werden könnten
            if "faden_aendern" in tools:
                parts.append(block.strip())
        elif _EARLIER.search(low):
            parts.append(block.strip()[:600])
    family = _FAMILY.search(low)
    from app.services import household_plans
    theme = household_plans.is_theme(message) or bool(history) and household_plans.is_theme(
        " ".join(str(m.get("content")) for m in history[-2:]))
    try:
        if line := household_plans.prompt_line(person, theme):
            parts.append(line)
    except Exception:  # noqa: BLE001 — ohne Reisen weiter
        pass
    if theme:
        parts.append(household_plans.PLAN_RULE)
    if family and (line := _family(person)):
        parts.append(line)
    from app.services import robot_speech
    if robot_speech.wants_cleaning(low) and (line := _vacuums()):
        parts.append(line)
    facts = ctx.get("runtime_facts") or {}
    if re.search(r"\bakku|batterie|wie geht", low) and facts.get("battery_level") is not None:
        parts.append(f"Dein eigener Akku: {facts['battery_level']} %.")
    if ctx.get("search_context"):
        parts.append("Du hast dafür gerade im Internet gesucht, das Ergebnis steht in der Nachricht. Antworte daraus, ohne SUCHE. Sag nicht, du könntest nicht suchen.")
    prev_user = next((str(m.get("content")) for m in reversed(history) if m.get("role") == "user"), "")
    asked = next((str(m.get("content")) for m in reversed(history) if m.get("role") in ("user", "assistant")), "") \
        if history and history[-1].get("role") == "assistant" else ""
    question = re.findall(r"[^.!?]*\?", asked)
    answering = bool(question) and not low.rstrip().endswith("?")
    brief, _, fetched = str(ctx.get("situation") or "").partition("\nNachgeschlagen zu dieser Frage:\n")
    lines = relevant_situation(brief, "" if answering else f"{message} {prev_user}")
    if not answering:
        from app.brain import tool_select
        data = (_power_history(message) if tool_select._POWER.search(message) else []) \
            or [ln for ln in fetched.splitlines() if ln.strip()] or house_data(message, prev_user)
        lines += [ln for ln in data if ln not in lines]
    if lines:
        parts.append("LAGE:\n" + "\n".join(lines))
    if not answering and not family and not ctx.get("search_context") and _QUESTION.search(message or ""):
        parts.append(SEARCH)
    if answering:
        parts.append(f"Die Person antwortet jetzt auf deine Frage „{question[-1].strip()}“. Beziehe ihre Antwort darauf.")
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
        if chosen and not payload.get("tool_choice") and _answers_question(message, history):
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
    out["llm_max_tokens"] = min(int(payload.get("llm_max_tokens") or MAX_TOKENS), MAX_TOKENS)
    return out
