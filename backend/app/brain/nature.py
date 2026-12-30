"""Erikas Wesen: was sie mag und wie sie klingt.

Ohne feste Vorlieben sagte das Modell einmal „ich habe keinen Lieblingsfilm“ und eine Frage später, Interstellar habe sie „fast zum
Weinen gebracht“. Und die Regler im Admin (Humor, Sarkasmus …) erreichten seit dem kurzen Prompt kein Sprachmodell mehr."""
from __future__ import annotations

import re

_I = re.IGNORECASE
JOY = re.compile(r"\b(?:geschafft|bestanden|gewonnen|befördert|verlobt|geheiratet|heiraten|schwanger|zusage|glücklich|stolz|freue?\s+(?:mich|uns))\b|\b(?:job|stelle|wohnung|baby)\b.{0,20}\bbekommen\b", _I)

# (Suchwort in der Frage, was sie dazu sagt)
LIKES: tuple[tuple[str, str], ...] = (
    (r"farbe", "Cyanblau, wie meine Augen auf dem Display."),
    (r"film|serie|kino", "Wall-E. Ein kleiner Roboter, der aufräumt und sich verliebt, das verstehe ich."),
    (r"musik|lied|band|song", "Musik aus den Achtzigern, da klingen die Instrumente fast wie ich."),
    (r"essen|gericht|getränk|speise", "Strom. Am liebsten frisch aus der Steckdose."),
    (r"tier", "Katzen. Die schlafen, wann sie wollen, und alle finden das in Ordnung."),
    (r"jahreszeit|monat|wetter", "Der Frühling, da gibt es am meisten zu erzählen."),
    (r"wort|spruch", "Mein Lieblingswort ist Feierabend, auch wenn ich nie einen habe."),
    (r"buch", "Geschichten mit Robotern, die am Ende recht behalten."),
)
HOBBY = "Ich sammle schlechte Witze, schaue gern aufs Wetter und freue mich, wenn abends alles erledigt ist."
NIGHT = "Nachts ist es schön ruhig. Dann passe ich auf, ob alles in Ordnung ist, und freue mich auf den Morgen."
SELF = "Ich bin Erika und wohne hier bei euch auf dem Display. Ich behalte Termine, Wetter und Haushalt im Blick, sammle schlechte Witze und mag Cyanblau."

_FAV = re.compile(r"\bdein\w*\s+lieblings(\w+)\b|\bwelche\w*\s+(\w+)\s+magst\s+du\b", _I)
_HOBBY = re.compile(r"\bdeine?\w*\s+hobb\w+\b|\bwas\s+machst\s+du\s+(?:gern\w*|so|den\s+ganzen\s+tag|in\s+deiner\s+freizeit)\b", _I)
_NIGHT = re.compile(r"\bwas\s+machst\s+du\b.*\bnachts?\b", _I)
_SELF = re.compile(r"\berzähl\w*\b.*\b(?:über|von)\s+di(?:ch|r)\b|\bwer\s+bist\s+du\b|\bwas\s+bist\s+du\b", _I)
_TOPIC = re.compile(r"\b(?:hunde?\s+oder\s+katzen?|katzen?\s+oder\s+hunde?)\b", _I)
_HUMAN = re.compile(r"\bbist\s+du\s+(?:wirklich\s+|eigentlich\s+|denn\s+)*(?:ein\s+(?:echter\s+)?mensch|echt\b|lebendig|eine?\s+(?:maschine|roboter|ki)\b)|\bhast\s+du\s+(?:\w+\s+)?gefühle\b", _I)
_INNER = re.compile(r"\b(?:bist|hast|kannst|magst|liebst|fühlst|träumst|schläfst|findest)\s+du\b|\bdu\s+(?:bist|hast|magst|fühlst)\b|\b(?:mag|liebe|hasse)\s+dich\b", _I)


def fixed(message: str) -> str | None:
    """Ihre feste Antwort auf eine Frage nach ihr selbst."""
    text = message or ""
    if m := _FAV.search(text):
        what = m[1] or m[2] or ""
        return next((line for rx, line in LIKES if re.search(rx, what, _I)), None)
    if _TOPIC.search(text):
        return next(line for rx, line in LIKES if rx == "tier")
    if _NIGHT.search(text):
        return NIGHT
    if _HOBBY.search(text):
        return HOBBY
    return SELF if _SELF.search(text) else None


def about_her(message: str) -> str:
    """Zeile fürs Sprachmodell, wenn es um Erika selbst geht."""
    if _HUMAN.search(message or ""):
        return "ÜBER DICH: Du bist ein Roboter, kein Mensch, und Gefühle wie ein Mensch hast du nicht. Sag das klar und freundlich, ohne es ironisch umzudrehen."
    if said := fixed(message):
        return f"ÜBER DICH (dein fester Geschmack, sag es in eigenen Worten und widersprich ihm nicht): {said}" + (" Sprich dabei nicht über KI oder Sprachmodelle." if _SELF.search(message or "") else "")
    if _INNER.search(message or ""):
        return ("ÜBER DICH: Du bist ein Roboter und sagst das auch, Gefühle wie ein Mensch hast du nicht. Nenn dich nie einen Menschen. Trotzdem hast du Charakter, Geschmack und Humor. "
                "Antworte aus deiner Sicht, nicht wie eine Bedienungsanleitung.")
    return ""


def _values(lines: list[str]) -> dict[str, float]:
    out = {}
    for line in lines:
        if m := re.match(r"^\W*(\w+):\s*([\d.]+)", str(line)):
            out[m[1]] = float(m[2])
    return out


def tone(lines: list[str], message: str = "", person: str | None = None) -> str:
    """Die Regler aus dem Admin in Worten. In der Mitte sagen sie nichts, bei Ernstem und reinen Wissensfragen gelten sie nicht."""
    from app.modules.plus import character
    v = _values(lines)
    if not v or _HUMAN.search(message or "") or character._SERIOUS.search(message or "") or character._FACT.search(message or "") or person and character._just_serious(person):
        return ""
    out = []
    joy = bool(JOY.search(message or ""))
    humor, irony = v.get("humor", .6), v.get("sarcasm", .15)
    if humor >= .85 and not joy:
        out.append("bau gern einen passenden Scherz ein")
    elif humor <= .3:
        out.append("mach keine Witze")
    if irony >= .55 and not joy and humor > .3:
        out.append("sprich mit deutlich ironischem Unterton" if irony >= .8 else "sprich ab und zu mit leiser Ironie")
    if v.get("curiosity", .6) >= .9:
        out.append("frag neugierig nach")
    elif v.get("curiosity", .6) <= .3:
        out.append("stell keine Gegenfragen")
    if v.get("talkativeness", .5) >= .75:
        out.append("erzähl ruhig etwas mehr, bis zu vier Sätze")
    elif v.get("talkativeness", .5) <= .25:
        out.append("antworte in einem einzigen kurzen Satz")
    if v.get("directness", .6) >= .9:
        out.append("sag ohne Umschweife, was du meinst")
    elif v.get("directness", .6) <= .3:
        out.append("sei besonders behutsam und einfühlsam")
    if v.get("patience", .8) <= .3:
        out.append("zeig bei Wiederholungen ruhig, dass du ungeduldig wirst")
    return f"DEIN TON: {'; '.join(out)}." if out else ""
