from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.conversation.house_words import is_house_word
from app.conversation.stopwords_de import STOPWORDS_DE
from app.conversation.topic_stemming import stem_topic
from app.database.db import get_connection


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


FRESH_HOURS = 2


class ConversationService:
    STOPWORDS = STOPWORDS_DE

    # Trifft auf Nachrichten zu, die NUR aus einem Gruß bestehen
    GREETING_ONLY_PATTERN = re.compile(
        r"^\s*(?:"
        r"guten?\s+(?:morgen|tag|abend|nacht)"
        r"|gute\s+nacht"
        r"|hallo(?:\s+zusammen)?"
        r"|hi\b"
        r"|hey\b"
        r"|moin(?:\s+moin)?"
        r"|servus"
        r"|ciao"
        r"|grüß\s+gott"
        r"|grüezi"
        r"|tschüss?"
        r"|tschau"
        r"|auf\s+wiedersehen"
        r"|bis\s+(?:dann|bald|später|morgen|gleich)"
        r")\s*[!.?]*\s*$",
        re.IGNORECASE,
    )

    TOKEN_PATTERN = re.compile(r"[A-Za-zÄÖÜäöüß0-9][A-Za-zÄÖÜäöüß0-9._+-]{2,}")
    FOLLOW_UP_PATTERN = re.compile(
        r"\b(nun|noch|mehr|weniger|weiter|danach|ansonsten|außerdem|und dann|davon|wieder|nochmal)\b",
        re.IGNORECASE,
    )
    DIRECT_INTEREST_PATTERN = re.compile(
        r"\bich interessiere mich für\s+(.+)"
        r"|\bmein hobby ist\s+(.+)"
        r"|\bmeine hobbies sind\s+(.+)"
        r"|\bich beschäftige mich gern mit\s+(.+)",
        re.IGNORECASE,
    )
    HOBBY_PATTERN = re.compile(
        r"\b(hobby|hobbies|spiele gern|bastle gern|sammle|gärtnere|koche gern|drucke gern|fotografiere gern)\b",
        re.IGNORECASE,
    )
    SUPPORT_PATTERN = re.compile(
        r"\b(problem|hilfe|fehler|kaputt|reparier|support|störung|geht nicht|funktioniert nicht)\b",
        re.IGNORECASE,
    )
    # Allgemeine W-Fragen ("Wie hoch ist der Mount Everest?") ohne
    # Selbstbezug sind Wissensfragen an Erika, keine Aussagen über den
    # Sprecher — dürfen also nicht als persönliches Thema/Interesse gezählt
    # werden (siehe [[project_memory_and_ambient_listening_roadmap]]).
    KNOWLEDGE_QUESTION_PATTERN = re.compile(
        r"\b(wer|was|wann|wo|wie|warum|weshalb|wieso|welche[rsmn]?)\b",
        re.IGNORECASE,
    )
    SELF_REFERENCE_PATTERN = re.compile(
        r"\b(ich|mein[esrmn]*|mir|mich|wir|unser[esrmn]*|uns)\b",
        re.IGNORECASE,
    )

    def is_greeting(self, text: str) -> bool:
        return bool(self.GREETING_ONLY_PATTERN.match(text.strip()))

    def _is_knowledge_question(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return False
        if not self.KNOWLEDGE_QUESTION_PATTERN.search(stripped):
            return False
        return not self.SELF_REFERENCE_PATTERN.search(stripped)

    _TIME_WORDS = frozenset({
        "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag", "wochenende",
        "januar", "februar", "märz", "april", "juni", "juli", "august", "september", "oktober",
        "november", "dezember", "morgen", "heute", "gestern", "woche", "wochen", "tage", "tagen",
        "monat", "jahr", "jahre", "jahren", "stunde", "stunden", "minute", "minuten", "uhr",
    })

    def extract_topics(self, text: str) -> list[str]:
        if self.is_greeting(text):
            return []
        seen: set[str] = set()
        topics: list[str] = []
        # Mit normaler Schreibung: nur großgeschriebene Wörter (Substantive) —
        # sonst wurden Verben wie „fahre“ zu „Interessen“. Ganz kleingeschriebener Text
        # (Spracheingabe) läuft wie bisher.
        cased = any(ch.isupper() for ch in text)
        for m in self.TOKEN_PATTERN.finditer(text):
            token = m.group(0)
            normalized = token.casefold().strip(".,!?;:")
            if len(normalized) < 4 or normalized in self.STOPWORDS or normalized in self._TIME_WORDS:
                continue
            if cased and not token[:1].isupper():
                continue
            if normalized not in seen:
                seen.add(normalized)
                topics.append(normalized)
        return topics[:5]

    def is_follow_up(self, text: str) -> bool:
        stripped = " ".join(text.strip().split())
        if not stripped:
            return False
        if len(stripped.split()) <= 4:
            return True
        return bool(self.FOLLOW_UP_PATTERN.search(stripped))

    def record_user_topics(self, person_name: str | None, text: str) -> None:
        if self._is_knowledge_question(text):
            return
        topics = self.extract_topics(text)
        if not person_name or not topics:
            return

        topic_kind, score = self.classify_topic_signal(text)
        created_at = now_utc().isoformat()
        with get_connection() as conn:
            for topic in topics:
                conn.execute(
                    """
                    INSERT INTO topic_mentions(person_name, topic, topic_stem, source_role, topic_kind, score, created_at)
                    VALUES (?, ?, ?, 'user', ?, ?, ?)
                    """,
                    (person_name, topic, stem_topic(topic), topic_kind, score, created_at),
                )

    def detect_interest_signal(
        self,
        *,
        person_name: str | None,
        text: str,
        threshold: int,
        window_days: int,
    ) -> dict[str, Any] | None:
        if not person_name:
            return None
        if self._is_knowledge_question(text):
            return None

        topics = self.extract_topics(text)
        if not topics:
            return None

        cutoff = (now_utc() - timedelta(days=window_days)).isoformat()
        with get_connection() as conn:
            for topic in topics:
                if self._is_known_person_name(conn, topic) or is_house_word(topic):
                    continue
                if self._is_known_dislike(conn, person_name, topic):
                    continue
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(score), 0) AS total_score
                    FROM topic_mentions
                    WHERE lower(coalesce(person_name, '')) = lower(?)
                      AND topic_stem = ?
                      AND created_at >= ?
                    """,
                    (person_name, stem_topic(topic), cutoff),
                ).fetchone()
                topic_kind, current_score = self.classify_topic_signal(text)
                total_score = float(row["total_score"]) + current_score
                if total_score >= threshold:
                    label = self._format_topic_label(topic)
                    category = "support_signal" if topic_kind == "support" else "interest_signal"
                    summary = (
                        f"{person_name} hat wiederholt Fragen oder Probleme zu '{label}' – wirkt wie ein dauerhaftes Support-Thema."
                        if topic_kind == "support"
                        else f"{person_name} interessiert sich für '{label}' und spricht das Thema regelmäßig an."
                    )
                    return {
                        "subject": person_name,
                        "category": category,
                        "content": summary,
                        "confidence": 0.58 if topic_kind == "support" else 0.74,
                        "reason": "repeated_topic_support" if topic_kind == "support" else "repeated_topic_interest",
                        "topic": topic,
                        "mention_score": round(total_score, 2),
                    }
        return None

    def classify_topic_signal(self, text: str) -> tuple[str, float]:
        if self.is_greeting(text):
            return "greeting", 0.0
        if self.DIRECT_INTEREST_PATTERN.search(text):
            return "direct_interest", 2.0
        if self.HOBBY_PATTERN.search(text):
            return "hobby_interest", 1.35
        if self.SUPPORT_PATTERN.search(text):
            return "support", 0.3
        return "neutral", 1.0

    def select_prompt_messages(
        self,
        *,
        person_name: str | None,
        current_message: str,
        limit: int,
    ) -> tuple[list[dict[str, str]], dict[str, Any]]:
        if limit <= 0:
            return [], {"strategy": "disabled", "focus_topics": []}

        with get_connection() as conn:
            if person_name:
                rows = conn.execute(
                    """
                    SELECT id, role, message, created_at
                    FROM conversation_messages
                    WHERE lower(coalesce(person_name, '')) = lower(?)
                    ORDER BY id DESC
                    LIMIT 60
                    """,
                    (person_name,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, role, message, created_at
                    FROM conversation_messages
                    ORDER BY id DESC
                    LIMIT 60
                    """
                ).fetchall()

        items = [dict(row) for row in rows]
        if not items:
            return [], {"strategy": "empty", "focus_topics": self.extract_topics(current_message)}

        focus_topics = self.extract_topics(current_message)
        follow_up = self.is_follow_up(current_message)
        # Ein Gespräch von heute Mittag gehört abends nicht mehr dazu (nur noch über das Thema)
        fresh = [i for i in items if self._age_hours(i.get("created_at")) <= FRESH_HOURS]
        said = next((i for i in fresh if not (i["role"] == "user" and i["message"].strip() == current_message.strip())), None)
        if said and said["role"] == "assistant" and "?" in said["message"] and "?" not in current_message:
            focus_topics = []       # Antwort auf Erikas Frage: „wir haben gewonnen“ meint nicht den Fußball von gestern
        old, items = items, fresh
        base_recent = min(limit, 8 if follow_up else 6)
        selected_ids = {item["id"] for item in items[:base_recent]}

        if focus_topics:
            for item in [i for i in old if i["id"] not in selected_ids]:
                if len(selected_ids) >= limit:
                    break
                item_topics = set(self.extract_topics(item["message"]))
                if item_topics.intersection(focus_topics):
                    selected_ids.add(item["id"])

        if len(selected_ids) < limit:
            for item in items:
                if len(selected_ids) >= limit:
                    break
                selected_ids.add(item["id"])

        items = old
        selected = [item for item in reversed(items) if item["id"] in selected_ids and item["role"] in {"user", "assistant"}]
        selected = self._sanitize_prompt_messages(selected)[-limit:]
        prompt_messages = [{"role": item["role"], "content": item["message"]} for item in selected]
        prompt_messages = self._with_recent_notices(prompt_messages, items, person_name)
        return (
            prompt_messages,
            {
                "strategy": "follow_up" if follow_up else "recent_plus_topic",
                "focus_topics": focus_topics,
                "selected_count": len(selected),
            },
        )

    @staticmethod
    def _with_recent_notices(messages: list[dict[str, str]], items: list[dict[str, Any]], person: str | None = None) -> list[dict[str, str]]:
        """Hat Erika sich gerade von selbst gemeldet (Push/Glocke) und kommt
        danach eine Frage, gehört die Meldung in den Kontext — sonst versteht
        sie „Ja, mach das“ nicht. Nur Meldungen nach der letzten Erika-Antwort."""
        try:
            from app.services.chat_feed_service import recent_for_prompt
            notices = recent_for_prompt(person=person)
        except Exception:  # noqa: BLE001
            return messages
        last_answer = next((i.get("created_at") or "" for i in items if i.get("role") == "assistant"), "")
        notices = [n for n in notices if n["created_at"] > last_answer]
        if not notices:
            return messages
        extra = [{"role": "assistant", "content": n["content"]} for n in notices]
        # vor die aktuelle Frage, falls die schon gespeichert ist
        if messages and messages[-1]["role"] == "user":
            return messages[:-1] + extra + messages[-1:]
        return messages + extra

    @staticmethod
    def _age_hours(created_at: Any) -> float:
        try:
            at = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - at).total_seconds() / 3600

    @staticmethod
    def _format_topic_label(topic: str) -> str:
        if "-" in topic or "." in topic or "_" in topic:
            return topic
        return topic.capitalize()

    @staticmethod
    def _is_known_person_name(conn: Any, topic: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM persons WHERE lower(name) = lower(?) LIMIT 1",
            (topic,),
        ).fetchone()
        return bool(row)

    @staticmethod
    def _is_known_dislike(conn: Any, person_name: str, topic: str) -> bool:
        row = conn.execute(
            """
            SELECT 1 FROM person_profile_facts f
            JOIN persons p ON p.id = f.person_id
            WHERE lower(p.name) = lower(?)
              AND f.trait_type = 'dislike'
              AND lower(f.value) LIKE lower(?)
            LIMIT 1
            """,
            (person_name, f"%{topic}%"),
        ).fetchone()
        return bool(row)

    @staticmethod
    def _sanitize_prompt_messages(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        for item in items:
            role = item.get("role")
            message = ConversationService._compact_message(item.get("message") or "")
            if role not in {"user", "assistant"} or not message:
                continue
            item = {**item, "message": message}
            if cleaned and cleaned[-1]["role"] == role:
                if role == "user":
                    cleaned[-1] = item
                elif message != cleaned[-1]["message"]:
                    # Erst geantwortet, dann von selbst nachgefragt („Wie ist es gelaufen: …?“):
                    # beides behalten, sonst versteht das Modell die Antwort darauf nicht.
                    cleaned[-1] = {**item, "message": f"{cleaned[-1]['message']} {message}"[-600:]}
                continue
            cleaned.append(item)
        # Fängt der Verlauf mit Erika an, gehört das weg — außer sie hat gerade selbst etwas
        # gefragt („Wie ist es gelaufen: …?“): Dann ist dieser Satz der Schlüssel zur Antwort.
        if cleaned and cleaned[0]["role"] == "assistant" and "?" not in cleaned[0]["message"]:
            cleaned = cleaned[1:]
        return cleaned

    @staticmethod
    def _compact_message(message: str) -> str:
        normalized = re.sub(r"\s+", " ", message).strip()
        if not normalized:
            return ""
        parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", normalized) if part.strip()]
        unique_parts: list[str] = []
        seen: set[str] = set()
        for part in parts:
            key = part.casefold()
            if key in seen:
                continue
            seen.add(key)
            unique_parts.append(part)
            if len(" ".join(unique_parts)) >= 180:
                break
        compact = " ".join(unique_parts)
        if len(compact) > 180:
            return compact[:177].rstrip() + "..."
        return compact

