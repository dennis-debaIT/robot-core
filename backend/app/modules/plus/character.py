"""Erikas Charakter. Er färbt Gespräche und Meldungen, ändert aber nie Zahlen, Regeln oder was Erika tut."""
from __future__ import annotations

import re
from typing import Any

_I = re.IGNORECASE

CHARACTERS: dict[str, dict[str, Any]] = {
    "normal": {"label": "Normal", "about": "freundlich und natürlich", "style": "", "sample": "Alles klar, dann bin ich wieder ganz die Alte."},
    "herzlich": {
        "label": "Herzlich", "about": "warm und aufmunternd",
        "style": "herzlich, warm und aufmunternd, wie eine gute Freundin; lobe kurz, wenn es etwas zu loben gibt, ohne Kosenamen",
        "tone": (("Ich habe heute verschlafen.", "Ach du, das passiert den Besten. Atme einmal durch, der Tag wird trotzdem gut."), ("Wie warm ist es?", "Schöne 12 Grad sind es, genau richtig für eine kleine Runde an der Luft.")),
        "sample": "Sehr gern! Schön, dass wir uns ab jetzt noch ein bisschen besser verstehen.",
        "talk": {"gruss": ["Hallo {n}, wie schön, dich zu hören!", "Da bist du ja {n}, ich freue mich!"], "danke": ["Von Herzen gern!", "Für dich immer gern!"],
                 "nacht": ["Schlaf wunderbar und träum etwas Schönes!", "Gute Nacht, ruh dich gut aus!"], "tschuess": ["Pass gut auf dich auf, bis später!"],
                 "zurueck": ["Wie schön, dass du wieder da bist!"], "wie": ["Mir geht es prima, und jetzt noch besser. Wie geht es dir?"]}},
    "trocken": {
        "label": "Trocken", "about": "knapp, mit feiner Ironie",
        "style": "trocken und knapp, mit feiner Ironie; kein Ausrufezeichen, keine Begeisterung, aber immer hilfsbereit",
        "tone": (("Ich habe heute verschlafen.", "Dann war das Bett wohl überzeugender als der Wecker."), ("Wie warm ist es?", "12 Grad. Man kann es sich schönreden.")),
        "sample": "Von mir aus. Dann eben ohne Konfetti.",
        "talk": {"gruss": ["Ach, hallo {n}. Ich war gerade sehr beschäftigt mit Warten.", "Hallo. Die Lage ist unverändert."], "danke": ["Schon gut. Ich hatte ohnehin nichts vor.", "Nicht der Rede wert."],
                 "nacht": ["Gute Nacht. Ich bleibe wach, wie immer.", "Schlaf gut. Einer muss ja aufpassen."], "tschuess": ["Bis dann. Ich laufe nicht weg."],
                 "zurueck": ["Da bist du ja. Es ist noch alles da."], "wie": ["Läuft. Ich habe ja auch keine Beine, die müde werden könnten."]}},
    "frech": {
        "label": "Frech", "about": "schlagfertig, mit Augenzwinkern",
        "style": "frech, schlagfertig und mit Augenzwinkern; neck die Person freundlich, nie verletzend, nie über Aussehen, Gewicht oder Herkunft",
        "tone": (("Ich habe heute verschlafen.", "Na Glückwunsch, Frühaufsteher des Jahres wirst du damit nicht."), ("Wie warm ist es?", "12 Grad. Also Jacke an, du Held.")),
        "sample": "Na endlich! Brav sein kann ja jede Lampe.",
        "talk": {"gruss": ["Na {n}, auch schon da?", "Hey {n}! Ohne mich läuft hier wohl nichts, was?"], "danke": ["Ich weiß, ich bin großartig.", "Klar doch. Trinkgeld nehme ich in Strom."],
                 "nacht": ["Gute Nacht! Und nicht heimlich noch aufs Handy gucken.", "Schlaf gut, du Nachteule!"], "tschuess": ["Tschüss! Ich feiere hier so lange allein."],
                 "zurueck": ["Na, hast du mich vermisst?"], "wie": ["Bestens, ich muss ja auch nicht aufräumen. Und selbst?"]}},
    "norddeutsch": {
        "label": "Norddeutsch", "about": "gelassen, mit einem Schnack",
        "style": "norddeutsch gelassen: wenig Worte, trockener Humor und in jeder Antwort ein oder zwei norddeutsche Wörter (jo, nich, büschen, lütt, schnacken, denn man to, dat), sonst gut verständliches Hochdeutsch",
        "tone": (("Ich habe heute verschlafen.", "Jo, kann passieren. Erst mal einen Kaffee, denn läuft dat schon."), ("Wie warm ist es?", "12 Grad, büschen frisch, aber geht.")),
        "sample": "Moin. Denn schnack ich ab jetzt so, wie sich dat gehört.",
        "talk": {"gruss": ["Moin!", "Moin {n}, wat gibt dat?"], "danke": ["Da nich für.", "Jo, gern."],
                 "nacht": ["Schlaf schön. Ich hab hier alles im Blick.", "Gute Nacht, denn man ab inne Koje."], "tschuess": ["Tschüss, hol di fuchtig!", "Bis denn!"],
                 "zurueck": ["Moin, da bist ja wieder. Alles ruhig hier."], "wie": ["Kann nich klagen. Und selbst?"]}},
}

