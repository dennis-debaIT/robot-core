from __future__ import annotations

import json
import random
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.brain.decision_engine import CandidateKind, DecisionEngine
from app.brain.initiative import InitiativeEngine
from app.brain.llm_client import LLMRouter
from app.brain.personality import PersonalityService
from app.brain.prompt_builder import PromptBuilder
from app.brain.tools import ToolCalls
from app.audit.service import AuditService
from app.cloud.service import CloudBoundaryService
from app.conversation.service import ConversationService
from app.core.settings import SettingsService
from app.database.db import get_connection, read_state, write_state
from app.device.service import DeviceService
from app.hardware.fake_battery import FakeBattery
from app.hardware.fake_camera import FakeCamera
from app.hardware.fake_microphone import FakeMicrophone
from app.memory.service import MemoryService
from app.profile.service import PersonProfileService
from app.profile.relationship import PersonRelationshipService
from app.voice.service import TtsService
from app.search.service import SearchService
from app.services import switch_log, time_parse_de
from app.skills.base import SkillContext


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_ROOM_DEN = ("flur", "gang", "keller", "raum", "boden", "garten", "balkon", "bereich", "eingang", "korridor", "speicher")
_ROOM_DAS = ("zimmer", "bad", "büro", "buero", "wc", "atelier", "studio", "foyer", "lager")
_ROOM_DIE = ("küche", "kueche", "diele", "garage", "kammer", "toilette", "treppe", "terrasse", "galerie", "loggia",
             "stube", "werkstatt", "halle", "ecke", "waschküche")


def _of_person(name: str) -> str | None:
    """Raum „Lina“ gehört Lina: „Linas Zimmer“. Sonst hieß es „Lina hat Max zuletzt gesaugt“. None: kein Name aus dem Haushalt."""
    try:
        from app.database.db import get_connection
        with get_connection() as conn:
            known = {str(r["name"]).strip().lower() for r in conn.execute("SELECT name FROM persons").fetchall()}
    except Exception:  # noqa: BLE001 — ohne Personen bleibt der Raumname
        return None
    if name.lower() not in known:
        return None
    return f"das Zimmer von {name}" if name.lower().endswith(("s", "x", "z", "ß")) else f"{name}s Zimmer"


def _and_list(parts: list[str]) -> str:
    return " und ".join(x for x in (", ".join(parts[:-1]), parts[-1]) if x)


def _room_accusative(name: str) -> str:
    """„Flur“ → „den Flur“, „Küche“ → „die Küche“, „Wohnzimmer“ → „das Wohnzimmer“.
    Mehrwortnamen („Linas Zimmer“) und Unbekanntes bleiben wie sie sind."""
    n = " ".join(name.split())
    low = n.lower()
    if not n or " " in n or low.startswith(("den ", "die ", "das ")):
        return n
    for art, ends in (("das", _ROOM_DAS), ("die", _ROOM_DIE), ("den", _ROOM_DEN)):
        if low.endswith(ends):
            return f"{art} {n}"
    return _of_person(n) or n


def _robot_start_failure_speech(name: str, kind: str) -> str:
    """Gesprochene Fehlermeldung beim Roboterstart — ohne technische Details
    (die stehen in der Anzeige und im Protokoll), aber mit dem richtigen Grund."""
    if kind == "integration":
        return (f"{name} hat den Startbefehl nicht angenommen. Seine Integration in Home Assistant "
                "meldet einen Fehler, vermutlich hilft ein Update der Integration. Details stehen im Protokoll.")
    if kind == "no_ha":
        return f"{name} kann nicht starten, weil Home Assistant nicht verbunden ist."
    if kind == "ha_error":
        return (f"{name} hat den Startbefehl nicht angenommen. Home Assistant hat ihn abgelehnt, "
                "Details stehen im Protokoll.")
    if kind == "not_started":
        return f"{name} hat den Auftrag bekommen, ist aber nicht losgefahren. Schau bitte in der App des Herstellers nach, ob etwas gemeldet wird."
    if kind == "timeout":
        return (f"{name} hat den Startbefehl nicht angenommen. Die Cloud des Herstellers antwortet gerade nicht, "
                "versuch es bitte gleich nochmal.")
    return f"{name} hat den Startbefehl nicht angenommen. Versuch es bitte gleich nochmal."

class RobotCore:
    EMOJI_PATTERN = re.compile(
        "["
        "\U0001F300-\U0001F5FF"
        "\U0001F600-\U0001F64F"
        "\U0001F680-\U0001F6FF"
        "\U0001F900-\U0001F9FF"
        "\U0001FA70-\U0001FAFF"
        "\u2600-\u27BF\u2B50\u2B55\uFE0F\u200D"
        "]+",
        flags=re.UNICODE,
    )
    LIGHT_COMMAND_PATTERN = re.compile(
        r"\b(?:schalte?|mach[e]?|dreh[e]?|tu[e]?|dimm[e]?|stell[e]?|setz[e]?|bring[e]?|regulier[e]?)\b.{0,80}\b(?:licht(?:er)?|lampe[n]?|beleuchtung|aus|ein|an)\b"
        r"|\b(?:licht(?:er)?|lampe[n]?|beleuchtung)\b.{0,50}\b(?:an|ein|aus|hell|dunkel|\d+\s*(?:prozent\b|%))"
        r"|\ball[e]?\s+(?:licht(?:er)?|lampe[n]?|beleuchtung|aus|an|ein)\b"
        r"|\b(?:alles?|alle)\s+(?:aus|an|ein)\b"
        r"|\b(?:kannst\s+du|bitte)\b.{0,40}\b(?:licht|lampe|beleuchtung)\b.{0,30}\b(?:aus|an|ein|hell|dunkler|dimmen)\b"
        r"|\blicht\s+(?:aus|an|ein|hell|dunkel|dimmen)\b"
        r"|\b(?:mach|schalte?)\s+(?:es\s+)?(?:hell|dunkel|dunkler|heller)\b",
        re.IGNORECASE | re.DOTALL,
    )

    BATTERY_QUESTION_PATTERN = re.compile(
        r"\bdein(?:en?)?\s+(?:akku|batterie|ladestand|akkustand)"
        r"|\b(?:akku|batterie|ladestand)\b.{0,30}\bhast\s+du\b"
        r"|\b(akku|batterie|ladestand)\b.*\b(wie viel|wieviel|wie hoch|prozent|stand)\b"
        r"|\b(wie viel|wieviel|wie hoch)\b.*\b(akku|batterie|ladestand)\b",
        re.IGNORECASE,
    )
    # Schließt Fahrzeug-Akkufragen ("Wie viel Akku hat das Auto?") von der
    # Erika-Eigenstatus-Antwort aus — die übernimmt _try_vehicle_query weiter
    # unten in der Kette, sonst gewinnt hier immer Erikas eigener Akkustand.
    _VEHICLE_CONTEXT_PATTERN = re.compile(
        r"\b(auto|fahrzeug|dacia|spring|wagen|elektroauto)\b",
        re.IGNORECASE,
    )
    UPDATE_QUESTION_PATTERN = re.compile(
        r"\b(update|updates|aktualisierung|aktualisierungen)\b",
        re.IGNORECASE,
    )
    DISPLAY_QUESTION_PATTERN = re.compile(
        r"\b(display|anzeige)\b.*\b(status|zustand|anzeigt|zeigt)\b"
        r"|\b(status|zustand)\b.*\b(display|anzeige)\b",
        re.IGNORECASE,
    )
    DEVICE_STATE_QUESTION_PATTERN = re.compile(
        r"\b(gerätezustand|geraetezustand|status|lage)\b",
        re.IGNORECASE,
    )
    KNOWLEDGE_QUESTION_PATTERN = re.compile(
        r"\b(?:was\s+wei(?:ß|ss)t\s+du\s+über|erzähl(?:e)?\s+mir\s+etwas\s+über)\s+([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß-]*)",
        re.IGNORECASE,
    )
    SHOPPING_COMMAND_PATTERN = re.compile(
        r"\b(?:füge?|pack[e]?|schreib[e]?|notier[e]?|setz[e]?|stell[e]?|tue?)\b.{0,50}\b(?:einkaufsliste|einkaufszettel)\b"
        r"|\b(?:einkaufsliste|einkaufszettel)\b.{0,50}\b(?:hinzu|dazu|ergänz[e]?|hinzufüg[e]?)\b"
        r"|\b(?:lösch[e]?|entfern[e]?|streiche?|nimm\s+weg|streich\s+durch)\b.{0,50}\b(?:einkaufsliste|einkaufszettel)\b"
        r"|\b\w.{1,60}\b(?:auf\s+(?:die\s+)?einkaufsliste|zur?\s+(?:die?\s+)?einkaufsliste)\b",
        re.IGNORECASE | re.DOTALL,
    )

    def __init__(self) -> None:
        self.settings = SettingsService()
        self.audit = AuditService()
        self.cloud = CloudBoundaryService()
        self.conversation = ConversationService()
        self.device = DeviceService()
        self.personality = PersonalityService()
        self.memory = MemoryService()
        self.profile = PersonProfileService()
        self.relationship = PersonRelationshipService()
        self.tts = TtsService(self.settings)
        self.decision_engine = DecisionEngine()
        self.prompt_builder = PromptBuilder()
        self.llm = LLMRouter()
        self.initiative = InitiativeEngine()
        self.search = SearchService()
        self.camera = FakeCamera()
        self.microphone = FakeMicrophone()
        self.battery = FakeBattery()
        self.cloud.ensure_state()
        self.device.ensure_state()

    def _log_event(self, event_type: str, payload: dict[str, Any]) -> None:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO events(event_type, payload, created_at) VALUES (?, ?, ?)",
                (event_type, json.dumps(payload), now_iso()),
            )

    def _log_message(self, role: str, message: str, person_name: str | None) -> None:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO conversation_messages(role, person_name, message, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (role, person_name, message, now_iso()),
            )

    # Reise gerade als Faden gemerkt → Bestätigung in dieser Antwort (Person → Satz)
    _travel_notes: dict[str, str] = {}

    _FACT_LABELS: dict[str, str] = {
        "age":             "Du bist {v} Jahre alt.",
        "favorite_color":  "Deine Lieblingsfarbe ist {v}.",
        "favorite_food":   "Dein Lieblingsessen ist {v}.",
        "favorite_drink":  "Dein Lieblingsgetränk ist {v}.",
        "occupation":      "Du arbeitest als {v}.",
        "hometown":        "Du kommst aus {v}.",
        "residence":       "Du wohnst in {v}.",
        "interest":        "Du interessierst dich für {v}.",
        "preference":      "Du magst {v}.",
        "dislike":         "Du magst {v} nicht.",
        "nickname":        "Dein Spitzname ist {v}.",
        "personal":        "Du hast über dich gesagt: „{v}.“",
    }

    def _profile_facts_for_prompt(self, person_name: str) -> list[str]:
        person = self.profile.get_person(person_name)
        if not person:
            return []
        lines = []
        from app.conversation.house_words import clean_facts
        facts = clean_facts(person.get("facts") or [])
        has_birthday = any(f.get("trait_type") == "birthday" for f in facts)
        for fact in facts:
            tt = fact.get("trait_type", "")
            v = str(fact.get("value", "")).strip()
            if not v:
                continue
            if tt == "birthday":
                line = self._birthday_line(v, you=True)
                if line:
                    lines.append(line)
                continue
            if tt == "age" and has_birthday:
                continue                  # Alter ergibt sich aus dem Geburtsdatum
            template = self._FACT_LABELS.get(tt)
            if template:
                lines.append(template.format(v=v))
            elif tt not in {"person_profile", "response_humor_preference",
                            "response_style_preference", "response_length_preference",
                            # Einstellung (in welchen Kalender Erika einträgt), kein Wissen über die Person
                            "write_calendar_entity"}:
                lines.append(f"{tt.replace('_', ' ').capitalize()}: {v}.")
        return lines

    @staticmethod
    def _birthday_line(value: str, *, you: bool, name: str = "") -> str | None:
        import importlib
        try:
            bd = importlib.import_module("app.skills.018_birthday")
            return bd.describe(value, bd._today(), you=you, name=name)
        except Exception:  # noqa: BLE001
            return None

    def _person_gender_line(self, person_name: str | None) -> str:
        if not person_name:
            return ""
        person = self.profile.get_person(person_name)
        gender = (person or {}).get("gender")
        if gender == "m":
            return (
                f"Die aktuell erkannte/adressierte Person ({person_name}) ist männlich — "
                f"nutze bei Bedarf männliche Anredeformen (z. B. \"lieber {person_name}\"). "
            )
        if gender == "w":
            return (
                f"Die aktuell erkannte/adressierte Person ({person_name}) ist weiblich — "
                f"nutze bei Bedarf weibliche Anredeformen (z. B. \"liebe {person_name}\"). "
            )
        return ""

    # Kategorie-Boost: wie wertvoll ist eine Memory-Kategorie als Kontext
    _MEM_CAT_BOOST: dict[str, float] = {
        "interest_signal":  1.4,
        "support_signal":   1.1,
        "general":          0.9,
        "recherche":        0.85,
    }

    @staticmethod
    def _recency_weight(created_at: str | None) -> float:
        """Neuere Erinnerungen stärker gewichten."""
        if not created_at:
            return 1.0
        try:
            dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            age_days = (datetime.now(timezone.utc) - dt).days
            if age_days <= 7:   return 1.5
            if age_days <= 30:  return 1.2
            if age_days <= 90:  return 1.0
            return 0.7
        except Exception:
            return 1.0

    def _notes_for_prompt(self, person_name: str | None) -> list[str]:
        try:
            from app.services.note_service import NoteService
            from app.profile.service import ProfileService
            person_id = None
            if person_name:
                p = ProfileService().get_by_name(person_name)
                if p:
                    person_id = p["id"]
            svc = NoteService()
            notes = svc.list_notes(person_id=person_id)[:15]
            return [f"[{n['title']}]: {n['content']}" for n in notes]
        except Exception:
            return []

    def _approved_memories_for_prompt(
        self,
        person_name: str | None,
        message: str | None = None,
        limit: int = 6,
    ) -> list[str]:
        if not person_name:
            return []

        fact_lines = self._profile_facts_for_prompt(person_name)

        items = self.memory.list_approved_for_subject(person_name)
        if not items:
            return fact_lines

        SKIP_CATEGORIES = {"person_profile", "preference", "dislike", "interest", "age",
                           "occupation", "favorite_food", "favorite_drink", "favorite_color"}
        query_tokens = self._prompt_keywords(message or "")

        # Scoring: keyword_overlap × kategorie_boost × recency × confidence
        scored: list[tuple[float, int, str]] = []
        for index, item in enumerate(items):
            if item.get("category") in SKIP_CATEGORIES:
                continue
            content = item["content"]
            content_tokens = self._prompt_keywords(content)
            overlap = len(query_tokens & content_tokens) if query_tokens else 0
            if overlap == 0:
                continue
            cat_boost   = self._MEM_CAT_BOOST.get(item.get("category", ""), 1.0)
            recency     = self._recency_weight(item.get("created_at"))
            confidence  = float(item.get("confidence") or 0.7)
            score = overlap * cat_boost * recency * confidence
            scored.append((score, index, content))

        scored.sort(key=lambda e: (e[0], -e[1]), reverse=True)

        # Duplikate entfernen: ähnliche Contents (>50% Token-Overlap) → nur besten behalten
        seen_tokens: list[set[str]] = []
        deduped: list[str] = []
        for _, _, content in scored:
            ctoks = self._prompt_keywords(content)
            duplicate = any(
                len(ctoks & s) / max(len(ctoks | s), 1) > 0.5
                for s in seen_tokens
            )
            if not duplicate:
                seen_tokens.append(ctoks)
                deduped.append(content)

        # Dynamisches Limit: bei hoher Relevanz mehr Kontext mitgeben
        top_score = scored[0][0] if scored else 0.0
        dynamic_limit = min(limit + 2, 8) if top_score >= 2.0 else limit

        topic_items = [self._to_second_person(c, person_name) for c in deduped[:dynamic_limit]]
        return fact_lines + topic_items

    _COMPLEX_QUESTION = re.compile(
        r"\b(?:erkläre?|beschreibe?|erzähl|nenn(?:e|)\s+mir|liste?\s+auf|"
        r"wie\s+funktioniert|was\s+ist\s+der\s+unterschied|was\s+ist\s+besser|"
        r"was\s+sind\s+die|vergleiche?|fasse?\s+zusammen|warum|weshalb|wieso)\b",
        re.IGNORECASE,
    )

    @classmethod
    def _tells_story(cls, message: str, prev: list[str]) -> bool:
        """„Erzähl mir eine Gutenachtgeschichte“ (auch „noch eine“) darf länger werden als zwei Sätze."""
        ask = re.compile(r"\b(?:erzähl\w*|lies|les\w*|schreib\w*|kennst|noch)\b", re.IGNORECASE)
        from app.modules.plus import stories
        return bool(cls._STORY.search(message) and ask.search(message) or stories.continues(message)
                    or re.match(r"\W*(?:bitte\s+)?noch\s+(?:eine?|mal)\b", message, re.IGNORECASE) and prev and cls._STORY.search(prev[-1]))

    @staticmethod
    def _dynamic_max_tokens(message: str, base: int) -> int:
        """Erhöht max_tokens für komplexe/lange Fragen."""
        if len(message) > 80 or RobotCore._COMPLEX_QUESTION.search(message):
            return min(base + 150, 500)
        if len(message) > 50:
            return min(base + 80, 400)
        return base

    @staticmethod
    def _to_second_person(content: str, person_name: str) -> str:
        """
        Wandelt Dritte-Person-Aussagen über person_name in direkte Du-Ansprache um.
        Beispiel: "Tobias mag Kaffee." → "Du magst Kaffee."
        """
        name = re.escape(person_name)

        # Verb-Paare: 3. Person → 2. Person (Singular)
        VERB_PAIRS = [
            ("interessiert sich", "interessierst dich"),
            ("ist", "bist"),
            ("hat", "hast"),
            ("mag", "magst"),
            ("liebt", "liebst"),
            ("möchte", "möchtest"),
            ("verfolgt", "verfolgst"),
            ("fragt", "fragst"),
            ("spricht", "sprichst"),
            ("bevorzugt", "bevorzugst"),
            ("arbeitet", "arbeitest"),
            ("wohnt", "wohnst"),
            ("kommt", "kommst"),
            ("heißt", "heißt"),
            ("trinkt", "trinkst"),
            ("isst", "isst"),
            ("spielt", "spielst"),
            ("hört", "hörst"),
            ("schaut", "schaust"),
            ("liest", "liest"),
        ]

        result = content
        for verb3, verb2 in VERB_PAIRS:
            # "Tobias mag" → "Du magst"
            result = re.sub(
                rf"\b{name}\s+{re.escape(verb3)}\b",
                f"Du {verb2}",
                result,
                flags=re.IGNORECASE,
            )

        # Possessivform: "Tobias'" oder "Tobias's" → "Dein"
        result = re.sub(rf"\b{name}(?:'s?|s')\s+", "Dein ", result, flags=re.IGNORECASE)

        # Reiner Name am Satzanfang (nach vorherigen Ersetzungen noch übrig)
        result = re.sub(rf"(?m)^{name}\b", "Du", result, flags=re.IGNORECASE)

        # Kapitalisiierung nach Satzanfang normalisieren
        result = re.sub(r"(?m)^du\b", "Du", result)

        return result

    @staticmethod
    def _prompt_keywords(text: str) -> set[str]:
        return {
            token
            for token in re.findall(r"[A-Za-zÄÖÜäöüß0-9-]{3,}", text.casefold())
            if token not in {"und", "oder", "aber", "dass", "weil", "eine", "einer", "einem", "einen"}
        }

    # Erfundene Aktionen: Das Modell behauptet „Ich habe dir einen Timer gestellt",
    # obwohl in dieser Runde kein Werkzeug lief (z.B. weil gar keine angeboten
    # wurden). Erkannt wird nur die Kombination Ich-habe + Aktions-Objekt + Erledigt-Verb.
    _CLAIM_OBJECTS = (
        ("Timer", r"timer"), ("Wecker", r"wecker"), ("Erinnerung", r"erinnerung"),
        ("Licht", r"licht|lampe|beleuchtung"), ("Notiz", r"notiz"), ("Termin", r"termin"),
        ("Einkaufsliste", r"einkaufsliste|einkaufszettel"), ("Hausaufgabe", r"hausaufgabe"),
        ("Saugroboter", r"saugroboter|staubsauger|sauger|roboter"), ("Nachricht", r"nachricht"),
    )
    _CLAIM_VERBS = (r"gestellt|gesetzt|eingestellt|eingetragen|eingeschaltet|ausgeschaltet|angeschaltet|"
                    r"angemacht|ausgemacht|gedimmt|angelegt|erstellt|hinzugefügt|notiert|gespeichert|"
                    r"gestartet|losgeschickt|gesendet|geschickt|gelöscht|aktiviert|deaktiviert")

    @classmethod
    def _unbacked_action_claim(cls, reply: str) -> tuple[str, str] | None:
        """(bereinigte Antwort, Objekt) wenn die Antwort eine erledigte Aktion
        behauptet — sonst None. Nur aufrufen, wenn KEIN Werkzeug ausgeführt wurde."""
        sentences = re.split(r"(?<=[.!?])\s+", (reply or "").strip())
        kept: list[str] = []
        found: str | None = None
        for s in sentences:
            low = s.casefold()
            if (re.search(r"\b(ich\s+hab(e)?|hab(e)?\s+ich)\b", low)
                    and re.search(rf"\b({cls._CLAIM_VERBS})\b", low)
                    and not re.search(r"\b(nicht|kein|keine|keinen|nie)\b", low)):
                obj = next((name for name, pat in cls._CLAIM_OBJECTS if re.search(rf"({pat})", low)), None)
                if obj:
                    found = found or obj
                    continue
            kept.append(s)
        if not found:
            return None
        return " ".join(kept).strip(), found

    _CLAIM_OFFERS = {
        "Timer": "den Timer stellen", "Wecker": "den Wecker stellen", "Erinnerung": "die Erinnerung anlegen",
        "Licht": "das Licht schalten", "Notiz": "die Notiz speichern", "Termin": "den Termin eintragen",
        "Einkaufsliste": "das auf die Einkaufsliste setzen", "Hausaufgabe": "die Hausaufgabe eintragen",
        "Saugroboter": "den Saugroboter starten", "Nachricht": "die Nachricht senden",
    }

    @classmethod
    def _claim_correction(cls, obj: str) -> str:
        offer = cls._CLAIM_OFFERS.get(obj)
        return ("Korrektur: Das habe ich nicht wirklich erledigt."
                + (f" Soll ich {offer}?" if offer else ""))

    # Fragen zu Erikas eigenen Daten gehören nicht ins Internet: „Wie teuer ist
    # der Diesel?" landete in der Websuche (die oft blockt) statt bei den
    # Spritpreisen im Lagebild. Wetter und Fußball bleiben suchbar (andere Orte,
    # andere Vereine).
    _OWN_DATA_AREAS = frozenset({"fuel_prices", "waste", "chores", "vehicles", "pv", "robots", "timer",
                                 "reminders", "calendar", "lights", "printer"})

    @classmethod
    def _answer_from_own_data(cls, message: str) -> bool:
        try:
            from app.services.situation_service import is_enabled, topics_for
            return is_enabled() and bool(set(topics_for(message)) & cls._OWN_DATA_AREAS)
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _sanitize_reply_text(reply: str) -> str:
        cleaned = reply.replace("\r", "")
        cleaned = re.sub(r"(?m)^\s*[*-]\s+", "", cleaned)
        cleaned = cleaned.replace("  \n", "\n")
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        cleaned = re.sub(r"(?m)^\s*[^\wÄÖÜäöüß0-9\s]{1,3}\s*$", "", cleaned)
        cleaned = RobotCore.EMOJI_PATTERN.sub("", cleaned)
        cleaned = re.sub(r"\*\*([^*\n]+)\*\*|__([^_\n]+)__", lambda m: m.group(1) or m.group(2), cleaned)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r" *\n *", "\n", cleaned)
        paragraphs: list[str] = []
        seen_paragraphs: set[str] = set()
        for part in cleaned.split("\n\n"):
            normalized = re.sub(r"\s+", " ", part).strip()
            if not normalized:
                continue
            key = normalized.casefold()
            if key in seen_paragraphs:
                continue
            seen_paragraphs.add(key)
            paragraphs.append(normalized)
        cleaned = "\n\n".join(paragraphs)
        return cleaned.strip()

    def _personalize_response(
        self,
        *,
        person_name: str | None,
        default_response_style: str,
    ) -> tuple[dict[str, Any], str, list[str]]:
        personality = dict(self.personality.get())
        response_style = default_response_style
        preference_lines: list[str] = []
        preferences = self.profile.get_response_preferences(person_name)
        global_state = self.relationship.get_global_state()
        mood = self.relationship.get_mood()

        personality["friendliness"] = max(0.0, min(1.0, personality["friendliness"] + float(global_state["warmth"]) * 0.05 - float(global_state["tension"]) * 0.04))
        personality["patience"] = max(0.0, min(1.0, personality["patience"] + float(global_state["warmth"]) * 0.04 - float(global_state["tension"]) * 0.05))
        personality["directness"] = max(0.0, min(1.0, personality["directness"] + float(global_state["tension"]) * 0.04))
        personality["sarcasm"] = max(0.0, min(1.0, personality["sarcasm"] + float(global_state["tension"]) * 0.03))

        # Stimmungseinfluss auf Persönlichkeit und Ton
        mood_score = float(mood.get("score", 0.0))
        if mood_score >= 0.5:
            personality["friendliness"] = min(1.0, personality["friendliness"] + 0.08)
            personality["humor"] = min(1.0, personality["humor"] + 0.05)
            preference_lines.append("Erikas Stimmung ist aktuell sehr gut — antworte lebhaft und herzlich.")
        elif mood_score >= 0.2:
            personality["friendliness"] = min(1.0, personality["friendliness"] + 0.04)
            preference_lines.append("Erikas Stimmung ist aktuell gut.")
        elif mood_score <= -0.55:
            personality["talkativeness"] = max(0.0, personality["talkativeness"] - 0.14)
            personality["patience"] = max(0.0, personality["patience"] - 0.08)
            preference_lines.append("Erika ist aktuell gereizt — antworte sehr knapp und sachlich, kein Small Talk.")
        elif mood_score <= -0.25:
            personality["talkativeness"] = max(0.0, personality["talkativeness"] - 0.07)
            preference_lines.append("Erika ist aktuell etwas müde — Antworten dürfen kürzer und nüchterner ausfallen.")

        humor_preference = preferences.get("response_humor_preference")
        if humor_preference == "higher":
            personality["humor"] = min(1.0, personality["humor"] + 0.18)
            personality["friendliness"] = min(1.0, personality["friendliness"] + 0.04)
            preference_lines.append("Diese Person mag eher humorvolle Antworten, solange sie kurz und passend bleiben.")
        elif humor_preference == "lower":
            personality["humor"] = max(0.0, personality["humor"] - 0.18)
            personality["sarcasm"] = max(0.0, personality["sarcasm"] - 0.05)
            preference_lines.append("Diese Person mag eher nüchterne Antworten ohne unnötige Witze.")

        style_preference = preferences.get("response_style_preference")
        if style_preference == "sachlich":
            response_style = "sachlich, klar und präzise"
            personality["directness"] = min(1.0, personality["directness"] + 0.08)
            personality["talkativeness"] = max(0.0, personality["talkativeness"] - 0.08)
            preference_lines.append("Diese Person bevorzugt einen sachlichen, nüchternen Ton.")
        elif style_preference == "locker":
            response_style = "locker, freundlich und natürlich"
            personality["friendliness"] = min(1.0, personality["friendliness"] + 0.05)
            personality["directness"] = max(0.0, personality["directness"] - 0.04)
            preference_lines.append("Diese Person mag einen lockereren, persönlichen Ton.")

        length_preference = preferences.get("response_length_preference")
        if length_preference == "short":
            personality["talkativeness"] = max(0.0, personality["talkativeness"] - 0.16)
            preference_lines.append("Diese Person bevorzugt eher kurze Antworten.")
        elif length_preference == "detailed":
            personality["talkativeness"] = min(1.0, personality["talkativeness"] + 0.16)
            preference_lines.append("Diese Person akzeptiert etwas ausführlichere Antworten, wenn sie hilfreich sind.")

        if person_name:
            person = self.profile.get_person(person_name)
            if person:
                state = self.relationship.get_person_state(person["id"])
                warmth = float(state["warmth"])
                tension = float(state["tension"])
                openness = float(state["openness"])
                interaction_count = int(state.get("interaction_count", 0))
                personality["friendliness"] = max(0.0, min(1.0, personality["friendliness"] + warmth * 0.18 - tension * 0.20))
                personality["patience"] = max(0.0, min(1.0, personality["patience"] + warmth * 0.12 - tension * 0.24))
                personality["directness"] = max(0.0, min(1.0, personality["directness"] + tension * 0.16))
                personality["sarcasm"] = max(0.0, min(1.0, personality["sarcasm"] + tension * 0.18))
                personality["humor"] = max(0.0, min(1.0, personality["humor"] + warmth * 0.06))
                personality["talkativeness"] = max(0.0, min(1.0, personality["talkativeness"] + openness * 0.08))
                if tension >= 0.55 and warmth <= -0.15:
                    preference_lines.append(
                        "Diese Person war zuletzt häufig gereizt — antworte knapp und sachlich, "
                        "keine langen Ausführungen, keine persönlichen Anmerkungen, direkt zur Antwort."
                    )
                elif warmth >= 0.55 and tension <= 0.15:
                    preference_lines.append(
                        "Mit dieser Person ist das Verhältnis sehr warm und vertraut — du darfst herzlich antworten. "
                        "Formulierungen wie 'natürlich', 'sehr gerne', 'kein Problem' klingen authentisch."
                    )
                elif warmth >= 0.35 and tension <= 0.2:
                    preference_lines.append("Mit dieser Person ist der Ton zuletzt warm und vertraut — du darfst etwas herzlicher antworten.")
                if interaction_count >= 30:
                    preference_lines.append(
                        f"Du hast bereits {interaction_count} Gespräche mit dieser Person geführt — "
                        "du kannst direkter antworten und musst nicht jeden Begriff erklären."
                    )

        return personality, response_style, preference_lines

    @staticmethod
    def _materialization_policy(memory: dict[str, Any]) -> dict[str, str]:
        if memory.get("candidate_kind") == CandidateKind.PROFILE.value:
            return {
                "action": "profile_fact",
                "reason": "candidate_marked_as_profile",
            }
        return {
            "action": "person_stub",
            "reason": "memory_only_for_subject",
        }

    def _build_status(self) -> dict[str, Any]:
        settings = self.settings.get_effective()
        device = self.device.get()
        with get_connection() as conn:
            battery_level = read_state(conn, "battery_level", 100)
            display_status = read_state(conn, "display_status", "idle")
            last_person = read_state(conn, "last_person_detected")
            active_person = read_state(conn, "active_person_name")
            last_person_detected_at = read_state(conn, "last_person_detected_at")
            last_conversation_at = read_state(conn, "last_conversation_at")
            initiative_last_suggested_at = read_state(conn, "initiative_last_suggested_at")
            event_count = conn.execute("SELECT COUNT(*) AS total FROM events").fetchone()["total"]
            pending_memory_count = conn.execute(
                "SELECT COUNT(*) AS total FROM memory_entries WHERE status = 'pending'"
            ).fetchone()["total"]

        current_person = active_person or last_person
        known_person = bool(current_person and self.memory.list_approved_for_subject(current_person))
        initiative = self.initiative.evaluate(
            person_name=current_person,
            known_person=known_person,
            battery_level=battery_level,
            last_conversation_at=last_conversation_at,
            initiative_last_suggested_at=initiative_last_suggested_at,
            quiet_minutes=settings.quiet_minutes,
            critical_battery_threshold=settings.critical_battery_threshold,
            greeting_suggestion_template=settings.greeting_suggestion_template,
        )

        return {
            "battery_level": battery_level,
            "display_status": display_status,
            "active_person_name": active_person,
            "last_person_detected": last_person,
            "last_person_detected_at": last_person_detected_at,
            "last_conversation_at": last_conversation_at,
            "known_person_detected": known_person,
            "initiative": initiative,
            "pending_memory_count": pending_memory_count,
            "event_count": event_count,
            "device": device,
            "config": {
                "quiet_minutes": settings.quiet_minutes,
                "critical_battery_threshold": settings.critical_battery_threshold,
                "response_style": settings.response_style,
                "explain_only_on_request": settings.explain_only_on_request,
                "llm_max_tokens": settings.llm_max_tokens,
                "llm_history_turns": settings.llm_history_turns,
                "topic_interest_threshold": settings.topic_interest_threshold,
                "topic_interest_window_days": settings.topic_interest_window_days,
            },
        }

    def get_status(self) -> dict[str, Any]:
        return self._build_status()

    def get_device_identity(self) -> dict[str, Any]:
        return self.cloud.get_device_identity()

    def get_sync_contract(self) -> dict[str, Any]:
        return self.cloud.get_sync_contract()

    def get_device(self) -> dict[str, Any]:
        return self.device.get()

    def update_device(self, patch: dict[str, Any]) -> dict[str, Any]:
        updated = self.device.update(patch)
        self.audit.log(
            action="device.updated",
            target_type="device",
            target_id=updated["device_name"],
            summary="Gerätezustand wurde aktualisiert.",
            details={
                "device_name": updated["device_name"],
                "effective_state": updated["effective_state"],
                "network_connected": updated["network_connected"],
                "server_connected": updated["server_connected"],
                "update_status": updated["update_status"],
            },
        )
        return updated

    def list_audit_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.audit.list_entries(limit=limit)

    def generate_greeting(self, person_id: int) -> dict[str, Any] | None:
        """Erzeugt eine kontextuelle Begrüßung basierend auf Beziehungsstatus, Stimmung, Zeit und aktivem Kontext."""
        import random
        person = self.profile.get_person_by_id(person_id)
        if not person:
            return None

        name = person["name"]
        state = self.relationship.get_person_state(person_id)
        warmth  = float(state.get("warmth", 0.0))
        tension = float(state.get("tension", 0.0))
        mood = self.relationship.get_mood()
        mood_score = float(mood.get("score", 0.0))

        # Greeting-Konfiguration lesen
        from app.services.integration_config_service import IntegrationConfigService
        cfg = IntegrationConfigService().get_config()
        att = cfg.get("attention", {})
        use_llm              = bool(att.get("greeting_use_llm", True))
        ctx_time             = bool(att.get("greeting_context_time", True))
        ctx_calendar         = bool(att.get("greeting_context_calendar", True))
        ctx_pv               = bool(att.get("greeting_context_pv", True))
        ctx_topics           = bool(att.get("greeting_context_topics", True))

        # Zeit seit letztem Gespräch dieser Person (nicht global)
        minutes_since = 99999
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT MAX(created_at) as last_at FROM conversation_messages
                WHERE lower(coalesce(person_name,'')) = lower(?) AND role = 'user'
                """,
                (name,),
            ).fetchone()
            last_at = row["last_at"] if row else None

            topic_rows = conn.execute(
                "SELECT title FROM active_topics WHERE person_name=? AND status='active' "
                "ORDER BY importance DESC, mentions DESC LIMIT 3",
                (name,),
            ).fetchall()

        if last_at:
            try:
                dt = datetime.fromisoformat(last_at.replace("Z", "+00:00"))
                minutes_since = int((datetime.now(timezone.utc) - dt).total_seconds() / 60)
            except Exception:
                pass

        # Weniger als 8 Minuten → keine Begrüßung
        if minutes_since < 8:
            return {"text": None, "skip": True, "reason": "too_recent"}

        # Abwesenheitskontext
        if minutes_since > 1440:
            absence = "long"
        elif minutes_since > 240:
            absence = "medium"
        elif minutes_since > 30:
            absence = "short"
        else:
            absence = "none"

        # Ton basierend auf Beziehungsstatus
        if tension >= 0.45 and warmth <= 0.1:
            tone = "reserved"
        elif warmth >= 0.5 and tension <= 0.25:
            tone = "warm"
        elif warmth >= 0.2:
            tone = "friendly"
        else:
            tone = "neutral"

        if mood_score <= -0.5 and tone == "warm":
            tone = "friendly"
        elif mood_score <= -0.5 and tone == "friendly":
            tone = "neutral"

        topics = [r["title"] for r in topic_rows] if ctx_topics else []

        # ── LLM-generierte Begrüßung ─────────────────────────────────────────
        if use_llm:
            text = self._generate_greeting_llm(
                name=name, tone=tone, absence=absence,
                topics=topics, ctx_time=ctx_time,
                ctx_calendar=ctx_calendar, ctx_pv=ctx_pv,
                cfg=cfg,
            )
        else:
            text = None

        # ── Template-Fallback ────────────────────────────────────────────────
        if not text:
            _GREETINGS: dict[str, dict[str, list[str]]] = {
                "warm": {
                    "long":   [f"Oh, {name}! Schön, dass du wieder da bist.", f"Hey {name}, ich hab dich vermisst! Wie war's?", f"Willkommen zurück, {name}! Schön, dich zu sehen."],
                    "medium": [f"Hey {name}! Schön, dich wieder zu sehen.", f"Da bist du ja wieder, {name}! Alles gut?"],
                    "short":  [f"Hallo {name}!", f"Hey {name}!"],
                    "none":   [f"Hallo {name}!", f"Hey {name}!"],
                },
                "friendly": {
                    "long":   [f"Hallo {name}, lange nicht gesehen!", f"Oh, {name}! Schön, dass du wieder da bist."],
                    "medium": [f"Hallo {name}!", f"Hey {name}, wie geht's?"],
                    "short":  [f"Hallo {name}!"],
                    "none":   [f"Hallo {name}!"],
                },
                "neutral": {
                    "long":   [f"Hallo {name}.", f"{name}."],
                    "medium": [f"Hallo {name}."],
                    "short":  [f"Hallo."],
                    "none":   [f"Hallo."],
                },
                "reserved": {
                    "long":   [f"{name}."],
                    "medium": [f"Hm."],
                    "short":  [f"Hm."],
                    "none":   [f"Hm."],
                },
            }
            options = _GREETINGS.get(tone, _GREETINGS["neutral"]).get(absence, ["Hallo."])
            text = random.choice(options)

            # Themen-Addon im Template-Modus
            topic_used = None
            if topics and tone not in ("reserved",):
                topic = random.choice(topics[:2])
                topic_used = topic
                if absence == "none":
                    proactive = [
                        f"Ich wollte kurz fragen — wie sieht's aus mit {topic}?",
                        f"Darf ich kurz stören? Ich musste gerade an {topic} denken.",
                        f"Hey, kurze Frage: {topic} — alles im Griff?",
                    ]
                    if mood_score >= 0.2:
                        proactive.append(f"Sag mal, {topic} — gibt's da was Neues?")
                    text += " " + random.choice(proactive)
                elif absence in ("medium", "long"):
                    addons = [
                        f"Du hast zuletzt öfter über {topic} gesprochen — noch aktuell?",
                        f"Wie läuft's übrigens mit {topic}?",
                    ]
                    text += " " + random.choice(addons)

        return {
            "text": text,
            "skip": False,
            "tone": tone,
            "absence": absence,
            "minutes_since": minutes_since,
            "warmth": warmth,
            "tension": tension,
            "mood_label": mood.get("label", "neutral"),
        }

    def _generate_greeting_llm(
        self,
        *,
        name: str,
        tone: str,
        absence: str,
        topics: list[str],
        ctx_time: bool,
        ctx_calendar: bool,
        ctx_pv: bool,
        cfg: dict[str, Any],
    ) -> str | None:
        """Generiert eine Begrüßung per LLM. Gibt None zurück bei Fehler → Template-Fallback."""
        try:
            context_lines: list[str] = []
            situation = None
            try:
                from app.services.situation_service import build_situation
                situation = build_situation(brief=True)
            except Exception as exc:  # noqa: BLE001
                self.audit.log_warn(source="situation", message=f"Lagebild für Begrüßung fehlgeschlagen: {type(exc).__name__}: {exc}")
            if situation:
                # Das Lagebild enthält Uhrzeit, Termine, Wetter, PV … schon — die
                # Einzelabfragen unten entfallen dann.
                ctx_calendar = ctx_pv = False

            if ctx_time:
                from datetime import datetime as _dt
                import locale as _locale
                now = _dt.now()
                h = now.hour
                if 5 <= h < 12:
                    tageszeit = "Morgen"
                elif 12 <= h < 17:
                    tageszeit = "Mittag"
                elif 17 <= h < 22:
                    tageszeit = "Abend"
                else:
                    tageszeit = "Nacht"
                context_lines.append(f"Tageszeit: {tageszeit} ({now.strftime('%H:%M')} Uhr)")

            if ctx_calendar:
                try:
                    from app.search.providers.homeassistant import HomeAssistantProvider
                    cal_cfg = cfg.get("calendar", {})
                    selected = cal_cfg.get("selected_calendars") or []
                    events = HomeAssistantProvider().get_events_upcoming(days=1, selected_calendars=selected or None)
                    if events:
                        ev = events[0]
                        context_lines.append(f"Nächster Termin: {ev.get('summary', '')} um {ev.get('start', '')}")
                except Exception as exc:
                    self.audit.log_warn(source="ha", message=f"Kalenderkontext für Begrüßung nicht ladbar: {type(exc).__name__}: {exc}")

            if ctx_pv:
                try:
                    from app.services.pv_service import PvService
                    from app.services.integration_config_service import IntegrationConfigService
                    pv_cfg = cfg.get("pv", {})
                    if pv_cfg.get("enabled"):
                        sensors = pv_cfg.get("sensors", {})
                        daily_id = sensors.get("daily", "")
                        if daily_id:
                            from app.services.homeassistant_service import HomeAssistantService
                            ha = HomeAssistantService()
                            st = ha.get_state(daily_id)
                            if st and st.get("state") not in (None, "unavailable", "unknown"):
                                val = st["state"]
                                unit = (st.get("attributes") or {}).get("unit_of_measurement", "kWh")
                                context_lines.append(f"PV-Tagesertrag bisher: {val} {unit}")
                except Exception as exc:
                    self.audit.log_warn(source="ha", message=f"PV-Kontext für Begrüßung nicht ladbar: {type(exc).__name__}: {exc}")

            if topics:
                context_lines.append(f"Aktive Gesprächsthemen: {', '.join(topics[:2])}")

            _TONE_HINT = {
                "warm":     "herzlich, persönlich",
                "friendly": "freundlich",
                "neutral":  "sachlich, kurz",
                "reserved": "knapp, distanziert",
            }
            _ABSENCE_HINT = {
                "long":   "war sehr lange nicht da (über 1 Tag)",
                "medium": "war mehrere Stunden weg",
                "short":  "war kurz weg",
                "none":   "ist schon eine Weile da, aber Erika hat lange nichts gesagt",
            }

            context_block = ("\n".join(f"- {l}" for l in context_lines)) if context_lines else "Kein zusätzlicher Kontext."
            situation_block = f"\nAktuelle Lage im Haushalt:\n{situation}\n" if situation else ""
            prompt = (
                f"Begrüße {name}. Ton: {_TONE_HINT.get(tone, 'freundlich')}. "
                f"Situation: {name} {_ABSENCE_HINT.get(absence, '')}.\n"
                f"Kontext:\n{context_block}\n{situation_block}\n"
                "Formuliere eine kurze, natürliche Begrüßung auf Deutsch (max. 2 Sätze). "
                + ("Steht in der Lage etwas, das für die Person in den nächsten Stunden wirklich zählt "
                   "(Termin bald, Regen, Müll heute/morgen, Auto-Akku knapp, Aufgabe überfällig), "
                   "erwähne genau den wichtigsten Punkt beiläufig — sonst nichts davon, keine Aufzählung. "
                   if situation else "")
                + "Keine Fragen außer einer konkreten wenn der Kontext dazu passt. "
                "Kein 'Wie kann ich helfen?'. Kein Markdown. Nichts erfinden, was nicht im Kontext steht."
            )

            from app.modules.plus import character
            result = self.llm.generate(
                {
                    "messages": [
                        {"role": "system", "content": (
                            "Du bist Erika, ein sozialer KI-Roboter im Haushalt. "
                            "Antworte ausschließlich auf Deutsch. "
                            "Formuliere ausschließlich die Begrüßung selbst — keinen Zusatz, keine Erklärung. " + character.prompt_line()
                        )},
                        {"role": "user", "content": prompt},
                    ],
                    "llm_max_tokens": 120 if situation else 80,
                },
                timeout_seconds=8,
            )
            text = (result.get("reply") or "").strip()
            if text and situation:
                # Im Verlauf ablegen: nimmt die Person einen Hinweis/ein Angebot aus
                # der Begrüßung auf („ja, erinnere mich“), kennt das Gespräch ihn.
                try:
                    self._log_message("assistant", text, name)
                except Exception:  # noqa: BLE001
                    pass
            return text if text else None
        except Exception as exc:
            self.audit.log_warn(source="llm", message=f"LLM-Begrüßung fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    def list_conversation_messages(self, person_name: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        with get_connection() as conn:
            if person_name:
                rows = conn.execute(
                    """
                    SELECT id, role, person_name, message, created_at
                    FROM conversation_messages
                    WHERE lower(coalesce(person_name, '')) = lower(?)
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (person_name, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, role, person_name, message, created_at
                    FROM conversation_messages
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def list_profiles(self) -> list[dict[str, Any]]:
        people = self.profile.list_people()
        for item in people:
            item["relationship_state"] = self.relationship.get_person_state(item["id"])
            item["facts_count"] = len(item.get("facts") or [])
            memories = self.memory.list_memories(subject=item["name"])
            item["memory_count"] = sum(1 for m in memories if m.get("status") == "approved")
            item["pending_count"] = sum(1 for m in memories if m.get("status") == "pending")
        return people

    def get_person_workspace(self, person_id: int) -> dict[str, Any] | None:
        person = self.profile.get_person_by_id(person_id)
        if not person:
            return None
        return {
            "person": person,
            "relationship_state": self.relationship.get_person_state(person_id),
            "global_relationship_state": self.relationship.get_global_state(),
            "memories": self.memory.list_memories(subject=person["name"]),
            "conversation": self.list_conversation_messages(person_name=person["name"], limit=60),
        }

    def get_person_preferences(self, person_id: int) -> dict[str, Any] | None:
        person = self.profile.get_person_by_id(person_id)
        if not person:
            return None
        return {
            "person_id": person["id"],
            "person_name": person["name"],
            "preferences": self.profile.get_response_preferences(person["name"]),
        }

    def update_person_preferences(self, person_id: int, patch: dict[str, str]) -> dict[str, Any] | None:
        person = self.profile.get_person_by_id(person_id)
        if not person:
            return None

        conflicts: list[dict[str, Any]] = []
        for trait_type, value in patch.items():
            if value == "default":
                self.profile.clear_trait(person["name"], trait_type)
            else:
                result = self.profile.upsert_fact_resolved(
                    person_name=person["name"],
                    trait_type=trait_type,
                    value=value,
                    source_memory_id=None,
                    confidence=1.0,
                )
                if result["conflict"]:
                    conflicts.append(result["conflict"])

        updated = self.get_person_preferences(person_id)
        self.audit.log(
            action="profile.preferences_updated",
            target_type="person",
            target_id=str(person_id),
            summary="Antwortpräferenzen der Person wurden geändert.",
            details={"person_name": person["name"], "patch": patch, "conflicts": conflicts},
        )
        return {
            **updated,
            "conflicts": conflicts,
        }

    def reset_global_persona(self) -> dict[str, Any]:
        personality = self.personality.reset_defaults()
        relationship = self.relationship.reset_global_state()
        self.audit.log(
            action="persona.global_reset",
            target_type="personality",
            target_id="default_personality",
            summary="Globale Persönlichkeit und globale Beziehungsdynamik wurden zurückgesetzt.",
            details={"personality": personality, "relationship": relationship},
        )
        return {"personality": personality, "global_relationship_state": relationship}

    def reset_person_persona(self, person_id: int) -> dict[str, Any] | None:
        person = self.profile.get_person_by_id(person_id)
        if not person:
            return None

        for trait_type in (
            "response_humor_preference",
            "response_style_preference",
            "response_length_preference",
        ):
            self.profile.clear_trait(person["name"], trait_type)

        relationship = self.relationship.reset_person_state(person_id)
        preferences = self.get_person_preferences(person_id)
        self.audit.log(
            action="persona.person_reset",
            target_type="person",
            target_id=str(person_id),
            summary="Personenspezifische Antwortdynamik wurde zurückgesetzt.",
            details={"person_name": person["name"], "relationship": relationship},
        )
        return {
            "person_id": person_id,
            "person_name": person["name"],
            "relationship_state": relationship,
            "preferences": preferences["preferences"] if preferences else {},
        }

    def propose_memory(
        self,
        *,
        content: str,
        category: str = "general",
        subject: str | None = None,
        source: str = "api",
    ) -> dict[str, Any]:
        if category == "general":
            decision = self.decision_engine.analyze_chat(content, subject)
            if decision.candidates:
                candidate = decision.candidates[0]
                return self.memory.propose(
                    content=candidate.content,
                    category=candidate.category,
                    subject=candidate.subject,
                    source=source,
                    dedupe_statuses=("pending", "approved"),
                    candidate_kind=candidate.kind.value,
                    decision_reason=candidate.reason,
                    confidence=candidate.confidence,
                )

        return self.memory.propose(
            content=content,
            category=category,
            subject=subject,
            source=source,
        )

    def preview_chat_prompt(
        self,
        message: str,
        person_name: str | None = None,
        search_context: str | None = None,
    ) -> dict[str, Any]:
        settings = self.settings.get_effective()
        status = self.get_status()
        effective_personality, effective_response_style, preference_lines = self._personalize_response(
            person_name=person_name,
            default_response_style=settings.response_style,
        )
        recent_messages, selection_meta = self.conversation.select_prompt_messages(
            person_name=person_name,
            current_message=message,
            limit=settings.llm_history_turns,
        )
        notes_lines = self._notes_for_prompt(person_name)
        from app.services.memory_service import MemoryService
        session_memory = MemoryService().build_session_context(person_name)
        try:
            from app.brain.tools import LOOKUP, active_tools, schemas
            tool_schemas = schemas(active_tools())
        except Exception as exc:  # noqa: BLE001 — ohne Werkzeuge weiter wie bisher
            self.audit.log_warn(source="assistant.action", message=f"Werkzeuge nicht ladbar: {type(exc).__name__}: {exc}")
            tool_schemas, LOOKUP = [], ""
        # Kann das Modell nachschlagen, reicht die Kurzlage (spart Tokens)
        has_lookup = any((t.get("function") or {}).get("name") == LOOKUP for t in tool_schemas)
        try:
            from app.services.situation_service import build_situation
            situation = build_situation(brief=has_lookup)
            if situation and has_lookup:
                from app.services.situation_service import prefetch_for
                extra = [] if self._answers_followup(message, person_name) else prefetch_for(message)
                if extra:
                    situation += "\nNachgeschlagen zu dieser Frage:\n" + "\n".join(extra)
                    # Dieselbe Frage schon einmal gestellt? Die alte Antwort war dann
                    # offenbar nicht gut — sonst wiederholt das Modell sie wörtlich.
                    recent_messages = self._drop_repeated_question(recent_messages, message)
        except Exception as exc:  # noqa: BLE001 — ohne Lagebild weiter wie bisher
            self.audit.log_warn(source="situation", message=f"Lagebild fehlgeschlagen: {type(exc).__name__}: {exc}")
            situation = None
        payload = self.prompt_builder.build_chat_payload(
            message=message,
            person_name=person_name,
            personality=effective_personality,
            approved_memories=self._approved_memories_for_prompt(person_name, message=message),
            person_gender_line=self._person_gender_line(person_name),
            recent_messages=recent_messages,
            runtime_facts={
                "battery_level": status["battery_level"],
                "display_status": status["display_status"],
                "device_state": status["device"]["effective_state"],
            },
            response_style=effective_response_style,
            explain_only_on_request=settings.explain_only_on_request,
            person_preference_lines=preference_lines,
            search_context=search_context,
            notes_lines=notes_lines,
            session_memory=session_memory,
            situation=situation,
            has_tools=bool(tool_schemas),
            has_lookup=has_lookup,
        )
        if tool_schemas:
            payload["tools"] = tool_schemas
        payload["llm_max_tokens"] = settings.llm_max_tokens
        payload["context"]["selection"] = selection_meta
        return payload

    def _learn_from_interaction(self, person_name: str | None, message: str) -> dict[str, Any] | None:
        if not person_name:
            return None
        try:   # Reise mit Datum sofort als Faden merken (nicht erst bei der Auswertung alle 6 h)
            from app.modules.threads import travel
            note = travel.remember(person_name, message)
            if note:
                self._travel_notes[person_name.lower()] = note
        except Exception as exc:  # noqa: BLE001
            self.audit.log_warn(source="threads", message=f"Reise-Erkennung fehlgeschlagen: {type(exc).__name__}: {exc}")
        try:   # Zeitraum und Mitreisende merken — beantwortet später „wann sind wir zurück?“
            from app.services import household_plans
            household_plans.observe(person_name, message)
        except Exception as exc:  # noqa: BLE001
            self.audit.log_warn(source="threads", message=f"Reise merken fehlgeschlagen: {type(exc).__name__}: {exc}")
        person = self.profile.get_person(person_name)
        if not person:
            return None
        return self.relationship.apply_user_message(person_id=person["id"], message=message)

    def _keep_preferences(self, person_name: str | None, decision: Any, memories: list[dict[str, Any]], heard: str = "") -> None:
        """„Wir mögen …“, „ich mag keine …“: klar gesagt gilt sofort, ohne Freigabe. Sichtbar und löschbar in der App."""
        if not person_name:
            return
        clear = {c.content: c for c in decision.candidates
                 if c.subject == person_name and (c.reason in ("explicit_preference_statement", "explicit_dislike_statement")
                    or c.category in ("favorite_food", "favorite_drink", "height", "occupation", "hometown", "residence", "pet", "family_relation")
                    or c.category == "favorite_color" and "farbe" in heard.lower())}
        for i, m in enumerate(memories):
            c = clear.get(str(m.get("content")))
            if c is None or m.get("status") != "pending":
                continue
            try:
                kept = self.approve_memory(int(m["id"]))
                if kept:
                    memories[i] = {**m, "status": "approved"}
                    self._travel_notes[person_name.lower()] = f"Ich habe mir gemerkt, dass du {c.profile_value} {'nicht magst' if c.category == 'dislike' else 'magst'}." \
                        if c.category in ("preference", "dislike") else "Das habe ich mir gemerkt."
            except Exception as exc:  # noqa: BLE001 — bleibt dann ein Vorschlag
                self.audit.log_warn(source="memory", message=f"Vorliebe nicht übernommen: {type(exc).__name__}: {exc}")

    def _get_last_user_message(self, person_name: str | None) -> str | None:
        with get_connection() as conn:
            if person_name:
                row = conn.execute(
                    "SELECT message FROM conversation_messages WHERE role='user'"
                    " AND lower(coalesce(person_name,''))=lower(?)"
                    " ORDER BY id DESC LIMIT 1",
                    (person_name,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT message FROM conversation_messages WHERE role='user'"
                    " ORDER BY id DESC LIMIT 1"
                ).fetchone()
        return row["message"] if row else None

    @staticmethod
    def _weather_facts(messages: list[dict[str, Any]]) -> str:
        """Alles, woraus eine Wetterzahl stammen darf: Prompt, Gespräch und die Wetterdaten."""
        from app.services.situation_service import lookup
        return "\n".join([str(m.get("content")) for m in messages] + list(lookup(["weather"]) or [])) or " "

    def _truth_source(self, payload: dict[str, Any], extra: list[str] | None = None) -> dict[str, Any]:
        """Woraus Termine und Laufzeiten stammen dürfen. Erikas eigene frühere Sätze zählen nicht, sonst bestätigt sich eine Erfindung selbst."""
        if payload.get("llm_long"):
            return {}                             # Geschichten dürfen erfinden
        rows = payload.get("messages") or []
        known = "\n".join([str(m.get("content")) for m in rows if m.get("role") != "assistant"
                           and not (m.get("role") == "user" and str(m.get("content")).rstrip().endswith("?"))] + list(extra or [])) or " "

        def calendar(sentence: str) -> str:
            from app.search.providers.homeassistant import HomeAssistantProvider
            self.audit.log_warn(source="assistant.action", message=f"Erfundener Termin durch den Kalender ersetzt: '{sentence.strip()[:160]}'")
            m = re.search(r"\b(übermorgen|morgen|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|diese\s+woche)\b", sentence, re.IGNORECASE)
            day = (m.group(1) if m else "heute").lower()
            try:
                found = HomeAssistantProvider().search(f"Was steht {'am ' if day.endswith('tag') or day == 'mittwoch' else ''}{day} an?")
            except Exception:  # noqa: BLE001
                found = None
            said = " ".join(str((found or {}).get("snippet") or "").split())
            return f"Im Kalender steht: {said}" + ("" if said.endswith((".", "!")) else ".") if said else ""
        return {"known": lambda: known, "calendar": calendar}

    @staticmethod
    def _local_only() -> bool:
        """Nur lokales Sprachmodell: auch keine Websuche — die Frage bliebe sonst nicht im Haus."""
        try:
            from app.brain import local_llm
            return local_llm.local_only()
        except Exception:  # noqa: BLE001
            return False

    def _prepare_chat(self, message: str, person_name: str | None = None, logged_as: str | None = None) -> tuple[str, dict[str, Any], list[dict[str, Any]], Any, Any]:
        from app.search.service import SearchResult
        settings = self.settings.get_effective()
        captured = self.microphone.capture_text(message)
        from app.memory import told
        decision = self.decision_engine.analyze_chat(told.tidy(logged_as or captured), person_name)
        self._learn_from_interaction(person_name, logged_as or captured)
        proposed_memories = [
            self.memory.propose(
                content=candidate.content,
                category=candidate.category,
                subject=candidate.subject,
                source="chat_auto",
                dedupe_statuses=("pending", "approved"),
                candidate_kind=candidate.kind.value,
                decision_reason=candidate.reason,
                confidence=candidate.confidence,
            )
            for candidate in decision.candidates
            if candidate.kind in {CandidateKind.MEMORY, CandidateKind.PROFILE}
        ]

        self._keep_preferences(person_name, decision, proposed_memories, captured)

        interest_signal = self.conversation.detect_interest_signal(
            person_name=person_name,
            text=logged_as or captured,
            threshold=settings.topic_interest_threshold,
            window_days=settings.topic_interest_window_days,
        )
        if interest_signal:
            proposed_memories.append(
                self.memory.propose(
                    content=interest_signal["content"],
                    category=interest_signal["category"],
                    subject=interest_signal["subject"],
                    source="chat_topic_tracking",
                    dedupe_statuses=("pending", "approved"),
                    candidate_kind=CandidateKind.MEMORY.value,
                    decision_reason=interest_signal["reason"],
                    confidence=interest_signal["confidence"],
                )
            )
            # Auto-Promote: Bei doppeltem Schwellwert wird Interesse zu Profilwissen
            promote_threshold = settings.topic_interest_threshold * 2
            if (
                interest_signal["category"] == "interest_signal"
                and interest_signal.get("mention_score", 0) >= promote_threshold
                and person_name
            ):
                topic_label = interest_signal.get("topic", "").capitalize()
                from app.conversation.house_words import is_house_word
                if is_house_word(topic_label):
                    topic_label = ""
                # Grüße und Funktionswörter niemals als Interesse promoten
                _NO_PROMOTE = {
                    "guten", "gute", "hallo", "hello", "moin", "morgen", "abend",
                    "nacht", "tschüss", "okay", "danke", "soll", "sollte",
                    "machen", "macht", "welchen", "welche", "letzten", "ersten",
                    "nächsten", "wurde", "werden", "haben", "sein",
                    # Verben / Partizipien
                    "gespielt", "gemacht", "gesagt", "geworden", "gegeben",
                    "gesehen", "gehört", "gefunden", "gesucht", "gefragt",
                    "steht", "stehen", "liegt", "liegen", "läuft", "sitzt",
                    "passiert", "existiert", "geboren", "gestorben",
                    # Generische Nomen
                    "platz", "stelle", "ort", "punkt", "lage", "fall",
                    "schritt", "teil", "form", "grund", "tage", "wochen",
                    "monat", "jahr", "uhr", "zeit", "zahl", "wert", "name",
                    # Adjektive
                    "bekannt", "berühmt", "wichtig", "richtig", "falsch",
                    "möglich", "nötig", "fertig", "klein", "groß", "neu", "alt",
                }
                if topic_label and topic_label.lower() not in _NO_PROMOTE and len(topic_label) >= 5:
                    promoted = self.profile.upsert_fact_if_missing(
                        person_name=person_name,
                        trait_type="interest",
                        value=topic_label,
                        confidence=0.8,
                    )
                    if promoted:
                        self.audit.log(
                            action="interest.auto_promoted",
                            target_type="profile_fact",
                            target_id=person_name,
                            summary=f"Interesse '{topic_label}' automatisch zu Profilwissen promoviert.",
                            details={"topic": topic_label, "score": interest_signal.get("mention_score")},
                        )

        # Web-Recherche wenn nötig (nie nach Leuten aus dem Haus)
        from app.services import household_people, lookup_open
        search_result: SearchResult | None = None
        search_context: str | None = None
        from app.brain import no_llm
        if not no_llm.active() and self.search.needs_search(captured) and not self._answer_from_own_data(captured) \
                and not self._local_only() and not self._answers_followup(captured, person_name) \
                and not household_people.named(captured) and not self._PERSONAL.search(captured) and not self._COMMON.search(captured) and not self._VAGUE.search(captured):
            query = self.search.extract_query(captured) if not self._elliptic(captured, person_name) else ""
            if self._NOT_DATES.search(captured):
                query = "TV Programm heute Abend 20:15" if re.search(r"fernseh|\btv\b", captured, re.IGNORECASE) else captured
            # Pronomen/Verweisworte ("danach", "das") → Thema aus vorheriger Nutzernachricht
            if query and self.search.is_reference_query(query):
                prev = self._get_last_user_message(person_name)
                if prev:
                    query = self.search.extract_query(prev)
            unclear = not query or query.strip().lower() == captured.strip().lower() and lookup_open.wanted(captured)       # „such im Internet“ ohne Thema
            search_result = None if unclear else self._looked_up.pop(query, None) or self.search.search(query)
            asked_web = re.match(r"\W*suche im internet nach\b", captured, re.IGNORECASE)
            if not search_result and asked_web:
                search_result = self.search.search(query)          # zugesagt, also ein zweiter Versuch
            if search_result:
                search_context = self.search.format_prompt_block(search_result)
            elif unclear and lookup_open.wanted(captured):
                search_context = "[Web-Recherche]: Es wurde nicht gesucht, weil unklar ist, wonach. Frag in einem kurzen Satz, wonach du suchen sollst."
            elif asked_web:                                         # sonst behauptet das Modell, es habe kein Internet
                search_context = "[Web-Recherche]: Die Suche lief gerade, fand aber nichts. Sag genau das in einem kurzen Satz. Nenne keine Vermutung und behaupte nicht, du hättest kein Internet."

        # Kurze Bestätigung ("ja gerne", "bitte", etc.) → prüfe was Erika zuletzt angeboten hat
        _AFFIRMATION = re.compile(
            r"^\s*(ja|jo|ok|gerne|bitte|klar|super|toll|natürlich|genau|stimmt|richtig|"
            r"ja\s+gerne|ja\s+bitte|ja\s+klar|sehr\s+gerne|ja\s+natürlich|"
            r"ja\s+genau|ja\s+stimmt|ja\s+richtig|ja\s+super|das\s+stimmt|"
            r"klingt\s+gut|mach\s+das|go|yes)\s*[!.?]?\s*$",
            re.IGNORECASE,
        )
        try:
            from app.services.situation_service import is_enabled as _situation_on
            situation_on = _situation_on()
        except Exception:  # noqa: BLE001
            situation_on = False
        # Mit Lagebild stehen Wetter/Termine schon im Prompt — ein „Ja“ gilt dann
        # meist einem Angebot („Soll ich dich erinnern?“), keiner Suche.
        if not search_result and not situation_on and _AFFIRMATION.match(captured.strip()):
            try:
                with get_connection() as conn:
                    row = conn.execute(
                        "SELECT message FROM conversation_messages "
                        "WHERE role = 'assistant' ORDER BY created_at DESC LIMIT 1"
                    ).fetchone()
                last_reply = (row["message"] if row else "").lower()
                forced: str | None = None
                if any(w in last_reply for w in ("wetter", "vorhersage", "temperatur", "grad")):
                    forced = "wetter heute morgen"
                elif any(w in last_reply for w in ("termin", "kalender", "liegt an", "steht an",
                                                    "veranstaltung", "abrufen")):
                    forced = "was liegt heute an"
                if forced:
                    search_result = self.search.search(forced)
                    if search_result:
                        search_context = self.search.format_prompt_block(search_result)
            except Exception as exc:
                self.audit.log_warn(source="search", message=f"Bestätigungs-Suchanfrage fehlgeschlagen: {type(exc).__name__}: {exc}")

        payload = self.preview_chat_prompt(captured, person_name, search_context=search_context)
        note = self._travel_notes.get((person_name or "").lower())
        msgs = payload.get("messages") or []
        if note and msgs and msgs[0].get("role") == "system":
            payload["just_noted"] = note        # der kurze Prompt ersetzt die Systemnachricht
            msgs[0]["content"] = (f"{msgs[0]['content']}\n\nGerade eben neu gemerkt: {note} "
                                  "Bestätige das der Person in einem kurzen Halbsatz.")
        self._log_event("speech_input", {"text": logged_as or captured, "person_name": person_name})
        self._log_message("user", logged_as or captured, person_name)
        self.conversation.record_user_topics(person_name, logged_as or captured)

        with get_connection() as conn:
            write_state(conn, "display_status", "listening")
            write_state(conn, "active_person_name", person_name)

        return captured, payload, proposed_memories, decision, search_result

    def _elliptic(self, text: str, person_name: str | None) -> bool:
        """„Wer war als Erster oben?“ nach dem Mount Everest: Ohne das Thema fand die Suche den Großglockner."""
        nouns = [w for w in re.findall(r"[\wäöüß-]+", text)[1:] if w[:1].isupper() and not re.match(r"(?:Erste|Zweite|Dritte|Letzte|Erika)", w)]
        if nouns or len(text.split()) > 7 or re.search(r"\d|wetter|temperatur|regen|termin|internet|öffnungszeit", text, re.IGNORECASE):
            return False
        try:
            from app.services import followup
            return bool(followup._earlier(person_name)[1])
        except Exception:  # noqa: BLE001
            return False

    def _build_search_query_from_context(
        self,
        llm_reply: str,
        user_message: str,
        person_name: str | None,
    ) -> str:
        """
        Baut einen sinnvollen Suchbegriff aus dem LLM-Reply + User-Nachricht.
        Strategie:
        1. Eigennamen/Entitäten aus LLM-Reply extrahieren (z.B. 'SV Darmstadt')
        2. Persönliche Pronomen in User-Nachricht durch Profil-Fakten ersetzen
        3. Fallback: User-Nachricht bereinigt
        """
        import re as _re

        # 1. Entitäten aus LLM-Reply extrahieren
        # Sucht nach "über X", "zu X", "von X" gefolgt von Eigenname
        entity_match = _re.search(
            r'(?:über|zu|von|bei|für)\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß0-9\s\.\-]{2,40}?)(?:\.|,|\?|!|$|\s+(?:weiß|habe|kann|soll))',
            llm_reply, _re.IGNORECASE
        )
        entity = entity_match.group(1).strip() if entity_match else ""

        # 2. Persönliche Referenzen in User-Nachricht durch Profil-Fakten ersetzen
        query = user_message
        if person_name:
            person = self.profile.get_person(person_name)
            facts = {f["trait_type"]: f["value"] for f in (person.get("facts") or [])} if person else {}

            _PERSONAL_REPLACEMENTS = [
                (_re.compile(r'\bmein(?:en?)?\s+lieblingsverein\b', _re.I), facts.get("interest", "")),
                (_re.compile(r'\bmein(?:e)?\s+lieblingsfarbe\b', _re.I), facts.get("favorite_color", "")),
                (_re.compile(r'\bmein(?:en?)?\s+lieblingsessen\b', _re.I), facts.get("favorite_food", "")),
                (_re.compile(r'\bmein(?:e)?\s+vorliebe\b', _re.I), facts.get("preference", "")),
                (_re.compile(r'\bmein(?:e)?\s+(?:hobby|interesse)\b', _re.I), facts.get("interest", "")),
                (_re.compile(r'\bmeinen?\s+verein\b', _re.I), facts.get("interest", "")),
                (_re.compile(r'\bich\b', _re.I), person_name or ""),
            ]
            for pattern, replacement in _PERSONAL_REPLACEMENTS:
                if replacement:
                    query = pattern.sub(replacement, query)

        # 3. Bestes Ergebnis wählen: Eigenname > ersetzte Query > Original
        if entity and len(entity) > 3:
            return entity
        query = query.strip()
        if query and not _re.match(r'^(was|wie|wer|wo|wann|welche[rs]?)\s+weißt\b', query, _re.I):
            return query
        return user_message.strip()

    def _complete_followup(self, captured: str, person_name: str | None) -> str | None:
        from app.services import followup
        try:
            from app.services import rephrase
            plain = rephrase.smooth(captured)
            full = followup.complete(plain, person_name, self) or (plain if plain != captured else None)
        except Exception as exc:  # noqa: BLE001 — dann bleibt der Satz, wie er ist
            self.audit.log_warn(source="followup", message=f"{type(exc).__name__}: {exc}")
            full = None
        followup.remember(person_name, captured, full or captured)
        return full

    def _record_direct_chat_input(self, captured: str, person_name: str | None, *, logged: bool = False) -> None:
        # logged=True: _prepare_chat hat Eingabe und Themen schon festgehalten (Vorlagen-Antwort
        # nach dem LLM-Vorlauf) — sonst stünde die Nachricht doppelt im Verlauf
        if not logged:
            self._log_event("speech_input", {"text": captured, "person_name": person_name})
            self._log_message("user", captured, person_name)
            self.conversation.record_user_topics(person_name, captured)
        with get_connection() as conn:
            write_state(conn, "display_status", "listening")
            if person_name is not None:
                write_state(conn, "active_person_name", person_name)

    def _finalize_chat(self, reply: str, person_name: str | None) -> None:
        sanitized_reply = self._sanitize_reply_text(reply)
        from app.memory import told
        told.honour(sanitized_reply, person_name, self)
        with get_connection() as conn:
            write_state(conn, "display_status", "responding")
            write_state(conn, "last_conversation_at", now_iso())
            # active_person_name wird hier NICHT geändert — wird nur über
            # das Display-Dropdown oder Kamera-Erkennung gesetzt/gelöscht

        self._log_message("assistant", sanitized_reply, person_name)
        self._log_event("display_status", {"status": "responding"})

    _OWN_STATE_WORDS = set("""wie ist war was der die das dein deine deiner status lage zustand gerätezustand geraetezustand gerät geraet system aktuell aktuelle
        aktueller aktuellen gerade jetzt denn so und hallo hey erika bitte mal sag mir zeig du bist geht es dir bei von vom des im moment allgemein allgemeine
        gib einen kurz kurzen steht sieht aus heute""".split())

    def _asks_own_state(self, message: str) -> bool:
        """„Status der Waschmaschine“ und „Lage in der Welt“ meinen nicht Erika."""
        words = re.findall(r"[\wäöüß]+", message.casefold())
        return all(w in self._OWN_STATE_WORDS for w in words)

    @staticmethod
    def _names_a_device(message: str) -> bool:
        """„Wie viel Akku hat der Zoe?“ meint das Auto, „… hat Willi?“ den Mäher, nicht Erika."""
        from app.services import equipment
        try:
            cfg = equipment.config()
            names = equipment.car_names(cfg) + [r["name"] for kind in ("vacuum", "lawn_mower") for r in equipment.robots(cfg, kind)]
            words = {w for n in names for w in re.findall(r"[\wäöüß]{3,}", str(n).lower())}
        except Exception:  # noqa: BLE001
            return False
        return bool(words & set(re.findall(r"[\wäöüß]{3,}", message.lower())))

    def _try_answer_runtime_question(self, message: str) -> str | None:
        status = self.get_status()
        if self.BATTERY_QUESTION_PATTERN.search(message) and not self._VEHICLE_CONTEXT_PATTERN.search(message) and not self._names_a_device(message):
            return f"Mein Akkustand liegt gerade bei {status['battery_level']} %."
        if self.UPDATE_QUESTION_PATTERN.search(message):
            update_status = status["device"]["update_status"]
            if update_status == "idle":
                return f"Nein, es steht kein Update an. Mein Akku ist bei {status['battery_level']} %."
            if update_status == "available":
                return "Ja, es gibt ein ausstehendes Update. Es wurde noch nicht gestartet."
            if update_status == "failed":
                return "Ein Update ist fehlgeschlagen. Das sollte geprüft werden."
            return f"Ein Update läuft gerade. Aktueller Stand: {update_status}."
        if self.DISPLAY_QUESTION_PATTERN.search(message):
            return f"Mein Display steht gerade auf {status['display_status']}."
        if self.DEVICE_STATE_QUESTION_PATTERN.search(message) and self._asks_own_state(message):
            state = {"ready": "bereit", "busy": "beschäftigt", "error": "gestört", "updating": "beim Update",
                     "offline": "offline"}.get(str(status['device']['effective_state']), status['device']['effective_state'])
            display = {"responding": "läuft", "offline": "ist nicht erreichbar"}.get(
                str(status['display_status']), status['display_status'])
            return f"Alles gut: Ich bin {state}, mein Akku ist bei {status['battery_level']} % und das Display {display}."
        return None

    def _try_answer_person_knowledge_question(self, message: str, speaker: str | None = None) -> str | None:
        match = self.KNOWLEDGE_QUESTION_PATTERN.search(message)
        if not match:
            return None

        person_name = match.group(1).strip()
        if person_name.lower() in ("mich", "mir") and speaker:
            person_name = speaker
        profile = self.profile.get_person(person_name)
        approved_memories = self.memory.list_approved_for_subject(person_name)
        if not profile and not approved_memories:
            # „Was weißt du über Trade Republic / meinen Verein / den Lauf …“ — keine Person
            return None

        me = match.group(1).strip().lower() in ("mich", "mir")
        profile_facts = []
        likes: dict[str, list[str]] = {"preference": [], "dislike": []}
        if profile:
            from app.conversation.house_words import clean_facts
            for fact in clean_facts(profile["facts"]):
                trait = fact["trait_type"]
                value = fact["value"]
                if trait == "person_profile":
                    continue
                if trait == "birthday":
                    line = self._birthday_line(value, you=me, name=person_name)
                    if line:
                        profile_facts.append(line)
                    continue
                if trait in likes:
                    likes[trait].insert(0, str(value))          # zuletzt Gesagtes zuerst
                elif trait == "height":
                    profile_facts.append(f"{person_name} ist {value} groß.")
                elif trait == "favorite_color":
                    profile_facts.append(f"{person_name} mag die Farbe {value}.")
                elif trait == "eye_color":
                    profile_facts.append(f"{person_name} hat {value} Augen.")
                elif trait == "age":
                    profile_facts.append(f"{person_name} ist {value} Jahre alt.")
                elif trait == "occupation":
                    profile_facts.append(f"{person_name} arbeitet als {value}.")
                elif trait == "hometown":
                    profile_facts.append(f"{person_name} kommt aus {value}.")
                elif trait == "residence":
                    profile_facts.append(f"{person_name} wohnt in {value}.")
                elif trait == "language":
                    profile_facts.append(f"{person_name} spricht {value}.")
                elif trait == "favorite_food":
                    profile_facts.append(f"{person_name} isst am liebsten {value}.")
                elif trait == "favorite_drink":
                    profile_facts.append(f"{person_name} trinkt am liebsten {value}.")
                elif trait == "pet":
                    if ":" in value:
                        pet_type, pet_name = value.split(":", 1)
                        profile_facts.append(f"{person_name} hat einen {pet_type} namens {pet_name}.")
                    else:
                        profile_facts.append(f"{person_name} hat einen {value}.")
                elif trait == "family_relation":
                    if ":" in value:
                        relation, relation_name = value.split(":", 1)
                        profile_facts.append(f"{self._possessive_form(person_name)} {relation} heißt {relation_name}.")
                    else:
                        profile_facts.append(f"{person_name}: {value}")
                elif trait == "person_relationship":
                    if ":" in value:
                        relation, other_person = value.split(":", 1)
                        profile_facts.append(f"{other_person} ist {self._possessive_form(person_name)} {relation}.")
                    else:
                        profile_facts.append(f"{person_name}: {value}")
                # andere Merkmale (z. B. Einstellungen wie write_calendar_entity) nicht vorlesen

        memory_only_items = [
            item["content"]
            for item in approved_memories
            if item.get("candidate_kind") == CandidateKind.MEMORY.value
        ]

        # Alle Vorlieben in einem Satz: vorher fiel nach drei Punkten alles Weitere weg
        joined = lambda items: items[0] if len(items) == 1 else f"{', '.join(items[:-1])} und {items[-1]}"  # noqa: E731
        spoken = [f"{person_name} mag {joined(likes['preference'][:6])}."] if likes["preference"] else []
        spoken += [f"Nicht so gern {'magst du' if me else f'mag {person_name}'} {joined(likes['dislike'][:4])}."] if likes["dislike"] else []
        own = None
        if me and profile:                    # Was jemand über sich selbst sagt, bekommt nur er selbst zu hören
            from app.memory import told
            own = told.spoken(profile["facts"])
        if profile_facts or spoken or own:
            details = " ".join(profile_facts[:3] + spoken)
            if me:
                said = f"Über dich weiß ich zum Beispiel: {self._to_second_person(details, person_name)}" if details else ""
                return " ".join(x for x in (said, own) if x)
            return f"Über {person_name} weiß ich aktuell Folgendes: {details}"

        if memory_only_items:
            details = " ".join(memory_only_items[:2])
            return (
                f"Über {person_name} gibt es aktuell freigegebene Aussagen, aber noch kein bestätigtes Profilwissen. "
                f"Bisher gespeichert ist: {details}"
            )

        if profile:
            return f"Über {person_name} ist aktuell noch kein bestätigtes Wissen gespeichert."

        return f"Über {person_name} weiß ich aktuell noch nichts."

    # „Sag mir Bescheid, wenn der Dacia voll geladen ist“ will keine Auskunft über den
    # Akkustand jetzt, sondern später eine Meldung (Werkzeug erinnern_wenn).
    _NOTIFY_LATER = re.compile(
        r"\b(?:bescheid|meld\w*\s+dich|benachrichtig\w*|erinner\w*)\b.*\b(?:wenn|sobald|falls)\b"
        r"|\b(?:wenn|sobald|falls)\b.*\b(?:bescheid|meld\w*\s+dich|benachrichtig\w*|erinner\w*)\b", re.IGNORECASE)
    _STATUS_SKILLS = frozenset({"vehicle", "pv", "robot", "home_status", "places", "summary", "calendar"})
    _REMIND_ME = re.compile(r"\b(?:erinner\w*\s+(?:mich|uns)|(?:mich|uns)\b.{0,60}\berinner\w*|weck\w*\s+mich)\b", re.IGNORECASE)

    _TOPIC_WEATHER = re.compile(r"\b(?:wetter|regen\w*|regnet|schirm|schnee|temperatur)\b", re.IGNORECASE)
    _TOPIC_OTHER = re.compile(r"\b(?:kalender|termine?|steht\s+an|vor|anziehen|jacke|unternehmen|aufgaben|müll\w*)\b", re.IGNORECASE)

    @classmethod
    def _two_topics(cls, text: str) -> bool:
        """„Was steht im Kalender, und brauche ich einen Schirm?“ — feste Antworten kennen nur eine
        Hälfte. Das Sprachmodell bekommt beide Datensätze und beantwortet beides."""
        if cls._TOPIC_WEATHER.search(text) and re.search(r"\b(?:spiel\w*|fußball|anpfiff|konzert)\b", text, re.IGNORECASE):
            return True                     # „Wetter beim Spiel von St. Pauli“ zeigte das Wetter in Paulista
        halves = re.split(r"\b(?:und|sowie)\b", text, maxsplit=1)
        return len(halves) == 2 and any(cls._TOPIC_WEATHER.search(a) and cls._TOPIC_OTHER.search(b)
                                        for a, b in (halves, halves[::-1]))

    def _dispatch_skills(self, ctx: SkillContext) -> tuple[str | None, str, Any | None]:
        """Iteriert die Skill-Registry (app/skills/), gibt (reply, reason, extra)
        des ersten Treffers zurück, oder (None, "", None) wenn nichts passt.

        Ersetzt die früher zwei unabhängigen, auseinandergelaufenen if/elif-Ketten
        in chat() und stream_chat() — beide riefen bisher unterschiedliche Teilmengen
        der ~18 Command-Handler auf (chat() kannte z.B. keine Kalender-/Erinnerungs-/
        Timer-Befehle). Template-Suche (_try_template_search) bleibt bewusst
        AUSSERHALB dieser Schleife: sie läuft im Original-Code erst NACH
        _prepare_chat() (Decision-Engine + Memory-Vorschläge), nicht davor — das
        wird unten in chat()/stream_chat() weiterhin exakt so sequenziert."""
        from app.skills.registry import get_skills
        self._take_reply_card()  # Karte eines früheren Aufrufs nicht weiterreichen
        later = bool(self._NOTIFY_LATER.search(ctx.message or "")) or self._two_topics(ctx.message or "")
        for skill in get_skills():
            if later and skill.name in (self._STATUS_SKILLS | {"plans"}):
                continue
            if not skill.can_handle(ctx):
                continue
            reply, extra = skill.handle(ctx)
            if reply:
                return reply, skill.reason, extra
        return None, "", None

    SPOKEN_LIMIT = 300      # Zeichen, ≈ 20 Sekunden Vorlesen
    _SEARCH_MARKER = "SUCHE:"

    @staticmethod
    def _is_search(text: str) -> bool:
        """„SUCHE: …“, auch mit Tippfehler des Modells („SUCH: …“)."""
        return bool(re.match(r"\s*(?:SUCHE?|SUCHEN)\s*:|\s*<\|?tool|\s*(?:call:|nachsch)", text or "", re.IGNORECASE))
    _SEARCH_FILLERS = [
        "Lass mich kurz nachschauen …",
        "Moment, ich schaue nach …",
        "Einen Moment, ich recherchiere kurz …",
    ]

    @classmethod
    def _extract_search_marker(cls, reply: str) -> str | None:
        """Erkennt das vom LLM selbst gesetzte Unsicherheits-Signal
        "SUCHE: <anfrage>" (case-/whitespace-tolerant) und liefert die
        Suchanfrage — oder None, wenn die Antwort bereits final ist."""
        text = (reply or "").strip()
        if not cls._is_search(text):
            return None
        query = text.split(":", 1)[1].strip(" :\"'")
        return query or None

    def _document_answer(self, asked: str, reply: str, person_name: str | None) -> dict[str, Any]:
        """Frage zu einer geschickten Unterlage: nichts davon ins Gesprächsgedächtnis, in die Themen oder auf das Display."""
        from app.modules.plus import photo_talk
        reply = self._sanitize_reply_text(reply)
        photo_talk.remember(asked, reply, person_name)
        return {"reply": reply, "llm_provider": "core", "used_fallback": False, "proposed_memories": [], "status": self.get_status(),
                "decision": {"should_respond": True, "response_reason": "document_answer", "candidates": []}}

    def chat(self, message: str, person_name: str | None = None, client_id: str | None = None) -> dict[str, Any]:
        from app.services.person_resolve import resolve_person_name
        person_name = resolve_person_name(person_name)   # App-Konto „Tobias Baum“ → Person „Tobias“
        switch_log.speaking(person_name)
        captured = self.microphone.capture_text(message)
        self._save_evening_recap_response(captured, person_name)
        full = self._complete_followup(captured, person_name)      # „und gestern?“ → ganze Frage
        ctx = SkillContext(message=full or message, captured=full or captured, person_name=person_name, core=self,
                           client_id=client_id)
        reply, reason, extra = self._dispatch_skills(ctx)
        from app.profile import manners
        if reply is not None and reason == "document_answer":
            return self._document_answer(captured, reply, person_name)
        if reply is not None:
            self._learn_from_interaction(person_name, captured)
            note = self._travel_notes.pop((person_name or "").lower(), None)
            if note:
                reply = f"{reply} {note}"
            reply = manners.touch(captured, reply, person_name)
            self._record_direct_chat_input(captured, person_name)
            sanitized = self._sanitize_reply_text(reply)
            self._finalize_chat(sanitized, person_name)
            self._store_reply_text(sanitized)
            if extra:
                self._update_display_intent(extra, person_name)
            result: dict[str, Any] = {
                "reply": sanitized,
                "llm_provider": "core" if reason == "core_direct_answer" else "template",
                "used_fallback": False,
                "decision": {"should_respond": True, "response_reason": reason, "candidates": []},
                "proposed_memories": [],
                "status": self.get_status(),
            }
            if reason == "core_direct_answer":
                result["llm_context"] = self.preview_chat_prompt(captured, person_name)
            skill_card = self._take_reply_card()
            if skill_card:
                result["card"] = skill_card
            return result

        # LLM-Pfad: _prepare_chat übernimmt Logging, Decision-Engine und Memory-Vorschläge
        captured, payload, proposed_memories, decision, search_result = self._prepare_chat(full or message, person_name, captured if full else None)
        template_text, template_search_result = self._try_template_search(captured, person_name)
        note = self._travel_notes.pop((person_name or "").lower(), None)
        if template_text and note:
            template_text = f"{template_text} {note}"
        if template_text:
            reply = self._sanitize_reply_text(template_text)
            self._finalize_chat(reply, person_name)
            self._store_reply_text(reply)
            if template_search_result:
                self._update_display_intent(template_search_result, person_name)
            result = {
                "reply": reply,
                "llm_provider": "template",
                "used_fallback": False,
                "decision": {"should_respond": True, "response_reason": "template", "candidates": []},
                "proposed_memories": proposed_memories,
                "status": self.get_status(),
            }
            card = self._reply_card(template_search_result)
            if card:
                result["card"] = card
            return result

        settings = self.settings.get_effective()
        payload["llm_max_tokens"] = self._dynamic_max_tokens(
            captured, payload.get("llm_max_tokens", settings.llm_max_tokens)
        )
        if self._tells_story(captured, [str(m.get("content")) for m in (payload.get("messages") or [])[1:-1] if m.get("role") == "user"][-1:]):
            payload["llm_long"] = True
        try:
            from app.brain import no_llm
            if no_llm.active():
                llm_result = {"reply": no_llm.reply(captured, person_name, self._answers_followup(captured, person_name), self), "provider": "core", "used_fallback": False}
            else:
                llm_result = self.llm.generate(payload, timeout_seconds=settings.llm_timeout_seconds)
            if llm_result.get("used_fallback"):
                self.audit.log_warn(source="llm.fallback", message=f"LLM-Fallback verwendet (Provider: {llm_result.get('provider','?')})")
        except Exception as _llm_exc:
            self.audit.log_error(source="llm", message=f"LLM nicht erreichbar: {type(_llm_exc).__name__}: {_llm_exc}")
            llm_result = {"reply": "Das kann ich leider gerade nicht beantworten.", "provider": "mock", "used_fallback": True}

        llm_result = self._run_tool_rounds(payload, llm_result, person_name, settings)

        # Reaktive Websuche: das LLM signalisiert selbst Unsicherheit via SUCHE:-Marker
        # (siehe Anweisung in prompt_builder.py), statt dass wir Hedging-Phrasen raten müssen.
        search_query = self._extract_search_marker(llm_result.get("reply", ""))
        if search_query:
            self.audit.log_info(source="chat.search_marker", message=f"SUCHE:-Marker ausgelöst — Nachricht: '{captured}' → Suchanfrage: '{search_query}'")
            followup = SearchService().search(search_query) if not self._local_only() else None
            self.audit.log_info(source="chat.search_marker", message=f"Websuche für '{search_query}': {'Treffer' if followup else 'KEIN Treffer'}")
            if followup:
                search_ctx_block = SearchService().format_prompt_block(followup)
                payload = self.preview_chat_prompt(captured, person_name, search_context=search_ctx_block)
                payload["llm_max_tokens"] = self._dynamic_max_tokens(
                    captured, payload.get("llm_max_tokens", settings.llm_max_tokens)
                )
                try:
                    llm_result = self.llm.generate(payload, timeout_seconds=settings.llm_timeout_seconds)
                except Exception as _llm_exc:
                    self.audit.log_error(source="llm", message=f"LLM nach Websuche nicht erreichbar: {type(_llm_exc).__name__}: {_llm_exc}")
                    llm_result = {"reply": "Das konnte ich leider auch nicht herausfinden.", "provider": "mock", "used_fallback": True}
            else:
                llm_result = {"reply": "Das konnte ich leider auch nicht herausfinden.", "provider": llm_result.get("provider", "mock"), "used_fallback": True}

        reply = self._sanitize_reply_text(llm_result["reply"])
        if llm_result.get("provider") != "core" and (truth := self._truth_source(payload, [str(a.get("result")) for a in llm_result.get("actions") or []])):
            from app.brain.reply_guard import invented_appointment, invented_duration, invented_moment, Gate
            if invented_appointment(reply, truth["known"]()) or invented_duration(reply, truth["known"]()) or any(invented_moment(x, truth["known"]()) for x in re.split(r"(?<=[.!?])\s+", reply)):
                gate = Gate(claims=False, **truth)
                reply = (gate.push(reply) + gate.finish()).strip() or reply
        if llm_result.get("provider") != "core":
            from app.brain.reply_guard import right_dates
            reply = right_dates(reply, "\n".join(str(m.get("content")) for m in payload.get("messages") or [] if m.get("role") != "assistant"))
        if not llm_result.get("actions"):
            claim = self._unbacked_action_claim(reply)
            if claim:
                rest, obj = claim
                self.audit.log_warn(source="assistant.action", message=f"Erfundene Aktion ({obj}) aus der Antwort entfernt: '{reply[:160]}'")
                reply = f"{rest} {self._claim_correction(obj)}".strip() if rest else self._claim_correction(obj)
        self._finalize_chat(reply, person_name)
        self._store_reply_text(reply)
        if search_result:
            self._update_display_intent(search_result, person_name)
        result = {
            "reply": reply,
            "llm_provider": llm_result.get("provider", "mock"),
            "used_fallback": llm_result.get("used_fallback", False),
            "llm_context": payload,
            "decision": {"should_respond": True, "response_reason": "llm", "candidates": []},
            "proposed_memories": proposed_memories,
            "status": self.get_status(),
        }
        topic_card = self._topic_card(captured)
        if topic_card:
            result["card"] = topic_card
        return result

    def _stream_two(self, parts: tuple[str, str], person_name: str | None, client_id: str | None) -> Any:
        """Erst der Befehl, dann der Gesprächsteil — für den Zuhörer eine Antwort."""
        first = ""
        for event in self.stream_chat(parts[0], person_name, client_id):
            if event.startswith("event: done"):
                first = str(json.loads(event.split("data: ", 1)[1]).get("reply") or "").strip()
            else:
                yield event
        yield self._sse_event("delta", {"text": " "})
        for event in self.stream_chat(parts[1], person_name, client_id):
            if event.startswith("event: done"):
                done = json.loads(event.split("data: ", 1)[1])
                done["reply"] = f"{first} {done.get('reply') or ''}".strip()
                self._store_reply_text(done["reply"], done=True)
                event = self._sse_event("done", done)
            if not event.startswith("event: meta"):
                yield event

    def stream_chat(self, message: str, person_name: str | None = None, client_id: str | None = None) -> Any:
        from app.services.person_resolve import resolve_person_name
        person_name = resolve_person_name(person_name)   # App-Konto „Tobias Baum“ → Person „Tobias“
        switch_log.speaking(person_name)
        settings = self.settings.get_effective()
        captured = self.microphone.capture_text(message)
        self._save_evening_recap_response(captured, person_name)
        full = self._complete_followup(captured, person_name)      # „und gestern?“ → ganze Frage
        ctx = SkillContext(message=full or message, captured=full or captured, person_name=person_name, core=self,
                           client_id=client_id)
        from importlib import import_module
        if parts := import_module("app.skills.003_two_commands").then_talk(message, self):
            return self._stream_two(parts, person_name, client_id)
        direct_reply, reason, extra = self._dispatch_skills(ctx)

        if direct_reply is not None and reason == "document_answer":
            done = self._document_answer(captured, direct_reply, person_name)
            return iter([self._sse_event("meta", {k: done[k] for k in ("llm_provider", "used_fallback", "decision", "proposed_memories")}),
                         self._sse_event("delta", {"text": done["reply"]}), self._sse_event("done", done)])

        if direct_reply is not None:
            self._record_direct_chat_input(captured, person_name)
            self._learn_from_interaction(person_name, captured)
            note = self._travel_notes.pop((person_name or "").lower(), None)
            if note:
                direct_reply = f"{direct_reply} {note}"
            from app.profile import manners
            direct_reply = manners.touch(captured, direct_reply, person_name)
            provider = "core" if reason == "core_direct_answer" else "template"
            skill_card = self._take_reply_card()

            def direct_generate() -> Any:
                direct_text = self._sanitize_reply_text(direct_reply)
                yield self._sse_event(
                    "meta",
                    {
                        "llm_provider": provider,
                        "used_fallback": False,
                        "decision": {"should_respond": True, "response_reason": reason, "candidates": []},
                        "proposed_memories": [],
                    },
                )
                yield self._sse_event("delta", {"text": direct_text})
                self._finalize_chat(direct_text, person_name)
                self._store_reply_text(direct_text, done=True)
                if extra:
                    self._update_display_intent(extra, person_name)
                done = {
                    "reply": direct_text,
                    "llm_provider": provider,
                    "used_fallback": False,
                    "decision": {"should_respond": True, "response_reason": reason, "candidates": []},
                    "proposed_memories": [],
                    "status": self.get_status(),
                }
                if skill_card:
                    done["card"] = skill_card
                yield self._sse_event("done", done)

            return direct_generate()

        # LLM-Pfad: _prepare_chat übernimmt Logging, Decision-Engine und Memory-Vorschläge
        # (auch für den nachfolgenden Template-Suche-Versuch — läuft absichtlich erst
        # NACH _prepare_chat, siehe Kommentar in _dispatch_skills)
        captured, payload, proposed_memories, decision, search_result = self._prepare_chat(full or message, person_name, captured if full else None)
        payload["llm_max_tokens"] = self._dynamic_max_tokens(captured, payload.get("llm_max_tokens", settings.llm_max_tokens))
        template_text, template_search_result = self._try_template_search(captured, person_name)
        note = self._travel_notes.pop((person_name or "").lower(), None)
        if template_text and note:
            template_text = f"{template_text} {note}"
        reason = "template" if template_text else "llm"

        if template_text:
            self._record_direct_chat_input(captured, person_name, logged=True)

            def template_generate() -> Any:
                text = self._sanitize_reply_text(template_text)
                yield self._sse_event("meta", {"llm_provider": "template", "used_fallback": False,
                                               "decision": {"should_respond": True, "response_reason": reason, "candidates": []},
                                               "proposed_memories": []})
                yield self._sse_event("delta", {"text": text})
                self._finalize_chat(text, person_name)
                self._store_reply_text(text, done=True)
                if template_search_result:
                    self._update_display_intent(template_search_result, person_name)
                done = {"reply": text, "llm_provider": "template",
                        "used_fallback": False,
                        "decision": {"should_respond": True, "response_reason": reason, "candidates": []},
                        "proposed_memories": [], "status": self.get_status()}
                card = self._reply_card(template_search_result)
                if card:
                    done["card"] = card
                yield self._sse_event("done", done)

            return template_generate()

        from app.brain import no_llm
        if no_llm.active():
            def fixed_generate() -> Any:
                decided = {"should_respond": True, "response_reason": "no_llm", "candidates": []}
                yield self._sse_event("meta", {"llm_provider": "core", "used_fallback": False, "decision": decided, "proposed_memories": []})
                text = self._sanitize_reply_text(no_llm.reply(captured, person_name, self._answers_followup(captured, person_name), self))
                yield self._sse_event("delta", {"text": text})
                self._finalize_chat(text, person_name)
                self._store_reply_text(text, done=True)
                yield self._sse_event("done", {"reply": text, "llm_provider": "core", "used_fallback": False, "decision": decided, "proposed_memories": [], "status": self.get_status()})
            return fixed_generate()

        def llm_generate() -> Any:
            yield self._sse_event("meta", {
                "llm_provider": "external", "used_fallback": False,
                "decision": {"should_respond": True, "response_reason": "llm", "candidates": []},
                "proposed_memories": proposed_memories,
            })
            prev = [str(m.get("content")) for m in (payload.get("messages") or [])[1:-1] if m.get("role") == "user"][-1:]
            if self._tells_story(captured, prev):
                payload["llm_long"] = True
            full_reply = ""
            spoken_text = ""        # was wirklich ausgegeben wurde (satzweise geprüft)
            # Nur die ersten paar Zeichen zurückhalten, um auf den SUCHE:-Marker zu
            # prüfen — der Rest streamt normal weiter (echtes Token-Streaming bleibt
            # für den Normalfall erhalten, keine spürbare Extra-Latenz).
            marker_len = len(self._SEARCH_MARKER)
            peek_buffer = ""
            peeking = True
            is_search = False
            provider, fragments, used_fallback = self.llm.stream_generate(
                payload, timeout_seconds=settings.llm_timeout_seconds
            )
            tool_calls = None
            from app.brain.reply_guard import WEB, Gate, cut_off, raw_call, web_question
            from app.brain import tool_select
            from app.brain.tools import last_user_text
            _msgs = payload.get("messages") or []
            from app.brain import command_tool
            gate = Gate(offers=bool(tool_select.wanted(last_user_text(_msgs), _msgs[1:-1])), refusals=command_tool.relevant(captured), web=web_question(captured) and not self._local_only(),
                        limit=0 if self._COMPLEX_QUESTION.search(captured) or payload.get("llm_long") else self.SPOKEN_LIMIT,
                        asked=[str(m.get("content")) for m in _msgs[1:-1] if m.get("role") == "assistant"][-4:],
                        facts=lambda: self._weather_facts(_msgs), **self._truth_source(payload))
            try:
                for fragment in fragments:
                    if isinstance(fragment, ToolCalls):
                        tool_calls = list(fragment)
                        continue
                    full_reply += fragment
                    if peeking:
                        peek_buffer += fragment
                        if len(peek_buffer) < marker_len:
                            continue
                        peeking = False
                        if self._is_search(peek_buffer):
                            is_search = True
                            continue  # nichts sprechen, Marker-Text nur sammeln
                        fragment = peek_buffer
                    if is_search:
                        continue  # weiter sammeln bis der Marker-Satz komplett ist
                    ready = gate.push(fragment)
                    spoken_text += ready
                    for piece in self._stream_delta_pieces(ready) if ready else ():
                        yield self._sse_event("delta", {"text": piece})
                        self._store_reply_text(spoken_text, done=False)
            except Exception as _llm_exc:
                if not full_reply:
                    self.audit.log_error(source="llm", message=f"LLM-Stream fehlgeschlagen: {type(_llm_exc).__name__}: {_llm_exc}")
                    full_reply = "Das kann ich leider gerade nicht beantworten."
                    yield self._sse_event("delta", {"text": full_reply})
                    reply = self._sanitize_reply_text(full_reply)
                    self._finalize_chat(reply, person_name)
                    self._store_reply_text(reply, done=True)
                    yield self._sse_event("done", {
                        "reply": reply, "llm_provider": provider, "used_fallback": True,
                        "decision": {"should_respond": True, "response_reason": "llm", "candidates": []},
                        "proposed_memories": proposed_memories, "status": self.get_status(),
                    })
                    return

            if peeking:
                # Antwort war kürzer als der Marker selbst — hier entscheiden/ausgeben.
                peeking = False
                if self._is_search(peek_buffer):
                    is_search = True
                elif peek_buffer:
                    spoken_text += (ready := gate.push(peek_buffer))
                    if ready:
                        yield self._sse_event("delta", {"text": ready})

            if is_search and (raw := raw_call(full_reply)) is not None:
                # als Text geschriebener Werkzeugaufruf → ausführen statt vorlesen
                kind, value = raw
                if kind == "suche":
                    full_reply = f"{self._SEARCH_MARKER} {value}"
                else:
                    is_search, full_reply = False, ""
                    if kind == "bereiche" and value and not tool_calls:
                        tool_calls = [{"id": "text_1", "type": "function",
                                       "function": {"name": tool_select.LOOKUP, "arguments": json.dumps({"bereiche": value})}}]
            elif is_search and not re.match(r"\s*SUCHE?N?\s*:", full_reply, re.IGNORECASE):
                is_search = False                 # „Nachschlagen kann ich das …“ ist normaler Text
                ready = gate.push(full_reply)
                spoken_text += ready
                if ready:
                    yield self._sse_event("delta", {"text": ready})
            if not is_search:
                rest = gate.finish()
                if gate.tool == WEB and not tool_calls:
                    # „Das weiß ich leider nicht“ auf eine Wissensfrage → nachsehen statt fragen, ob sie nachsehen soll
                    is_search, rest, full_reply = True, "", f"{self._SEARCH_MARKER} {self.search.extract_query(captured)}"
                elif gate.tool is not None:
                    # Satz behauptet etwas, das nur ein Werkzeug kann, und wurde zurückgehalten
                    if tool_calls:
                        rest = gate.held          # der Aufruf kam doch noch
                    elif gate.tool == command_tool.NAME:
                        # „Das kann ich nicht“ auf einen Auftrag → in einen bekannten Befehl übersetzen lassen
                        tool_calls = self._translate_refused(captured, payload, settings)
                        rest = "" if tool_calls else gate.held
                        if not tool_calls:
                            command_tool.note_unknown(captured, person_name)
                    else:
                        tool_calls = self._recover_claimed_action(gate.tool, payload, settings)
                        rest = "" if tool_calls else gate.honest_rest()
                        self.audit.log_info(source="assistant.action", message=(
                            f"Behauptete Aktion {'nachgeholt' if tool_calls else 'weggelassen'} "
                            f"({gate.tool or 'unklar'}): '{gate.held[:140]}'"))
                        if gate.tool == "licht_schalten" and not tool_calls:
                            rest = self._claim_offer(gate.tool)     # „da habe ich den Fokus verloren“ allein ließe offen, ob geschaltet wurde
                        elif not tool_calls and re.search(r"\b(?:aus|an|ein)(?:schalten|machen)\W*$", captured, re.IGNORECASE):
                            rest = ""                 # „Da bist du ja fleißig“ auf „ja ausschalten“ klang nach erledigt
                        if not rest and not tool_calls and len(spoken_text.strip()) < 40:
                            rest = self._claim_offer(gate.tool, captured, person_name)      # sonst bliebe nur „Gerne.“
                elif not tool_calls and spoken_text.strip() and cut_off(rest):
                    rest = ""                     # an der Längengrenze abgeschnittener Satz
                if rest:
                    if spoken_text and not spoken_text[-1:].isspace() and not rest[:1].isspace():
                        rest = " " + rest
                    spoken_text += rest
                    for piece in self._stream_delta_pieces(rest):
                        yield self._sse_event("delta", {"text": piece})
                        self._store_reply_text(spoken_text, done=False)
                if not is_search:
                    full_reply = spoken_text

            if tool_calls and not is_search:
                spoken = full_reply.strip()
                more = yield from self._stream_tool_rounds(payload, full_reply, tool_calls, person_name, settings,
                                                           already_spoken=spoken)
                if self._is_search(more):
                    is_search = True          # Modell will nach der Aktion noch im Netz suchen
                    full_reply = more
                else:
                    full_reply = f"{spoken} {more}".strip() if spoken else more

            if is_search:
                search_query = self._extract_search_marker(full_reply) or ""
                self.audit.log_info(source="chat.search_marker", message=f"SUCHE:-Marker ausgelöst (Stream) — Nachricht: '{captured}' → Suchanfrage: '{search_query}'")
                yield self._sse_event("searching", {"searching": True})
                filler = random.choice(self._SEARCH_FILLERS)
                yield self._sse_event("delta", {"text": filler})
                self._store_reply_text(filler, done=False)

                followup = SearchService().search(search_query) if search_query and not self._local_only() else None
                self.audit.log_info(source="chat.search_marker", message=f"Websuche für '{search_query}': {'Treffer' if followup else 'KEIN Treffer'}")
                if not followup:
                    fallback_text = "Das konnte ich leider auch nicht herausfinden."
                    yield self._sse_event("delta", {"text": fallback_text})
                    reply = self._sanitize_reply_text(fallback_text)
                    self._finalize_chat(reply, person_name)
                    self._store_reply_text(reply, done=True)
                    yield self._sse_event("done", {
                        "reply": reply, "llm_provider": provider, "used_fallback": True,
                        "decision": {"should_respond": True, "response_reason": "llm", "candidates": []},
                        "proposed_memories": proposed_memories, "status": self.get_status(),
                    })
                    return

                search_ctx_block = SearchService().format_prompt_block(followup)
                search_payload = self.preview_chat_prompt(captured, person_name, search_context=search_ctx_block)
                search_payload["llm_max_tokens"] = self._dynamic_max_tokens(
                    captured, search_payload.get("llm_max_tokens", settings.llm_max_tokens)
                )
                full_reply = ""
                for key in ("tools", "tool_choice"):        # die Recherche ist da, jetzt wird nur noch geantwortet
                    search_payload.pop(key, None)
                provider, fragments, used_fallback = self.llm.stream_generate(
                    search_payload, timeout_seconds=settings.llm_timeout_seconds
                )
                try:
                    for fragment in fragments:
                        if isinstance(fragment, ToolCalls):
                            continue
                        full_reply += fragment
                        for piece in self._stream_delta_pieces(fragment):
                            yield self._sse_event("delta", {"text": piece})
                            self._store_reply_text(full_reply, done=False)
                except Exception as _llm_exc:
                    if not full_reply:
                        self.audit.log_error(source="llm", message=f"LLM nach Websuche fehlgeschlagen: {type(_llm_exc).__name__}: {_llm_exc}")
                        full_reply = "Das konnte ich leider auch nicht herausfinden."
                        yield self._sse_event("delta", {"text": full_reply})

            if not tool_calls:
                # Schon gesprochen → nicht zurücknehmbar; ehrlich korrigieren.
                claim = self._unbacked_action_claim(self._sanitize_reply_text(full_reply))
                if claim:
                    obj = claim[1]
                    self.audit.log_warn(source="assistant.action", message=f"Erfundene Aktion ({obj}) im Stream korrigiert: '{full_reply[:160]}'")
                    correction = self._claim_correction(obj)
                    yield self._sse_event("delta", {"text": " " + correction})
                    full_reply = f"{full_reply.strip()} {correction}"
            reply = self._sanitize_reply_text(full_reply)
            self._finalize_chat(reply, person_name)
            self._store_reply_text(reply, done=True)
            if search_result:
                self._update_display_intent(search_result, person_name)
            done = {
                "reply": reply, "llm_provider": provider, "used_fallback": used_fallback,
                "decision": {"should_respond": True, "response_reason": "llm", "candidates": []},
                "proposed_memories": proposed_memories, "status": self.get_status(),
            }
            topic_card = self._topic_card(captured)
            if topic_card:
                done["card"] = topic_card
            yield self._sse_event("done", done)

        return llm_generate()

    # ------------------------------------------------------ Werkzeuge

    @staticmethod
    def _drop_repeated_question(messages: list[dict[str, Any]], question: str) -> list[dict[str, Any]]:
        """Entfernt frühere Paare (gleiche Frage → Antwort) aus dem Verlauf."""
        norm = lambda t: " ".join(str(t or "").lower().split()).strip(" ?!.")  # noqa: E731
        q = norm(question)
        out: list[dict[str, Any]] = []
        skip_answer = False
        for i, m in enumerate(messages):
            if skip_answer and m.get("role") == "assistant":
                skip_answer = False
                continue
            skip_answer = False
            nxt = messages[i + 1] if i + 1 < len(messages) else None
            if (m.get("role") == "user" and norm(m.get("content")) == q
                    and nxt is not None and nxt.get("role") == "assistant"):
                skip_answer = True
                continue
            out.append(m)
        return out

    _CLAIM_OFFER_TEXT = {
        "einkaufsliste_hinzufuegen": "Soll ich das auf die Einkaufsliste setzen?",
        "timer_setzen": "Soll ich einen Timer stellen?", "erinnerung_setzen": "Um wie viel Uhr soll ich dich daran erinnern?",
        "termin_eintragen": "Soll ich das in den Kalender eintragen?", "licht_schalten": "Soll ich das Licht schalten?",
        "notiz_speichern": "Soll ich mir das notieren?", "nachschlagen": "Das weiß ich gerade leider nicht.",
        "saugroboter": "Losgefahren ist noch keiner. Nenn mir einen Raum, dann schicke ich den passenden Saugroboter.",
        "erinnern_wenn": "Dafür habe ich kein passendes Gerät gefunden, bei dem ich mich melden kann.",
    }

    @classmethod
    def _claim_offer(cls, tool: str | None, said: str = "", person: str | None = None) -> str:
        from app.brain import command_tool, no_llm
        if not tool and re.search(r"^\W*(?:reservier|überweis|verschick|buch)\w*\b", said, re.IGNORECASE) or not tool and no_llm._ORDER.search(said):
            command_tool.note_unknown(said, person)         # „Alles klar.“ klänge, als wäre es geschehen
            return no_llm.pick("auftrag_modell", ["Das kann ich leider nicht.", "Dafür habe ich hier keine Möglichkeit, es ist nichts passiert.", "Das geht über mich leider nicht."])
        return cls._CLAIM_OFFER_TEXT.get(tool or "", "Alles klar.")

    def _recover_claimed_action(self, tool: str, payload: dict[str, Any], settings: Any) -> list | None:
        """Das Modell hat eine Aktion nur behauptet. Wollte die Person sie wirklich, wird das
        Werkzeug jetzt verlangt; sonst None — dann fällt der Satz weg, statt dass Erika
        ungefragt etwas tut."""
        from app.brain import tool_select
        from app.brain import tools as T
        messages = payload.get("messages") or []
        wanted = tool_select.wanted(T.last_user_text(messages), messages[1:-1])
        if tool == tool_select.LOOKUP and "?" not in T.last_user_text(messages) and not tool_select._YES.match(T.last_user_text(messages)) \
                and not self._answer_from_own_data(T.last_user_text(messages)):
            return None             # „ich schaue mal nach“ auf eine bloße Bemerkung
        if tool != tool_select.LOOKUP and tool not in wanted:
            # Gegenstand unklar oder schief benannt („notiert, dass ich dich erinnere“)
            actions = wanted - tool_select.READ_ONLY - {"faden_merken", "faden_aendern"}
            tool = next(iter(actions)) if len(actions) == 1 else ""
        if tool != tool_select.LOOKUP and tool not in wanted:
            return None
        chosen = [t for t in payload.get("tools") or [] if (t.get("function") or {}).get("name") == tool]
        if not chosen:
            return None
        try:
            result = self.llm.generate({**payload, "tools": chosen, "tool_choice": "required"},
                                       timeout_seconds=settings.llm_timeout_seconds)
        except Exception as exc:  # noqa: BLE001
            self.audit.log_warn(source="assistant.action", message=f"Nachholen fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None
        return [c for c in result.get("tool_calls") or [] if (c.get("function") or {}).get("name") == tool] or None

    def _translate_refused(self, captured: str, payload: dict[str, Any], settings: Any) -> list | None:
        from app.brain import command_tool
        chosen = [t for t in payload.get("tools") or [] if (t.get("function") or {}).get("name") == command_tool.NAME]
        if not chosen:
            return None
        try:
            result = self.llm.generate({**payload, "tools": chosen, "tool_choice": "required"},
                                       timeout_seconds=settings.llm_timeout_seconds)
        except Exception as exc:  # noqa: BLE001
            self.audit.log_warn(source="assistant.action", message=f"Befehl übersetzen fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None
        for call in result.get("tool_calls") or []:
            fn = call.get("function") or {}
            args = fn.get("arguments")
            try:
                args = args if isinstance(args, dict) else json.loads(args or "{}")
            except ValueError:
                continue
            if fn.get("name") == command_tool.NAME and command_tool.recognise(command_tool.clean(args.get("befehl")), self):
                return [call]
        return None

    def _run_tool_rounds(self, payload: dict[str, Any], llm_result: dict[str, Any],
                         person_name: str | None, settings: Any) -> dict[str, Any]:
        """Führt angeforderte Werkzeuge aus und holt die Antwort danach
        (höchstens ``MAX_ROUNDS`` Runden). Ohne Werkzeugaufruf unverändert."""
        from app.brain import tools as T
        if not llm_result.get("tool_calls"):
            return llm_result
        ctx = T.ToolContext(person_name=person_name, core=self,
                            user_message=T.last_user_text(payload.get("messages") or []))
        messages = payload["messages"]
        all_results: list = []
        for round_no in range(1, T.MAX_ROUNDS + 1):
            calls = llm_result.get("tool_calls")
            if not calls:
                break
            results = T.run_calls(calls, ctx)
            all_results += results
            if T.all_ok(results):
                # Geklappt → selbst bestätigen, keine zweite Anfrage (Groq-Kontingent)
                llm_result = {**llm_result, "reply": T.confirm_reply(llm_result.get("reply"), results)}
                llm_result.pop("tool_calls", None)
                break
            messages = T.followup_messages(messages, llm_result.get("reply"), results)
            follow = {**payload, "messages": messages}
            if round_no >= T.MAX_ROUNDS or T.only_lookups(results) or T.only_silent(results):
                # Nur nachgeschlagen → antworten, ohne Werkzeuge (spart ~800 Tokens)
                follow.pop("tools", None)
            try:
                llm_result = self.llm.generate(follow, timeout_seconds=settings.llm_timeout_seconds)
            except Exception as exc:  # noqa: BLE001
                self.audit.log_warn(source="assistant.action", message=f"Antwort nach Aktion fehlgeschlagen: {type(exc).__name__}: {exc}")
                llm_result = {"reply": "", "provider": "external", "used_fallback": True}
                break
        if not str(llm_result.get("reply") or "").strip() or llm_result.get("tool_calls"):
            llm_result = {**llm_result, "reply": T.summary_reply(all_results)}
        llm_result.pop("tool_calls", None)
        llm_result["actions"] = [{"name": (c.get("function") or {}).get("name"), "result": r} for c, r in all_results]
        return llm_result

    def _stream_tool_rounds(self, payload: dict[str, Any], content: str, calls: list,
                            person_name: str | None, settings: Any, already_spoken: str = "") -> Any:
        """Stream-Variante: führt Werkzeuge aus, streamt die Antwort danach.
        Gibt (per ``yield from``) den zusätzlich gesprochenen Text zurück."""
        from app.brain.reply_guard import WEB, Gate, cut_off, web_question
        from app.brain import tools as T
        ctx = T.ToolContext(person_name=person_name, core=self,
                            user_message=T.last_user_text(payload.get("messages") or []))
        messages = payload["messages"]
        all_results: list = []
        text = ""
        for round_no in range(1, T.MAX_ROUNDS + 1):
            results = T.run_calls(calls, ctx)
            all_results += results
            if T.all_ok(results):
                # Geklappt → selbst bestätigen, keine zweite Anfrage (Groq-Kontingent)
                extra = T.confirm_reply(None, results)
                text = f"{text} {extra}".strip()
                yield self._sse_event("delta", {"text": (" " if already_spoken or content else "") + extra})
                return text
            messages = T.followup_messages(messages, content, results)
            follow = {**payload, "messages": messages}
            if round_no >= T.MAX_ROUNDS or T.only_lookups(results) or T.only_silent(results):
                follow.pop("tools", None)
            calls, content = None, ""
            # Anfang zurückhalten: will das Modell nach der Aktion noch im Netz suchen
            # („SUCHE: …“), darf der Marker nicht bei der Person landen
            marker_len = len(self._SEARCH_MARKER)
            peek, peeking, searching = "", True, False
            # satzweise, damit kein halber Satz am Ende steht; nach reinem Nachschlagen ist keine Aktion passiert
            # Kein Werkzeug hat geklappt: „Ich habe das notiert“ wäre gelogen
            failed = not any(str(r).startswith("OK") for _, r in all_results)
            gate = Gate(claims=False, drop_claims=T.only_lookups(results) or failed, web=T.only_lookups(results) and not already_spoken
                        and not self._local_only() and web_question(ctx.user_message), **self._truth_source({**payload, "messages": messages}))
            try:
                _provider, fragments, _fb = self.llm.stream_generate(
                    follow, timeout_seconds=settings.llm_timeout_seconds)
                for fragment in fragments:
                    if isinstance(fragment, T.ToolCalls):
                        calls = list(fragment)
                        continue
                    content += fragment
                    if peeking:
                        peek += fragment
                        if len(peek.lstrip()) < marker_len:
                            continue
                        peeking = False
                        if self._is_search(peek):
                            searching = True
                            continue
                        fragment = peek
                    if searching:
                        continue
                    fragment = gate.push(fragment)
                    if not fragment:
                        continue
                    text += fragment
                    for piece in self._stream_delta_pieces(fragment):
                        yield self._sse_event("delta", {"text": piece})
                        self._store_reply_text(f"{already_spoken} {text}".strip(), done=False)
            except Exception as exc:  # noqa: BLE001
                self.audit.log_warn(source="assistant.action", message=f"Antwort nach Aktion fehlgeschlagen: {type(exc).__name__}: {exc}")
                break
            if peeking and peek:
                if self._is_search(peek):
                    searching = True
                else:
                    peek = gate.push(peek)
                    text += peek
                    if peek:
                        yield self._sse_event("delta", {"text": peek})
            rest = gate.finish()
            if gate.tool == WEB and not calls and not searching:
                return f"{self._SEARCH_MARKER} {self.search.extract_query(ctx.user_message)}"   # Hausdaten halfen nicht
            if rest and not searching and not (text.strip() and cut_off(rest)):
                text += rest
                yield self._sse_event("delta", {"text": rest})
            if searching:
                # Suche an den Aufrufer zurückgeben (der führt sie aus wie beim ersten Durchgang)
                return content.strip()
            if not calls:
                break
        if not text.strip():
            text = T.summary_reply(all_results)
            yield self._sse_event("delta", {"text": text})
        return text

    @staticmethod
    def _stream_delta_pieces(fragment: str, max_chars: int = 80) -> list[str]:
        # Leerzeichen an Stückgrenzen erhalten (Empfänger hängt Stücke direkt an)
        from app.brain.llm_client import chunk_text_keep_spaces
        return chunk_text_keep_spaces(fragment, max_chars)

    @staticmethod
    def _sse_event(event: str, payload: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def approve_memory(self, memory_id: int) -> dict[str, Any] | None:
        memory = self.memory.approve(memory_id)
        if not memory:
            return None

        profile_update = None
        conflict = None
        materialization = self._materialization_policy(memory)
        if materialization["action"] == "profile_fact" and memory.get("subject"):
            profile_value = self._extract_profile_value(memory)
            profile_result = self.profile.upsert_fact_resolved(
                person_name=memory["subject"],
                trait_type=memory["category"],
                value=profile_value,
                source_memory_id=memory["id"],
                confidence=memory.get("confidence"),
            )
            profile_update = profile_result["person"]
            conflict = profile_result["conflict"]
        elif memory.get("subject"):
            profile_update = self.profile.ensure_person_stub(memory["subject"])

        self.audit.log(
            action="memory.approved",
            target_type="memory",
            target_id=str(memory["id"]),
            summary="Memory wurde freigegeben.",
            details={
                "memory_id": memory["id"],
                "subject": memory.get("subject"),
                "category": memory.get("category"),
                "candidate_kind": memory.get("candidate_kind"),
                "materialization_action": materialization["action"],
                "materialization_reason": materialization["reason"],
                "conflict": conflict,
            },
        )

        return {
            "memory": memory,
            "profile_update": profile_update,
            "materialization": materialization,
            "conflict": conflict,
        }

    def reject_memory(self, memory_id: int) -> dict[str, Any] | None:
        memory = self.memory.reject(memory_id)
        if not memory:
            return None

        profile_update = None
        if memory.get("candidate_kind") == CandidateKind.PROFILE.value:
            profile_update = self.profile.remove_fact_by_memory(memory["id"])

        self.audit.log(
            action="memory.rejected",
            target_type="memory",
            target_id=str(memory["id"]),
            summary="Memory wurde abgelehnt oder entfernt.",
            details={
                "memory_id": memory["id"],
                "subject": memory.get("subject"),
                "category": memory.get("category"),
                "candidate_kind": memory.get("candidate_kind"),
            },
        )

        return {"memory": memory, "profile_update": profile_update}

    def delete_person(self, person_id: int) -> dict[str, Any] | None:
        person = self.profile.get_person_by_id(person_id)
        if not person:
            return None

        person_name = person["name"]
        deleted_memories = self.memory.delete_by_subject(person_name)
        deleted_profile = self.profile.delete_person(person_id)

        with get_connection() as conn:
            deleted_messages = conn.execute(
                "DELETE FROM conversation_messages WHERE lower(coalesce(person_name, '')) = lower(?)",
                (person_name,),
            ).rowcount
            last_person = read_state(conn, "last_person_detected")
            if isinstance(last_person, str) and last_person.casefold() == person_name.casefold():
                write_state(conn, "last_person_detected", None)
                write_state(conn, "last_person_detected_at", None)

        self.audit.log(
            action="person.deleted",
            target_type="person",
            target_id=str(person_id),
            summary="Person wurde lokal hart gelöscht.",
            details={
                "person_name": person_name,
                "deleted_memory_count": deleted_memories,
                "deleted_message_count": deleted_messages,
            },
        )

        return {
            "deleted_person": deleted_profile,
            "deleted_memory_count": deleted_memories,
            "deleted_message_count": deleted_messages,
        }

    @staticmethod
    def _extract_profile_value(memory: dict[str, Any]) -> str:
        if memory["category"] == "person_profile":
            return memory["subject"] or memory["content"]
        if memory["category"] == "height":
            match = re.match(
                rf"^{re.escape(memory['subject'])} ist (.+?) gro(?:ß|ss)\.$",
                memory["content"],
            )
            if match:
                return match.group(1)
        if memory["category"] == "favorite_color":
            prefix = f"{memory['subject']} mag die Farbe "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "eye_color":
            prefix = f"{memory['subject']} hat "
            suffix = " Augen."
            if memory["content"].startswith(prefix) and memory["content"].endswith(suffix):
                return memory["content"][len(prefix):-len(suffix)]
        if memory["category"] == "age":
            prefix = f"{memory['subject']} ist "
            suffix = " Jahre alt."
            if memory["content"].startswith(prefix) and memory["content"].endswith(suffix):
                return memory["content"][len(prefix):-len(suffix)]
        if memory["category"] == "occupation":
            prefix = f"{memory['subject']} arbeitet als "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "hometown":
            prefix = f"{memory['subject']} kommt aus "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "residence":
            prefix = f"{memory['subject']} wohnt in "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "language":
            prefix = f"{memory['subject']} spricht "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "favorite_food":
            prefix = f"{memory['subject']} isst am liebsten "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "favorite_drink":
            prefix = f"{memory['subject']} trinkt am liebsten "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "response_humor_preference":
            if "humorvolle Antworten" in memory["content"]:
                return "higher"
            if "nüchterne Antworten" in memory["content"]:
                return "lower"
        if memory["category"] == "response_style_preference":
            if "sachlich" in memory["content"]:
                return "sachlich"
            if "locker" in memory["content"]:
                return "locker"
        if memory["category"] == "response_length_preference":
            if "kurze Antworten" in memory["content"]:
                return "short"
            if "ausführlichere Antworten" in memory["content"]:
                return "detailed"
        if memory["category"] == "pet":
            named_match = re.match(
                rf"^{re.escape(memory['subject'])} hat einen (.+?) namens (.+)\.$",
                memory["content"],
            )
            if named_match:
                return f"{named_match.group(1)}:{named_match.group(2)}"
            simple_match = re.match(
                rf"^{re.escape(memory['subject'])} hat einen (.+)\.$",
                memory["content"],
            )
            if simple_match:
                return simple_match.group(1)
        if memory["category"] == "family_relation":
            match = re.match(
                rf"^{re.escape(RobotCore._possessive_form(memory['subject']))} (.+?) hei(?:ß|ss)t (.+)\.$",
                memory["content"],
            )
            if match:
                return f"{match.group(1)}:{match.group(2)}"
        if memory["category"] == "person_relationship":
            match = re.match(
                rf"^(.+?) ist {re.escape(RobotCore._possessive_form(memory['subject']))} (.+)\.$",
                memory["content"],
            )
            if match:
                return f"{match.group(2)}:{match.group(1)}"
        if memory["category"] == "preference":
            prefix = f"{memory['subject']} mag "
            return memory["content"][len(prefix):].rstrip(".") if memory["content"].startswith(prefix) else memory["content"]
        if memory["category"] == "interest":
            match = re.match(
                rf"^{re.escape(memory['subject'])} interessiert sich für (.+)\.$",
                memory["content"],
            )
            if match:
                return match.group(1)
        if memory["category"] == "dislike":
            prefix = f"{memory['subject']} mag "
            suffix = " nicht."
            if memory["content"].startswith(prefix) and memory["content"].endswith(suffix):
                return memory["content"][len(prefix):-len(suffix)]
        return memory["content"]

    @staticmethod
    def _possessive_form(name: str) -> str:
        if name.casefold().endswith(("s", "ß", "x", "z")):
            return f"{name}'"
        return f"{name}s"

    @staticmethod
    def _reply_card(search_result: Any) -> dict[str, Any] | None:
        """Anzeige-Karte (z. B. Tabelle) aus dem Suchergebnis — die App zeigt sie
        unter der Antwort an, statt sie vorlesen zu lassen."""
        card = (getattr(search_result, "meta", None) or {}).get("card")
        return card if isinstance(card, dict) else None

    # Karten aus direkten Antworten (Skills liefern nur Text): der Handler legt
    # die Karte hier ab, chat()/stream_chat() holen sie direkt nach dem Dispatch
    # im selben Thread ab — parallele Anfragen kommen sich so nicht in die Quere.
    _card_slot = threading.local()

    def _set_reply_card(self, card: dict[str, Any] | None) -> None:
        RobotCore._card_slot.card = card if isinstance(card, dict) else None

    def _take_reply_card(self) -> dict[str, Any] | None:
        card = getattr(RobotCore._card_slot, "card", None)
        RobotCore._card_slot.card = None
        return card

    _WASTE_QUESTION = re.compile(
        r"\b(?:wann|welche\w*|was|nächste\w*|kommt|kommen|abgeholt|abholung|abfuhr|geleert|raus\w*)\b",
        re.IGNORECASE,
    )

    def _topic_card(self, message: str) -> dict[str, Any] | None:
        """Karte zu einer frei (vom LLM) beantworteten Frage — bisher nur Müll:
        „Wann kommt der Müll?" zeigt die nächsten Abholtermine an."""
        try:
            from app.services.situation_service import topics_for
            text = str(message or "")
            if "waste" not in topics_for(text) or not self._WASTE_QUESTION.search(text):
                return None
            from app.services.integration_config_service import IntegrationConfigService
            if not (IntegrationConfigService().get_config().get("waste") or {}).get("enabled", False):
                return None
            from app.modules.waste.router import get_waste
            from app.search.providers.cards import waste_card
            return waste_card((get_waste() or {}).get("bins") or [])
        except Exception as exc:  # noqa: BLE001 — Karte ist Beiwerk
            self.audit.log_warn(source="chat.card", message=f"Müll-Karte fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    _OWN_REQUEST = re.compile(
        r"\?|^\s*(?:erika[,!]?\s+)?(?:bitte\s+)?(?:wie|was|wer|wen|wem|wo|wohin|woher|wann|warum|wieso|welch\w*|"
        r"zeig\w*|sag\w*|such\w*|erzähl\w*|gibt|hast|kannst|könntest|ist|sind|hat|haben|wird|spiel\w*|schalt\w*|mach)\b",
        re.IGNORECASE)

    def _answers_followup(self, captured: str, person_name: str | None) -> bool:
        """True, wenn der Satz die Antwort auf Erikas Nachfrage ist („Wie ist es gelaufen: …?“ —
        „ganz gut, wir haben gewonnen!“). Dann keine Fußball-/Wetter-/Websuche über
        Stichwörter, sondern im Gespräch antworten. Eigene Fragen bleiben normale Fragen."""
        if not person_name or self._OWN_REQUEST.search(captured):
            return False
        try:
            from app.database.db import get_connection
            from app.modules.threads.service import FOLLOWUP_ANSWER_MIN
            since = (datetime.now(timezone.utc) - timedelta(minutes=FOLLOWUP_ANSWER_MIN)).isoformat()
            with get_connection() as conn:
                last = conn.execute(
                    "SELECT message, created_at FROM conversation_messages WHERE role='assistant'"
                    " AND lower(person_name)=lower(?) ORDER BY id DESC LIMIT 1", (person_name,)).fetchone()
                if not last or str(last["created_at"]) < since:
                    return False
                return conn.execute(
                    "SELECT 1 FROM threads WHERE lower(person_name)=lower(?) AND question=? AND last_asked_at >= ?",
                    (person_name, last["message"], since)).fetchone() is not None
        except Exception:  # noqa: BLE001 — Modul/Tabelle fehlt → normales Verhalten
            return False

    _WHEN = (r"(?:(?:nächste|kommende|diese)\s+woche|(?:am\s+)?wochenende|übermorgen|morgen|heute|"
             r"am\s+(?:mon|diens|mitt|donners|frei|sams|sonn)(?:tag|woch))")
    _AND_WHEN = re.compile(rf"^\W*(?:ach\s+)?und\s+(?P<when>{_WHEN})\W*$", re.IGNORECASE)

    def _expand_followup(self, query: str, person_name: str | None) -> str:
        """„Steht am Wochenende was an?“ — „und nächste Woche?“ → „Steht nächste Woche was an?“"""
        m = self._AND_WHEN.match(query or "")
        place = None if m else re.match(r"^\W*(?:ach\s+)?und\s+(?:in|für)\s+(?P<x>[A-ZÄÖÜ][\wäöüß-]+(?:\s+[A-ZÄÖÜ][\wäöüß-]+)?)\W*$", query or "")
        if not m and not place:
            return query
        since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?)"
                " AND created_at >= ? ORDER BY id DESC LIMIT 3", (person_name or "", since)).fetchall()
        prev = next((r["message"] for r in rows if r["message"].strip() != query.strip()), "")
        if not prev or len(prev) > 120:
            return query
        if place:
            # „Brauche ich morgen einen Schirm?“ — „und in Hamburg?“
            from app.services.situation_service import topics_for
            if "weather" not in topics_for(prev):
                return query
            day = re.search(rf"\b{self._WHEN}\b", prev, re.IGNORECASE)
            return f"Wie wird das Wetter {day.group(0) if day else 'heute'} in {place.group('x')}?"
        when = m.group("when")
        new, n = re.subn(rf"\b(?:am\s+)?{self._WHEN}\b", when, prev, count=1, flags=re.IGNORECASE)
        return new if n else f"{prev.rstrip(' ?!.')} {when}?"

    _looked_up: dict[str, Any] = {}          # schon gesucht (skills/011), nicht noch einmal
    _PERSONAL = re.compile(r"\bwird\s+(?:es\s+)?(?:langsam|schon|bald|früh)\s+(?:dunkel|hell)\b(?!.*\?)|\b(?:mir|uns|ihr|ihm)\s+ist\b|\bist\s+(?:mir|uns)\b|\bich\s+(?:friere|schwitze)\b|\bwas\s+(?:denkst|hältst|meinst)\s+du\b|\bwas\s+ist\s+(?:besser|schöner|leckerer)\b|\bwie\s+findest\s+du\b"
                           r"|\bmagst\s+du\b|^\W*und\s+(?:was|welche\w*)\s+ist\s+mein\w*\W*$|\bwas\s+(?:soll\w*|kann|können|könnte\w*)\s+(?:ich|wir)\b.*\b(?:machen|unternehmen)\b|\bsoll\s+ich\s+(?:lieber|besser|eher)\b|\b(?:mein|unser)e?\s+lieblings\w+|\bdein\w*\s+(?:lieblings\w+|hobb\w+)|^\W*und\s+(?:über|von|bei|wenn)\b"
                           r"|\bwie\s+(?:groß|alt|hoch|lang|breit|schwer)\s+ist\s+(?:mein|unser)\w*\b", re.IGNORECASE)
    # Allgemeinwissen: Die Websuche lieferte zu „Was ist ein Vulkan?“ einen Aufsatz über Eisvulkane
    _COMMON = re.compile(r"\bwas\s+(?:ist|sind)\s+(?:denn\s+|eigentlich\s+)*(?:ein|eine|die\s+hauptstadt|der\s+unterschied)\b|\bwie\s+funktionier\w+\s+(?:ein|eine)\b|\bjemand\b|\bwas\s+(?:war|ist)\s+(?:gestern|heute|hier|da|denn)\s+(?:\w+\s+)?los\b|\bwas\s+(?:war|ist)\s+(?:denn\s+)?das\b.*\b(?:für\s+ein\w*)\b|\bwie\s+weit\s+ist\s+(?:der|die|das)\s+(?:3d-?\s?)?(?:druck\w*|wäsche|essen)\b", re.IGNORECASE)
    # „Wie weit ist der nächste weg?“ (nach Sternen): ohne das Gespräch davor sucht das Internet Unsinn
    _VAGUE = re.compile(r"\bwie\s*viel\s+(?:geld|euro)\s+(?:ist|sind|wäre|macht)\s+(?:das|es)\b|\bmein\w*\s+(?:punkte\w*|platz)\b|^\W*(?:und\s+)?(?:wer|was|welche[rs]?|wo)\s+(?:ist|sind|war)\s+(?:es\s+|da\s+|davon\s+|jetzt\s+)*(?:besser|schlechter|größer|kleiner|wärmer|kälter|teurer|billiger|schneller|schöner|näher|weiter)\W*$|\bwie\s+(?:weit|groß|alt|hoch|lang)\s+ist\s+(?:denn\s+)?(?:der|die|das)\s+(?:nächste|erste|zweite|andere|letzte|größte|kleinste)\w*(?:\s+(?:denn|weg|entfernt|davon))*\W*$", re.IGNORECASE)
    _NOT_DATES = re.compile(r"\b(?:im\s+(?:fernseh\w*|tv|kino|radio)|zu\s+(?:essen|trinken|mittag))\b", re.IGNORECASE)
    _STORY = re.compile(r"\b(?:geschichte|märchen|gutenachtgeschichte|gedicht)\b", re.IGNORECASE)

    @staticmethod
    def _second_day(query: str) -> str | None:
        """„Wie wird das Wetter am Montag und Dienstag?“ → dieselbe Frage nur für den zweiten Tag."""
        days = r"(?:heute|morgen|übermorgen|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)"
        m = re.search(rf"\b(?P<a>{days})\s+und\s+(?:am\s+)?(?P<b>{days})\b", query, re.IGNORECASE)
        return f"{query[:m.start('a')]}{m['b']}{query[m.end('b'):]}" if m else None

    def _try_template_search(self, query: str, person_name: str | None = None) -> tuple[str | None, Any]:
        """Versucht Football/Wetter/Kalender-Anfragen ohne LLM zu beantworten."""
        if self._answers_followup(query, person_name):
            return None, None
        query = self._expand_followup(query, person_name)
        if self._PERSONAL.search(query) or self._two_topics(query):
            return None, None       # „mir ist kalt“ will kein Wetter, „was denkst du über Fußball“ keine Tabelle
        if re.search(r"\b(?:mäher|mähroboter|rasenmäher|saugroboter|staubsauger)\b", query, re.IGNORECASE):
            return None, None       # „Kann der Mäher bei Regen raus?“ ergab das Wetter von Mahéru
        if self._NOT_DATES.search(query):
            return None, None       # „Was gibt es heute im Fernsehen?“ ist keine Kalenderfrage
        if self._REMIND_ME.search(query) or self._NOTIFY_LATER.search(query):
            return None, None       # „Erinnere mich morgen an die Koffer“ ist keine Kalenderfrage
        from app.search.providers.football import FootballProvider
        from app.search.providers.weather import WeatherProvider
        from app.search.providers.homeassistant import HomeAssistantProvider
        from app.search.service import SearchResult

        for Provider in (WeatherProvider, FootballProvider, HomeAssistantProvider):
            try:
                p = Provider()
                if not p.can_handle(query):
                    continue
                raw = p.search(query)
                if raw and isinstance(p, WeatherProvider) and (second := self._second_day(query)) and (more := p.search(second)) and more.get("snippet") and more["snippet"] != raw.get("snippet"):
                    raw = {**raw, "snippet": f"{raw['snippet']} {more['snippet']}"}
                if not raw or not raw.get("snippet"):
                    return None, None
                sr = SearchResult(
                    query=query,
                    snippet=raw["snippet"],
                    title=raw.get("title", ""),
                    url=raw.get("url", ""),
                    is_stable=raw.get("is_stable", False),
                    memory_content=None,
                    meta={k: v for k, v in raw.items() if k not in ("snippet", "title", "url", "is_stable")},
                )
                return sr.snippet, sr
            except Exception as exc:
                self.audit.log_warn(source="search", message=f"Template-Suchanbieter {Provider.__name__} fehlgeschlagen: {type(exc).__name__}: {exc}")
                continue
        return None, None

    _ROBOT_WORDS = r"(?:roboter|saugroboter|mähroboter|staubsauger|mäher|rasenmäher|roborock|roomba)"
    _ROBOT_ART   = r"(?:der|die|den|mein(?:en?)?|man|unser(?:en?)?)"  # 'man' = STT-Fehler für 'mein'

    ROBOT_QUERY_PATTERN = re.compile(
        r"\b(?:"
        r"was\s+macht\s+" + r"(?:der|die|den|mein(?:en?)?|man|unser(?:en?)?)?\s*" + r"(?:roboter|saugroboter|mähroboter|staubsauger|mäher|rasenmäher|roborock|roomba)"
        r"|was\s+macht\s+(?:roboter|saugroboter|mähroboter|staubsauger|mäher)\s+\w+"
        r"|wie\s+(?:ist|steht|viel|weit|lange)\s+.{0,20}(?:roboter|saugroboter|mähroboter|staubsauger|mäher|rasenmäher)"
        r"|(?:ist|sind)\s+.{0,20}(?:roboter|saugroboter|mähroboter|staubsauger|mäher)\s+.{0,20}(?:fertig|zuhause|laden|fehler|aktiv|beschäftigt|kaputt)"
        r"|status\s+.{0,20}(?:roboter|saugroboter|mähroboter|staubsauger|mäher)"
        r"|(?:roboter|saugroboter|mähroboter|staubsauger|mäher)\s+(?:\w+\s+)?(?:piept|blinkt|hängt|steckt|bewegt\s+sich\s+nicht)"
        r"|(?:roboter|saugroboter|mähroboter|staubsauger|mäher)\s+.{0,20}(?:status|akku|batterie|fertig|fehler|läuft|aktiv)"
        r"|(?:akku|batterie|problem|störung|fehler)\b.{0,20}\b(?:roboter|saugroboter|mähroboter|staubsauger|mäher)"
        r"|(?:roboter|saugroboter|staubsauger)\s+.{0,20}(?:problem|störung)"
        r"|wo\s+(?:ist|sind)\s+.{0,20}(?:roboter|saugroboter|mähroboter|staubsauger|mäher)"
        r"|wann\s+(?:ist|war|wird)\s+.{0,20}(?:roboter|saugroboter|mähroboter|staubsauger|mäher)\s+.{0,15}(?:fertig|zurück|zuhause)"
        r")\b",
        re.IGNORECASE,
    )

    ROBOT_COMMAND_PATTERN = re.compile(
        r"\b(?:schick(?:e)?|send[e]?|lass|fahr(?:e)?|starte?|reinig(?:e|en|t)?|saug(?:e|en|t)?|wisch(?:e|en|t)?|putz(?:e|en|t)?|säubern?|säubere|schick\s+los"
        r"|mäh(?:en|e)?|gemäht\s+werden|mow|leg\s+los|soll\s+(?:mähen|saugen|wischen|reinigen|starten|loslegen|nach\s+hause|pausieren)"
        r"|\w*gekleckert|\w*gekrümelt|verschüttet|ausgekippt|sauerei"
        r"|schick\s+\w+\s+nach\s+hause|fahr\s+\w+\s+(?:nach\s+hause|zur\s+basis)"
        # „muss gesaugt werden“, „ist dreckig“, „muss doppelt …“ — was davon ein Auftrag ist,
        # entscheidet robot_speech.intent()
        r"|(?:staub|auf|durch|ab|aus)(?:saug|wisch)\w*|(?:staub|auf|durch|ab|aus)?ge(?:saugt|wischt|putzt|säubert|fegt)|gereinigt"
        r"|sauber\w*|unsauber|(?:ver)?dreck\w*|schmutz\w*|staub\w*|krümel\w*|haare|doppelt|zweimal|dreimal"
        r"|nach\s+hause|(?:zur|in\s+die)\s+(?:basis|station|ladestation)|soll|stopp\w*|pausier\w*|pause|anhalten|halte?\b.{1,30}\ban|komm\w*\b.{0,20}\bzurück)\b",
        re.IGNORECASE,
    )

    def _try_robot_query(self, query: str) -> str | None:
        """Beantwortet Statusfragen zu Robotern direkt aus HA-Daten."""
        if not self.ROBOT_QUERY_PATTERN.search(query):
            return None
        try:
            from app.services.robot_service import RobotService
            from app.services.integration_config_service import IntegrationConfigService
            cfg = IntegrationConfigService().get_config() or {}
            svc = RobotService()
            robots = svc.list_robots_with_config(cfg)
            if not robots:
                return None

            q = query.lower()
            if re.search(r"\bmäh|\brasen", q):          # nach dem Mäher gefragt: nicht den Saugroboter nennen
                robots = [r for r in robots if r.get("domain") == "lawn_mower"]
                if not robots:
                    return "Ein Mähroboter ist bei mir nicht eingerichtet."
            elif re.search(r"saug", q) and any(r.get("domain") == "vacuum" for r in robots):
                robots = [r for r in robots if r.get("domain") == "vacuum"]
            elif re.search(r"saug", q) and not self._robots_named(query, robots):
                return "Ein Saugroboter ist bei mir nicht eingerichtet."
            matched = None
            for r in robots:
                name_words = [w for w in re.split(r"\s+", r.get("name", "").lower()) if len(w) > 2]
                if any(w in q for w in name_words):
                    matched = r
                    break
            targets = [matched] if matched else robots

            from app.services import robot_status
            parts = [robot_status.line(svc, r) for r in targets]
            if not parts:
                return None
            return ". ".join(parts) + "."
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"Roboter-Statusabfrage fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    _VACUUM_TIMES = re.compile(
        r"\b(?:(doppelt(?:e[nmrs]?)?|zweifach(?:e[nmrs]?)?|zweimal|zwei\s*mal|2\s*(?:x|mal)|dreimal|drei\s*mal"
        r"|dreifach(?:e[nmrs]?)?|3\s*(?:x|mal))\b"
        r"|(zwei|drei|2|3)\s+(?:durchg(?:a|ä)nge?n?|zyklen|runden|durchläufe?n?))", re.IGNORECASE)
    _ROBOT_COND_PATTERN = re.compile(
        r"\b(?:wenn|sobald|falls|morgen|übermorgen|später|nachher|heute\s+(?:abend|nacht|nachmittag|mittag))\b"
        r"|\b(?:um|ab|gegen)\s+\d{1,2}\b"
        r"|\bin\s+(?:\d+|einer|eine|einem|zwei|drei)\s+(?:halben\s+)?(?:minuten?|min|stunden?|std)\b",
        re.IGNORECASE)
    _ROBOT_QUESTION_START = re.compile(
        # „Wer putzt bei Lina?“ schickte den Roboter los
        r"^\W*(?:(?:erika|und|sag\s+mal)\W+)*(?:wann|wurde|wurden|warum|wieso|weshalb|hat|haben|ist|war|wie|welche[rsnm]?|was|wer|wem|wen|wo|woher|wohin|womit|seit\s+wann"
        r"|saugt|wischt|putzt|reinigt|fährt|arbeitet)\b", re.IGNORECASE)                  # „Putzt Willi oben?“

    # Offene Rückfrage je Person → Auftrag, Art, Zeitpunkt. Art: „choice“ (welcher Roboter?),
    # „offer“ (Soll Carsten …?), „rooms“ (Welche Räume?)
    _robot_choice: dict[str, dict[str, Any]] = {}
    ROBOT_CHOICE_TTL_S = 300

    @staticmethod
    def _name_norm(text: str) -> str:
        """Für Namensvergleiche: „Karsten“ = „Carsten“, „Krümelknecht“ = „Krümel Knecht“."""
        t = str(text or "").lower()
        for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("ph", "f"), ("th", "t"),
                     ("ck", "k"), ("tz", "z"), ("ca", "ka"), ("co", "ko"), ("cu", "ku"), ("y", "i")):
            t = t.replace(a, b)
        return t

    @classmethod
    def _robots_named(cls, q: str, robots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nq = cls._name_norm(q)
        nq_joined = re.sub(r"\s+", "", nq)
        out = []
        for r in robots:
            name = cls._name_norm(r.get("name", ""))
            words = [w for w in re.split(r"\s+", name) if len(w) > 2]
            joined = re.sub(r"\s+", "", name)
            if any(re.search(r"\b" + re.escape(w), nq) for w in words) or (len(joined) > 3 and joined in nq_joined):
                out.append(r)
        return out

    _just_started: dict[str, list[tuple]] = {}
    _BARE_ROBOT_STOP = re.compile(r"^\W*(?:(?:bitte|jetzt|sofort)\s+)*(?:stopp?\w*|halt|anhalten|pause|pausier\w*|abbrechen|aufhören|hör\s+auf|zurück|nach\s+hause)(?:\s+(?:bitte|jetzt|sofort))*\W*$", re.IGNORECASE)
    UNDO_START_S = 180
    _UNDO = re.compile(r"^\W*(?:erika\W+)?(?:(?:nein|ne|nee|halt|stopp?|moment|oh|ach|sorry|ups|bitte|das\s+war\s+falsch)\W+)*"
                       r"(?:doch\s+nicht|lieber\s+nicht|nein|nee?|stopp?|halt|abbrechen|abbruch|brich\s+(?:das\s+)?ab|zurück|nicht\s+jetzt)\W*$", re.IGNORECASE)

    def undo_robot_start(self, text: str, person_name: str | None) -> str | None:
        """„Nein, doch nicht“ direkt nach dem Losschicken → zurück zur Station."""
        # Erst beim „stopp“ verbrauchen: Ein Satz dazwischen ließ es den falschen Roboter treffen
        key = (person_name or "").lower()
        entries = [x for x in self._just_started.get(key, []) if time.monotonic() - x[0] <= self.UNDO_START_S]
        fresh = [x for x in entries if len(x) < 3]          # drittes Feld: seitdem wurde etwas anderes gesagt
        started = list(dict.fromkeys(x[1] for x in fresh or entries))
        if started and not self._UNDO.search(text or ""):
            self._just_started[key] = [(x[0], x[1], True) for x in entries]
            return None
        if not started or not fresh and not re.search(r"\b(?:stopp?|halt|abbrechen|abbruch|zurück)\b", text or "", re.IGNORECASE):
            return None                 # ein „nein“ gilt inzwischen etwas anderem
        self._just_started.pop(key, None)
        for name in started:
            self._try_robot_command(f"{name} nach Hause", person_name)
        return f"Alles klar, {' und '.join(started)} {'fährt' if len(started) == 1 else 'fahren'} wieder zur Station."

    def _remember_robot_choice(self, person_name: str | None, q: str, kind: str = "choice",
                               robots: list[str] | None = None) -> None:
        import time as _time
        self._robot_choice[(person_name or "").lower()] = {"query": q, "at": _time.monotonic(), "kind": kind,
                                                           "robots": robots or []}

    def _resume_robot_choice(self, query: str, person_name: str | None) -> tuple[str, list[str]] | None:
        """Kurze Antwort auf die Rückfrage („Carsten“, „den Krümel“, „ja bitte“, „die Küche“)
        → ursprünglicher Auftrag und die gemeinten Roboter."""
        from app.services import robot_speech
        import time as _time
        key = (person_name or "").lower()
        pend = self._robot_choice.get(key)
        if not pend or _time.monotonic() - pend["at"] > self.ROBOT_CHOICE_TTL_S:
            return None
        kind = pend.get("kind", "choice")
        if kind != "offer" and re.match(r"^\W*(?:(?:nein|nee|ne|nö)\b\W*(?:danke|lieber\s+nicht|doch\s+nicht|lass\s+(?:es|mal))?|keiner(?:\s+von\s+(?:beiden|denen))?|abbrechen|vergiss\s+es)\W*$", query, re.IGNORECASE):
            self._robot_choice.pop(key, None)
            return "-", []
        # neues Thema, auch „Willi, mach Pause“: Der Name allein ist eine Wahl, mit Steuerbefehl nicht (30.12.2026: er fuhr los)
        if robot_speech._UNCLEAN.search(query) or robot_speech.steer(query) or re.search(r"\bmäh|\brasen", query, re.IGNORECASE):
            self._robot_choice.pop(key, None)
            return None
        if kind == "offer" and robot_speech.is_yes(query):
            self._robot_choice.pop(key, None)
            return pend["query"], pend["robots"]
        if kind != "choice":                      # Angebot gilt nur für die nächste Antwort
            self._robot_choice.pop(key, None)
        if kind == "time":                        # „Um wie viel Uhr?“ — „um neun“, „halb zehn“
            said = query.lower().strip(" .!")
            if len(said.split()) > 6 or query.rstrip().endswith("?") or robot_speech._NOT.search(query):
                return None
            if not time_parse_de.parse_when(said).at:
                said = f"um {said}"
            return (f"{pend['query']} {said}", pend["robots"]) if time_parse_de.parse_when(said).at else None
        if kind == "rooms":
            if len(query.split()) > 10 or query.rstrip().endswith("?") or robot_speech._NOT.search(query):
                return None
            if pend["robots"]:              # „Welche Räume soll Willi reinigen?“ — „Berta soll das Bad machen“
                from app.services import equipment
                if any(r["entity_id"] not in pend["robots"] for r in self._robots_named(query, equipment.robots(equipment.config()))):
                    return None
            return f"{pend['query']} {query.lower()}", pend["robots"]
        from app.services import robot_strength
        if len(robot_strength.read(query)[2].split()) > 5 or robot_speech._NOT.search(query):
            return None
        wish = pend["query"] + "".join(f" {w}" for w in [robot_strength.words(*robot_strength.read(query)[:2])] if w)   # „Willi, im Turbo Modus“
        if robot_speech.is_yes(query) and len(query.split()) <= 3:
            return "?", []                          # „ja gerne“ auf „Welcher soll fahren?“
        from app.services.robot_service import RobotService
        from app.services.integration_config_service import IntegrationConfigService
        vacuums = [r for r in RobotService().list_robots_with_config(IntegrationConfigService().get_config() or {})
                   if r.get("domain") == "vacuum"]
        named = self._robots_named(query, vacuums)
        if len(named) != 1 and re.search(r"\b(?:beide|alle|jeder|zusammen)\b", query, re.IGNORECASE):
            self._robot_choice.pop(key, None)
            return wish, [r["entity_id"] for r in vacuums]
        if not named:                             # „oben“ auf „Welcher soll fahren?“
            from app.modules.floors import service as F
            named = [r for r in vacuums if F.robot_floor(r["entity_id"]) in (F.pick(query) or [])]
        if len(named) != 1:
            return None
        self._robot_choice.pop(key, None)
        return wish, [named[0]["entity_id"]]

    @staticmethod
    def _person_names() -> list[str]:
        try:
            from app.database.db import get_connection
            with get_connection() as conn:
                return [r["name"].strip() for r in conn.execute("SELECT name FROM persons") if (r["name"] or "").strip()]
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _room_in_text(name: str, q: str) -> bool:
        n = re.escape(name.lower().strip())
        # "Bad" passt auch zu "Badezimmer", "Küche" zu "Küchen…"
        return bool(n) and re.search(r"\b" + n + r"(?:\w*)?\b", q) is not None

    _MOW_GO = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest|würdest)\s+du\s+)?(?:(?:bitte|mal|jetzt)\s+)*(?:(?:den\s+)?rasen\s+mähen|mäh\w*|start\w*|(?:schick|lass|fang|leg)\w*\b.*\b(?:mähen|los\w*|raus\w*|fahren|arbeiten|starten|an|garten|rasen))\b", re.IGNORECASE)
    _MOW_SHOULD = re.compile(r"\b(?:soll|muss|müsste|kann)\b.*\b(?:mähen|gemäht\s+werden|losfahren|losmähen|starten|anfangen)\b", re.IGNORECASE)
    _MOW_ASK_DU = re.compile(r"\b(?:kannst|könntest|würdest)\s+du\b.*\b(?:mähen|starten|losschicken)\b", re.IGNORECASE)
    _MOW_NOT = re.compile(r"\b(?:nicht|kein\w*|nie|ich|wir|er|sie|nachbar\w*|gestern|heute\s+schon|hat|haben|habe|wurde|ist|war|erinner\w*|bescheid|warum|wieso|wann|wer|wie|was|messer|klinge\w*"
                          # „Lass den Mäher heute mal stehen“ startete ihn
                          r"|steh\w*|drin\w*|ruhe\w*|pause|aus|hause|station|basis|garage|schuppen|warte\w*|aufhör\w*|stopp\w*|später)\b", re.IGNORECASE)

    @classmethod
    def _wants_mowing(cls, query: str, named: bool) -> str | None:
        """'now', 'later' oder None. Ein Gerät mit Messern fährt nur auf einen eindeutigen Auftrag los."""
        q = " ".join((query or "").split())
        if not (named or re.search(r"\bmäh\w*|\brasen", q, re.IGNORECASE)) or cls._MOW_NOT.search(q):
            return None
        asks = q.endswith("?")
        if not (cls._MOW_ASK_DU.search(q) if asks else cls._MOW_GO.search(q) or cls._MOW_SHOULD.search(q) or cls._MOW_ASK_DU.search(q)):
            return None
        return "later" if cls._ROBOT_COND_PATTERN.search(q) else "now"

    _GREETING = re.compile(r"\b(?:guten?|schönen?)\s+(?:morgen|mittag|tag|abend|nacht)\b", re.IGNORECASE)

    @classmethod
    def _robot_later(cls, q: str) -> bool:
        """Soll es nicht sofort losgehen? „um halb neun“ und „am Samstag“ fuhren sofort los."""
        q = cls._GREETING.sub(" ", q)
        if cls._ROBOT_COND_PATTERN.search(q):
            return True
        w = time_parse_de.parse_when(q)
        return bool(w.at or (w.day_offset or 0) > 0 or w.spans and (w.daypart or w.unsupported))

    def _known_room(self, q: str, rooms: list[str]) -> str:
        """„bei Nina“ statt „Mina“: verhörten Namen durch den Raum ersetzen."""
        if any(self._room_in_text(x, q) for x in rooms):
            return q
        from importlib import import_module
        hist = import_module("app.skills.135_robot_history")
        near, said = hist._misheard(q, {x for x in rooms if x})
        return re.sub(r"\b" + re.escape(said) + r"\b", near.lower(), q, flags=re.IGNORECASE) if near and not hist._known_person(said) else q

    def _two_modes(self, q: str, vacuums: list[dict[str, Any]], vacuum_configs: dict[str, Any], svc: Any,
                   person_name: str | None, rooms: list[str]) -> str | None:
        """„Saug unten und wisch oben“: zwei Aufträge, nicht beides überall."""
        from app.modules.floors import service as F
        from app.services import robot_speech
        parts = re.split(r"\s*(?:,\s*)?\b(?:und|sowie)\b\s*(?:(?:dann|danach|auch)\s+)?", q)
        if len(parts) != 2 or robot_speech.EXCEPT.search(q) or robot_speech._NOT.search(q) or q.rstrip().endswith("?") or self._robot_later(q):
            return None
        modes = [robot_speech.mode_words(p) for p in parts]
        if modes not in ([(True, False), (False, True)], [(False, True), (True, False)]):
            return None
        who = []
        for p in parts:
            floors = F.pick(p, names=rooms + [r["name"] for r in vacuums])
            here = [r for r in vacuums if floors is None or F.robot_floor(r["entity_id"]) in floors]
            hit = [r["entity_id"] for r in here if any(self._room_in_text(str(x.get("name") or ""), p) for x in (vacuum_configs.get(r["entity_id"]) or {}).get("rooms") or [])]
            who.append(hit or ([r["entity_id"] for r in here] if floors else []))
        if len(who[0]) != 1 or len(who[1]) != 1:
            return None
        if who[0] == who[1]:
            name = next(r["name"] for r in vacuums if r["entity_id"] == who[0][0])
            return f"{name} kann immer nur einen Auftrag auf einmal. Sag mir bitte zuerst den einen und danach den anderen."
        said = [self._vacuum_command(p, vacuums, vacuum_configs, svc, person_name) for p in parts]
        return " ".join(s for s in said if s) or None

    def _whole_house(self, q: str, vacuums: list[dict[str, Any]], named: list[dict[str, Any]], wish: str,
                     resumed: bool, svc: Any, person_name: str | None) -> str | None:
        """Saugroboter ohne eingerichtete Räume (andere Marke, frisch angeschlossen): Er kann nur alles reinigen."""
        from app.services import robot_speech
        if robot_speech.EXCEPT.search(q):
            return "Einzelne Räume kann ich erst auslassen, wenn die Räume im Admin unter Roboter eingerichtet sind."
        if self._robot_later(q):
            return "Zu einer bestimmten Zeit kann ich nur Räume reinigen lassen, und die sind noch nicht eingerichtet."
        if len(named or vacuums) > 1:
            self._remember_robot_choice(person_name, q)
            return "Welcher Roboter soll fahren: " + " oder ".join(r["name"] for r in vacuums) + "?"
        robot = (named or vacuums)[0]
        extra = [w for w in robot_speech.leftover(q, [robot["name"]]) if w not in ("alles", "alle", "räume", "wohnung", "haus", "ganze", "ganzen", "überall")]
        if not resumed and (wish == "offer" or extra):
            self._remember_robot_choice(person_name, q, "offer", [robot["entity_id"]])
            return f"Einzelne Räume sind für {robot['name']} noch nicht eingerichtet. Soll er alles reinigen?"
        if str(robot.get("base_state") or "").lower() == "unavailable":
            return f"{robot['name']} ist gerade nicht erreichbar, ich kann ihn nicht losschicken."
        svc.command(robot["entity_id"], "start")
        return f"{robot['name']} fährt jetzt los und reinigt alles."

    # „Er soll erst saugen und dann wischen“: ohne Raum und Roboter, aber eindeutig ein Saugroboter
    _HE_SHALL = re.compile(r"\W*(?:erika\W+)?(?:(?:und|dann|also|jetzt|bitte)\W+)*(?:er|der\s+(?:saug|wisch)?roboter)\s+soll(?:te)?\s+"
                           r"(?:(?:bitte|jetzt|gleich|mal|nur|erst|zuerst|erstmal)\s+)*(?:saugen|wischen|staubsaugen)"
                           r"(?:\s*,?\s*(?:und\s+)?(?:(?:dann|danach|anschließend|hinterher)\s+)?(?:erst\s+)?(?:saugen|wischen))?\W*$", re.IGNORECASE)

    def _vacuum_command(self, q: str, vacuums: list[dict[str, Any]], vacuum_configs: dict[str, Any],
                        svc: Any, person_name: str | None, resumed: list[str] | None = None,
                        after: tuple[dict[str, Any], str] | None = None) -> str | None:
        """Räume → passender Roboter (auch ohne Namen), Reinigungsart und Durchgänge
        aus dem Satz; mit Uhrzeit-Bedingung wird ein Auftrag daraus."""
        from app.services import robot_speech
        if resumed is None and self._ROBOT_QUESTION_START.search(q):
            return None   # "Wurde die Küche gesaugt?" ist keine Aufforderung
        alle = bool(re.search(r"\ball(?:e|en)?\s*r[äa]ume?\b|\bganze[ns]?\s+(?:haus|wohnung)\b|\büberall\b", q))
        all_rooms = [str(x.get("name") or "") for c in vacuum_configs.values() for x in (c or {}).get("rooms") or []]
        from app.services import robot_strength
        raw, q = q, robot_speech.without_other_mode(q)
        said, skip, skip_floors = after[1] if after else q, [], None
        suction, water, q = robot_strength.read(q, all_rooms + [str(r["name"]) for r in vacuums])
        as_wished = robot_strength.words(suction, water)
        cut = robot_speech.EXCEPT.search(q)
        if any(all_rooms):
            if resumed is None and not after and (both := self._two_modes(raw, vacuums, vacuum_configs, svc, person_name, all_rooms)):
                return both
            if cut:
                from app.modules.floors import service as F
                tail = self._known_room(q[cut.end():], all_rooms)
                skip = [x for x in dict.fromkeys(all_rooms) if x and self._room_in_text(x, tail)]
                skip_floors = F.pick(tail, names=all_rooms)
                q = f"{q[:cut.start()].strip(' ,')} {robot_speech.without_places(F.strip(tail) if skip_floors else tail, skip)}".strip()
                alle = alle or not any(self._room_in_text(x, q) for x in all_rooms)
            else:
                q = self._known_room(q, all_rooms)
        dirt = robot_speech._UNCLEAN.search(q) is not None
        alle = alle and not dirt                  # „im Bad liegen überall Krümel“
        named = [r for r in vacuums if r["entity_id"] in resumed] if resumed else \
            [] if dirt else self._robots_named(q, vacuums)          # „Krümel im Bad“ meint nicht Krümel Knecht
        if resumed is None and not named and re.search(r"\b(?:alle|beide|die|den|dem|der)\b.{0,20}\b(?:\w*roboter|\w*sauger)\b|\bbeide\W*$", q) and robot_speech.steer(q):
            out = [r for r in vacuums if str(r.get("base_state") or r.get("state") or "").lower() not in ("docked", "unavailable")]
            if not out:
                return "Gerade ist kein Saugroboter unterwegs."
            home = robot_speech.steer(q) == "return_to_base"      # wer an der Station steht, braucht kein „stopp“
            named = list(vacuums) if home and re.search(r"\b(?:alle|beide)\b", q) else out
        if resumed is None and not named and re.search(r"\bbeide\b(?!\s+\w*(?:zimmer|räume|bäder|flure|etagen|male?)\b)", q) and len(vacuums) == 2:
            named = list(vacuums)                 # „Schick beide los“
        if resumed is None and named and (cmd := robot_speech.steer(q)):
            dropped = sum(int((svc.command(r["entity_id"], cmd) or {}).get("dropped") or 0) for r in named)
            who = " und ".join(r["name"] for r in named)
            many = len(named) > 1
            gone = " Den Auftrag für danach habe ich auch gestrichen." if dropped == 1 else " Die Aufträge für danach habe ich auch gestrichen." if dropped else ""
            return {"return_to_base": f"{who} {'fahren' if many else 'fährt'} zurück zur Station.",
                    "pause": f"{who} {'machen' if many else 'macht'} Pause.",
                    "stop": f"{who} {'halten' if many else 'hält'} an."}[cmd] + gone
        if after and not named and any(self._room_in_text(str(x.get("name") or ""), q) for x in (vacuum_configs.get(after[0]["entity_id"]) or {}).get("rooms") or []):
            named = [after[0]]                    # „wenn Willi fertig ist, saug den Flur“: er macht weiter, wenn er den Raum kennt
        from app.modules.floors import service as F
        floors = F.pick(q, names=all_rooms + [r["name"] for r in vacuums])
        wish = "start" if resumed is not None else robot_speech.intent(
            q, all_rooms, self._person_names(), bool(named), bool(self._VACUUM_TIMES.search(q)))
        if resumed is None and not after and any(all_rooms) and self._HE_SHALL.match(q):
            self._remember_robot_choice(person_name, said, "rooms", [vacuums[0]["entity_id"]] if len(vacuums) == 1 else [])
            return "Gern. Welche Räume sollen gereinigt werden?"
        if wish is None:
            return "Alles klar, ich schicke jetzt keinen Saugroboter los." if resumed is None and not cut and robot_speech.REFUSED.search(q) and not q.rstrip().endswith("?") else None
        if cut and any(all_rooms):
            if not skip and not skip_floors:
                return "Was ich auslassen soll, habe ich nicht verstanden, deshalb fährt noch keiner los. Ich kenne diese Räume: " + ", ".join(sorted({x for x in all_rooms if x})) + "."
            if skip_floors and not skip:          # „alles außer oben“
                vacuums = [r for r in vacuums if F.robot_floor(r["entity_id"]) not in skip_floors]
                named = [r for r in named if r in vacuums]
                if not vacuums:
                    return "Dann bleibt kein Saugroboter übrig."
        whole_floor = False
        if floors is not None and resumed is None:
            here = [r for r in vacuums if F.robot_floor(r["entity_id"]) in floors]
            if not here:
                return F.missing(q, "kein Saugroboter")
            if named and not [r for r in named if r in here]:
                home = F.place(F.robot_floor(named[0]["entity_id"]))
                return f"{named[0]['name']} fährt {home}, nicht {F.spoken(q)}." if home else f"Auf welcher Etage {named[0]['name']} fährt, ist noch nicht eingetragen. Das geht im Admin unter Geräte, Etagen."
            named = [r for r in named if r in here]
            if not any(self._room_in_text(x, q) for x in all_rooms):
                if robot_speech.leftover(time_parse_de.strip_time_expressions(F.strip(q)), [r["name"] for r in vacuums] + ["alle", "alles", "räume", "ganz", "ganze", "komplett", "überall"]):
                    return None           # „Saug oben die Treppe“: das kann keiner
                whole_floor = alle = True
            elif not any(self._room_in_text(str(x.get("name") or ""), q) for r in here for x in (vacuum_configs.get(r["entity_id"]) or {}).get("rooms") or []):
                return f"Den Raum gibt es {F.spoken(q)} bei den Saugrobotern nicht."
            vacuums = here
        if not any((c or {}).get("rooms") for c in vacuum_configs.values()):
            if after:
                return "Für danach kann ich nur einzelne Räume vormerken, und die sind noch nicht eingerichtet."
            return self._whole_house(f"{q} {as_wished}".strip(), vacuums, named, wish, bool(resumed), svc, person_name)
        plans: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        for r in (named or vacuums):
            rooms = (vacuum_configs.get(r["entity_id"]) or {}).get("rooms") or []
            hit = rooms if (alle and (named or whole_floor or len(vacuums) == 1)) else [x for x in rooms if self._room_in_text(str(x.get("name") or ""), q)]
            if skip and (not skip_floors or F.robot_floor(r["entity_id"]) in skip_floors):
                hit = [x for x in hit if not any(self._room_in_text(s, str(x.get("name") or "").lower()) for s in skip)]
            if hit:
                plans.append((r, hit))
        if not plans and named and not alle:
            # „schick Carsten in die Küche“ — die Küche kennt nur Krümel Knecht
            others = [(r, x) for r in vacuums if r not in named
                      for x in (vacuum_configs.get(r["entity_id"]) or {}).get("rooms") or [] if self._room_in_text(str(x.get("name") or ""), q)]
            if others:
                r, x = others[0]
                self._remember_robot_choice(person_name, said, "offer", [r["entity_id"]])
                return f"{named[0]['name']} kann {_room_accusative(str(x['name']))} nicht reinigen. Soll {r['name']} das übernehmen?"
        if not plans and not alle and resumed is None and wish == "start" and not q.rstrip().endswith("?") \
                and not robot_speech.leftover(time_parse_de.strip_time_expressions(q), [r["name"] for r in vacuums] + (["karsten", "beide"] if named else [])):
            self._remember_robot_choice(person_name, said, "rooms", [r["entity_id"] for r in named])
            return f"Welche Räume soll {named[0]['name']} reinigen?" if len(named) == 1 else "Welche Räume sollen gereinigt werden?"
        if not plans:
            if dirt and re.search(r"\b(?:boden|fußboden|hier|überall|teppich)\b", q) and not re.search(r"\bnicht\b", q):
                self._remember_robot_choice(person_name, "reinige", "rooms", [r["entity_id"] for r in vacuums] if len(vacuums) == 1 else [])
                return "In welchem Raum? Dann schicke ich einen Saugroboter los." if len(vacuums) > 1 else f"In welchem Raum? Dann schicke ich {vacuums[0]['name']} los."
            if alle and not named and len(vacuums) > 1:
                self._remember_robot_choice(person_name, said)
                but = " außer " + " und ".join(skip) if skip else ""
                return f"Welcher Roboter soll alle Räume{but} reinigen: " + " oder ".join(r["name"] for r in vacuums) + (" oder beide?" if len(vacuums) == 2 else " oder alle?")
            return None
        if not named and len(plans) > 1:
            # Derselbe Raumname bei mehreren Robotern (z.B. "Flur" oben und unten) → nachfragen
            per_room: dict[str, list[str]] = {}
            for r, hit in plans:
                for x in hit:
                    per_room.setdefault(str(x["name"]).lower(), []).append(r["name"])
            doppelt = {k: v for k, v in per_room.items() if len(v) > 1}
            if doppelt:
                room, who = next(iter(doppelt.items()))
                self._remember_robot_choice(person_name, said)
                spots = [(r["name"], F.place(F.robot_floor(r["entity_id"]))) for r, _ in plans if r["name"] in who]
                if all(p for _, p in spots) and len({p for _, p in spots}) == len(spots):
                    where = _room_accusative(room.capitalize())
                    return f"{where[0].upper()}{where[1:]} gibt es " + " und ".join(f"{p} bei {n}" for n, p in spots) + ". Welcher soll fahren?"
                return f"Den Raum „{room.capitalize()}“ kennen {' und '.join(who)} — welcher soll fahren?"

        # Reinigungsart: "saugen" → nur saugen, "wischen" → nur wischen,
        # "reinigen/putzen" oder beides → saugen und wischen
        plain = q                                 # „Willi Wisch soll saugen“: der Name ist keine Reinigungsart
        for r in vacuums:
            plain = re.sub(rf"\b{re.escape(str(r['name']).lower())}\b", " ", plain)
        saug, wisch = robot_speech.mode_words(plain)
        in_turn = False                           # „erst saugen, dann wischen“
        if saug and not wisch:
            wanted = ["sweeping"]
        elif wisch and not saug:
            wanted = ["mopping"]
        elif saug and wisch and re.search(r"\b(?:dann|danach|anschließend|nach\s+dem)\b", q):
            wanted = ["sweeping_then_mopping", "mopping_after_sweeping", "sweeping_and_mopping"]
            in_turn = True
        else:
            wanted = ["sweeping_and_mopping", "sweeping_then_mopping", "mopping_after_sweeping"]
        tm = self._VACUUM_TIMES.search(q)
        word = (tm.group(1) or tm.group(2) or "").lower() if tm else ""
        cycles = 3 if word.startswith(("drei", "3")) else (2 if tm else 1)

        if wish == "offer":
            what = robot_strength.spoken(saug, wisch, suction, water, in_turn)
            times = {1: "", 2: " in zwei Durchgängen", 3: " in drei Durchgängen"}[cycles]
            self._remember_robot_choice(person_name, said, "offer", [r["entity_id"] for r, _ in plans])
            return "Soll " + " und ".join(
                f"{r['name']} {' und '.join(_room_accusative(str(x['name'])) for x in hit)}" for r, hit in plans) + f"{times} {what}?"

        cond = None
        if after:
            if self._robot_later(q):
                return f"Bitte nur eins von beiden: entweder wenn {after[0]['name']} fertig ist oder zu einer bestimmten Zeit."
            from app.modules.watches import robot_after
            first = after[0]
            if (works := robot_after.busy(first["entity_id"])) is None:
                return f"{first['name']} ist gerade nicht erreichbar, deshalb bekomme ich nicht mit, wann er fertig ist."
            if not works:
                what = robot_strength.spoken(saug, wisch, suction, water, in_turn)
                self._remember_robot_choice(person_name, f"{q} {as_wished}".strip(), "offer", [r["entity_id"] for r, _ in plans])
                return f"{first['name']} fährt gerade nicht. Soll " + " und ".join(
                    f"{'er' if r is first or r['entity_id'] == first['entity_id'] else r['name']} jetzt gleich {_and_list([_room_accusative(str(x['name'])) for x in hit])}" for r, hit in plans) + f" {what}?"
            cond = {"after": first}
        elif self._robot_later(q):
            when = time_parse_de.parse_when(q)
            cond = {"at": when.at} if when.at else self._parse_vehicle_condition(q, "start")
            if not when.at and "vorbei" in (when.reason or ""):
                return "Die Uhrzeit ist heute schon vorbei. Sag mir bitte, wann es stattdessen losgehen soll."
            if (not cond or "at" not in cond) and not when.unsupported and when.spans and not re.search(r"\b(?:wenn|sobald|falls)\b", q):
                self._remember_robot_choice(person_name, said, "time", [r["entity_id"] for r, _ in plans])
                return "Um wie viel Uhr soll es losgehen?"
            if not cond or "at" not in cond:
                return ("Mit dieser Bedingung kann ich das noch nicht selbst erledigen, deshalb ist kein Roboter "
                        "losgefahren. Zu einer Uhrzeit geht es, z. B. „sauge das Wohnzimmer um 14 Uhr“.")

        replies = []
        for r, hit in plans:
            vc = vacuum_configs.get(r["entity_id"]) or {}
            modes = vc.get("modes") or []
            mode = next((m for k in wanted for m in modes if m.get("key") == k), None)
            as_set = mode is None and next((m for m in modes if m.get("key") == "standard"), None)
            if as_set:
                mode = as_set                    # Ecovacs ohne Betriebsart: Er reinigt, wie er eingestellt ist
            if mode is None and not modes:
                mode = {"key": wanted[0], "cleaning_mode_option": wanted[0]}
            if mode is None:
                replies.append(f"{r['name']} kann das so nicht — für ihn ist keine passende Reinigungsart eingerichtet.")
                continue
            body: dict[str, Any] = {"entity_id": r["entity_id"], "segments": [x["id"] for x in hit],
                                    "cleaning_mode_option": mode.get("cleaning_mode_option") or mode["key"],
                                    "cleaning_times": cycles}
            for k in ("suction_level", "water_volume"):
                if mode.get(k) is not None:
                    body[k] = mode[k]
            sucks, wets, note = robot_strength.fit(r["name"], mode["key"], svc.strengths(r["entity_id"]) if as_wished else (True, True), suction, water)
            if sucks is not None:
                body["suction_level"] = sucks
            if wets:
                body["water_volume"] = wets
            two_runs = mode["key"] in ("sweeping_then_mopping", "mopping_after_sweeping")
            what = robot_strength.spoken(mode["key"] != "mopping", mode["key"] != "sweeping", sucks, wets, two_runs)
            if in_turn and not two_runs and not as_set:
                note += f" Nacheinander kann {r['name']} das nicht, er macht beides in einem Zug."
            if as_set:
                what = f"{robot_strength.spoken(True, False, sucks)[:-6]}reinigen"
            known = (vacuum_configs.get(r["entity_id"]) or {}).get("rooms") or []
            room_str = "alle Räume" if (len(hit) > 3 or whole_floor) and len(hit) == len(known) else _and_list([_room_accusative(str(x["name"])) for x in hit])
            times = {1: "", 2: " in zwei Durchgängen", 3: " in drei Durchgängen"}[cycles]
            if cond and "after" in cond:
                from app.modules.watches import robot_after
                first = cond["after"]
                try:
                    robot_after.plan(first, {"type": "robot_clean", "label": f"{r['name']} {what}", "name": r["name"], **body},
                                     f"{room_str} {what}", person_name)
                except ValueError as exc:
                    replies.append(str(exc))
                    continue
                go = "fährt er gleich wieder los" if r["entity_id"] == first["entity_id"] else f"fährt {r['name']} los"
                wait = " Vorher macht er sich an der Station noch sauber, das dauert ein paar Minuten." if not replies and robot_after.at_station(first["entity_id"]) else ""
                replies.append(f"Okay, sobald {first['name']} fertig ist, {go} und wird {room_str}{times} {what}.{note}{wait}")
                continue
            if cond:
                from app.modules.watches import service as ws
                at = cond["at"]
                try:
                    ws.create("time", {"at": at.astimezone(timezone.utc).isoformat(),
                                       "action": {"type": "robot_clean", "label": f"{r['name']} {what}",
                                                  "name": r["name"], **body}},
                              f"{r['name']}: {room_str} {what}", person_name,
                              days=(at - datetime.now(at.tzinfo)).total_seconds() / 86400 + 0.05)
                except ValueError as exc:
                    replies.append(str(exc))
                    continue
                today = datetime.now(at.tzinfo).date()
                day = "" if at.date() == today else (" morgen" if at.date() == today + timedelta(days=1) else f" am {at:%d.%m.}")
                replies.append(f"Okay,{day} um {at:%H:%M} Uhr fährt {r['name']} los und wird {room_str}{times} {what}.{note}")
                continue
            if "unavailable" in (str(r.get("state") or "").lower(), str(r.get("base_state") or "").lower()) or str(r.get("state") or "").lower() == "unknown":
                # HA nimmt den Befehl trotzdem an (20.12.: Dreame-Cloud fand Krümel nicht) —
                # nicht ins Leere schicken, sondern merken und losschicken, sobald er wieder da ist
                from app.modules.watches import service as ws
                try:
                    ws.defer_until_online({"type": "robot_clean", "label": f"{r['name']} {what}", "name": r["name"], **body},
                                          r["name"], person_name, f"{r['name']}: {room_str} {what}")
                    replies.append(f"{r['name']} ist gerade nicht erreichbar. Ich merke mir den Auftrag, schaue alle paar "
                                   f"Minuten nach und schicke ihn los, sobald er wieder da ist.")
                except ValueError as exc:
                    replies.append(str(exc))
                continue
            res = svc.clean_segments(body)
            if not (res or {}).get("ok"):
                replies.append(_robot_start_failure_speech(r["name"], (res or {}).get("error_kind", "")))
                continue
            replies.append(f"{r['name']} fährt jetzt los und wird {room_str}{times} {what}.{note}")
            self._just_started.setdefault((person_name or "").lower(), []).append((time.monotonic(), r["name"]))
        if cond and replies and all(x.startswith("Okay,") for x in replies):
            replies.append("Du findest das unter Aufträge.")
        return " ".join(replies)

    @staticmethod
    def _steer_all(q: str, robots: list[dict[str, Any]], svc: Any) -> str | None:
        """„Stoppe alle Roboter“ meint auch den Mäher, aber nur die, die gerade fahren."""
        from app.services import robot_speech
        if not re.search(r"\b(?:alle|sämtliche|beide)\s+(?:unsere\s+)?roboter\b", q) or q.rstrip().endswith("?") or not (cmd := robot_speech.steer(q)):
            return None
        state = lambda r: str(r.get("base_state") or r.get("state") or "").lower()  # noqa: E731
        out = [r for r in robots if state(r) not in ("docked", "charging", "unavailable", "unknown", "")]
        if cmd != "return_to_base":
            out = [r for r in out if state(r) not in ("paused", "idle")]
        if not out:
            return "Gerade ist kein Roboter unterwegs."
        for r in out:
            mower = r.get("domain") == "lawn_mower"
            svc.command(r["entity_id"], ("dock" if cmd == "return_to_base" else "pause") if mower else cmd)
        names = [str(r["name"]) for r in out]
        who, many = ", ".join(names[:-1]) + f" und {names[-1]}" if len(names) > 1 else names[0], len(names) > 1
        return {"return_to_base": f"{who} {'fahren' if many else 'fährt'} zurück zur Station.",
                "pause": f"{who} {'machen' if many else 'macht'} Pause.", "stop": f"{who} {'halten' if many else 'hält'} an."}[cmd]

    def _try_robot_command(self, query: str, person_name: str | None = None) -> str | None:
        """Erkennt Roboter-Befehle und führt sie direkt aus."""
        query = re.sub(r"\b(nass|feucht)(?=(?:ge)?wisch)", r"\1 ", query, flags=re.IGNORECASE)
        try:
            resumed = self._resume_robot_choice(query, person_name)
        except Exception:  # noqa: BLE001
            resumed = None
        chosen: list[str] | None = None
        if resumed and resumed[0] == "-":
            return "Okay, dann fährt keiner los."
        if resumed and resumed[0] == "?":
            from app.services import equipment
            names = [r["name"] for r in equipment.robots(equipment.config())]
            return f"Welcher denn: {', '.join(names[:-1])} oder {names[-1]}?" if len(names) > 1 else None
        if resumed:
            query, chosen = resumed
        elif not self.ROBOT_COMMAND_PATTERN.search(query) and not re.search(r"\b(?:fertig|danach)\b.*\b(?:los|hin)?(?:schicken|fahren)\b", query, re.IGNORECASE):
            return None
        try:
            from app.services.robot_service import RobotService
            from app.services.integration_config_service import IntegrationConfigService

            svc = RobotService()
            full_cfg = IntegrationConfigService().get_config() or {}
            robots_cfg = full_cfg.get("robots") or {}
            vacuum_configs = robots_cfg.get("vacuum_configs") or {}
            all_robots = svc.list_robots_with_config(full_cfg)

            q = query.lower()
            if chosen is None and re.match(r"\W*erika\W+(?:(?:bitte|jetzt)\W+)*(?:stopp?|halt|hör\s+auf)(?:\s+(?:bitte|jetzt))*\W*$", q):
                return None               # heißt „sei still“, der Mäher fuhr davon nach Hause
            if chosen is None and self._BARE_ROBOT_STOP.match(query):
                # „stopp“ ohne Namen meint den, der gerade fährt — nie den parkenden Mäher
                active = [r for r in all_robots if str(r.get("state") or "").lower() in ("cleaning", "mowing", "returning", "paused")]
                if not active:
                    return None
                if len(active) > 1:
                    names = " oder ".join(str(r["name"]) for r in active)
                    return f"Welchen meinst du: {names}? Sag zum Beispiel: {active[0]['name']} stopp."
                query = f"{active[0]['name']} {query}"
                q = query.lower()

            if chosen is None and (told := self._steer_all(q, all_robots, svc)):
                return told

            # ── Mähroboter-Pfad ─────────────────────────────────────────────
            _MOWER_INTENT = re.compile(
                r"\b(?:mäh(?:en|e)?|rasenmäher|mähroboter|mäher"
                r"|soll\s+mähen|starte?\s+(?:den\s+)?(?:mähroboter|mäher|rasenmäher)"
                r"|nach\s+hause|zur\s+basis|zurück(?:\s+zur\s+basis)?|dock(?:en)?"
                r"|pausier(?:en|e)?|anhalten|stopp(?:en)?)\b",
                re.IGNORECASE,
            )
            _MOWER_DOCK = re.compile(
                r"\b(?:nach\s+hause|(?:zur|in\s+die)\s+(?:basis|ladestation|station)|zurück|dock(?:en)?"
                r"|aufhören|hör\s+auf|abbrechen|stopp)\b",
                re.IGNORECASE,
            )
            _MOWER_PAUSE = re.compile(
                r"\b(?:pausier(?:en|e)?|anhalten|halt)\b",
                re.IGNORECASE,
            )
            mowers = [r for r in all_robots if r.get("domain") == "lawn_mower"]
            if self._robots_named(query, [r for r in all_robots if r.get("domain") == "vacuum"]) and not self._robots_named(query, mowers):
                mowers = []               # „Carsten nach Hause“ meint nicht den Mähroboter
            if re.search(r"saug", q) and not re.search(r"mäh|rasen", q):
                mowers = []               # „alle Saugroboter nach Hause“ schickte den Mäher heim
            if mowers and chosen is None and (_MOWER_INTENT.search(query) or self._robots_named(query, mowers) or not [r for r in all_robots if r.get("domain") == "vacuum"]):
                mower = None
                for r in mowers:
                    name_words = [w for w in re.split(r"\s+", r.get("name", "").lower()) if len(w) > 2]
                    if any(w in q for w in name_words):
                        mower = r
                        break
                if not mower and len(mowers) == 1:
                    mower = mowers[0]
                if mower:
                    # „Stopp den Tee Timer“ schickte den Mäher heim: ohne Namen nur, wenn sonst nichts genannt ist
                    about = bool(re.search(r"mäh|rasen|robot", q) or self._robots_named(query, [mower])) or not self._STEER_WORDS.sub("", q).strip(" .,!?")
                    if not about:
                        pass                    # „Fahr das Auto vor“ startete hier den Mäher
                    elif re.search(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:mäh|fahr|schick|lass|starte?)\w*\b.*\b(?:wenn|sobald|falls)\b", q) and not q.endswith("?"):
                        return f"{mower['name']} kann ich nur sofort losschicken. Sag mir einfach Bescheid, wenn er fahren soll."
                    elif _MOWER_DOCK.search(query):
                        svc.command(mower["entity_id"], "dock")
                        return f"Okay, {mower['name']} fährt jetzt nach Hause."
                    elif _MOWER_PAUSE.search(query):
                        svc.command(mower["entity_id"], "pause")
                        return f"Okay, {mower['name']} ist pausiert."
                    elif (go := self._wants_mowing(query, bool(self._robots_named(query, [mower])))) == "now":
                        if mower.get("winter") and str(mower.get("base_state") or "").lower() in ("unavailable", "unknown"):
                            return f"{mower['name']} macht gerade Winterschlaf und ist ausgeschaltet. Schalte ihn ein, dann schicke ich ihn los."
                        if str(mower.get("base_state") or "").lower() in ("unavailable", "unknown"):
                            return f"{mower['name']} ist gerade nicht erreichbar, ich kann ihn nicht losschicken."
                        svc.command(mower["entity_id"], "start_mowing")
                        return f"Okay, {mower['name']} fängt jetzt an zu mähen."
                    elif go == "later":
                        return f"{mower['name']} kann ich nur sofort losschicken, nicht zu einer bestimmten Zeit."

            # ── Saugroboter-Pfad ─────────────────────────────────────────────
            vacuums = [r for r in all_robots if r.get("domain") == "vacuum"]
            if not vacuums:
                return None
            if (full_cfg.get("watches") or {}).get("enabled", True) and re.search(r"\b(?:wenn|sobald|nachdem|falls|danach|anschließend|hinterher|anschluss|nächstes)\b", q):
                from app.modules.watches import robot_after
                found = robot_after.parse(query, vacuums, self, vacuum_configs)
                if isinstance(found, str):
                    return found
                if found:
                    return self._vacuum_command(found[1].lower(), vacuums, vacuum_configs, svc, person_name, chosen, after=(found[0], q))
            return self._vacuum_command(q, vacuums, vacuum_configs, svc, person_name, chosen)
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"Roboter-Befehl fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    _TIMER_PATTERN = re.compile(
        r"\b(?:stell(?:e|en)?(?:\s+(?:mir|einen|ein|mal))?\s+)?timer\b"
        r"|\btimer\s+(?:auf|für|von|starten|setzen)\b"
        r"|\b(?:alarm|wecker)\s+(?:in|auf|für|stell)\b"
        r"|\b(\d+)\s*(?:minuten?|sekunden?|stunden?)\s+(?:timer|alarm)\b"
        r"|\bstell(?:e)?\s+(?:mir\s+)?(?:einen?\s+)?(?:timer|alarm|wecker)\b"
        r"|\b(?:setz[e]?|start[e]?)\s+(?:einen?\s+)?timer\b"
        r"|\bweck(?:e)?\s+mich\b",
        re.IGNORECASE,
    )
    _TIMER_CANCEL_PATTERN = re.compile(
        r"\b(?:stopp?|abbr[eü]ch?|beend[e]?|lösch[e]?|cancel|reset|abschalten)\s+(?:den\s+|die\s+|alle\s+)?"
        r"(?:(?:ersten|zweiten|dritten|letzten)\s+)?(?:[a-zäöüß]+-?)?(?:timer|alarm|wecker)\b"
        r"|\b(?:timer|alarm|wecker)\s+(?:stopp?|stoppen|abbr[eü]ch?|abbrechen|beend[e]?|beenden|lösch[e]?|löschen|aus|weg)\b"
        r"|\b(?:timer|alarm|wecker)\s+(?:nicht\s+mehr|deaktivieren)\b"
        r"|\balle\s+(?:timer|alarme?|wecker)\b",
        re.IGNORECASE,
    )
    _TIMER_DISMISS_PATTERN = re.compile(
        r"^\W*(?:erika\W+)?(?:stopp?|stop|halt|aus|ok(?:ay)?|fertig|danke|ruhe|genug|hör\s+auf)\W*$",
        re.IGNORECASE,
    )
    _TIMER_LABEL_RE = re.compile(
        r'\bmit\s+namen?\s+([A-Za-zÄÖÜäöüß]{2,}(?:\s+[A-Za-zÄÖÜäöüß]{2,})?)'
        r'|\bnamens\s+([A-Za-zÄÖÜäöüß]{2,}(?:\s+[A-Za-zÄÖÜäöüß]{2,})?)'
        r'|\bfür\s+(?:die\s+|den\s+|das\s+|dem\s+|einen?\s+|einem\s+)?([A-Za-zÄÖÜäöüß]{2,})',
        re.IGNORECASE,
    )
    _TIMER_REMAINING_PATTERN = re.compile(
        r"\bwie\s+lang[e]?\s+(?:noch|dauer(?:t|n)|brauch(?:t|en)|müssen|muss)\b"
        r"|\bwie\s+lang[e]?\s+(?:läuft|geht)\b.*\b(?:timer|wecker)\b"
        r"|\bnoch\s+wie\s+lang[e]?\b"
        r"|\bwie\s+viel\s+zeit\b"
        r"|\bnoch\s+(?:wie\s+lang[e]?|viel\s+zeit)\b"
        r"|\b(?:rest(?:zeit)?|verbleibend[e]?)\s+(?:beim?\s+)?timer\b"
        r"|\btimer\s+(?:status|rest|wie\s+lang[e]?)\b",
        re.IGNORECASE,
    )
    _TIMER_LIST_PATTERN = re.compile(
        r"\bwelch[e]?\s+timer\b"
        r"|\bwie\s+viele?\s+timer\b"
        r"|\bzeig[e]?\s+(?:mir\s+)?(?:alle?\s+)?timer\b"
        r"|\bwas\s+(?:für\s+)?timer\s+(?:laufen?|sind|l[aä]uft|aktiv)\b",
        re.IGNORECASE,
    )
    _TIMER_RENAME_PATTERN = re.compile(
        r"\b(?:nenn[e]?|benenn[e]?|umbenennen?|umbenenn[e]?|umtaufen?)\b.{0,60}\btimer\b"
        r"|\btimer\b.{0,60}\b(?:nenn[e]?|benenn[e]?|heißt?|soll\s+heißen?|umbenennen?)\b",
        re.IGNORECASE,
    )
    _TIMER_LABEL_BLACKLIST = frozenset([
        "timer", "alarm", "wecker", "mich", "dich", "uns", "euch", "ihn", "sie", "es",
        "minuten", "sekunden", "stunden", "minute", "sekunde", "stunde", "mal",
        # Zahl-/Mengenwörter ("Timer für zehn Minuten" → kein Name "Zehn")
        "halbe", "halben", "halber", "einer", "eine", "einen", "einem", "ein",
        "anderthalb", "eineinhalb", "zweieinhalb", "paar", "ca", "circa", "etwa",
    ])
    # Dauer-/Zahlwort-Parser liegen in app/services/time_parse_de.py (gemeinsam für alle Skills)
    @staticmethod
    def _number_from_word(word: str) -> float | None:
        """Zahlwort → Zahl (bis 99, halbe/anderthalb). None wenn kein Zahlwort."""
        return time_parse_de.number_from_word(word)

    @staticmethod
    def _parse_duration_seconds(text: str) -> int | None:
        """Erste erkennbare Dauer ("in einer halben Stunde", "1 Stunde 20") in Sekunden."""
        return time_parse_de.parse_duration_seconds(text)

    _CALENDAR_PATTERN = re.compile(
        r"\bkalendereintrag\b"
        r"|\b(trag[e]?|erstell[e]?|anlegen?|notier[e]?|füg[e]?\s+ein|merk[e]?\s+(?:dir|vor)|speicher[e]?).{0,60}\b(termin|eintrag|event|kalender|appointment|verabredung|besprechung|meeting)\b"
        r"|\b(termin|event|besprechung|meeting|verabredung).{0,40}\b(tragen?|erstellen?|anlegen?|eintragen?|einplanen?|merken?|speichern?)\b"
        r"|\b(kalender|terminkalender).{0,40}\b(eintragen?|erstellen?|anlegen?|notieren?|hinzufügen?|ergänzen?)\b"
        # "trag … ein" nur als Aufforderung am Satzanfang ("Ich trage heute ein rotes Kleid" ist keiner)
        r"|^\W*(?:(?:bitte|erika|hey\s+erika|kannst\s+du|könntest\s+du|würdest\s+du)[\s,]+)*"
        r"trag[e]?\s+(?:bitte\s+)?.{0,60}\bein[\s.!?]*$"
        r"|\btrag[e]?\s+.{0,60}\bim\s+kalender\b",
        re.IGNORECASE,
    )

    def _try_calendar_command(self, captured: str, person_name: str | None) -> str | None:
        if not self._CALENDAR_PATTERN.search(captured):
            return None
        try:
            from app.modules.calendar import change as calendar_change, titles as calendar_titles
            from app.modules.calendar.service import CalendarWriteService
            svc = CalendarWriteService()
            entity_id = svc.resolve_entity(person_name)
            if not entity_id:
                return "Kein Kalender konfiguriert. Bitte im Admin unter Personen oder Kalender einen Schreibkalender festlegen."

            from datetime import datetime, timezone
            today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
            from app.services import date_de
            dated = date_de.find(captured, datetime.now().date())
            if dated and (reply := self._calendar_dated(svc, entity_id, captured, dated, person_name)):
                return reply
            local = self._calendar_local_parse(captured)
            if local:
                title, date_str, time_str, duration_m = local
                return self._calendar_create(svc, entity_id, title, date_str, time_str, duration_m, person_name)

            from app.brain import no_llm
            if no_llm.active():
                return "Für den Termin brauche ich Titel, Tag und Uhrzeit in einem Satz. Zum Beispiel: Trag am Freitag um 15 Uhr Friseur ein."
            # LLM für strukturierte Extraktion von Datum/Zeit/Titel (nur wenn lokal nichts Eindeutiges)
            from app.brain.llm_client import LLMRouter
            weekday_de = ["Montag","Dienstag","Mittwoch","Donnerstag","Freitag","Samstag","Sonntag"]
            today_label = weekday_de[datetime.now().weekday()] + ", " + today
            extraction_prompt = (
                f"Heute ist {today_label}. Extrahiere aus folgendem Text einen Kalendereintrag und antworte NUR mit gültigem JSON.\n"
                f"Format: {{\"title\": \"...\", \"date\": \"YYYY-MM-DD\", \"time\": \"HH:MM\", \"duration_min\": 60}}\n"
                f"Erfinde nichts: Ist kein Tag genannt, lass date leer. Ist keine Uhrzeit genannt, lass time leer. Dauer Standard 60 Min.\n"
                f"Text: \"{captured}\""
            )
            router = LLMRouter()
            result = router.generate({
                "messages": [
                    {"role": "system", "content": "Du extrahierst strukturierte Kalendereinträge aus natürlicher Sprache. Antworte nur mit JSON."},
                    {"role": "user", "content": extraction_prompt},
                ],
                "llm_task": "extract",
            }, timeout_seconds=10)
            reply_text = (result.get("reply") or "").strip()

            # JSON aus Antwort extrahieren
            import json, re as _re
            m = _re.search(r'\{[^}]+\}', reply_text, _re.DOTALL)
            if not m:
                return "Ich konnte den Termin nicht verstehen. Bitte genauer formulieren."
            data = json.loads(m.group(0))
            title       = str(data.get("title") or "").strip()
            title       = calendar_titles.from_clause(title) or title
            if calendar_titles.problem(title):
                return "Den Titel habe ich nicht verstanden, deshalb habe ich nichts eingetragen. Sag mir bitte Titel, Tag und Uhrzeit in einem Satz."
            date_str    = str(data.get("date") or "").strip()
            time_str    = str(data.get("time") or "").strip()
            duration_m  = int(data.get("duration_min") or 60)

            # Erkennt der gemeinsame Parser eine eindeutige Uhrzeit (inkl. Tag),
            # gilt sie statt der LLM-Schätzung ("morgen um halb acht")
            when = time_parse_de.parse_when(captured)
            if not when.unsupported and when.at is not None:
                date_str, time_str = when.at.strftime("%Y-%m-%d"), when.at.strftime("%H:%M")
            if not date_str or not time_str:            # 28.12.2026: ohne Angabe stand „Spiel“ heute um 12 Uhr im Kalender
                from app.modules.calendar import speech
                try:
                    day = datetime.fromisoformat(date_str).strftime(" am %d.%m.%Y") if date_str else ""
                except ValueError:
                    day = ""
                return speech._ask(person_name, f"Trag{day} {title} ein", speech.ASK_TIME if day else speech.ASK_DAY, title)

            from datetime import timedelta
            start_dt = datetime.fromisoformat(f"{date_str}T{time_str}:00")
            if start_dt.date() < datetime.now().date():
                return "Dieser Tag ist schon vorbei. Für welches Datum soll ich den Termin eintragen?"
            end_dt   = start_dt + timedelta(minutes=duration_m)
            ok = svc.create_event(entity_id, title, start_dt, end_dt)
            if not ok:
                return "Fehler beim Anlegen des Termins in Home Assistant."
            calendar_change.note(person_name, entity_id, title, start_dt.isoformat())

            # Bestätigung formatieren
            weekday = weekday_de[start_dt.weekday()]
            return f"Termin '{title}' wurde für {weekday}, {start_dt.strftime('%d.%m.%Y')} um {start_dt.strftime('%H:%M')} Uhr eingetragen."
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"Kalendereintrag konnte nicht angelegt werden: {type(exc).__name__}: {exc}")
            return None

    _CAL_TITLE = re.compile(r"\b(?:mit\s+(?:dem\s+)?(?:namen|titel|eintrag|text|betreff)|namens|titel)\s*:?\s+[„\"']?(?P<t>.+?)[“\"']?\s*[.!?]*$",
                            re.IGNORECASE)
    _CAL_FILLER = re.compile(
        r"\b(?:trag(?:e|t)?|eintragen|erstell(?:e|en)?|leg(?:e)?|anlegen|an|notier(?:e|en)?|füg(?:e)?|hinzu|ein|bitte|"
        r"einen|eine|neuen|neue|den|dem|der|die|das|in|im|meinen|meinem|unseren|unserem|kalender|terminkalender|"
        r"kalendereintrag|eintrag|termin|für|am|um|kannst|du|mir|mal|uhr|merk(?:e)?|dir|vor|speicher(?:e)?|mit)\b",
        re.IGNORECASE)

    def _calendar_local_parse(self, captured: str) -> tuple[str, str, str, int] | None:
        """Titel und Zeitpunkt ohne Sprachmodell: „Trag Zahnarzt morgen um halb acht ein“,
        „Kalendereintrag für morgen 14 Uhr mit dem Namen Test 1“. Unklar → None."""
        when = time_parse_de.parse_when(captured)
        if when.unsupported or when.at is None:
            return None
        m = self._CAL_TITLE.search(captured)
        if m:
            title = time_parse_de.strip_time_expressions(m.group("t")).strip(" ,.!?")
        else:
            rest = time_parse_de.strip_time_expressions(captured)
            rest = self._CAL_FILLER.sub(" ", rest)
            title = " ".join(re.findall(r"[\wäöüÄÖÜß\-]+", rest))
        words = title.split()
        if not words or len(words) > 6 or not re.search(r"[a-zäöüß]", title, re.IGNORECASE):
            return None
        title = title[:1].upper() + title[1:]
        from app.modules.calendar import titles
        if titles.problem(title):
            return None
        return title, when.at.strftime("%Y-%m-%d"), when.at.strftime("%H:%M"), 60

    def _calendar_dated(self, svc: Any, entity_id: str, captured: str, dated: tuple, person_name: str | None = None) -> str | None:
        """Ausdrücklich genanntes Datum oder Zeitraum. Ohne Uhrzeit wird es ein ganztägiger Eintrag."""
        from app.services import date_de
        first, last, (a, b) = dated
        rest = f"{captured[:a]} {captured[b:]}"
        m = self._CAL_TITLE.search(rest)
        when = time_parse_de.parse_when(f"übermorgen {rest}")      # sonst zählt „8:30 Uhr“ ab jetzt und wird 20:30
        if when.unsupported or time_parse_de.parse_duration_seconds(rest):
            return None                     # mehrere Zeiten, Dauer: das Modell liest genauer
        title = time_parse_de.strip_time_expressions(m.group("t") if m else rest).strip(" ,.!?")
        if not m:
            title = " ".join(re.findall(r"[\wäöüÄÖÜß\-]+", self._CAL_FILLER.sub(" ", title)))
        if not title or len(title.split()) > 6:
            return None
        title = title[:1].upper() + title[1:]
        from app.modules.calendar import change, titles
        if titles.problem(title):
            return None
        if when.at is not None and first == last:
            return self._calendar_create(svc, entity_id, title, first.isoformat(), when.at.strftime("%H:%M"), 60, person_name)
        if when.at is not None:
            return None
        if not svc.create_all_day(entity_id, title, first, last):
            return "Fehler beim Anlegen des Termins in Home Assistant."
        change.note(person_name, entity_id, title, first.isoformat())
        return f"Termin '{title}' wurde {'ganztägig für ' if first == last else 'vom '}{date_de.spoken(first, last)} eingetragen."

    def _calendar_create(self, svc: Any, entity_id: str, title: str, date_str: str, time_str: str,
                         duration_m: int, person_name: str | None = None) -> str:
        from datetime import datetime, timedelta
        from app.modules.calendar import change
        start_dt = datetime.fromisoformat(f"{date_str}T{time_str}:00")
        if not svc.create_event(entity_id, title, start_dt, start_dt + timedelta(minutes=duration_m)):
            return "Fehler beim Anlegen des Termins in Home Assistant."
        change.note(person_name, entity_id, title, start_dt.isoformat())
        weekday = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][start_dt.weekday()]
        return (f"Termin '{title}' wurde für {weekday}, {start_dt.strftime('%d.%m.%Y')} um "
                f"{start_dt.strftime('%H:%M')} Uhr eingetragen.")

    def _try_scene_command(self, captured: str) -> str | None:
        import re, json
        q = captured.lower()
        if not re.search(r'\bszene\b', q):
            return None
        m = re.search(r'szene[n]?\s+[»„"\']?([^\'"»"]+?)[\'\"«"»]?\s*(?:aktivieren?|starten?|einschalten?|laden?|abspielen?|an)?$', q)
        if not m:
            m = re.search(r'(?:aktiviere?|starte?|spiele?|lade?)\s+(?:die\s+)?szene[n]?\s+[»„"\']?(.+?)[\'\"«"»]?\s*$', q)
        if not m:
            return None
        scene_name = m.group(1).strip().rstrip('.')
        if not scene_name:
            return None
        try:
            from app.database.db import get_connection
            with get_connection() as conn:
                rows = conn.execute("SELECT id, name FROM light_scenes").fetchall()
            best_id, best_name = None, None
            name_lower = scene_name.lower()
            for row in rows:
                if row["name"].lower() == name_lower:
                    best_id, best_name = row["id"], row["name"]
                    break
                if name_lower in row["name"].lower() or row["name"].lower() in name_lower:
                    best_id, best_name = row["id"], row["name"]
            if not best_id:
                return f"Szene '{scene_name}' nicht gefunden."
            from app.modules.lights.service import LightService
            from app.database.db import get_connection
            with get_connection() as conn:
                row = conn.execute("SELECT light_states FROM light_scenes WHERE id = ?", (best_id,)).fetchone()
            if not row:
                return "Szene konnte nicht geladen werden."
            states = json.loads(row["light_states"])
            svc = LightService()
            for light in states:
                eid = light.get("entity_id", "")
                if not eid:
                    continue
                if light.get("state") == "off":
                    svc.control_light({"entity_id": eid, "service": "turn_off"})
                else:
                    cmd: dict = {"entity_id": eid, "service": "turn_on"}
                    if light.get("brightness_pct") is not None:
                        cmd["brightness_pct"] = light["brightness_pct"]
                    if light.get("hs_color"):
                        cmd["hs_color"] = light["hs_color"]
                    elif light.get("color_temp_kelvin"):
                        cmd["color_temp_kelvin"] = light["color_temp_kelvin"]
                    elif light.get("rgb_color"):
                        cmd["rgb_color"] = light["rgb_color"]
                    svc.control_light(cmd)
            return f"Szene '{best_name}' aktiviert."
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"Lichtszene fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    # ── Fahrzeug-Befehle (Laden starten/stoppen, Klima) ─────────────────────
    _CAR_WORDS = r"(?:auto|dacia|spring|wagen|fahrzeug|e-?auto|elektroauto)"
    _VEHICLE_START_PATTERN = re.compile(
        r"\blade?\s+(?:mal\s+|bitte\s+|jetzt\s+)*(?:das|den|die|mein(?:en)?|unser(?:en)?)?\s*" + _CAR_WORDS + r"\b"
        r"|\b(?:kannst|könntest|würdest|magst)\s+du\b.{0,40}\b" + _CAR_WORDS + r"\b.{0,25}\b(?:auf)?laden\b"
        r"|\b(?:starte?|beginne?)\b.{0,30}\b(?:laden|ladevorgang|ladung|aufladen)\b"
        r"|^\W*(?:erika\W+)?(?:das|der|die|den|mein|unser)\s+" + _CAR_WORDS + r"\s+soll\b.*\b(?:geladen\s+werden|(?:auf)?laden)\b"
        r"|\blade?\s+(?:bitte\s+|mal\s+|dann\s+|es\s+|ihn\s+|sie\s+)*(?:bis|auf)\s+(?:zu\s+)?\d{1,3}\s*(?:%|prozent)"
        r"|^\s*(?:bitte\s+)?(?:das\s+|den\s+)?" + _CAR_WORDS + r"\s+(?:bitte\s+|mal\s+|jetzt\s+)*(?:auf)?laden\b",
        re.IGNORECASE,
    )
    _VEHICLE_STOP_PATTERN = re.compile(
        r"\b(?:stopp?e?|beende|unterbrich|brich)\b.{0,30}\b(?:laden|ladevorgang|ladung)\b"
        r"|\b(?:hör|höre)\s+(?:mit\s+dem\s+laden\s+)?auf\b.{0,30}\b(?:laden|zu\s+laden)\b"
        r"|\bhör\w*\b.{0,30}\bauf\s+zu\s+laden\b"
        r"|\bhör\w*\s+auf\s+(?:das\s+)?" + _CAR_WORDS + r"\s+zu\s+laden\b"
        r"|\b(?:laden|ladevorgang)\s+(?:stoppen|beenden|abbrechen|unterbrechen)\b"
        r"|\b" + _CAR_WORDS + r"\b.{0,20}\bnicht\s+(?:mehr\s+)?(?:weiter\s+)?laden\b"
        r"|\blade?\s+(?:bitte\s+)?(?:das|den|die|mein\w*)\s+" + _CAR_WORDS + r"\s+(?:jetzt\s+)?nicht\s+(?:mehr|weiter)\b",
        re.IGNORECASE,
    )
    _VEHICLE_CLIMATE_PATTERN = re.compile(
        r"\b" + _CAR_WORDS + r"\b.{0,40}\b(?:vor(?:heizen|klimatisieren|kühlen|wärmen)|klima(?:anlage)?\s+(?:an|ein|einschalten|anschalten|starten|anmachen))\b"
        r"|\b(?:heiz|heize|kühl|kühle|wärm|wärme)\w*\s+(?:(?:mal|bitte|doch|schon)\s+)*(?:das|den|mein\w*)\s+" + _CAR_WORDS + r"\b.{0,30}\bvor\b"
        r"|\b(?:mach\w*|heiz\w*)\b.{0,25}\b" + _CAR_WORDS + r"\b.{0,20}\bwarm\b|\b" + _CAR_WORDS + r"\b.{0,30}\b(?:warm|kühl)\s*(?:machen|laufen)\b"
        r"|\bklima(?:anlage)?\b.{0,30}\b" + _CAR_WORDS + r"\b.{0,20}\b(?:an|ein|einschalten|anschalten|starten|anmachen)\b"
        r"|\b(?:schalte?|mach|starte?)\b.{0,10}\bklima(?:anlage)?\b.{0,20}\b(?:im|vom|beim)\s+" + _CAR_WORDS + r"\b",
        re.IGNORECASE,
    )
    _VEHICLE_ADVICE_PATTERN = re.compile(
        r"\b(?:soll|sollte|muss|müsste|lohnt|wann|wie\s+lange|wie\s+viel|wieviel|was\s+kostet)\b", re.IGNORECASE)

    _VEHICLE_COND_PATTERN = re.compile(
        r"\b(?:wenn|sobald|falls|bis|ab|bei|um|morgen|später|nachher|heute\s+(?:abend|nacht))\b"
        r"|\bin\s+(?:\d+|einer|eine|einem|zwei|drei)\b", re.IGNORECASE)
    _NUM_WORDS = {"einer": 1, "eine": 1, "einem": 1, "zwei": 2, "drei": 3}

    _CABLE_COND_PATTERN = re.compile(
        r"\b(?:wenn|sobald|falls)\b.*\b(?:kabel|ladekabel|stecker|(?:an|ein)(?:ge)?steck\w*|angeschlossen|anschließe|steckt)\b", re.IGNORECASE)

    @classmethod
    def _charge_not_before(cls, q: str) -> datetime | None:
        """Frühester Beginn in „lade morgen um 2 Uhr bis 80 Prozent“; None = sofort."""
        rest = re.sub(r"\b(?:bis|auf|bei)?\s*(?:zu\s+)?\d{1,3}\s*(?:%|prozent)", " ", q)
        if at := (cls._parse_vehicle_condition(rest, "start") or {}).get("at"):
            return at
        from app.brain.tools import local_tz
        now = datetime.now(local_tz())
        day = 2 if "übermorgen" in rest else 1 if re.search(r"(?<!heute )\bmorgen\b", rest) else 0
        hour = 18 if re.search(r"\babend\b", rest) else 22 if re.search(r"\bnacht\b", rest) else 0
        if not day and not hour:
            return None
        at = (now + timedelta(days=day)).replace(hour=hour, minute=0, second=0, microsecond=0)
        return at if at > now else None

    def _plan_charge(self, v: dict[str, Any], label: str, pct: int | None, at: datetime | None, state: dict[str, Any] | None,
                     unplugged: bool, person_name: str | None) -> str:
        """Vormerken: laden, sobald Kabel und Uhrzeit passen, und bei ``pct`` stoppen."""
        from app.modules.watches import car_charge
        if pct and pct < 100:
            if not str(v.get("stop_charging_button_entity") or "").strip().startswith("button."):
                return f"Beim {label} ist keine Taste zum Stoppen hinterlegt, deshalb kann ich nicht bei {pct} Prozent aufhören."
            if not str(v.get("battery_entity") or "").strip():
                return f"Beim {label} kenne ich den Akkustand nicht, deshalb kann ich nicht bei {pct} Prozent aufhören."
        try:
            until = car_charge.plan(v, label, pct, at, person_name)
        except ValueError as exc:
            return str(exc)
        from app.brain.tools import local_tz
        today, until = datetime.now(local_tz()).date(), until.astimezone(local_tz())
        knows_plug = (state or {}).get("plug") is not None
        when = ""
        if at:
            n = (at.date() - today).days
            when = f"{ {0: 'heute', 1: 'morgen', 2: 'übermorgen'}.get(n, f'am {at:%d.%m.}')}" + (f" ab {at:%H:%M} Uhr" if at.hour or at.minute else "")
        what = f"lade ich den {label}" + (f" bis {pct} Prozent" if pct and pct < 100 else "")
        cable = "sobald das Kabel steckt" if knows_plug else "angesteckt sein muss er dann"
        head = f"Okay, {when} {what}, {cable}." if when else f"Okay, {cable}, {what}." if knows_plug else f"Okay, dann {what}."
        note = " Gerade steckt es nicht." if unplugged else ""
        weekday = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")[until.weekday()]
        return f"{head}{note} Das gilt bis {weekday} und steht unter Aufträge."

    @classmethod
    def _parse_vehicle_condition(cls, q: str, action: str) -> dict[str, Any] | None:
        """Bedingung im Fahrzeugbefehl → {pct, op, until} | {at} | {unknown}; None = sofort."""
        pm = re.search(r"(\d{1,3})\s*(?:%|prozent)", q)
        if pm:
            pct = int(pm.group(1))
            if action == "climate" or not 1 <= pct <= 100:
                return {"unknown": True}
            until = action == "start" and bool(re.search(r"\b(?:bis|auf)\s+(?:\w+\s+){0,3}?\d{1,3}\s*(?:%|prozent)", q))
            if until:
                return {"pct": pct, "op": "ge", "until": True}
            if re.search(r"\bunter\b|weniger|fällt|sinkt|runter", q):
                op = "le"
            elif re.search(r"\büber\b|mehr\s+als|mindestens|erreicht", q):
                op = "ge"
            else:
                op = "ge" if action == "stop" else "le"
            return {"pct": pct, "op": op}
        if not cls._VEHICLE_COND_PATTERN.search(q):
            return None
        if re.search(r"\b(?:wenn|falls|sobald|bei)\b.*(?:\bgrad\b|°|\bregnet\b|\bschneit\b|\bfriert\b|\bfrost\b)", q):
            return {"unknown": True}             # lieber nichts tun, als die Bedingung zu überhören (``skills/001_routines.py``)
        from app.brain.tools import local_tz
        now = datetime.now(local_tz())
        tm = re.search(r"\b(?:um|ab|gegen)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?\b", q)
        if tm and int(tm.group(1)) < 24 and int(tm.group(2) or 0) < 60:
            at = now.replace(hour=int(tm.group(1)), minute=int(tm.group(2) or 0), second=0, microsecond=0)
            if "übermorgen" in q:
                at += timedelta(days=2)
            elif re.search(r"\bmorgen\b", q) and not re.search(r"\bheute\s+morgen\b", q):
                at += timedelta(days=1)
            elif at <= now:
                at += timedelta(days=1)
            return {"at": at}
        rm = re.search(r"\bin\s+(\d+|einer|eine|einem|zwei|drei)\s+(halben\s+)?(minuten?|min|stunden?|std)\b", q)
        if rm:
            n = int(rm.group(1)) if rm.group(1).isdigit() else cls._NUM_WORDS[rm.group(1)]
            minutes = n * (60 if rm.group(3).startswith(("stunde", "std")) else 1)
            if rm.group(2):
                minutes //= 2
            if 1 <= minutes <= 48 * 60:
                return {"at": now + timedelta(minutes=minutes)}
        return {"unknown": True}

    def _vehicle_conditional(self, cond: dict[str, Any], action: str, v: dict[str, Any], label: str,
                             entity: str, state: dict[str, Any] | None, person_name: str | None) -> str:
        """Bedingten Fahrzeugbefehl als Auftrag anlegen — Erika drückt die Taste,
        sobald die Bedingung eintritt (watches-Modul)."""
        from app.modules.watches import service as ws
        names = {"start": "Laden starten", "stop": "Laden stoppen", "climate": "Klima einschalten"}
        hint = ("Ich kann das abhängig vom Akkustand (z. B. „beende das Laden bei 80 Prozent“) "
                "oder zu einer Uhrzeit („heiz das Auto um 7 Uhr vor“).")
        if cond.get("unknown"):
            return f"Mit dieser Bedingung kann ich das noch nicht selbst erledigen, deshalb habe ich nichts gedrückt. {hint}"
        battery = None
        try:
            battery = float(((state or {}).get("battery") or {}).get("state"))
        except (TypeError, ValueError):
            pass
        charging = str(((state or {}).get("charging") or {}).get("state") or "").lower() in (
            "on", "charging", "in_charge", "charge_in_progress", "true", "1")
        try:
            if "at" in cond:
                at = cond["at"]
                ws.create("time", {"at": at.astimezone(timezone.utc).isoformat(),
                                   "action": {"type": "button", "entity_id": entity, "label": names[action]}},
                          f"{label}: {names[action]}", person_name,
                          days=(at - datetime.now(at.tzinfo)).total_seconds() / 86400 + 0.05)
                day = "" if at.date() == datetime.now(at.tzinfo).date() else (
                    " morgen" if at.date() == (datetime.now(at.tzinfo) + timedelta(days=1)).date() else f" am {at:%d.%m.}")
                verb = {"start": "starte ich beim {l} das Laden", "stop": "stoppe ich beim {l} das Laden",
                        "climate": "schalte ich im {l} die Klimaanlage ein"}[action].format(l=label)
                return f"Okay,{day} um {at:%H:%M} Uhr {verb}. Du findest das unter Aufträge."
            pct, op = int(cond["pct"]), cond["op"]
            bat_entity = str(v.get("battery_entity") or "").strip()
            if not bat_entity:
                return f"Beim {label} kenne ich den Akkustand nicht, deshalb kann ich das nicht abhängig davon erledigen."
            now_txt = f" (gerade {round(battery)} Prozent)" if battery is not None else ""
            if cond.get("until"):
                stop = str(v.get("stop_charging_button_entity") or "").strip()
                if not stop.startswith("button."):
                    return f"Beim {label} ist keine Taste zum Stoppen hinterlegt, deshalb kann ich nicht bei {pct} Prozent aufhören."
                if battery is not None and battery >= pct:
                    return f"Der Akku vom {label} steht schon bei {round(battery)} Prozent, ich habe nichts gestartet."
                params = {"entity_id": bat_entity, "name": f"Akku vom {label}", "op": "ge", "value": pct,
                          "value_label": f"{pct} %", "action": {"type": "button", "entity_id": stop, "label": "Laden stoppen"}}
                ws.create("entity", params, f"{label}: Laden stoppen", person_name, days=2)
                if charging:
                    return f"Der {label} lädt schon. Ich stoppe das Laden, sobald der Akku {pct} Prozent erreicht hat{now_txt}."
                ok = self._press_vehicle_button(entity, "start", label)
                if not ok:
                    return (f"Das Laden beim {label} ließ sich nicht starten — Home Assistant hat den Befehl nicht angenommen. "
                            f"Den Stopp bei {pct} Prozent habe ich trotzdem als Auftrag angelegt.")
                return (f"Okay, ich lade den {label} jetzt und stoppe bei {pct} Prozent{now_txt}. "
                        f"Das Auto muss dafür angesteckt sein.")
            met = battery is not None and (battery >= pct if op == "ge" else battery <= pct)
            if met:
                ok = self._press_vehicle_button(entity, action, label)
                done = "gestoppt" if action == "stop" else "gestartet"
                return (f"Der Akku vom {label} steht schon bei {round(battery)} Prozent — ich habe das Laden gleich {done}."
                        if ok else f"Der Akku steht schon bei {round(battery)} Prozent, aber Home Assistant hat den Befehl nicht angenommen.")
            params = {"entity_id": bat_entity, "name": f"Akku vom {label}", "op": op, "value": pct,
                      "value_label": f"{pct} %", "action": {"type": "button", "entity_id": entity, "label": names[action]}}
            ws.create("entity", params, f"{label}: {names[action]}", person_name, days=2)
            what = "beende ich das Laden" if action == "stop" else "starte ich das Laden"
            when = f"der Akku {pct} Prozent erreicht hat" if op == "ge" else f"der Akku auf {pct} Prozent gefallen ist"
            return f"Okay, beim {label} {what}, sobald {when}{now_txt}. Du findest das unter Aufträge."
        except ValueError as exc:
            return str(exc)

    def _press_vehicle_button(self, entity: str, action: str, label: str) -> bool:
        from app.modules.lights.service import LightService
        ok = bool(LightService().press_button(entity).get("ok"))
        self.audit.log_info(source="vehicles",
                            message=f"Sprachbefehl {action} für {label}: {'gesendet' if ok else 'fehlgeschlagen'}",
                            details={"entity_id": entity, "action": action, "ok": ok})
        return ok

    def _try_vehicle_command(self, captured: str, person_name: str | None = None) -> str | None:
        """Laden starten/stoppen und Klima über die in der Fahrzeug-Konfiguration
        hinterlegten HA-Tasten — dieselben, die Display und App schon drücken."""
        q = (captured or "").strip().lower()
        if not q or not re.search(r"lad|klima|heiz|kühl|wärm|warm", q):
            return None
        try:
            from app.services.integration_config_service import IntegrationConfigService
            cfg = IntegrationConfigService().get_config()
        except Exception:
            return None
        vcfg = cfg.get("vehicles") or {}
        items = [v for v in (vcfg.get("items") or []) if isinstance(v, dict) and v.get("enabled", True)]
        if not vcfg.get("enabled", True) or not items:
            return None
        # Eigene Fahrzeugnamen ("die Zoe") wie "Auto" behandeln
        label_words = {w for v in items for w in str(v.get("label") or v.get("id") or "").lower().split() if len(w) >= 3}
        m = q
        for w in label_words:
            m = re.sub(r"\b" + re.escape(w) + r"\b", "auto", m)
        if self._VEHICLE_STOP_PATTERN.search(m):
            action = "stop"
        elif self._VEHICLE_CLIMATE_PATTERN.search(m):
            action = "climate"
        elif self._VEHICLE_START_PATTERN.search(m):
            wish = re.match(r"\W*(?:erika\W+)?(?:das|der|die|den|mein|unser)\s+auto\s+soll\b", m) and "?" not in q
            if re.search(r"\bnicht\b", q) or self._VEHICLE_ADVICE_PATTERN.search(q) and not wish:
                return None  # Frage/Ratschlag ("soll ich das Auto laden?") → Statusantwort
            action = "start"
        else:
            return None
        key = {"start": "start_charging_button_entity", "stop": "stop_charging_button_entity",
               "climate": "climate_button_entity"}[action]
        try:
            named = [v for v in items
                     if any(w and len(w) >= 3 and re.search(r"\b" + re.escape(w) + r"\b", q)
                            for w in str(v.get("label") or v.get("id") or "").lower().split())]
            pool = named or items
            with_button = [v for v in pool if str(v.get(key) or "").strip().startswith("button.")]
            what = {"start": "das Laden starten", "stop": "das Laden stoppen", "climate": "die Klimaanlage einschalten"}[action]
            if not with_button:
                where = f"Beim {pool[0].get('label') or 'Auto'}" if len(pool) == 1 else "Bei deinen Autos"
                verb = {"start": "das Laden nicht starten", "stop": "das Laden nicht stoppen", "climate": "die Klimaanlage nicht einschalten"}[action]
                return f"{where} kann ich {verb}, dafür ist im Admin unter Fahrzeuge keine passende Taste hinterlegt."
            if len(with_button) > 1:
                names = " oder ".join(str(v.get("label") or v.get("id")) for v in with_button)
                return f"Bei welchem Auto soll ich {what}: {names}?"
            v = with_button[0]
            label = str(v.get("label") or v.get("id") or "Auto")
            entity = str(v.get(key)).strip()
            cond = self._parse_vehicle_condition(q, action)
            state = None
            if action != "climate" or cond:
                from app.modules.vehicles.service import VehicleService
                for cur in (VehicleService().list_vehicles(cfg).get("vehicles") or []):
                    if cur.get("id") == v.get("id"):
                        state = cur
                        break
            if action == "stop" and not cond:
                from app.modules.watches import car_charge
                dropped = car_charge.drop(v.get("id"))
            else:
                dropped = False
            from app.modules.vehicles.service import VehicleService, is_unplugged
            unplugged = is_unplugged(((state or {}).get("plug") or {}).get("state"))
            loading = VehicleService._is_charging_state(((state or {}).get("charging") or {}).get("state") or "")
            if dropped and not loading:
                return f"Okay, das vorgemerkte Laden beim {label} ist gelöscht."
            if action == "start":
                cable, plug = bool(self._CABLE_COND_PATTERN.search(q)), (state or {}).get("plug")
                until = int(cond["pct"]) if cond and cond.get("until") else None
                if cable and not plug:
                    return f"Ob beim {label} das Kabel steckt, wird mir nicht gemeldet. Ich kann aber zu einer Uhrzeit laden oder bei einem Akkustand aufhören."
                not_before = self._charge_not_before(q) if cond and (until or plug or cable) else None
                if not_before and (until or plug) and (not cond or cond.get("until") or "at" in cond or cond.get("unknown")):
                    said = self._plan_charge(v, label, until, not_before, state, unplugged, person_name)
                    stop = str(v.get("stop_charging_button_entity") or "").strip()
                    if not loading or not said.startswith("Okay"):
                        return said
                    if re.search(r"\berst\b", q) and stop.startswith("button."):      # „erst heute Nacht“, er lud einfach weiter
                        return said + (" Das laufende Laden habe ich dafür gestoppt." if self._press_vehicle_button(stop, "stop", label)
                                       else " Gerade lädt er noch, das Stoppen hat nicht geklappt.")
                    return said + " Gerade lädt er noch. Soll er damit aufhören, sag: Lade das Auto nicht weiter."
                if unplugged and not loading and (cable or until):
                    try:
                        level = float(((state or {}).get("battery") or {}).get("state"))
                    except (TypeError, ValueError):
                        level = None
                    if until and level is not None and level >= until and not cable:
                        return f"Der Akku vom {label} steht schon bei {round(level)} Prozent, ich habe nichts gestartet."
                    return self._plan_charge(v, label, until, None, state, unplugged, person_name)
                if cable and not until:
                    cond = None                       # Kabel steckt schon: jetzt laden
            if action == "stop" and not cond and unplugged and not loading:
                return f"Der {label} lädt gerade gar nicht, er ist nicht angesteckt."
            if cond:
                return self._vehicle_conditional(cond, action, v, label, entity, state, person_name)

            if action == "start":
                if state:
                    charge_state = str((state.get("charging") or {}).get("state") or "").lower()
                    if charge_state in ("on", "charging", "in_charge", "charge_in_progress", "true", "1"):
                        return f"Der {label} lädt schon."
                    try:
                        battery = float((state.get("battery") or {}).get("state"))
                    except (TypeError, ValueError):
                        battery = None
                    if battery is not None and battery >= 100:
                        return f"Der {label} ist schon voll geladen."
                    if unplugged:
                        return (f"Der {label} ist laut Home Assistant nicht angesteckt, deshalb starte ich nichts. "
                                "Soll ich warten, sag „Lade das Auto, sobald das Kabel steckt“.")

            ok = self._press_vehicle_button(entity, action, label)
            if not ok:
                return (f"Das hat nicht geklappt — Home Assistant hat den Befehl für den {label} nicht angenommen. "
                        f"Versuch es gleich noch einmal.")
            if action == "start":
                return (f"Okay, ich habe beim {label} das Laden gestartet. Das Auto muss dafür angesteckt sein; "
                        f"bis es sich zurückmeldet, kann es ein paar Minuten dauern.")
            if action == "stop":
                return f"Okay, ich habe beim {label} das Laden gestoppt."
            return f"Okay, die Klimaanlage im {label} läuft an."
        except Exception as exc:
            self.audit.log_warn(source="vehicles", message=f"Fahrzeugbefehl fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    _VEHICLE_QUERY_PATTERN = re.compile(
        r"\b(?:"
        # Zustandsfragen mit Fahrzeugnamen
        r"wie\s+(?:ist|viel|voll|leer|weit|hoch|lang|sieht|steht)\b.{0,50}\b(?:akku|ladestand|tank|tankstand|reichweite|laden|ladung|batterie|auto|fahrzeug|dacia|spring|wagen|elektro)"
        r"|(?:akku|ladestand|tank|tankstand|reichweite|ladung|batterie)\b.{0,40}\b(?:auto|fahrzeug|dacia|spring|wagen|vom|des|mein)"
        # "strom" bewusst NICHT hier — kollidiert mit PV-Fragen ("wieviel Strom hat
        # meine PV heute produziert?"), die eigenständig von _try_pv_query behandelt werden.
        r"|\b(?:wie\s+viel|wieviel)\s+(?:akku|reichweite|prozent|kilometer|km)\b"
        r"|\bwie\s*viele\s+(?:kilometer|km)\b.{0,40}\bnoch\b.{0,30}\b(?:fahren|weit|schaff\w*|komm\w*)\b"
        # Ladefragen in verschiedenen Wortstellungen
        r"|wird\b.{0,40}\b(?:auto|fahrzeug|dacia|spring|wagen|es)\b.{0,20}\b(?:geladen|aufgeladen|laden)"
        r"|(?:auto|fahrzeug|dacia|spring|wagen)\b.{0,30}\b(?:gerade\s+)?(?:am\s+laden|geladen|lädt|aufgeladen)"
        r"|(?:lädt|laden|geladen)\b.{0,30}\b(?:auto|fahrzeug|dacia|spring|wagen|es|gerade)"
        r"|\b(?:ist|wird)\b.{0,20}\b(?:dacia|spring|auto|fahrzeug|wagen)\b.{0,20}\b(?:geladen|laden|am\s+laden|am\s+strom|angesteckt|verbunden)"
        r"|\bam\s+laden\b"
        r"|\b(?:lädt|geladen|ladevorgang|ladestand)\b"
        # Reichweite / Allgemein
        r"|(?:alle?\s+)?(?:autos?|fahrzeuge)\b"
        r"|(?:wie\s+weit|weit)\s+komm(?:e|st)?\s+(?:ich|du|man)\s+noch\b"
        r"|(?:reicht|langt)\s+(?:der\s+akku|die\s+ladung|der\s+tank)\b"
        r")",
        re.IGNORECASE,
    )

    # Kilometerstand („wie viel Kilometer ist der Dacia gefahren“) — nicht die Reichweite
    # („wie viele Kilometer kann ich noch fahren“)
    _ODOMETER_PATTERN = re.compile(
        r"\b(?:kilometer|km|tacho)[\s-]?stand\b|\blaufleistung\b"
        r"|\bwie\s*viele?\s+(?:kilometer|km)\b(?!.*\bnoch\b).{0,50}\b(?:gefahren|gelaufen|runter|drauf|tacho)\b",
        re.IGNORECASE)
    _ODOMETER_PERIOD = re.compile(
        r"\b(?:heute|gestern|vorgestern|woche|monat|jahr|wochenende|letzte\w*|seit)\b", re.IGNORECASE)

    def _odometer_reply(self, v: dict, captured: str) -> str:
        label = v.get("label") or v.get("id") or "Das Fahrzeug"
        odo = v.get("odometer") or {}
        try:
            float(odo.get("state"))
        except (TypeError, ValueError):
            return f"Den Kilometerstand vom {label} kenne ich gerade nicht."
        reply = f"Der {label} hat {self._km(odo.get('state'))} auf dem Tacho."
        if self._ODOMETER_PERIOD.search(captured):
            reply += " Wie viel davon auf den gefragten Zeitraum fällt, weiß ich nicht."
        return reply

    _VEHICLE_ASKED = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:und\s+)?(?:wie|was|wo|wann|ist|sind|wird|hat|haben|lädt|reicht|kann|zeig\w*|sag\w*|status|alle)\b"
                                r"|akku|ladestand|reichweite|batterie|geladen|\blädt\b|am\s+laden|tankstand|status", re.IGNORECASE)
    _VEHICLE_TROUBLE = re.compile(r"\b(?:kaputt\w*|unfall\w*|beule\w*|kratzer|schaden|beschädigt|werkstatt|tüv|verkauf\w*|gekauft|kaufen|gestohlen|geklaut|gewaschen|waschen|abgeschleppt|panne|diesel|benzin|sprit\w*|abgeschlossen|verriegelt|kostet\w*|gekostet|kosten)\b"
                                  # „Wo steht das Auto?“ bekam den Akkustand; der Standort steht in den nachgeschlagenen Daten
                                  r"|\bwo\s+(?:steht|ist|parkt|hab\w*)\b", re.IGNORECASE)

    @staticmethod
    def _range_at(v: dict[str, Any], text: str) -> str | None:
        """„Wie weit komme ich mit 80 Prozent?“ → aus dem jetzigen Stand hochgerechnet."""
        m = re.search(r"\b(?:bei|mit)\s+(\d{1,3})\s*(?:%|prozent)", text, re.IGNORECASE)
        if not m or not re.search(r"reichweite|\bweit\b|kilometer|\bkm\b", text, re.IGNORECASE):
            return None
        try:
            now, km = float((v.get("battery") or {}).get("state")), float((v.get("range") or {}).get("state"))
        except (TypeError, ValueError):
            return None
        want = int(m.group(1))
        if now < 10 or not 0 < want <= 100:
            return None
        return f"Bei {want} Prozent wären es ungefähr {round(km / now * want)} Kilometer. Gerade sind es {round(now)} Prozent und {round(km)} Kilometer."

    def _try_vehicle_query(self, captured: str) -> str | None:
        from app.services import equipment
        if re.search(r"\bbescheid\b|\bmeld\w*\s+dich\b|\bbenachrichtig\w*|\berinner\w*", captured, re.IGNORECASE) and re.search(r"\b(?:wenn|sobald|falls)\b", captured, re.IGNORECASE):
            return None               # „Sag Bescheid, wenn das Auto 80 Prozent hat“ ist ein Auftrag (107_tell_me_when), keine Frage
        labels = equipment.car_names(equipment.config())
        said = captured
        for label in labels:                     # „Wie voll ist der Golf?“: eigene Namen zählen wie „Auto“
            if len(label) >= 2 and not re.search(r"\b(?:auto|dacia|spring)\b", said, re.IGNORECASE):
                said = re.sub(rf"\b{re.escape(label)}\b", f"Auto {label}", said, flags=re.IGNORECASE)
        reply = self._vehicle_query(said)
        if reply and reply.startswith("Ich habe keine") and not labels:
            return "Ein Auto ist bei mir nicht eingerichtet, dazu habe ich keine Daten."
        return equipment.car_grammar(reply, labels) if reply else reply

    def _vehicle_query(self, captured: str) -> str | None:
        wants_odometer = bool(self._ODOMETER_PATTERN.search(captured)) and (
            "stand" in captured.lower() or "laufleistung" in captured.lower()
            or bool(self._VEHICLE_CONTEXT_PATTERN.search(captured)))
        if re.search(r"\b(?:\w*roboter|staubsauger|sauger|mäher|handy|telefon|tablet|laptop|fahrrad|e-?bike|roller)\b", captured, re.IGNORECASE):
            return None               # „Ist der Akku vom Saugroboter voll?“ bekam den Stand vom Auto
        if not wants_odometer and not self._VEHICLE_QUERY_PATTERN.search(captured) or self._HOUSE_BATTERY.search(captured):
            return None
        if re.search(r"\bstrom\w*\b.*\b(?:vom\s+dach|solar\w*|sonne)\b", captured, re.IGNORECASE) and not self._VEHICLE_CONTEXT_PATTERN.search(captured):
            return None               # „Wie viel Prozent Strom kam letzte Woche vom Dach?“
        if re.search(r"\b(?:dein\w*|hast\s+du)\b", captured, re.IGNORECASE) \
                and not self._VEHICLE_CONTEXT_PATTERN.search(captured):
            return None   # „Wie ist dein Akkustand?“ meint Erika, nicht das Auto
        # „Er hat mein Auto kaputt gefahren“ erzählt etwas, fragt aber nicht nach dem Akku
        if not wants_odometer and not self._VEHICLE_ASKED.search(captured) or self._VEHICLE_TROUBLE.search(captured):
            return None
        try:
            from app.modules.vehicles.service import VehicleService
            from app.services.integration_config_service import IntegrationConfigService
            cfg = IntegrationConfigService().get_config()
            from app.modules.vehicles.router import current_vehicles
            data = current_vehicles(cfg)          # Cloud weg: letzter Stand mit Uhrzeit statt „keine Daten“
            vehicles = data.get("vehicles") or []
            if not vehicles:
                return "Ich habe keine Fahrzeuge konfiguriert."

            q = captured.lower()

            # Gezieltes Fahrzeug suchen (nach Label/Name)
            target = None
            for v in vehicles:
                label = (v.get("label") or v.get("id") or "").lower()
                if any(word in q for word in label.split()):
                    target = v
                    break

            if wants_odometer:
                chosen = [target] if target else vehicles
                self._set_vehicle_card(chosen)
                return " ".join(self._odometer_reply(v, captured) for v in chosen)

            # Alle Fahrzeuge wenn explizit gefragt oder nur eines vorhanden
            if target is None and ("alle" in q or "fahrzeuge" in q or len(vehicles) == 1):
                self._set_vehicle_card(vehicles)
                if len(vehicles) == 1 and (at := self._range_at(vehicles[0], captured)):
                    return at
                return self._format_vehicles_reply(vehicles)

            if target is None:
                target = vehicles[0]

            self._set_vehicle_card([target])
            return self._range_at(target, captured) or self._format_vehicle_reply(target)
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"Fahrzeugabfrage fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    _PV_QUERY_PATTERN = re.compile(
        r"\b(?:"
        r"pv[\s-]?anlage|photovoltaik|solaranlage"
        r"|\bpv\b"
        r"|(?:wie\s*viel|wieviel)\b.{0,30}\b(?:strom|energie|leistung)\b.{0,30}\b(?:pv|photovoltaik|solar|produziert|erzeugt|eingespeist)"
        r"|(?:wie\s*viel|wieviel)\s+sonne\b.{0,30}\b(?:geerntet|eingefangen|gesammelt|produziert)"
        r"|(?:strom|energie|leistung)\b.{0,20}\b(?:produziert|erzeugt)\b.{0,20}\b(?:pv|photovoltaik|solar)"
        r"|(?:pv|solar)[- ]?(?:ertrag|leistung|produktion|erzeugung)"
        r")",
        re.IGNORECASE,
    )

    _HOUSE_BATTERY = re.compile(r"\bhaus(?:akku|batterie|speicher)\w*|\b(?:akku|batterie|speicher)\s+(?:vom|des|im)\s+haus\w*|\b(?:strom|batterie|solar|pv-?)speicher\w*", re.IGNORECASE)
    _CONSUMPTION_PATTERN = re.compile(
        r"\b(?:verbraucht|verbrauch|(?:strom|energie|haus|tages|gesamt)verbrauch)\b", re.IGNORECASE)
    _TODAY_PATTERN = re.compile(
        r"\b(?:heute|gestern|bisher|tagesverbrauch|seit\s+(?:heute\s+)?(?:früh|morgen|mitternacht))\b", re.IGNORECASE)
    _NOT_TODAY_PATTERN = re.compile(
        r"\b(?:vorgestern|woche|monat|jahr|gerade|aktuell|jetzt|momentan)\b", re.IGNORECASE)

    def _try_consumption_today(self, captured: str) -> str | None:
        """„Wie viel Strom haben wir heute verbraucht?" → kWh seit Mitternacht."""
        if not (self._CONSUMPTION_PATTERN.search(captured) and self._TODAY_PATTERN.search(captured)) \
                or self._NOT_TODAY_PATTERN.search(captured) \
                or not re.search(r"strom|energie|kwh|kilowatt|\bhaus|\b(?:wir|ich|ihr)\b|tagesverbrauch",
                                 captured, re.IGNORECASE):
            return None
        try:
            from app.modules.pv.today import consumption_reply, energy_for_day, today_energy
            from app.services.integration_config_service import IntegrationConfigService
            cfg = IntegrationConfigService().get_config()
            if re.search(r"\bgestern\b", captured, re.IGNORECASE):
                from app.services.situation_service import now_local
                energy = energy_for_day(cfg, now_local().date() - timedelta(days=1))
                if energy and float(energy.get("house_kwh") or 0) < 0.05:
                    return "Für gestern habe ich keine Stromdaten aufgezeichnet."
                return consumption_reply(energy, "Gestern") if energy else None
            energy = today_energy(cfg)
            return consumption_reply(energy) if energy else None
        except Exception as exc:  # noqa: BLE001
            self.audit.log_warn(source="ha", message=f"Tagesverbrauch fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    def _try_pv_query(self, captured: str) -> str | None:
        consumption = self._try_consumption_today(captured)
        if consumption:
            return consumption
        house_battery = bool(self._HOUSE_BATTERY.search(captured))
        if re.search(r"\blohnt\b.*\beine\b|\bkaufen\b|\banschaffen\b|\bkostet\s+eine\b|\bgespart\b", captured, re.IGNORECASE):
            return None
        if not house_battery and (not self._PV_QUERY_PATTERN.search(captured)
                                  or re.search(r"\b(?:woche|monat|jahr|gestern|vorgestern)\b", captured, re.IGNORECASE)):
            return None                # Zeiträume rechnet die Strombilanz
        try:
            from app.services.pv_service import PvService
            from app.services.integration_config_service import IntegrationConfigService
            cfg = IntegrationConfigService().get_config()
            pv_cfg = cfg.get("pv", {})
            if not pv_cfg.get("enabled"):
                return None
            sensors = pv_cfg.get("sensors", {})
            if not sensors.get("daily") and not sensors.get("power"):
                return None
            state = PvService().get_state(sensors)
            if house_battery:
                level = (state.get("battery") or {}).get("value")
                return (f"Der Hausakku steht bei {self._pct(level)}." if level not in (None, "unavailable", "unknown")
                        else "Zu einem Hausakku habe ich keine Daten.")
            daily = state.get("daily") or {}
            power = state.get("power") or {}
            daily_val = daily.get("value")
            power_val = power.get("value")
            parts: list[str] = []
            if daily_val not in (None, "unavailable", "unknown"):
                parts.append(f"Heute hat deine PV-Anlage bisher {daily_val} {daily.get('unit') or 'kWh'} produziert.")
            if power_val not in (None, "unavailable", "unknown"):
                if power.get("stale"):
                    hhmm = str(power.get("as_of") or "")[11:16]
                    parts.append(f"Der Wechselrichter ist gerade nicht erreichbar; zuletzt{(' um ' + hhmm + ' Uhr') if hhmm else ''} "
                                 f"waren es {power_val} {power.get('unit') or 'W'}.")
                else:
                    parts.append(f"Aktuell erzeugt sie {power_val} {power.get('unit') or 'W'}.")
            if not parts:
                return "Ich habe gerade keine aktuellen PV-Daten verfügbar."
            return re.sub(r"(\d)\.(\d)", r"\1,\2", " ".join(parts))
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"PV-Abfrage fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    @staticmethod
    def _fmt_minutes(mins: int) -> str:
        if mins <= 0:
            return "vollständig geladen"
        if mins < 60:
            return f"noch etwa {mins} Minuten"
        h = mins // 60
        m = mins % 60
        if m == 0:
            return f"noch etwa {h} {'Stunde' if h == 1 else 'Stunden'}"
        return f"noch etwa {h} {'Stunde' if h == 1 else 'Stunden'} und {m} Minuten"

    @staticmethod
    def _pct(state: Any) -> str:
        try:
            return f"{round(float(state))} Prozent"
        except (TypeError, ValueError):
            return str(state)

    @staticmethod
    def _km(state: Any, unit: str = "km") -> str:
        try:
            val = round(float(state))
            return f"{val} Kilometer"
        except (TypeError, ValueError):
            return f"{state} {unit}"

    def _set_vehicle_card(self, vehicles: list) -> None:
        try:
            from app.search.providers.cards import vehicle_card
            self._set_reply_card(vehicle_card(vehicles))
        except Exception:  # noqa: BLE001 — Karte ist Beiwerk
            pass

    def _format_vehicle_reply(self, v: dict) -> str:
        label = v.get("label") or v.get("id") or "Fahrzeug"
        parts: list[str] = []

        # ── E-Auto ────────────────────────────────────────────
        battery = v.get("battery")
        if battery:
            pct = self._pct(battery.get("state"))
            parts.append(f"Der {label} hat gerade {pct} Akku.")

            rng = v.get("range")
            if rng:
                km = self._km(rng.get("state"), rng.get("unit", "km"))
                parts.append(f"Damit kommst du noch etwa {km} weit.")

            plug = v.get("plug")
            charging = v.get("charging")
            rct = v.get("remaining_charge_time")

            _CHARGING_STATES = {
                "on", "charging", "in_charge", "charge_in_progress",
                "plugged_in", "connected", "true", "1",
                "laden", "lädt", "active", "start",
            }
            # Explizit kein Laden — überschreibt rct-Fallback
            _NOT_CHARGING_STATES = {
                "not_charging", "not charging", "charge_error", "charge error",
                "stopped", "stop", "error", "off", "false", "0",
                "nicht am laden", "nicht_am_laden", "no_charging",
            }
            _PLUGGED_STATES = _CHARGING_STATES | {"plugged", "plugged_waiting_for_charge", "plug_in", "angeschlossen"}

            charge_state = (charging.get("state") or "").lower() if charging else ""
            plug_state   = (plug.get("state")    or "").lower() if plug    else ""

            rct_mins = 0
            try:
                rct_mins = int(float((rct or {}).get("state", 0) or 0))
            except (TypeError, ValueError):
                pass

            # rct > 0 nur als Fallback wenn der Ladestatus nicht explizit "kein Laden" meldet
            explicitly_not_charging = charge_state in _NOT_CHARGING_STATES
            is_charging = (
                charge_state in _CHARGING_STATES
                or plug_state in _CHARGING_STATES
                or (rct_mins > 0 and not explicitly_not_charging)
            )

            if is_charging:
                if rct_mins > 0:
                    parts.append(f"Das Auto lädt gerade — {self._fmt_minutes(rct_mins)}.")
                else:
                    parts.append("Das Auto lädt gerade.")
            elif plug_state in _PLUGGED_STATES:
                parts.append("Das Auto ist angesteckt, aber nicht am Laden.")
            elif plug_state in ("off", "unplugged", "disconnected", "not_connected", "false", "0"):
                parts.append("Das Auto ist aktuell nicht angesteckt.")
            else:
                # Kein (oder kein gemeldeter) Stecker-Sensor — z.B. Dacia Spring
                # über die Renault-Cloud: ob er steckt, wissen wir nicht.
                parts.append("Das Auto lädt gerade nicht.")

        # ── Verbrenner ────────────────────────────────────────
        fuel = v.get("fuel_level")
        if fuel:
            pct = self._pct(fuel.get("state"))
            parts.append(f"Der Tank vom {label} ist zu {pct} gefüllt.")
            rng = v.get("range")
            if rng and not battery:              # beim Plug-in-Hybrid steht sie schon beim Akku
                km = self._km(rng.get("state"), rng.get("unit", "km"))
                parts.append(f"Damit kommst du noch etwa {km} weit.")

        from importlib import import_module
        return " ".join(parts) + import_module("app.skills.068_car_range").stale_note(v) if parts else f"Ich habe keine aktuellen Daten für {label}."

    def _format_vehicles_reply(self, vehicles: list) -> str:
        if len(vehicles) == 1:
            return self._format_vehicle_reply(vehicles[0])
        count = len(vehicles)
        intro = f"Du hast {count} Fahrzeuge. "
        return intro + " ".join(self._format_vehicle_reply(v) for v in vehicles)

    def _try_summary_command(self, captured: str, person_name: str | None) -> str | None:
        if not person_name:
            return None
        try:
            from app.services.summary_service import get_config, build_summary
            person = self.profile.get_person(person_name)
            if not person:
                return None
            cfg = get_config(person["id"])
            phrases = [p.strip().lower() for p in (cfg.get("trigger_phrases") or []) if p.strip()]
            q = captured.strip().lower().rstrip('.,!?')
            if not any(q == phrase or q.startswith(phrase) for phrase in phrases):
                return None
            return build_summary(person["id"], person_name)
        except Exception as exc:
            self.audit.log_warn(source="ha", message=f"Tageszusammenfassung fehlgeschlagen: {type(exc).__name__}: {exc}")
            return None

    _CONVERSATION_SUMMARY_PATTERN = re.compile(
        r"\b(?:was\s+haben\s+wir\s+(?:heute|bisher|gerade)\s+(?:so\s+)?(?:besprochen|geredet|gemacht|diskutiert)"
        r"|fass(?:e|t)?\s+(?:unser(?:e|n)?|das)\s+(?:gespräch|unterhaltung|session)\s+zusammen"
        r"|worüber\s+haben\s+wir\s+(?:heute|gerade)\s+(?:gesprochen|geredet)"
        r"|was\s+war\s+(?:das\s+)?thema\s+(?:heute|unserer\s+unterhaltung)"
        r"|zusammenfassung\s+(?:unserer|des)\s+(?:heutig(?:en)?\s+)?(?:gespräch|unterhaltung))\b",
        re.IGNORECASE,
    )

    _NOTE_SAVE_PATTERN = re.compile(
        r"\b(?:merk(?:e|)\s+dir|notier(?:e|)|speicher(?:e|)\s+(?:die\s+)?notiz|leg(?:e|)\s+(?:eine?\s+)?notiz\s+an"
        r"|erinner(?:e|)\s+dich\s+an|denk\s+daran\s+dass?|behalte?\s+(?:im\s+kopf|in\s+erinnerung))\b"
        r"\s*[:\-–,]?\s*(.+)",
        re.IGNORECASE,
    )
    _NOTE_QUERY_PATTERN = re.compile(
        r"\b(?:was\s+(?:hast\s+du\s+dir\s+gemerkt|ist|sind|weißt\s+du)\s+(?:über|zu|bei|vom?|der|die|das)\s+(.+?)"
        r"|was\s+(?:ist|war|sind)\s+(?:der|die|das|mein(?:e)?)?\s*(.+?)\s*\?"
        r"|wie\s+(?:war|ist|lautet)\s+(?:mein(?:e)?|der|die|das|unser(?:e)?)?\s*(.+?)\s*\?"
        r"|ist\s+mein(?:e)?\s+(.+?)[\.\?!]*\s*$"
        r"|(.+?)\s+in\s+(?:meinen?\s+)?(?:notizen|aufzeichnungen)\b"
        r"|zeig(?:e?)\s+mir\s+(?:die\s+)?notiz(?:en)?\s+(?:zu|über|von)\s+(.+)"
        r"|(?:meine?\s+)?notiz(?:en)?\s+(?:zu|über|von)\s+(.+)"
        r"|hast\s+du\s+(?:eine?\s+)?notiz\s+(?:zu|über|von)\s+(.+))\b",
        re.IGNORECASE,
    )
    _NOTE_LIST_PATTERN = re.compile(
        r"\b(?:zeig(?:e?)\s+(?:mir\s+)?(?:alle\s+)?(?:meine\s+)?notizen"
        r"|was\s+hast\s+du\s+(?:dir\s+)?(?:alles\s+)?(?:gemerkt|notiert|gespeichert)"
        r"|welche\s+notizen\s+(?:hast\s+du|gibt\s+es)"
        r"|\bnotizen\b"
        r"|steht\s+.{0,30}in\s+(?:meinen?\s+)?(?:notizen|aufzeichnungen))\b",
        re.IGNORECASE,
    )
    _NOTE_DELETE_PATTERN = re.compile(
        r"\b(?:lösch(?:e?)|entfern(?:e?)|vergiss)\s+(?:die\s+)?notiz\s+(?:zu|über|von|mit\s+dem\s+titel)?\s*(.+)",
        re.IGNORECASE,
    )

    def _try_conversation_summary(self, captured: str, person_name: str | None) -> str | None:
        if not self._CONVERSATION_SUMMARY_PATTERN.search(captured):
            return None
        try:
            # "heute" = ab lokaler Mitternacht (created_at ist UTC)
            today_start = (
                datetime.now(timezone.utc).astimezone()
                .replace(hour=0, minute=0, second=0, microsecond=0)
                .astimezone(timezone.utc).isoformat()
            )
            with get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT message FROM conversation_messages
                    WHERE role = 'user' AND created_at >= ?
                      AND (? IS NULL OR lower(coalesce(person_name,'')) = lower(?))
                    ORDER BY id ASC
                    """,
                    (today_start, person_name, person_name),
                ).fetchall()
            if not rows:
                return "Wir haben heute noch nicht miteinander gesprochen."
            all_topics: list[str] = []
            seen: set[str] = set()
            for row in rows:
                for topic in self.conversation.extract_topics(row["message"]):
                    if topic not in seen:
                        seen.add(topic)
                        all_topics.append(topic)
            count = len(rows)
            if not all_topics:
                return f"Heute haben wir {count} Mal miteinander gesprochen, aber ich konnte keine klaren Themen erkennen."
            topic_labels = [t.capitalize() for t in all_topics[:6]]
            if len(topic_labels) > 1:
                topic_str = ", ".join(topic_labels[:-1]) + " und " + topic_labels[-1]
            else:
                topic_str = topic_labels[0]
            return f"Heute haben wir {count} Mal miteinander gesprochen. Themen waren unter anderem: {topic_str}."
        except Exception:
            return None

    def _save_evening_recap_response(self, captured: str, person_name: str | None) -> None:
        """Erkennt Antwort auf Abend-Recap-Frage und speichert sie als Tagesfazit-Notiz."""
        try:
            with get_connection() as conn:
                row = conn.execute(
                    "SELECT message FROM conversation_messages WHERE role='assistant' ORDER BY id DESC LIMIT 1"
                ).fetchone()
            if not row:
                return
            if "wie war dein tag heute" not in (row["message"] or "").lower():
                return
            from app.services.note_service import NoteService
            from datetime import date
            person_id = None
            if person_name:
                p = self.profile.get_person(person_name)
                if p:
                    person_id = p["id"]
            today_str = date.today().strftime("%d.%m.%Y")
            NoteService().create(
                title=f"Tagesfazit {today_str}",
                content=captured,
                person_id=person_id,
            )
        except Exception:
            pass

    def _try_note_command(self, captured: str, person_name: str | None) -> str | None:
        from app.services.note_service import NoteService
        svc = NoteService()

        person_id: int | None = None
        if person_name:
            p = self.profile.get_person(person_name)
            if p:
                person_id = p["id"]

        # Notiz speichern
        m = self._NOTE_SAVE_PATTERN.search(captured)
        if m:
            # Einkaufsliste gehört zum Einkaufs-Skill, nicht in die Notizen
            if re.search(r"einkaufs(?:liste|zettel)", captured, re.IGNORECASE):
                return None
            raw = re.sub(r"^[\s,:;\-–]*(?:(?:bitte|mal|doch|mir|dir)\b[\s,]*)*(?:dass\s+)?", "", m.group(1), flags=re.IGNORECASE)
            raw = raw.strip().rstrip(".,!?")
            if re.fullmatch(r"(?:(?:das|dies|es|bitte|mal|doch|auch|noch|jetzt|gut|einfach|für\s+mich|alles)\s*)+",
                            raw, re.IGNORECASE):
                return None
            # Titel: erstes Wort / Phrase bis zum Doppelpunkt oder erstem Satzzeichen
            # Inhalt: der Rest (oder alles wenn kein klarer Split)
            if ":" in raw:
                parts = raw.split(":", 1)
                title, content = parts[0].strip(), parts[1].strip()
            elif " ist " in raw.lower():
                idx = raw.lower().index(" ist ")
                title, content = raw[:idx].strip(), raw[idx + 5:].strip()
            else:
                title = raw[:40].rsplit(" ", 1)[0] if len(raw) > 40 else raw
                content = raw
            if title and content:
                svc.create(title=title, content=content, person_id=person_id)
                if content == title and (re.match(r"(?:ich|wir|er|sie|es)\s", content, re.IGNORECASE) or re.search(r"\bdass\b", captured, re.IGNORECASE)):
                    from importlib import import_module
                    said = import_module("app.skills.017_tell_person").main_clause(content)      # „ich keine Oliven mag“
                    return f"Notiert: {said}" if not said.startswith("Es geht") else f"Notiert: {content}"
                return f"Notiert: {content}" if content.startswith(title) else f"Notiert: {title} — {content}"
            return None

        # Notiz löschen
        m = self._NOTE_DELETE_PATTERN.search(captured)
        if m:
            query = m.group(1).strip()
            hits = svc.search(query, person_id=person_id)
            if not hits:
                return f"Ich habe keine Notiz zu '{query}' gefunden."
            svc.delete(hits[0]["id"])
            return f"Notiz '{hits[0]['title']}' gelöscht."

        # Notiz abfragen — VOR der Listenprüfung, damit "X in meinen Notizen"
        # gezielt sucht statt die gesamte Liste auszugeben
        m = self._NOTE_QUERY_PATTERN.search(captured)
        if m:
            query = next((g for g in m.groups() if g), None)
            if query:
                hits = svc.search(query.strip(), person_id=person_id)
                # nur echte Treffer: ein bedeutsames Wort der Frage muss in der Notiz stehen
                # („Was weißt du über den Lauf zwischen den Meeren?“ traf sonst eine x-beliebige Notiz)
                words = [w for w in re.findall(r"[a-zäöüß0-9]{4,}", query.lower())
                         if w not in ("dass", "dann", "wenn", "eine", "einen", "meine", "meinen", "zwischen", "über")]
                hits = [h for h in hits or [] if any(
                    re.search(rf"\b{re.escape(w)}", f"{h.get('title') or ''} {h.get('content') or ''}".lower())
                    for w in words)]
                if hits:
                    n = hits[0]
                    self._set_notes_display_intent()
                    return f"{n['title']}: {n['content']}"

        # Alle Notizen auflisten
        if self._NOTE_LIST_PATTERN.search(captured):
            notes = svc.list_notes(person_id=person_id)
            if not notes:
                return "Ich habe noch keine Notizen gespeichert."
            lines = [f"• {n['content']}" if str(n["content"]).startswith(str(n["title"])) else f"• {n['title']}: {n['content']}" for n in notes[:8]]
            return "Meine Notizen: " + ". ".join(x.rstrip(" .") for x in lines) + "."

        return None

    _REMINDER_PATTERN = re.compile(
        r"\b(?:erinner[e]?\s+(?:mich|uns)|setz[e]?\s+(?:eine?\s+)?erinnerung|stell[e]?\s+(?:eine?\s+)?erinnerung|leg[e]?\s+(?:eine?\s+)?erinnerung)\b"
        r"|\b(?:ich\s+soll\b.{0,30}nicht\s+vergessen\b)"
        r"|\b(?:vergiss?\s+nicht\b.{0,30}\bin\s+\d)",
        re.IGNORECASE,
    )
    _REMINDER_LIST_PATTERN = re.compile(
        r"\b(?:welche|was\s+für|zeig[e]?\s+(?:mir\s+)?(?:alle\s+)?|alle\s+)erinnerungen?\b"
        r"|\berinnerungen?\s+(?:anzeigen|auflisten|zeigen|habe\s+ich)\b"
        r"|\bhabe\s+ich\s+(?:noch\s+)?erinnerungen?\b",
        re.IGNORECASE,
    )
    _REMINDER_CANCEL_PATTERN = re.compile(
        r"\b(?:lösch[e]?|abbr[eü]ch?|beend[e]?|cancel|stopp?)\s+(?:die\s+|alle\s+|meine\s+|alle\s+meine\s+)?erinnerung(?:en)?\b"
        r"|\berinnerung(?:en)?\s+(?:lösch[e]?|abbr[eü]ch?|aus|weg|löschen)\b",
        re.IGNORECASE,
    )
    def _try_reminder_command(self, captured: str, person_name: str | None) -> str | None:
        from app.database.db import get_connection
        # Erinnerungen löschen — VOR dem Auflisten ("Lösche alle Erinnerungen")
        if self._REMINDER_CANCEL_PATTERN.search(captured):
            return self._cancel_reminders(captured, person_name)
        # Erinnerungen auflisten
        if self._REMINDER_LIST_PATTERN.search(captured):
            from app.services import reminder_words
            rows = reminder_words.open_rows(person_name, lights=True)
            if not rows:
                return "Du hast keine aktiven Erinnerungen."
            from datetime import datetime, timezone
            parts = []
            for r in rows:
                try:
                    fire = datetime.fromisoformat(r["fire_at"]).astimezone()
                    if r["repeat_rule"]:
                        from app.services import repeating
                        often = repeating.spoken(r["repeat_rule"])
                        parts.append(f"{r['text']}{'' if often in r['text'] else ' ' + often}" + ("" if r["repeat_rule"].startswith("h") else f" um {fire:%H:%M} Uhr"))
                    else:
                        name = re.sub(r"\s+um \d\d:\d\d Uhr$", "", r["text"]) if r["light_command"] else r["text"]
                        parts.append(f"{name} {time_parse_de.describe_when(fire)}")
                except Exception:
                    parts.append(r["text"])
            return "Deine Erinnerungen: " + ", ".join(parts) + "."
        if not self._REMINDER_PATTERN.search(captured):
            return None
        try:
            from datetime import datetime, timezone, timedelta

            # Erinnerungstext: alles nach "an", "daran," oder "dass" bis zum Satzende
            text_match = re.search(
                r'\b(?:erinner[e]?\s+(?:mich|uns)|erinnerung)\b.{0,60}?\b(?:daran|ans|an|dass)\b\s*,?\s*(?:dass\s+)?(.+?)\s*(?:[.!?](?=\s|$)|$)',
                captured, re.IGNORECASE
            )
            reminder_text = text_match.group(1).strip() if text_match else ""
            # Zeitangaben aus dem Text entfernen ("den Zahnarzt morgen um halb acht" → "den Zahnarzt")
            reminder_text = time_parse_de.strip_time_expressions(reminder_text)
            from app.services import reminder_words
            reminder_text = reminder_words.tidy(reminder_text)
            if not reminder_text:
                reminder_text = "Erinnerung"

            # Zeitpunkt über den gemeinsamen Parser (Tag, Tageszeit, Uhrzeit — Regeln
            # siehe app/services/time_parse_de.py). Unklares → Sprachmodell (Werkzeug).
            when = time_parse_de.parse_when(captured)
            if when.unsupported:
                return None
            seconds = self._parse_duration_seconds(captured)
            if when.at is not None:
                if seconds is not None:
                    return None   # Uhrzeit UND Dauer genannt → unklar
                if when.at <= time_parse_de.now_local():
                    return None
                fire_at = when.at.astimezone(timezone.utc).isoformat()
                confirm = time_parse_de.describe_when(when.at)
            else:
                if when.day_offset is not None or when.daypart:
                    return None   # "morgen"/"abends" ohne Uhrzeit → unklar
                # Fallback: relative Dauer ("in 30 Minuten")
                if seconds is None:
                    return None
                if seconds <= 0 or seconds > 366 * 86400:
                    return "So weit im Voraus kann ich nicht erinnern, höchstens ein Jahr."
                fire_at = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
                confirm = f"in {self._format_duration(seconds)}"

            from app.database.db import get_connection
            with get_connection() as conn:
                conn.execute(
                    "INSERT INTO reminders(text, fire_at, person_name, notified, dismissed, created_at) VALUES (?,?,?,0,0,?)",
                    (reminder_text, fire_at, person_name, datetime.now(timezone.utc).isoformat()),
                )
            if re.search(r"\b(?:zu\s+[a-zäöüß]{2,}n|[a-zäöüß]+zu[a-zäöüß]{3,}n)$", reminder_text):      # „die Kinder anzuziehen“
                return f"Ich erinnere dich {confirm} daran, {reminder_text}."
            if reminder_text == "Erinnerung":
                return f"Ich erinnere dich {confirm}."
            return f"Ich erinnere dich {confirm} an: {reminder_text}."
        except Exception:
            return None

    def _cancel_reminders(self, captured: str, person_name: str | None = None) -> str:
        """Löscht gezielt: "alle" → alle eigenen, sonst nur passende (Text enthält Suchbegriff). Die der anderen bleiben."""
        from app.database.db import get_connection
        from app.services import reminder_words
        rows = reminder_words.open_rows(person_name, lights=True, fired=True)
        if not rows:
            return "Du hast keine aktiven Erinnerungen."
        if re.search(r"\balle\b", captured, re.IGNORECASE):
            others = [] if person_name else [r for r in rows if (r["person_name"] or "").strip()]
            plans = [r for r in rows if r["light_command"] is not None and r not in others]
            ids = [r["id"] for r in rows if r not in others and r not in plans]
            left = (f" Die von {', '.join(sorted({r['person_name'] for r in others}))} lasse ich stehen, das muss jeder selbst sagen." if others else "") \
                + (" Geplante Schaltungen bleiben: " + ", ".join(r["text"] for r in plans[:4]) + "." if plans else "")
            reply = ("Alle Erinnerungen gelöscht." if ids else "Gelöscht habe ich nichts.") + left
        else:
            term_m = re.search(
                r"\berinnerung(?:en)?\b\s*(?:(?:ans?|am|für|fürs|zu|zum|zur|wegen|mit|über)\b)?\s*(?:(?:den|die|das|dem|der|meine[nm]?)\b)?\s*(.+)",
                captured, re.IGNORECASE,
            )
            term = term_m.group(1) if term_m else ""
            term = re.sub(r"\b(?:lösch(?:en|e)?|abbrechen|entfernen|bitte|wieder|aus|weg)\b", "", term, flags=re.IGNORECASE)
            term = re.sub(r"\s{2,}", " ", term).strip(" ,.!?")
            if term:
                t = term.casefold()
                hits = [r for r in rows if t in (r["text"] or "").casefold()] or reminder_words.matching(rows, term)
                if not hits:
                    return f"Ich habe keine Erinnerung zu „{term}“ gefunden."
                ids = [r["id"] for r in hits]
                reply = f"Erinnerung „{hits[0]['text']}“ gelöscht." if len(hits) == 1 else f"{len(hits)} Erinnerungen zu „{term}“ gelöscht."
            elif len(rows) == 1:
                ids = [rows[0]["id"]]
                reply = f"Erinnerung „{rows[0]['text']}“ gelöscht."
            else:
                names = ", ".join(r["text"] for r in rows[:5])
                return f"Welche Erinnerung soll ich löschen? Aktiv sind: {names}."
        with get_connection() as conn:
            conn.executemany("UPDATE reminders SET dismissed=1 WHERE id=?", [(i,) for i in ids])
        return reply

    @staticmethod
    def _format_duration(seconds: int) -> str:
        return time_parse_de.format_duration_de(seconds)

    def _extract_timer_label(self, text: str) -> str | None:
        # Erster Kandidat, der weder Füllwort noch Zahlwort ist ("für zehn Minuten für die Nudeln")
        for m in self._TIMER_LABEL_RE.finditer(text):
            candidate = next((g for g in m.groups() if g), None)
            if not candidate:
                continue
            candidate = candidate.strip().rstrip(".,!?")
            words = candidate.lower().split()
            if any(w in self._TIMER_LABEL_BLACKLIST or self._number_from_word(w) is not None for w in words):
                continue
            return candidate.capitalize()
        # „Timer Nudeln 9 Minuten“
        m = re.match(r"^\W*(?:[Ee]rika\W+)?[Tt]imer\s+([A-ZÄÖÜ][a-zäöüß]{2,})\s+(?=\S)", text)
        if m and m[1].lower() not in self._TIMER_LABEL_BLACKLIST and self._number_from_word(m[1].lower()) is None:
            return m[1]
        return None

    _TIMER_ORDINALS = {"ersten": 0, "erste": 0, "zweiten": 1, "zweite": 1, "dritten": 2, "dritte": 2}

    def _cancel_timers(self, captured: str) -> str:
        """Stoppt gezielt: Name/Ordinalzahl → dieser Timer; alle nur bei "alle"
        oder wenn genau einer läuft; sonst nachfragen."""
        from app.api.routers.timer import get_timer_status, cancel_timer, cancel_timer_by_id
        q = captured.lower()
        all_timers = get_timer_status().get("timers") or []
        timers = [t for t in all_timers if not t.get("finished")]
        if re.search(r"\balle\b", q):
            cancel_timer()
            return "Alle Timer gestoppt."
        if not timers:
            if all_timers:   # nur abgelaufene (klingelnde) Timer
                cancel_timer()
                return "Timer gestoppt."
            return "Es läuft gerade kein Timer."
        if re.search(r"\bwecker\b", q) and not re.search(r"timer", q):
            alarms = [t for t in timers if "wecker" in str(t.get("label") or "").lower()]
            if not alarms:
                return "Es ist kein Wecker gestellt."
            timers = alarms
        target = None
        for word, idx in self._TIMER_ORDINALS.items():
            if re.search(r"\b" + word + r"\b", q) and idx < len(timers):
                target = timers[idx]
                break
        if not target and re.search(r"\bletzten\b", q):
            target = timers[-1]
        name = None
        if not target:
            # Name aus "Nudel-Timer"/"Nudeltimer" oder "Timer für die Nudeln"
            compound = re.search(r"\b([a-zäöüß]{3,}?)-?(?:timer|wecker|alarm)\b", q)
            name = compound.group(1) if compound and compound.group(1) not in ("den", "die", "alle") else None
            if not name:
                label = self._extract_timer_label(captured)
                name = label.lower() if label else None
            if name:
                target = next((t for t in timers
                               if name in (t.get("label") or "").lower()
                               or (t.get("label") or "").lower().startswith(name[:4])), None)
            if not target:
                target = next((t for t in timers
                               if len((t.get("label") or "").strip()) >= 3
                               and re.search(r"\b" + re.escape((t.get("label") or "").strip().lower()), q)), None)
        if target:
            cancel_timer_by_id(target["id"])
            return f"Timer „{target.get('label') or 'Timer'}“ gestoppt."
        if name:
            return f"Ich habe keinen Timer mit dem Namen „{name.capitalize()}“ gefunden."
        if len(timers) == 1:
            cancel_timer_by_id(timers[0]["id"])
            return "Timer gestoppt."
        names = ", ".join(t.get("label") or "Timer" for t in timers)
        return f"Welchen Timer soll ich stoppen? Es laufen: {names}."

    def _try_timer_command(self, captured: str) -> str | None:
        try:
            return self._try_timer_command_inner(captured)
        except Exception:
            return None

    def _try_timer_command_inner(self, captured: str) -> str | None:
        q = captured.lower().strip()

        if self._TIMER_LIST_PATTERN.search(q):
            from app.api.routers.timer import get_timer_status
            status = get_timer_status()
            timers = [t for t in (status.get("timers") or []) if not t.get("finished")]
            if not timers:
                return "Es läuft gerade kein Timer."
            if len(timers) == 1:
                t = timers[0]
                return f"Ein Timer läuft: {t.get('label') or 'Timer'}, noch {self._format_duration(int(t.get('remaining_seconds') or 0))}."
            parts = [f"{t.get('label') or 'Timer'} ({self._format_duration(int(t.get('remaining_seconds') or 0))})" for t in timers]
            return f"{len(timers)} Timer laufen: " + ", ".join(parts) + "."

        remaining_m = self._TIMER_REMAINING_PATTERN.search(q)
        if remaining_m and not re.search(r"timer|wecker|alarm", q):
            # "Wie lange dauert ein Flug …?" ist keine Timer-Frage — nur wenn ein
            # laufender Timer beim Namen genannt wird
            from app.api.routers.timer import get_timer_status
            running = [t for t in (get_timer_status().get("timers") or []) if not t.get("finished")]
            if not any(len((t.get("label") or "").strip()) >= 3
                       and re.search(r"\b" + re.escape((t.get("label") or "").strip().lower()), q)
                       for t in running):
                remaining_m = None
        if remaining_m:
            from app.api.routers.timer import get_timer_status
            status = get_timer_status()
            timers = [t for t in (status.get("timers") or []) if not t.get("finished")]
            if not timers:
                return "Es läuft gerade kein Timer."
            label_m = self._TIMER_LABEL_RE.search(captured)
            query_label = next((g for g in label_m.groups() if g), None) if label_m else None
            if query_label:
                ql = query_label.lower()
                match = next((t for t in timers if ql in (t.get("label") or "").lower()), None)
                if not match:
                    return f"Ich habe keinen Timer mit dem Namen '{query_label.capitalize()}' gefunden."
                return f"Beim {match.get('label') or 'Timer'}-Timer noch {self._format_duration(int(match.get('remaining_seconds') or 0))}."
            if len(timers) == 1:
                t = timers[0]
                return f"Beim {t.get('label') or 'Timer'}-Timer noch {self._format_duration(int(t.get('remaining_seconds') or 0))}."
            parts = [f"{t.get('label') or 'Timer'}: noch {self._format_duration(int(t.get('remaining_seconds') or 0))}" for t in timers]
            return "Laufende Timer — " + ", ".join(parts) + "."

        if self._TIMER_RENAME_PATTERN.search(q):
            from app.api.routers.timer import get_timer_status, rename_timer
            status = get_timer_status()
            timers = [t for t in (status.get("timers") or []) if not t.get("finished")]
            if not timers:
                return "Es läuft gerade kein Timer."
            target = None
            for word, idx in self._TIMER_ORDINALS.items():
                if word in q and idx < len(timers):
                    target = timers[idx]
                    break
            if not target and len(timers) == 1:
                target = timers[0]
            if not target:
                label_m = self._TIMER_LABEL_RE.search(captured)
                ql = (next((g for g in label_m.groups() if g), None) or "").lower() if label_m else ""
                if ql:
                    target = next((t for t in timers if ql in (t.get("label") or "").lower()), None)
            if not target:
                return "Ich konnte nicht erkennen welchen Timer du umbenennen möchtest."
            new_name_m = re.search(
                r'\b(?:in|als|auf|heißt?|namen?)\s+([A-Za-zÄÖÜäöüß]{2,}(?:\s+[A-Za-zÄÖÜäöüß]{2,})?)\b',
                captured, re.IGNORECASE,
            )
            if not new_name_m:
                new_name_m = re.search(
                    r'\btimer\b\s*(?:\w+\s*){0,4}([A-Za-zÄÖÜäöüß]{3,})[\s.,!?]*$',
                    captured, re.IGNORECASE,
                )
            if not new_name_m:
                return "Ich konnte den neuen Namen nicht erkennen."
            new_label = new_name_m.group(1).strip().capitalize()
            old_label = target.get("label") or "Timer"
            rename_timer(target["id"], new_label)
            return f"Timer '{old_label}' wurde in '{new_label}' umbenannt."

        if self._TIMER_MOVE.search(q) and (moved := self._move_timer(captured)):
            return moved

        if self._TIMER_CANCEL_PATTERN.search(q):
            return self._cancel_timers(captured)

        if self._TIMER_DISMISS_PATTERN.match(q):
            from app.api.routers.timer import get_timer_status, dismiss_timer
            status = get_timer_status()
            if any(t.get("finished") for t in status.get("timers", [])):
                dismiss_timer()
                return "Timer quittiert."

        if not self._TIMER_PATTERN.search(q):
            return None
        seconds = self._parse_duration_seconds(q)
        if seconds is None and re.search(r"\b(?:wecker|alarm|weck(?:e)?\s+mich)\b", q):
            return self._set_alarm_at_clock(captured)
        if seconds is None or seconds <= 0 or seconds > 86400:
            return None
        duration_label = self._format_duration(seconds)
        subject = self._extract_timer_label(captured)
        label = subject or duration_label
        from app.api.routers.timer import set_timer
        set_timer({"duration_seconds": seconds, "label": label})
        if subject:
            return f"Timer für {subject} auf {duration_label} gestellt. Ich melde mich wenn die Zeit um ist."
        return f"Timer auf {duration_label} gestellt. Ich melde mich wenn die Zeit um ist."

    _STEER_WORDS = re.compile(r"\b(?:erika|bitte|jetzt|sofort|mal|doch|wieder|und|er|ihn|den|das|der|die|soll\w*|kann\w*|du|fahr\w*|geh\w*|komm\w*|schick\w*|lass|nach|hause|heim|zur|zu|in|basis|\w*station|zurück|dock\w*"
                              r"|aufhören|hör\w*|auf|abbrechen|brich|ab|stopp\w*|stop|halt\w*|an|anhalten|pausier\w*|pause|mach\w*|weiter|los|start\w*)\b", re.IGNORECASE)
    _TIMER_MOVE = re.compile(r"\b(?:verschieb\w*|verleg\w*|änder\w*|verlänger\w*|verkürz\w*|stell\w*)\b.*\b(?:den|meinen)\s+\w*(?:wecker|timer|alarm)\b"
                             r"|\b(?:wecker|timer|alarm)\b.*\b(?:verschieb\w*|verleg\w*|verlänger\w*|umstell\w*|später|früher)\b", re.IGNORECASE)

    def _move_timer(self, captured: str) -> str | None:
        """„Verschieb den Wecker auf sieben“, „verlänger den Timer um 5 Minuten“. Erst der neue, dann
        ist der alte weg — nie steht am Ende gar kein Wecker."""
        from app.api.routers.timer import cancel_timer_by_id, get_timer_status, set_timer
        q = captured.lower()
        timers = [t for t in (get_timer_status().get("timers") or []) if not t.get("finished")]
        if not timers:
            return "Es läuft gerade kein Wecker und kein Timer." if not re.search(r"\bstell", q) else None
        alarm = "wecker" in q or "alarm" in q
        fit = [t for t in timers if ("wecker" in str(t.get("label") or "").lower()) == alarm]
        if not fit:                            # „Stell den Wecker auf sieben“ überschrieb sonst den Pizza-Timer
            if alarm and re.search(r"\bstell", q):
                return self._set_alarm_at_clock(re.sub(r"\bauf\s+", "um ", captured, flags=re.IGNORECASE)) or "Es ist kein Wecker gestellt."
            return "Es ist kein Wecker gestellt." if alarm else None if re.search(r"\bstell", q) else "Es läuft gerade kein Timer."
        if len(fit) > 1:
            fit = [t for t in fit if str(t.get("label") or "").lower() in q] or fit
        if len(fit) != 1:
            return "Welchen meinst du: " + " oder ".join(str(t.get("label")) for t in fit[:4]) + "?"
        old = fit[0]
        change = re.search(r"\bum\b(?P<x>.*?\b(?:minuten?|stunden?|sekunden?)\b)", q)
        if change and (delta := self._parse_duration_seconds(change.group("x"))):
            sign = -1 if re.search(r"früher|verkürz|vor\b", q) else 1
            seconds = int(old["remaining_seconds"]) + sign * delta
            if not 0 < seconds <= 86400:
                return None
            label = str(old.get("label") or "Timer")
            if alarm:
                label = f"Wecker {time_parse_de.now_local() + timedelta(seconds=seconds):%H:%M}"
            if not set_timer({"duration_seconds": seconds, "label": label}).get("ok"):
                return None
            cancel_timer_by_id(old["id"])
            return f"{label}: noch {self._format_duration(seconds)}."
        # „auf sieben“ → „um 7 Uhr“
        text = re.sub(r"\bauf\s+(?=(?:halb|viertel|dreiviertel|\d|ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf))", "um ", captured, flags=re.IGNORECASE)
        if not alarm:
            return None
        before = {t["id"] for t in timers}
        tomorrow = (time_parse_de.now_local() + timedelta(seconds=int(old["remaining_seconds"]))).date() != time_parse_de.now_local().date()
        if tomorrow and not re.search(r"\b(?:heute|morgen|uhr\s+morgens)\b", text, re.IGNORECASE):
            text = f"morgen {text}"
        reply = self._set_alarm_at_clock(text)
        if not reply:
            return None
        if any(t["id"] not in before for t in get_timer_status().get("timers") or []):
            cancel_timer_by_id(old["id"])
        return reply.replace("gestellt", "statt vorher " + str(old.get("label") or "").removeprefix("Wecker ") + " gestellt")

    def _set_alarm_at_clock(self, captured: str) -> str | None:
        """„Stell einen Wecker auf halb sieben“ / „Weck mich morgen um 7“ → Timer bis dahin."""
        when = time_parse_de.parse_when(captured)
        if when.unsupported or when.at is None:
            return None
        if 17 <= when.at.hour <= 22 and (when.at - time_parse_de.now_local()).total_seconds() >= 3600 and not re.search(r"\b(?:heute|abends?|nachmittags?|mittags?|\w+zehn\s+uhr|\w*zwanzig\s+uhr)\b|(?<![:.])\b(?:1[3-9]|2[0-4])\s*(?:uhr|[:.]\d)|\b(?:um|für|auf|gegen)\s+(?:1[3-9]|2[0-4])\b", captured, re.IGNORECASE):
            when.at += timedelta(hours=12)         # „Wecker für 7 Uhr“, mittags gesagt, stellte 19 Uhr; gemeint ist der Morgen
        seconds = int((when.at - time_parse_de.now_local()).total_seconds())
        if seconds <= 0 or seconds > 86400:
            return None
        from app.api.routers.timer import set_timer
        set_timer({"duration_seconds": seconds, "label": f"Wecker {when.at:%H:%M}"})
        return f"Wecker {time_parse_de.describe_when(when.at)} gestellt."

    # Lichtwort + Schaltverb; die Uhrzeit selbst erkennt der gemeinsame Parser
    # („um 19 Uhr“, „um halb acht“, „morgen früh um 7“, „um 22:15“)
    _LIGHT_SCHEDULE_PATTERN = re.compile(
        r"^(?=.*\b(?:licht(?:er)?|lampe[n]?|beleuchtung)\b)"
        r"(?=.*\b(?:schalte?n?|mach(?:e|en)?|stell(?:e|en)?|dimm(?:e|en)?|dreh(?:e|en)?"
        r"|ein|aus|an|einschalten|ausschalten|anschalten|anmachen|ausmachen|heller|dunkler|\d+\s*prozent)\b|.*\d\s*%)",
        re.IGNORECASE | re.DOTALL,
    )
    _LIGHT_QUESTION_START = re.compile(
        r"^\W*(?:(?:hey\s+)?erika\W+)?(?:wann|wie|was|warum|wieso|ist|sind|geht|brennt|hast|habe)\b", re.IGNORECASE)

    def _try_light_schedule_command(self, captured: str, person_name: str | None) -> str | None:
        """Erkennt zeitgesteuerte Lichtbefehle ('Schalte um 19 Uhr das Licht X auf 50% ein')."""
        if not self._LIGHT_SCHEDULE_PATTERN.search(captured):
            return None
        if captured.rstrip().endswith("?") or self._LIGHT_QUESTION_START.search(captured):
            return None
        if self._REMINDER_PATTERN.search(captured) or re.search(r"einkaufs(?:liste|zettel)", captured, re.IGNORECASE):
            return None   # „Erinnere mich um 8 an die Lampe“ ist kein Lichtbefehl
        when = time_parse_de.parse_when(self._GREETING.sub(" ", captured))
        if not self._LIGHT_CONDITION.search(captured) and not self._LIGHT_NEGATION.search(captured) and when.at is None:
            # ohne brauchbare Uhrzeit schaltete es sofort
            if "vorbei" in (when.reason or ""):
                return "Die Uhrzeit ist heute schon vorbei. Sag mir bitte, wann ich das Licht stattdessen schalten soll."
            if not when.unsupported and when.day_offset is not None and (when.day_offset > 0 or when.daypart):
                return f"Um wie viel Uhr denn? Sag zum Beispiel: Licht im Flur {'morgen um 7' if when.day_offset else 'heute um 22'} Uhr aus."
        if not when.unsupported and when.at is None and re.search(r"\bin\s+(?:\d|\w+\s+(?:halben\s+|viertel\s*)?(?:minute|stunde|viertelstunde))", captured, re.IGNORECASE) \
                and 0 < (seconds := time_parse_de.parse_duration_seconds(captured) or 0) <= 86400:
            when.at = time_parse_de.now_local() + timedelta(seconds=seconds)      # „in 10 Minuten“ wurde nur ein Timer
        if when.unsupported or when.at is None:
            return None
        try:
            hour, minute = when.at.hour, when.at.minute
            fire_at = when.at.astimezone(timezone.utc).isoformat()
            # Zeit-Angabe aus dem Befehl entfernen, damit execute_light_command sauber parsen kann
            clean_cmd = time_parse_de.strip_time_expressions(captured)
            self._store_light_schedule(f"Lichtbefehl um {hour:02d}:{minute:02d} Uhr", fire_at, person_name, clean_cmd)
            return f"Okay, ich führe den Lichtbefehl {time_parse_de.describe_when(when.at)} aus."
        except Exception:
            return None

    @staticmethod
    def _store_light_schedule(text: str, fire_at: str, person_name: str | None, command: str, repeat_rule: str | None = None) -> None:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO reminders(text, fire_at, person_name, light_command, repeat_rule, notified, dismissed, created_at) "
                "VALUES (?,?,?,?,?,0,0,?)",
                (text, fire_at, person_name, command, repeat_rule, datetime.now(timezone.utc).isoformat()))

    LIGHT_CARRY_MIN = 5
    _LIGHT_CARRY = re.compile(r"\b(?:dann|danach|auch|ebenfalls|gleichzeitig|zur\s+gleichen\s+zeit)\b", re.IGNORECASE)
    _LIGHT_NOW = re.compile(r"\b(?:jetzt|sofort|gleich\s+jetzt|direkt|schon\s+mal)\b", re.IGNORECASE)

    def _light_like_before(self, captured: str, person_name: str | None) -> str | None:
        """„Licht im Flur um 23:45 auf 1 %“ — „schalte dann auch das Arbeitszimmer aus“: gleiche
        Uhrzeit bzw. gleiche Bedingung wie im Satz direkt davor, nicht sofort."""
        if not self._LIGHT_CARRY.search(captured) or self._LIGHT_NOW.search(captured):
            return None
        since = (datetime.now(timezone.utc) - timedelta(minutes=self.LIGHT_CARRY_MIN)).isoformat()
        with get_connection() as conn:
            prev = conn.execute(
                "SELECT message, created_at FROM conversation_messages WHERE role='user'"
                " AND lower(coalesce(person_name,''))=lower(?) AND created_at >= ? ORDER BY id DESC LIMIT 1",
                (person_name or "", since)).fetchone()
            row = conn.execute(
                "SELECT fire_at, created_at FROM reminders WHERE light_command IS NOT NULL AND light_command NOT LIKE 'radio:%' AND notified=0 AND dismissed=0"
                " AND lower(coalesce(person_name,''))=lower(?) AND created_at >= ? AND fire_at > ? ORDER BY id DESC LIMIT 1",
                (person_name or "", since, datetime.now(timezone.utc).isoformat())).fetchone()
            said_since = conn.execute(
                "SELECT count(*) FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?)"
                " AND created_at >= ?", (person_name or "", row["created_at"])).fetchone()[0] if row else 0
        if not prev:
            return None
        command = " ".join(self._LIGHT_CARRY.sub(" ", re.sub(r"^\W*und\b", " ", captured, flags=re.IGNORECASE)).split())
        if row:
            # Der Auftrag muss aus dem Satz direkt davor stammen (der wird kurz danach protokolliert)
            if said_since == 1:
                at = datetime.fromisoformat(row["fire_at"]).astimezone()
                self._store_light_schedule(f"Lichtbefehl um {at:%H:%M} Uhr", row["fire_at"], person_name, command)
                obj, _ = self._light_phrase(command)
                return f"Okay, {obj} schalte ich ebenfalls {time_parse_de.describe_when(at)}."
        cond = re.search(r"\b(?:wenn|sobald|nachdem)\b[^,.!?]*", prev["message"], re.IGNORECASE)
        if cond and self.LIGHT_COMMAND_PATTERN.search(prev["message"]) and self._ROBOT_DONE.search(cond.group(0)):
            return self._light_on_condition(f"{command.rstrip(' .!')}, {cond.group(0).strip()}", person_name)
        return None

    # „Ist das Licht in der Küche an?“ schaltete es ein
    _LIGHT_STATE_ASK = re.compile(
        r"^\W*(?:erika\W+)?(?:ist|sind|brennt|brennen|war|waren|leuchtet|leuchten|hast\s+du|habe\s+ich|haben\s+wir)\b"
        r"|\bob\b.*\b(?:an|aus|brennt)\b.*\b(?:ist|sind)?\W*$", re.IGNORECASE)

    def _light_state(self, captured: str) -> str | None:
        """Zustand der genannten Lampen; None, wenn keine genannt ist (dann antwortet ein anderer Skill)."""
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
        lights = ha.get_lights()
        if (said := ha.floor_state(captured, lights)) is not None:
            return said
        # Bei Fragen zählen auch Schalter mit dem Raum im Namen, eingeschaltete zuerst
        words = [w for w in re.findall(r"[a-zäöüß]{3,}", captured.lower()) if w not in ha._LIGHT_STOP]
        hits = [l for l in lights if any(ha._word_hits_name(w, l["name"]) for w in words)]
        if not hits:
            return None
        on = [" ".join(str(l["name"]).split()) for l in hits if str(l.get("state")).lower() == "on"]
        named = " ".join(str(min(hits, key=lambda l: len(l["name"] or ""))["name"]).split())
        if on:
            return f"Ja, an ist gerade: {', '.join(on[:4])}." if len(on) > 1 else f"{on[0]} ist an."
        return "Nein, da ist gerade alles aus." if len(hits) > 1 else f"{named} ist aus."

    def _try_light_command(self, captured: str, person_name: str | None = None) -> str | None:
        """Führt Lichtbefehl via HA aus und gibt Bestätigungstext zurück oder None."""
        asked = re.search(r"^\W*(?:(?:erika|und|sag\s+mal)\W+)*(?:welche[srnm]?|was|wo|wie\s*viele?|wieviele?|wer|wann|warum|wieso|weshalb|seit\s+wann|wie\s+(?:lange|oft|hell|dunkel))\b", captured, re.IGNORECASE)
        if asked:
            from app.modules.floors import service as F
            if F.pick(captured) is not None:      # „Welche Lichter sind unten an?“ schaltete sie ein
                return self._light_state(captured) if re.search(r"\b(?:an|aus|brenn\w*|leuchte\w*)\b", captured, re.IGNORECASE) else None
            if not re.search(r"\bwie\s*viele?\s*prozent\b", captured, re.IGNORECASE):
                return None                       # „Seit wann ist das Licht im Flur an?“ schaltete es ein
        if self._LIGHT_STATE_ASK.search(captured) and re.search(r"\b(?:licht\w*|lampe\w*)\b", captured, re.IGNORECASE):
            return self._light_state(captured) or self._light_elsewhere(captured)
        if re.search(r"\balle\s+(?:aus|an|ein)\s+(?:dem|der|den|die|das|einem?r?|unserem)\b|\b(?:wir|sie|ihr)\s+(?:gehen|fahren|sind|kommen|geht|seid)\b.*\balle\s+(?:aus|an)\b", captured, re.IGNORECASE) \
                and not re.search(r"\b(?:licht\w*|lampe\w*|mach|schalt\w*)\b", captured, re.IGNORECASE):
            return None                     # „Wir gehen jetzt alle aus dem Haus“ schaltete alle Lichter aus
        if re.search(r"\b(?:hälfte|50\s*prozent)\s+(?:der|aller|von\s+den)\s+(?:lichter|lampen)\b.*\b(?:an|aus|ausschalten|ausmachen|anmachen|einschalten)\W*$", captured, re.IGNORECASE):
            from app.search.providers.homeassistant import HomeAssistantProvider
            on = [" ".join(str(l["name"]).split()) for l in HomeAssistantProvider().get_lights() or [] if str(l.get("state")).lower() == "on"]
            return "Welche Hälfte, das kann ich nicht wissen. Sag mir die Lampen." + (f" An sind gerade: {', '.join(on[:8])}." if on else "")
        if not self.LIGHT_COMMAND_PATTERN.search(captured):
            from app.modules.floors import service as F
            bare = self._bare_light_command(captured) or (
                f"{captured} licht" if re.search(r"^\W*(?:bitte\s+)?dimm\w*\b|^\W*(?:bitte\s+)?(?:mach|stell)\w*\b.*\b(?:heller|dunkler)\W*$", captured, re.IGNORECASE) and F.pick(captured) else None)
            if not bare:
                return None
            captured = bare
        if self._LIGHT_STATE_ASK.search(captured):
            return self._light_state(captured)
        # „nein ist es nicht schalte das Licht im Wohnzimmer auf 100%“: Das Nicht gehört zum Widerspruch, nicht zum Wunsch
        captured = self._LIGHT_CONTRADICTION.sub("", captured)
        # Verneinung („nicht aus“, „auf keinen Fall“) → nichts schalten. Lieber einmal
        # zu vorsichtig als ein Licht gegen den ausdrücklichen Wunsch zu ändern.
        if self._LIGHT_NEGATION.search(captured):
            if re.match(r"\W*(?:erika\W+)?(?:warum|wieso|weshalb|kannst)\b", captured, re.IGNORECASE):
                return None                 # „Warum kannst du das Licht nicht anmachen?“
            return "Alles klar, ich ändere am Licht nichts."
        if self._LIGHT_CONDITION.search(captured):
            # „…wenn Carsten fertig ist“ — nie sofort schalten
            return self._light_on_condition(captured, person_name)
        if later := self._light_like_before(captured, person_name):
            return later
        from app.search.providers.homeassistant import HomeAssistantProvider
        return HomeAssistantProvider().execute_light_command(captured) or self._light_elsewhere(captured)

    _LIGHT_PLACE = re.compile(r"\b(?P<at>im|in\s+der|in\s+dem|bei|zimmer\s+von)\s+(?:(?:der|dem)\s+)?(?P<name>[a-zäöüß-]{3,})", re.IGNORECASE)

    def _light_elsewhere(self, captured: str) -> str | None:
        """Raum ohne bekanntes Licht: verhörten Namen richtigstellen oder es offen sagen. Das Modell behauptete sonst, es sei an."""
        m = self._LIGHT_PLACE.search(captured)
        if not m or not re.search(r"\b(?:licht\w*|lampe\w*)\b", captured, re.IGNORECASE):
            return None
        from importlib import import_module
        from app.search.providers.homeassistant import HomeAssistantProvider
        ha = HomeAssistantProvider()
        lights = ha.get_lights()
        if not lights or ha._find_lights(captured.lower(), lights):
            return None
        hist = import_module("app.skills.135_robot_history")
        groups = [" ".join(str(l["name"]).split()) for l in lights if l["is_group"]] or [" ".join(str(l["name"]).split()) for l in lights if l["entity_id"].startswith("light.")]
        near, said = hist._misheard(captured, set(groups))
        if near and not hist._known_person(said):
            fixed = re.sub(r"\b" + re.escape(said) + r"\b", near, captured, flags=re.IGNORECASE)
            return self._light_state(fixed) if self._LIGHT_STATE_ASK.search(captured) else ha.execute_light_command(fixed)
        name = m["name"]
        if not groups or not (name.lower().endswith(_ROOM_DEN + _ROOM_DAS + _ROOM_DIE) or hist._known_person(name)):
            return None
        place = f"{m['at'][0].upper()}{m['at'][1:].lower()} {name[0].upper()}{name[1:]}"
        return f"{place} kenne ich kein Licht. Schalten kann ich: {', '.join(groups[:8])}."

    # „Dimm das Wohnzimmer“, „Mach das Wohnzimmer etwas wärmer“ (kam als Wetterbericht zurück); nur mit dem Namen einer Lampe
    _BARE_DIM = re.compile(r"^\W*(?:(?:erika|bitte)\W+)*(?P<act>dimme?)\s+(?:bitte\s+)?(?:(?:das|den|die|im|in\s+der)\s+)?(?P<name>[\wäöüß -]+?)(?:\s+bitte)?\W*$", re.IGNORECASE)
    _BARE_TONE = re.compile(r"^\W*(?:(?:erika|bitte)\W+)*(?:mach|stell)e?\s+(?:bitte\s+)?(?:(?:das|den|die|es|im|in\s+der)\s+)*(?P<name>[\wäöüß -]+?)\s+(?P<act>(?:(?:etwas|ein\s+bisschen|bitte)\s+)*(?:wärmer|kälter))\W*$", re.IGNORECASE)
    _BARE_LIGHT = re.compile(
        r"^\s*(?:schalte?\s+|mach\w*\s+)?(?:bitte\s+)?(?:das\s+|den\s+|die\s+|im\s+|in\s+der\s+)?(?P<name>[a-zäöüß]+(?:\s+[a-zäöüß]+)?)"
        r"\s+(?:bitte\s+)?(?P<act>aus|an|ein|ausschalten|einschalten|anschalten|ausmachen|anmachen|auf\s+\d{1,3}\s*(?:%|prozent)"
        r"|(?:(?:etwas|ein\s+bisschen|bisschen|viel)\s+)?(?:heller|dunkler)|\d{1,3}\s*(?:%|prozent))\s*(?:bitte)?\s*[.!]?\s*$", re.IGNORECASE)
    # „Dimm den Flur auf 10 Prozent“, „Mach Wohnzimmer auf 20 Prozent und die Küche auf 50“
    _LEVEL_ORDER = re.compile(r"^\W*(?:(?:erika|bitte)\W+)*(?:(?:mach|stell|dimm|setz|schalt)\w*\s+)?(?:bitte\s+)?(?P<x>.*\bauf\s+\d{1,3}\s*(?:%|prozent).*)$", re.IGNORECASE)
    _LEVEL_PART = re.compile(r"^(?:(?:das|den|die|im|in\s+der|licht|lampe)\s+)*(?P<name>[\wäöüß -]+?)\s+auf\s+(?P<n>\d{1,3})\s*(?:%|prozent)?(?:\s+(?:dimmen|stellen|bitte))*$", re.IGNORECASE)

    @staticmethod
    def _lamp_key(name: Any) -> str:
        """„Licht Flur“ und „Flur Lampe“ heißen im Alltag „Flur“."""
        low = " ".join(str(name or "").lower().split())
        return " ".join(w for w in low.split() if w not in ("licht", "lichter", "lampe", "lampen")) or low

    def _light_levels(self, captured: str) -> str | None:
        m = self._LEVEL_ORDER.match(captured or "")
        if not m:
            return None
        parts = [self._LEVEL_PART.match(p.strip(" .!")) for p in re.split(r",\s*|\s+und\s+", m["x"]) if p.strip(" .!")]
        if not parts or not all(parts):
            return None
        from app.search.providers.homeassistant import HomeAssistantProvider
        known = {self._lamp_key(l.get("name")) for l in HomeAssistantProvider().get_lights() or []}
        if not all(self._lamp_key(p["name"]) in known for p in parts):
            return None
        return "Licht " + " und ".join(f"{p['name']} auf {p['n']} Prozent" for p in parts)

    def _bare_light_command(self, captured: str) -> str | None:
        """„Wohnzimmer ausschalten“, „Flur aus.“ — ohne das Wort Licht. Nur wenn der Name
        genau eine Lampe/Gruppe ist (sonst wäre „Arbeitszimmer aufräumen“ ein Lichtbefehl)."""
        if levels := self._light_levels(captured):
            return levels
        m = self._BARE_LIGHT.search(captured or "") or self._BARE_DIM.search(captured or "") or self._BARE_TONE.search(captured or "")
        if not m:
            return None
        name = m.group("name").strip().lower()
        try:
            from app.search.providers.homeassistant import HomeAssistantProvider
            lights = HomeAssistantProvider().get_lights()
        except Exception:  # noqa: BLE001
            return None
        if not any(self._lamp_key(l.get("name")) == self._lamp_key(name) for l in lights):
            return None
        if m.group("act").lower().startswith("dimm"):
            return f"Licht {m.group('name')} dunkler an"
        return f"Licht {m.group('name')} {m.group('act')}" + (" an" if m.group("act").lower().endswith(("heller", "dunkler", "wärmer", "kälter")) else "")

    _LIGHT_CONDITION = re.compile(r"\b(?:wenn|sobald|falls|nachdem)\b", re.IGNORECASE)
    _ROBOT_DONE = re.compile(r"\b(?:fertig|durch|zurück|zurueck|beendet|an\s+der\s+(?:station|basis)|geladen)\b",
                             re.IGNORECASE)

    @classmethod
    def _strip_light_condition(cls, text: str) -> str:
        parts = [p for p in re.split(r",\s*", text) if p.strip()]
        keep = [p for p in parts if not cls._LIGHT_CONDITION.search(p)]
        if keep and len(keep) < len(parts):
            return ", ".join(keep).strip()
        return re.sub(r"\s*\b(?:wenn|sobald|falls|nachdem)\b.*$", "", text, flags=re.IGNORECASE).strip()

    def _light_on_condition(self, captured: str, person_name: str | None) -> str:
        """Lichtbefehl mit Bedingung → Auftrag (Wächter). Bisher: „wenn <Saugroboter> fertig ist“."""
        no = ("Mit dieser Bedingung kann ich das Licht noch nicht selbst schalten, deshalb habe ich nichts "
              "geändert. Es geht „wenn Carsten fertig ist“ oder zu einer Uhrzeit, z. B. „um 22 Uhr“.")
        if not self._ROBOT_DONE.search(captured):
            return no
        from app.services.integration_config_service import IntegrationConfigService
        from app.services.robot_service import RobotService
        vacuums = [r for r in RobotService().list_robots_with_config(IntegrationConfigService().get_config() or {})
                   if r.get("domain") == "vacuum"]
        named = self._robots_named(captured, vacuums)
        if len(named) != 1:
            return no if not named else "Auf welchen Roboter soll ich warten: " + " oder ".join(r["name"] for r in named) + "?"
        robot = named[0]
        command = self._strip_light_condition(captured)
        if not command or not self.LIGHT_COMMAND_PATTERN.search(command):
            return no
        from app.modules.watches import service as ws
        obj, act = self._light_phrase(command)
        # „fertig“ = wieder an der Station (nach dem Mopp-Waschen), so gewünscht (21.12.)
        watch = {"entity_id": robot["entity_id"], "states": sorted(self._ROBOT_DONE_STATES)}
        try:
            ws.create("entity", {**watch, "name": robot["name"], "op": "is", "value": "fertig",
                                 "value_label": "fertig", "busy_first": True,
                                 "action": {"type": "light", "label": "Licht", "command": command,
                                            "object": obj, "act": act}},
                      f"{obj[:1].upper()}{obj[1:]} {act}, wenn {robot['name']} fertig ist", person_name, days=1)
        except ValueError as exc:
            return str(exc)
        idle = str(robot.get("state") or "").lower() in self._ROBOT_DONE_STATES
        when = (f"sobald {robot['name']} seine nächste Reinigung beendet hat" if idle
                else f"sobald {robot['name']} fertig ist")
        return f"Okay, {when}, schalte ich {obj} {act}. Du findest das unter Aufträge."

    _ROBOT_DONE_STATES = frozenset({"docked", "charging", "charging_completed", "idle"})

    @staticmethod
    def _light_phrase(command: str) -> tuple[str, str]:
        """„schalte das Licht im Arbeitszimmer bitte aus“ → („das Licht im Arbeitszimmer“, „aus“)."""
        t = re.sub(r"\b(?:bitte|doch|mal|wieder|gleich|dann)\b", " ", command, flags=re.IGNORECASE)
        t = re.sub(r"^\s*(?:schalte?n?|mach(?:e|en)?|stell(?:e|en)?|dreh(?:e|en)?)\b", " ", t, flags=re.IGNORECASE)
        m = re.search(r"\b(aus|an|ein|ab)(?:schalten|machen)?\s*[.!]?\s*$", t, re.IGNORECASE)
        act = "aus" if m and m.group(1).lower() in ("aus", "ab") else "ein"
        obj = " ".join((t[:m.start()] if m else t).split()).strip(" ,.") or "das Licht"
        return obj, act

    _LIGHT_CONTRADICTION = re.compile(
        r"^\W*(?:(?:nein|nee|ne|doch|aber|erika)\W+)*(?:(?:das|es)\s+)?(?:ist|stimmt)\s+(?:(?:es|das|er|sie|aber|doch|gar|ja|noch)\s+)*nicht\W+(?:(?:bitte|also|dann)\s+)*(?=(?:mach|schalt|stell|dreh|dimm)\w*\b)",
        re.IGNORECASE)
    _LIGHT_NEGATION = re.compile(
        r"\b(?:nicht|keinen\s+fall|keinesfalls|niemals|bloß\s+nicht|bloss\s+nicht|lieber\s+nicht)\b"
        r"(?!\s+(?:mehr\s+so|so|zu)\s+(?:hell|dunkel|grell))",   # „nicht so hell“ = dimmen, nicht verneinen
        re.IGNORECASE)

    def _set_notes_display_intent(self) -> None:
        from datetime import timedelta
        import json as _json
        expires = (datetime.now(timezone.utc) + timedelta(seconds=10)).isoformat()
        try:
            with get_connection() as conn:
                write_state(conn, "display_intent", _json.dumps(
                    {"mode": "notes", "expires_at": expires}
                ))
        except Exception:
            pass

    @staticmethod
    def _extract_shopping_item(text: str) -> tuple[str, str] | None:
        """Gibt (action, item) zurück — action = 'add' | 'remove'. None wenn kein Match."""
        t = text.strip()

        # ── Löschen ──────────────────────────────────────────────────────────
        for pat in [
            r"\b(?:lösch[e]?|entfern[e]?|streiche?|nimm\s+weg|streich\s+durch)\s+(.+?)\s+(?:von\s+(?:der\s+)?einkaufsliste|von\s+(?:dem\s+)?einkaufszettel|aus\s+(?:der\s+)?einkaufsliste)\b",
            r"\b(?:lösch[e]?|entfern[e]?|streiche?)\s+(.+?)\s+(?:von|aus)\s+(?:der\s+)?einkaufs",
        ]:
            m = re.search(pat, t, re.IGNORECASE)
            if m:
                item = re.sub(r"\s+(?:bitte|noch)\s*$", "", m.group(1), flags=re.IGNORECASE).strip()
                if item:
                    return "remove", item

        # ── Hinzufügen ────────────────────────────────────────────────────────
        _list = r"(?:auf\s+(?:die\s+|der\s+|den\s+|dem\s+)?(?:einkaufsliste|einkaufszettel)|zur?\s+(?:die?\s+)?(?:einkaufsliste|einkaufszettel))"
        for pat in [
            # "füge/schreib ITEM zur/auf die Einkaufsliste (hinzu)"
            r"\b(?:füge?|pack[e]?|schreib[e]?|notier[e]?|tue?)\s+(.+?)\s+" + _list + r"\b",
            # "setze/stelle ITEM auf die Einkaufsliste"
            r"\b(?:setz[e]?|stell[e]?)\s+(.+?)\s+" + _list + r"\b",
            # "füge zur Einkaufsliste ITEM hinzu"
            r"\b(?:füge?|pack[e]?)\s+(?:zur?\s+)?(?:die\s+)?einkaufsliste\s+(.+?)\s*(?:hinzu|dazu)?\s*$",
            # "ITEM auf die Einkaufsliste"
            r"^(.+?)\s+" + _list + r"\b",
            # "Einkaufsliste: ITEM" oder trailing nach "Einkaufsliste"
            r"\beinkaufsliste[:\s]+(.+)",
        ]:
            m = re.search(pat, t, re.IGNORECASE)
            if m:
                item = m.group(1).strip()
                # Führende Verben/Füllwörter ("Schreib bitte", "Kannst du") abschneiden
                lead = (r"^(?:kannst\s+du|könntest\s+du|würdest\s+du|kann\s+man|bitte|mal|noch|doch|mir|uns|"
                        r"schreib[e]?|pack[e]?|tue?|füge?|setz[e]?|stell[e]?|notier[e]?)\b[\s,]*")
                prev = None
                while prev != item:
                    prev = item
                    item = re.sub(lead, "", item, flags=re.IGNORECASE).strip()
                item = re.sub(r"\s+(?:hinzu|dazu|bitte|noch)\s*$", "", item, flags=re.IGNORECASE).strip()
                item = item.strip(" ,.!?")
                # Pronomen/Fragen sind kein Artikel → Sprachmodell
                if re.fullmatch(r"(?:es|das|dies|sie|ihn|etwas|was)", item, re.IGNORECASE) or \
                        re.match(r"(?:was|wer|wie|welche[rsmn]?|wann|warum|wo|ob)\b", item, re.IGNORECASE):
                    return None
                if item and len(item) > 1:
                    return "add", item

        return None

    def _try_shopping_command(self, text: str) -> str | None:
        if not self.SHOPPING_COMMAND_PATTERN.search(text) or "was hier genannt wird" in text:
            return None                 # ergänzter Satz fürs Sprachmodell (followup), kein Artikel
        result = self._extract_shopping_item(text)
        if not result:
            return None
        action, item = result
        from app.services.sync_service import create_item, list_items, delete_item
        if action == "add":
            # „Setz Tomaten auf die Einkaufsliste“ schrieb sie ein zweites Mal auf; „noch eine Milch“ ist dagegen gewollt
            have = set() if re.search(r"\bnoch\b", text, re.IGNORECASE) else {str(i.get("text") or "").strip().casefold() for i in list_items() or [] if not i.get("checked")}
            parts = [x.strip() for x in re.split(r"\s*,\s*|\s+und\s+", item) if x.strip()]
            if len(parts) > 1 and all(len(x.split()) <= 4 for x in parts) and not re.search(r"\b(?:salz\s+und\s+pfeffer|für|mit)\b", item, re.IGNORECASE):
                new = [x[:1].upper() + x[1:] for x in parts if x.casefold() not in have]
                there = [x[:1].upper() + x[1:] for x in parts if x.casefold() in have]
                for x in new:
                    create_item(x)
                self._set_shopping_display_intent()
                return " ".join(x for x in (f"Auf die Einkaufsliste gesetzt: {', '.join(new)}." if new else "", f"Stand schon drauf: {', '.join(there)}." if there else "") if x)
            if item.casefold() in have:
                self._set_shopping_display_intent()
                return f"Stand schon drauf: {item[:1].upper() + item[1:]}."
            create_item(item)
            self._set_shopping_display_intent()
            return f'"{item}" wurde zur Einkaufsliste hinzugefügt.'
        # remove: exakte Übereinstimmung bevorzugen ("Milch" löscht nicht "Hafermilch"),
        # Teilstring nur wenn nichts exakt passt
        items = list_items() or []
        item_key = item.casefold()
        matches = [i for i in items if i["text"].strip().casefold() == item_key]
        if not matches:
            matches = [i for i in items if item_key in i["text"].casefold()]
        if not matches:
            return f'"{item}" habe ich nicht auf der Einkaufsliste gefunden.'
        for m in matches:
            delete_item(m["id"])
        self._set_shopping_display_intent()
        if len(matches) == 1:
            return f'"{matches[0]["text"]}" wurde von der Einkaufsliste entfernt.'
        return f'{len(matches)} Einträge mit "{item}" wurden von der Einkaufsliste entfernt.'

    def _set_shopping_display_intent(self) -> None:
        from datetime import timedelta
        import json as _json
        expires = (datetime.now(timezone.utc) + timedelta(seconds=12)).isoformat()
        try:
            with get_connection() as conn:
                write_state(conn, "display_intent", _json.dumps(
                    {"mode": "shopping", "expires_at": expires}
                ))
        except Exception:
            pass

    def _set_lights_display_intent(self) -> None:
        from datetime import timedelta
        import json as _json
        expires = (datetime.now(timezone.utc) + timedelta(seconds=8)).isoformat()
        try:
            with get_connection() as conn:
                write_state(conn, "display_intent", _json.dumps(
                    {"mode": "lights", "expires_at": expires}
                ))
        except Exception:
            pass

    def _store_reply_text(self, text: str, done: bool = True) -> None:
        """Speichert den aktuellen LLM-Reply-Text für das Display-Panel."""
        import re as _re
        from datetime import timedelta

        # Thinking-Blöcke entfernen (Qwen3 / DeepSeek-style)
        clean = _re.sub(r"<think>.*?</think>", "", text, flags=_re.DOTALL).strip()

        # Denken noch im Gange (kein </think> → nur Thinking-Content) → nichts speichern
        if not clean and not done:
            return
        if "<think>" in text and "</think>" not in text:
            return

        display_text = clean if clean else text
        ttl = 60 if done else 20
        expires = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
        try:
            with get_connection() as conn:
                write_state(conn, "last_reply_text", {"text": display_text, "done": done, "expires_at": expires})
        except Exception:
            pass

    def _update_display_intent(self, search_result: Any, person_name: str | None = None) -> None:
        """Setzt display_intent in system_state nach einer Suchanfrage."""
        import json as _json
        import re as _re
        from datetime import datetime, timedelta, timezone
        if not search_result:
            return
        q = getattr(search_result, "query", "").lower()
        meta = getattr(search_result, "meta", None) or {}
        expires = (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat()
        if any(w in q for w in ("tabellenplatz", "spielergebnis", "gespielt", "tabellenstand",
                                "bundesliga", "hat gewonnen", "hat verloren", "letztes spiel",
                                "wie hat", "wie hatte", "ergebnis", "platz", "punkte",
                                "tabelle")):
            from app.search.providers.football import FootballProvider
            fp = FootballProvider()

            # 1. Team aus Suchergebnis-Meta (direkt vom Search-Provider)
            team_name = meta.get("team_name", "")

            # 2. Fallback: Team-Cache nach Keywords durchsuchen
            if not team_name:
                team_info = fp.detect_team_in_query(q)
                if team_info:
                    team_name = team_info.get("name", "")

            # 3. Kein Team im Query → Lieblingsverein aus Liga-Modul-Konfiguration
            #    (dieselbe Quelle, die auch die Liga-Seite selbst verwendet)
            if not team_name:
                try:
                    from app.services.integration_config_service import IntegrationConfigService
                    liga_cfg = IntegrationConfigService().get_config().get("liga") or {}
                    team_name = str(liga_cfg.get("favorite_team_name") or "").strip()
                except Exception:
                    pass

            # 4. Immer noch kein Team → Interessen im Nutzerprofil als Fallback
            if not team_name and person_name:
                try:
                    facts = self.profile.get_facts(person_name)
                    interests = [f["value"] for f in facts
                                 if f.get("trait_type") == "interest"]
                    for interest in interests:
                        match = fp.detect_team_in_query(interest)
                        if match:
                            team_name = match.get("name", "")
                            break
                except Exception:
                    pass

            # Submode: Spielergebnis vs. Tabelle
            _MATCH_WORDS = {"gespielt", "hat gewonnen", "hat verloren", "letztes spiel",
                            "wie hat", "wie hatte", "ergebnis", "spielergebnis", "tore"}
            is_match = any(w in q for w in _MATCH_WORDS)

            if team_name:
                intent = {"mode": "football", "team": team_name,
                          "submode": "match" if is_match else "table",
                          "expires_at": expires}
            else:
                # Nur Liga — kein Verein bekannt
                league_id, _ = fp._detect_league(q)
                intent = {"mode": "football", "team": None,
                          "submode": "league_table", "league_id": league_id,
                          "expires_at": expires}
        elif any(w in q for w in ("wetter", "temperatur", "regen", "wind", "grad", "schnee", "sonnig")):
            import re as _re
            _future_words = ("morgen", "übermorgen", "montag", "dienstag", "mittwoch",
                             "donnerstag", "freitag", "samstag", "sonntag", "wochenende")
            submode = "tomorrow" if any(w in q for w in _future_words) else "current"
            weather_location = meta.get("resolved_name") or None
            coat_url = meta.get("coat_of_arms_url") or None
            intent = {"mode": "weather_detail", "submode": submode,
                      "location": weather_location, "coat_of_arms_url": coat_url,
                      "expires_at": expires}
        elif meta.get("provider") == "calendar" or any(
            w in q for w in ("termin", "kalender", "verabredung", "geburtstag")
        ) or _re.search(r"\b(ansteh\w+|liegt\s+\w+\s*an|steht\s+\w+\s*an)\b", q):
            focus = meta.get("focus") or (
                "tomorrow" if _re.search(r"\bmorgen\b", q) else
                "week" if _re.search(r"\bwoche\b|\bwochenende\b", q) else
                "today"
            )
            intent = {"mode": "calendar", "focus": focus, "expires_at": expires}
        else:
            return
        with get_connection() as conn:
            write_state(conn, "display_intent", _json.dumps(intent))

    def simulate_person(self, person_name: str | None) -> dict[str, Any]:
        detection = self.camera.detect_person(person_name)
        with get_connection() as conn:
            write_state(conn, "last_person_detected", detection.person_name)
            write_state(conn, "last_person_detected_at", now_iso())
            write_state(conn, "display_status", "person_detected" if detection.person_name else "idle")

        self._log_event(
            "person_detected",
            {"person_name": detection.person_name, "confidence": detection.confidence},
        )

        status = self.get_status()
        if status["initiative"]["allowed"]:
            with get_connection() as conn:
                write_state(conn, "initiative_last_suggested_at", now_iso())
            status["initiative"]["recorded"] = True

        return {"event": "person_detected", "detection": detection.__dict__, "status": status}

    def simulate_battery(self, level: int) -> dict[str, Any]:
        normalized = self.battery.update_level(level)
        with get_connection() as conn:
            write_state(conn, "battery_level", normalized)
            write_state(conn, "display_status", "charging_needed" if normalized <= 20 else "idle")
        self._log_event("battery_update", {"level": normalized})
        self._log_event(
            "display_status",
            {"status": "charging_needed" if normalized <= 20 else "idle"},
        )
        return {"event": "battery_update", "battery_level": normalized, "status": self.get_status()}

    def simulate_speech(self, text: str, person_name: str | None = None) -> dict[str, Any]:
        return self.chat(text, person_name)

    def simulate_display(self, status: str) -> dict[str, Any]:
        with get_connection() as conn:
            write_state(conn, "display_status", status)
        self._log_event("display_status", {"status": status})
        return {"event": "display_status", "display_status": status, "status": self.get_status()}

