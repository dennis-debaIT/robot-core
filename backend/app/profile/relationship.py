from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _mood_label(score: float) -> str:
    if score >= 0.55: return "sehr gut"
    if score >= 0.2: return "gut"
    if score >= -0.15: return "neutral"
    if score >= -0.45: return "müde"
    return "gereizt"


class PersonRelationshipService:
    POSITIVE_PATTERN = re.compile(
        r"\b(danke\w*|bitte|super|toll|klasse|gut|lieb|nett|freue|cool|prima|lieb(?:e|\s+hab\w*)\s+dich)\b",
        re.IGNORECASE,
    )
    NEGATIVE_PATTERN = re.compile(
        r"\b(nervig|nervst|blöde?|doofe?|dumm|schlecht|nutzlos|peinlich)\b",
        re.IGNORECASE,
    )
    HOSTILE_PATTERN = re.compile(
        r"\b(scheiße|scheisse|kacke|unfähig|idiot|halt\s+(?:den\s+mund|die\s+klappe)|verpiss|hasse\s+dich|gemein)\b",
        re.IGNORECASE,
    )

    # Nur was Erika gilt, kränkt sie. „Ich bin traurig“ zählte bis zum 30.12.2026 als unfreundlich und machte sie einsilbig
    _AT_HER = re.compile(r"\b(?:du|dich|dir|dein\w*|erika|halt|verpiss)\b", re.IGNORECASE)
    MOOD_HALF_LIFE_H = 36.0
    WARMTH_HALF_LIFE_H = 24.0 * 60
    TENSION_HALF_LIFE_H = 48.0

    @staticmethod
    def _faded(value: float, since: Any, half_life_h: float) -> float:
        """Gefühle verblassen mit der Zeit, nicht mit jedem „Licht aus“: Sonst kam bei Höflichen nie gute Laune auf."""
        try:
            at = datetime.fromisoformat(str(since))
            hours = max(0.0, (datetime.now(timezone.utc) - (at if at.tzinfo else at.replace(tzinfo=timezone.utc))).total_seconds() / 3600)
        except ValueError:
            return float(value)
        return float(value) * 0.5 ** (hours / half_life_h)

    def _ensure_row(self, person_id: int) -> None:
        with get_connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM person_relationship_state WHERE person_id = ?",
                (person_id,),
            ).fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO person_relationship_state(
                        person_id, warmth, tension, openness, interaction_count, last_interaction_at, updated_at
                    )
                    VALUES (?, 0.0, 0.0, 0.0, 0, NULL, ?)
                    """,
                    (person_id, now_iso()),
                )

    def get_person_state(self, person_id: int) -> dict[str, Any]:
        self._ensure_row(person_id)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM person_relationship_state WHERE person_id = ?",
                (person_id,),
            ).fetchone()
        return dict(row) if row else {}

    def get_global_state(self) -> dict[str, Any]:
        with get_connection() as conn:
            state = read_state(conn, "global_relationship_state", None)
        return state or {
            "warmth": 0.0,
            "tension": 0.0,
            "openness": 0.0,
            "interaction_count": 0,
            "updated_at": None,
        }

    def reset_person_state(self, person_id: int) -> dict[str, Any]:
        self._ensure_row(person_id)
        timestamp = now_iso()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE person_relationship_state
                SET warmth = 0.0, tension = 0.0, openness = 0.0,
                    interaction_count = 0, last_interaction_at = NULL, updated_at = ?
                WHERE person_id = ?
                """,
                (timestamp, person_id),
            )
        return self.get_person_state(person_id)

    def reset_global_state(self) -> dict[str, Any]:
        fresh = {
            "warmth": 0.0,
            "tension": 0.0,
            "openness": 0.0,
            "interaction_count": 0,
            "updated_at": now_iso(),
        }
        with get_connection() as conn:
            write_state(conn, "global_relationship_state", fresh)
        return self.get_global_state()

    def apply_user_message(self, *, person_id: int, message: str) -> dict[str, Any]:
        self._ensure_row(person_id)
        message = message.strip()
        positive = len(self.POSITIVE_PATTERN.findall(message))
        at_her = bool(self._AT_HER.search(message))
        negative = len(self.NEGATIVE_PATTERN.findall(message)) if at_her else 0
        hostile = len(self.HOSTILE_PATTERN.findall(message)) if at_her else 0
        if negative or hostile:
            positive = 0                        # „du bist nicht gut, bitte sei still“

        sentiment = clamp((positive * 0.22) - (negative * 0.18) - (hostile * 0.35), -1.0, 1.0)
        hostility = 1.0 if hostile else 0.0

        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM person_relationship_state WHERE person_id = ?",
                (person_id,),
            ).fetchone()
            current = dict(row) if row else {
                "warmth": 0.0,
                "tension": 0.0,
                "openness": 0.0,
                "interaction_count": 0,
                "last_interaction_at": None,
                "updated_at": None,
            }

            before = current["last_interaction_at"]
            old_warmth = self._faded(current["warmth"], before, self.WARMTH_HALF_LIFE_H)
            warmth = clamp(old_warmth + sentiment * 0.16 * (1 - old_warmth if sentiment > 0 else 1) - (hostility * 0.08), -1.0, 1.0)
            tension = clamp(self._faded(current["tension"], before, self.TENSION_HALF_LIFE_H) + max(0.0, -sentiment) * 0.14 + (hostility * 0.2) - (positive * 0.04), 0.0, 1.0)
            openness = clamp((float(current["openness"]) * 0.992) + (positive * 0.06) - (hostility * 0.05), -1.0, 1.0)
            interaction_count = int(current["interaction_count"]) + 1
            timestamp = now_iso()

            conn.execute(
                """
                UPDATE person_relationship_state
                SET warmth = ?, tension = ?, openness = ?, interaction_count = ?, last_interaction_at = ?, updated_at = ?
                WHERE person_id = ?
                """,
                (warmth, tension, openness, interaction_count, timestamp, timestamp, person_id),
            )

            global_state = read_state(conn, "global_relationship_state", self.get_global_state())
            updated_global = {
                "warmth": clamp((float(global_state["warmth"]) * 0.998) + (warmth - float(current["warmth"])) * 0.06, -1.0, 1.0),
                "tension": clamp((float(global_state["tension"]) * 0.998) + (tension - float(current["tension"])) * 0.04, 0.0, 1.0),
                "openness": clamp((float(global_state["openness"]) * 0.998) + (openness - float(current["openness"])) * 0.03, -1.0, 1.0),
                "interaction_count": int(global_state.get("interaction_count", 0)) + 1,
                "updated_at": timestamp,
            }
            write_state(conn, "global_relationship_state", updated_global)

            # Stimmung aktualisieren: driftet mit jedem Gespräch leicht in Richtung Sentiment
            mood = read_state(conn, "erika_mood") or {"score": 0.0}
            old = self._faded(mood.get("score", 0.0), mood.get("updated_at"), self.MOOD_HALF_LIFE_H)
            new_score = clamp(old + sentiment * 0.36 * (1 - old if sentiment > 0 else 1), -1.0, 1.0)
            write_state(conn, "erika_mood", {
                "score": round(new_score, 3),
                "label": _mood_label(new_score),
                "updated_at": timestamp,
            })

        return {
            "person_state": self.get_person_state(person_id),
            "global_state": self.get_global_state(),
            "signal": {
                "sentiment": round(sentiment, 3),
                "hostility": hostility,
                "positive_terms": positive,
                "negative_terms": negative,
                "hostile_terms": hostile,
            },
        }

    def get_mood(self) -> dict[str, Any]:
        with get_connection() as conn:
            mood = read_state(conn, "erika_mood") or {"score": 0.0, "label": "neutral", "updated_at": None}
        score = round(self._faded(mood.get("score", 0.0), mood.get("updated_at"), self.MOOD_HALF_LIFE_H), 3)
        return {**mood, "score": score, "label": _mood_label(score)}

    def set_mood(self, score: float) -> dict[str, Any]:
        score = clamp(score, -1.0, 1.0)
        mood = {"score": round(score, 3), "label": _mood_label(score), "updated_at": now_iso()}
        with get_connection() as conn:
            write_state(conn, "erika_mood", mood)
        return mood

    def reset_mood(self) -> dict[str, Any]:
        return self.set_mood(0.0)

    def set_person_state(self, person_id: int, warmth: float, tension: float, openness: float) -> dict[str, Any]:
        self._ensure_row(person_id)
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE person_relationship_state
                SET warmth = ?, tension = ?, openness = ?, updated_at = ?
                WHERE person_id = ?
                """,
                (clamp(warmth, -1.0, 1.0), clamp(tension, 0.0, 1.0), clamp(openness, -1.0, 1.0), now_iso(), person_id),
            )
        return self.get_person_state(person_id)

    def set_global_state_values(self, warmth: float, tension: float, openness: float) -> dict[str, Any]:
        state = self.get_global_state()
        state.update({
            "warmth": clamp(warmth, -1.0, 1.0),
            "tension": clamp(tension, 0.0, 1.0),
            "openness": clamp(openness, -1.0, 1.0),
            "updated_at": now_iso(),
        })
        with get_connection() as conn:
            write_state(conn, "global_relationship_state", state)
        return state