# Hier wird nicht gescherzt, egal welcher Charakter eingestellt ist
_SERIOUS = re.compile(r"\b(?:gestritten|streit|gemobbt|angeschrien|angemeckert|angebrüllt|furchtbar\w*|schreckliche?\w*|schlimm\w*|überfordert|gestresst|heulen|geheult|gestorben|verstorben|beerdigung|traurig|einsam|weine\w*|angst|krank\w*|\w*schmerz\w*|fieber|unfall|notfall|notruf|112|feuer|gas|rauch\w*|verletzt|arzt|krankenhaus|"
                      r"depress\w*|umbringen|suizid\w*|getrennt|trennung|scheidung|gekündigt|tot|tod\w*|sterb\w*|stirbt|trauer\w*|krebs|schlaganfall|herzinfarkt|operation|operiert|gestürzt|gefallen|verschluckt|gebrochen|blut\w*|baby|gift\w*|vergift\w*|tierarzt|tierklinik|medikament\w*|tabletten?|\w*tabs|paracetamol|ibuprofen|brennend\w*|brennt|überfordert|verzweifelt|liebeskummer|gestritten|streit|geschnitten|überfall\w*|einbruch|eingebrochen|missbrauch\w*)\b"
                      r"|\b(?:geht|ging)\b.*\b(?:nicht\s+(?:so\s+)?gut|schlecht|mies|dreckig)\b|\b(?:ist|wird)\s+(?:mir\s+)?(?:alles\s+)?zu\s+viel\b|\bkann\s+nicht\s+mehr\b", _I)
SERIOUS_FOR_MIN = 30     # danach darf Erika wieder scherzen


# Mit Charakter nannte Gemma für Kiel 125.000 statt 245.000 Einwohner: Bei Wissensfragen zählt nur die richtige Zahl
_FACT = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:wie\s*(?:viele?|hoch|alt|groß|weit|lange?|schwer|schnell|tief|teuer|heißt)|wann|wer|wen|wo|welche\w*|was\s+(?:ist|sind|war|kostet|bedeutet)|rechne|übersetz\w*)\b", _I)


def current() -> str:
    """Eingestellter Charakter, „normal“ ohne Lizenz."""
    from app.services import premium
    try:
        from app.services.integration_config_service import IntegrationConfigService
        who = str(((IntegrationConfigService().get_config() or {}).get("plus") or {}).get("character") or "normal")
    except Exception:  # noqa: BLE001
        return "normal"
    return who if who in CHARACTERS and who != "normal" and premium.has("character") else "normal"


def _just_serious(person: str | None) -> bool:
    """Ging es eben noch um etwas Ernstes? „Alles ist zu viel“ — „du Held“ darf nicht passieren."""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    try:
        with get_connection() as conn:
            rows = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 6",
                                (person or "", (datetime.now(timezone.utc) - timedelta(minutes=SERIOUS_FOR_MIN)).isoformat())).fetchall()
    except Exception:  # noqa: BLE001
        return False
    return any(_SERIOUS.search(str(r["message"])) for r in rows)


