"""Lohnt sich eine Nachfrage? Eine Stelle für Gespräch, Mitlesen und Kalender.

Bis zum 25.12.2026 fragte Erika „Wurde das Esszimmer ordentlich gesaugt?“, „Wie ist es gelaufen: NDR1 NS | Hitquiz?“ und
„Bist du heute wieder etwas entspannter angekommen?“. Maßstab ist seitdem: Würde eine aufmerksame Freundin das fragen?
Im Zweifel nichts merken."""
from __future__ import annotations

import random
import re
from typing import Any

_I = re.IGNORECASE

# Aufträge an Erika und ihre Geräte: Ob es geklappt hat, weiß sie selbst
_ORDER = re.compile(r"\b(?:saugen|wischen|putzen|reinigen|mähen|staubsaugen)\s+lassen\b|\b(?:wurde|wird|ist)\b.*\b(?:gesaugt|gewischt|gemäht|geputzt|gereinigt)\b|\b\w*(?:saug|wisch|mäh)roboter\w*\b"
                    r"|\b(?:licht\w*|lampen?|radio|musik|timer|wecker|rollladen|rollläden|szene)\b.*\b(?:an|aus|ein|auf|zu|\w*schalten|\w*stellen|dimmen|abspielen|spielen)\b"
                    r"|\b(?:einkaufsliste|kalendereintrag)\b", _I)
_FEELING = re.compile(r"\b(?:krank\w*|erkält\w*|grippe|fieber|husten|corona|migräne|übel\w*|\w*schmerz\w*|weh|verletz\w*|gebrochen|operation|operiert|op|nicht\s+(?:so\s+|ganz\s+|besonders\s+)?(?:gut|wohl|fit)|schlecht|elend|"
                      r"müde|erschöpft|kaputt|schlaflos\w*|schlecht\s+geschlafen|traurig\w*|trauer\w*|gestorben|verstorben|einsam|allein|angst|sorgen|stress\w*|gestresst|überfordert|überlastet|zu\s+viel|niedergeschlagen|bedrückt|deprimiert|"
                      r"liebeskummer|getrennt|trennung|streit|gekündigt|kündigung|wütend|verzweifelt|unglücklich|geht\s+es\s+(?:\w+\s+)?(?:nicht|schlecht|mies))\b", _I)
FEELING_ASKS = ("Wie geht es dir heute?", "Geht es dir inzwischen wieder besser?", "Du hattest es zuletzt nicht leicht. Wie geht es dir jetzt?")

# Sendungen und Serientermine stehen als Erinnerung im Kalender, da „läuft“ nichts
_MEDIA = re.compile(r"\b(?:radio|ndr\s*\d*|n-?joy|wdr|swr|br\d?|mdr|antenne|ffn|rsh|tv|fernseh\w*|sendung|folge|staffel|serie|podcast|stream\w*|livestream|\w*quiz|gewinnspiel|mashup|wetter|bundesliga|anpfiff|formel\s*1|"
                    r"tatort|netflix|twitch|youtube)\b", _I)
# Termin → Nachfrage. Was hier nicht steht, ist keine Frage wert
_EVENTS: tuple[tuple[str, str], ...] = (
    (r"zahnarzt\w*|zahnärzt\w*|kieferorthopäd\w*", "Wie war es beim Zahnarzt?"),
    (r"tierarzt\w*|tierärzt\w*", "Wie war es beim Tierarzt?"),
    (r"\w*arzt|\w*ärztin|\w*ärzte|\w*arzttermin|dr\.?|praxis|klinik|krankenhaus|untersuchung|vorsorge\w*|impf\w*|mrt|röntgen\w*|ultraschall|blutabnahme|orthopäde\w*|hno|gyn\w*|u\d", "Wie war dein Arzttermin? Ist alles in Ordnung?"),
    (r"physio\w*|krankengymnastik|osteopath\w*|therapie\w*|therapeut\w*|massage", "Hat dir die Behandlung gutgetan?"),
    (r"vorstellungsgespräch\w*|bewerbungsgespräch\w*|probearbeiten", "Wie ist dein Vorstellungsgespräch gelaufen?"),
    (r"fahrprüfung|führerscheinprüfung", "Wie ist deine Fahrprüfung gelaufen?"),
    (r"\w*prüfung|klausur\w*|examen|klassenarbeit|mathearbeit", "Wie ist deine Prüfung gelaufen?"),
    (r"elternabend", "Wie war der Elternabend?"), (r"elterngespräch|elternsprechtag", "Wie war das Gespräch in der Schule?"),
    (r"friseur\w*|frisör\w*|haare\s+schneiden", "Bist du zufrieden mit deinen Haaren?"), (r"nägel|nagelstudio|maniküre", "Wie sind deine Nägel geworden?"),
    (r"werkstatt|tüv|inspektion", "Ist mit dem Auto alles gut gelaufen?"), (r"\w*besichtigung", "Wie war die Besichtigung?"), (r"umzug", "Wie ist der Umzug gelaufen?"),
    (r"\w*konzert", "Wie war das Konzert?"), (r"theater\w*", "Wie war es im Theater?"), (r"kino\w*", "Wie war der Film?"), (r"musical", "Wie war das Musical?"), (r"festival", "Wie war das Festival?"),
    (r"hochzeit", "Wie war die Hochzeit?"), (r"taufe|konfirmation|einschulung|kommunion", "Wie war die Feier?"), (r"party|\w*feier|sommerfest|schulfest", "Wie war die Feier?"), (r"weihnachtsmarkt", "Wie war es auf dem Weihnachtsmarkt?"),
    (r"ausflug|zoo|freizeitpark|heide-?\s?park|hansapark", "Wie war euer Ausflug?"), (r"(?:hand|fuß|volley|basket)ballspiel", "Wie ist das Spiel gelaufen?"), (r"wettkampf|turnier|marathon|punktspiel", "Wie ist es beim Wettkampf gelaufen?"),
    (r"(?:abend|mittag)?essen\s+(?:mit|bei|im)|brunch|frühstück\s+(?:mit|bei)|treffen\s+mit|date|kaffee\s+mit", "Hattest du eine schöne Zeit bei deiner Verabredung?"),
)


