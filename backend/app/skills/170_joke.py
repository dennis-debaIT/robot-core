"""Witze aus einem festen Vorrat. Sprachmodelle erzählen Witze ohne Pointe; hier stimmt sie,
wiederholt sich erst, wenn alle dran waren, und kommt ohne Wartezeit."""
from __future__ import annotations

import random
import re

from app.skills.base import Skill, SkillContext

JOKES = (
    "Was ist orange und geht über die Berge? Eine Wanderine.",
    "Was macht ein Pirat am Computer? Er drückt die Enter-Taste.",
    "Was ist weiß und stört beim Essen? Eine Lawine.",
    "Treffen sich zwei Magnete. Sagt der eine: Was soll ich heute bloß anziehen?",
    "Was sitzt auf dem Baum und winkt? Ein Huhu.",
    "Was ist grün und klopft an der Tür? Ein Klopfsalat.",
    "Warum können Skelette so schlecht lügen? Man durchschaut sie sofort.",
    "Was macht ein Clown im Büro? Faxen.",
    "Wie nennt man einen Bumerang, der nicht zurückkommt? Stock.",
    "Was ist braun und schwimmt im Meer? Ein U-Brot.",
    "Warum steht ein Pils im Wald? Weil die Tannen zapfen.",
    "Was ist ein Keks unter einem Baum? Ein schattiges Plätzchen.",
    "Was liegt am Strand und spricht undeutlich? Eine Nuschel.",
    "Was macht eine Wolke, wenn es juckt? Sie sucht einen Wolkenkratzer.",
    "Was ist rot und schlecht für die Zähne? Ein Ziegelstein.",
    "Wie heißt der Bruder von Elvis? Zwölfis.",
    "Was sagt der große Stift zum kleinen Stift? Wachsmalstift.",
    "Was ist unsichtbar und riecht nach Möhren? Ein Kaninchenpups.",
    "Welches Getränk trinken Firmenchefs? Leitungswasser.",
    "Was macht ein Dieb im Zirkus? Clown.",
    "Warum nehmen Schlümpfe beim Joggen ab? Weil das Gras sie am Bauch kitzelt und sie sich schlapplachen.",
    "Was ist gelb und kann nicht schwimmen? Ein Bagger, denn er hat nur einen Arm.",
    "Geht ein Cowboy zum Friseur. Kommt er wieder raus, Pony weg.",
    "Was macht die Biene im Fitnessstudio? Summba.",
    "Was ist der Lieblingssport von Saugrobotern? Staubsurfen.",
    "Was bestellt ein Maulwurf im Restaurant? Ein Drei-Gänge-Menü.",
    "Warum ist sechs böse auf sieben? Weil sieben acht neun.",
    "Was sagt eine Schnecke, die auf einer Schildkröte reitet? Huiii!",
    "Welche Handwerker essen am meisten? Maurer, die verputzen ganze Häuser.",
    "Was ist schwarz-weiß und kommt nicht vom Fleck? Ein Klebra.",
    "Warum gehen Ameisen nicht in die Kirche? Weil sie Insekten sind.",
    "Wie viel wiegt ein Influencer? Ein Instagramm.",
    "Was macht der Glaser, wenn er kein Glas hat? Er trinkt aus der Flasche.",
    "Was ist grün, glücklich und hüpft übers Feld? Eine Freuschrecke.",
    "Womit surft der Weihnachtsmann im Internet? Mit dem Schneemodem.",
    "Welcher Peter macht am meisten Lärm? Der Trom-Peter.",
)
KNOCK = (
    "Klopf, klopf. Wer ist da? Die Kuh. Die Kuh wer? Nein, die Kuh macht muh!",
    "Klopf, klopf. Wer ist da? Reis. Reis wer? Reis dich zusammen und mach auf!",
    "Klopf, klopf. Wer ist da? Harry. Harry wer? Harry up, es ist kalt hier draußen!",
)
_KNOCK = re.compile(r"\bklopf\w*\W*klopf\w*", re.IGNORECASE)
_ASK = re.compile(r"\b(?:erzähl\w*|kennst|sag|hast|noch|weißt|mach)\b.*\bwitz\w*\b|^\W*(?:noch\s+)?(?:ein(?:en)?\s+)?witz\w*\W*$", re.IGNORECASE)
_MORE = re.compile(r"^\W*(?:(?:und\s+)?noch\s+ein(?:en|er|s)?|(?:den|der)\s+(?:kenn\w*\s+ich|ist|war)\b.*|kenn\w*\s+ich\b.*|(?:ein(?:en)?\s+)?ander(?:en|er|n)|weiter)"
                   r"(?:\s+bitte)?\W*$", re.IGNORECASE)
_ABOUT = re.compile(r"\bwitz\w*\s+(?:über|von|mit)\b|\bwitzig\b", re.IGNORECASE)      # Wunschthema → Sprachmodell
_told: dict[str, list[int]] = {}


def _last_was_joke(person: str | None) -> bool:
    try:
        from app.database.db import get_connection
        with get_connection() as conn:
            row = conn.execute("SELECT message FROM conversation_messages WHERE role='assistant' AND"
                               " lower(coalesce(person_name,''))=lower(?) ORDER BY id DESC LIMIT 1", (person or "",)).fetchone()
        return bool(row) and any(j in str(row["message"]) for j in JOKES + KNOCK)
    except Exception:  # noqa: BLE001
        return False


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if _KNOCK.search(text) and re.search(r"\bwitz\w*", text, re.IGNORECASE):
        return random.choice(KNOCK), None
    again = bool(_MORE.match(text)) and _last_was_joke(ctx.person_name)
    if not again and (not _ASK.search(text) or _ABOUT.search(text)):
        return None, None
    told = _told.setdefault((ctx.person_name or "").lower(), [])
    if len(told) >= len(JOKES):
        del told[:-5]
    i = random.choice([n for n in range(len(JOKES)) if n not in told])
    told.append(i)
    lead = random.choice(("Dann den hier: ", "Na gut, ein anderer: ", "Einen hab ich noch: ")) if again else ""
    return lead + JOKES[i], None


SKILL = Skill(name="joke", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