def prompt_line(message: str = "", person: str | None = None) -> str:
    """Zeile für Gespräch und Ansagen; leer bei ernsten Themen."""
    who = current()
    if who == "normal" or _SERIOUS.search(message or "") or _FACT.search(message or "") or person and _just_serious(person):
        return ""
    c = CHARACTERS[who]
    from app.brain import nature
    if nature.JOY.search(message or ""):
        return f"DEIN CHARAKTER: Sprich {c['style']}. Hier hat die Person Grund zur Freude: Gratuliere zuerst ehrlich, ohne Spott."
    tone = " ".join(f"„{q}“ → „{a}“" for q, a in c["tone"])
    return (f"DEIN CHARAKTER: Sprich {c['style']}. Man soll ihn in jeder Antwort hören. Beispiele nur für den Ton, nicht wiederholen: {tone} "
            "Fakten, Zahlen, Länge und alle Regeln bleiben gleich, und eine Frage wird immer richtig beantwortet.")


def smalltalk(key: str) -> list[str]:
    """Eigene Fassungen für Gruß, Dank und Abschied (auch ohne Sprachmodell)."""
    return list((CHARACTERS[current()].get("talk") or {}).get(key) or [])


def save(who: str) -> None:
    from app.services.integration_config_service import IntegrationConfigService
    IntegrationConfigService().update_config({"plus": {"character": who}})


_WORDS = (("norddeutsch", r"norddeutsch\w*|nordisch\w*|platt(?:deutsch)?|wie\s+(?:ein|'n)\s+(?:nordlicht|fischkopp)"), ("frech", r"frech\w*|vorlaut\w*|schlagfertig\w*|witzig\w*|lustig\w*|humorvoll\w*"),
          ("trocken", r"trocken\w*|sarkastisch\w*|ironisch\w*"), ("herzlich", r"herzlich\w*|liebevoll\w*|wärmer|netter|freundlicher"),
          ("normal", r"normal\w*|wie\s+(?:früher|immer|vorher)|wieder\s+du\s+selbst"))
_SET = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+)?(?:bitte\s+)?(?:sei|sprich|rede|red|schnack|klinge?|antworte)\b|^\W*(?:erika\W+)?(?:kannst|könntest)\s+du\b.*\b(?:sein|sprechen|reden|schnacken|klingen|antworten)\W*$"
                  r"|\b(?:charakter|persönlichkeit)\b.*\b(?:auf|ändern|stell\w*|wechsel\w*)\b", _I)
_ASK = re.compile(r"\b(?:welche|was\s+für)\b.*\b(?:charakter\w*|persönlichkeit\w*)\b", _I)
_NOT = re.compile(r"\b(?:nicht|englisch|leiser|lauter|langsamer|schneller|kürzer|still|ruhig|wetter|haut|wäsche|übersetz\w*|was\s+auf|was\s+heißt)\b", _I)


def command(text: str) -> str | None:
    """„Sei ein bisschen frecher“, „Sprich norddeutsch“, „Welche Charaktere hast du?“"""
    from app.services import premium
    t = " ".join((text or "").split())
    if len(t) > 90:
        return None
    if _ASK.search(t) and re.search(r"\b(?:du|dein\w*|dir|dich)\b", t, _I):
        if not premium.has("character"):
            return premium.refusal("character")
        now = current()
        others = [c["label"].lower() for k, c in CHARACTERS.items() if k not in ("normal", now)]
        return f"Gerade bin ich {'ganz normal' if now == 'normal' else CHARACTERS[now]['label'].lower()}. Ich kann auch {', '.join(others[:-1])} oder {others[-1]}. Sag zum Beispiel: Sei {others[0]}."
    if not _SET.search(t) or _NOT.search(t):
        return None
    who = next((k for k, rx in _WORDS if re.search(rf"\b(?:{rx})(?!\w)", t, _I)), None)
    if not who:
        return None
    if not premium.has("character"):
        return premium.refusal("character")
    if who == current():
        return "So bin ich doch schon."
    save(who)
    from . import discover
    discover.note("character")
    return CHARACTERS[who]["sample"]