def event_question(event: dict[str, Any]) -> str | None:
    """Die Nachfrage zu einem beendeten Kalendertermin, None, wenn er keine wert ist."""
    title = " ".join(str(event.get("summary") or "").split())
    if not title or event.get("rrule") or event.get("recurrence_id") or _MEDIA.search(title) or re.search(r"\b(?:abgesagt|verschoben|entfällt|fällt\s+aus)\b", title, _I):
        return None
    return next((q for rx, q in _EVENTS if re.search(rf"(?<!\w)(?:{rx})(?!\w)", title, _I)), None)


def _robots() -> list[str]:
    try:
        from app.brain import command_tool
        return [n for n in command_tool._robot_names() if len(str(n)) > 2]
    except Exception:  # noqa: BLE001
        return []


def reason_against(text: str, question: str | None, kind: str) -> str | None:
    """Warum sich Erika das nicht merkt; None, wenn es eine Nachfrage wert ist."""
    both = f"{text} {question or ''}"
    if _ORDER.search(text) or _ORDER.search(question or ""):
        return "Auftrag"
    if any(re.search(rf"\b{re.escape(n)}\b", both, _I) or n.replace(" ", "").lower() in both.replace(" ", "").lower() for n in _robots()):
        return "Auftrag an einen Roboter"
    if kind == "termin" and _MEDIA.search(text):
        return "Sendung"
    if kind == "befinden" and not _FEELING.search(text):
        return "kein Befinden"
    if kind == "sonstiges":
        return "belanglos"
    return None


def good_question(question: str | None, text: str, kind: str) -> str | None:
    """Die Frage des Modells, wenn sie an die Person geht; sonst None (dann gilt die feste Fassung)."""
    if kind == "befinden":
        return random.choice(FEELING_ASKS)
    if kind == "termin" and (fixed := event_question({"summary": text})):
        return fixed
    q = " ".join(str(question or "").split())
    if not 8 <= len(q) <= 120 or not q.endswith("?") or q.count("?") > 1 or kind != "termin" and not re.search(r"\b(?:du|dich|dir|dein\w*|ihr|euch|euer|eure\w*)\b", q, _I):
        return None
    return q


# Antworten, mit denen Erika einen Auftrag erledigt oder eine Auskunft gegeben hat
_HANDLED = re.compile(r"\b(?:fährt\s+(?:jetzt|zurück|gleich)|erinnere\s+dich|Lichter?\s+(?:gesetzt|an|aus|\w+\s+auf)|Licht\s|Timer|Wecker|Einkaufsliste|eingetragen|notiert|spielt|eingeschaltet|ausgeschaltet|pausiert|Prozent\s+Akku|Kilowattstunden|Es\s+ist\s+\d)\b", _I)
_ME = re.compile(r"\b(?:ich|wir|mir|mich|uns|mein\w*|unser\w*)\b", _I)
_FEEL_OR_PLAN = re.compile(r"\b(?:muss|müssen|will|wollen|möchte\w*|werde\w*|habe\w*|haben|hab|hatte\w*|bin|sind|war|waren|geht|vor|plane\w*|soll\w*|freu\w*|fühl\w*)\b", _I)


def tells(rows: list[Any], waiting: bool = False) -> list[Any]:
    """Nur die Wortwechsel, in denen die Person etwas von sich erzählt. Aufträge und reine Fragen braucht das Modell nicht zu sehen.
    ``waiting``: Es sind schon Fäden offen, dann zählt auch „Der Keller ist fertig“."""
    from app.services.followup import _QUESTION, _ORDER as _DO
    keep: list[Any] = []
    for i, r in enumerate(rows):
        if r["role"] != "user":
            continue
        said = " ".join(str(r["message"]).split())
        reply = rows[i + 1] if i + 1 < len(rows) and rows[i + 1]["role"] == "assistant" else None
        before = rows[i - 1] if i and rows[i - 1]["role"] == "assistant" and str(rows[i - 1]["message"]).rstrip().endswith("?") else None
        personal = _FEEL_OR_PLAN.search(said) and _ME.search(said) or _FEELING.search(said)
        if _DO.match(said) or reply is not None and _HANDLED.search(str(reply["message"])) and not _FEELING.search(said):
            continue
        if not personal and before is None and not waiting or _QUESTION.search(said) and not (personal and re.search(r"[.,]", said)):
            continue
        keep += [x for x in (before, r, reply) if x is not None and x not in keep]
    return keep
