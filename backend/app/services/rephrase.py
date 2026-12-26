"""Sätze vor der Verarbeitung glätten: klein getippte Orte großschreiben, gleichbedeutende Fragen vereinheitlichen.

Aus der App kommt vieles klein geschrieben. „wie spät ist es in new york“ bekam die Uhrzeit von hier, „und nach kiel“ einen
Tabellenplatz: Ein Ort ist für die festen Antworten am großen Anfangsbuchstaben zu erkennen (Testlauf 26.12.2026)."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_NO_PLACE = frozenset("""der die das den dem des ein eine einem einen einer eines mein meine meinem meinen meiner unser unsere unserem unseren unserer hause haus hier da dort dahin draußen drinnen oben unten links rechts vorne hinten
 heute morgen gestern übermorgen vorgestern später gleich bald jetzt nachher eben dann danach mittag mittags abends abend nacht früh ende anfang mitternacht sonntag montag dienstag mittwoch donnerstag freitag samstag wochenende woche wochen
 ostern pfingsten weihnachten silvester neujahr januar februar märz april mai juni juli august september oktober november dezember zu zum zur mir dir uns euch ihm ihr ihnen allem allen alles etwas nichts welchem welcher
 wie was wo zwei drei vier fünf sechs sieben acht neun zehn elf zwölf zwanzig dreißig halb viertel ganz echt wirklich ordnung bar rot grün blau euro prozent grad stunden minuten arbeit schule kita bett sicht gefahr urlaub
 englisch spanisch französisch italienisch dänisch deutsch türkisch polnisch schwedisch fahrenheit celsius gramm kilo meter kilometer betrieb zukunft kürze ruhe frieden etwa rund ca mindestens höchstens maximal
 allein selbst innen außen vorn überall nirgendwo deutschland der küche küche bad flur keller garage garten wohnzimmer schlafzimmer esszimmer kinderzimmer büro strom sonne wind regen fleisch milch zucker""".split())
_AFTER = re.compile(r"\b(?P<p>nach|bis(?:\s+nach)?|in|aus)\s+(?P<x>[a-zäöüß][a-zäöüß-]{2,})(?:\s+(?P<y>[a-zäöüß]{3,}))?", _I)
_TWO = {"new", "bad", "sankt", "san", "los", "las", "rio", "st", "sao", "santa", "el", "le", "la", "hong", "tel", "kuala", "buenos", "abu"}
_DAYS = re.compile(r"\b(?:mon|diens|donners|frei|sams|sonn)tag\b|\bmittwoch\b|\b(?:wochenende|silvester|ostern|pfingsten|weihnachten|heiligabend|neujahr)\b")


def _cap(word: str) -> str:
    return "-".join(w[:1].upper() + w[1:] for w in word.split("-"))


def places(text: str) -> str:
    """Nur bei durchgehend klein getippten Sätzen; sonst hat die Person selbst groß geschrieben."""
    if re.search(r"[A-ZÄÖÜ]", text[1:]):
        return text

    def up(m: re.Match[str]) -> str:
        x, y = m["x"], m["y"]
        if x.lower() in _NO_PLACE:
            return m.group(0)
        head = text[m.start():m.start("x")]
        if y and x.lower() in _TWO:
            return f"{head}{_cap(x)} {_cap(y)}"
        return f"{head}{_cap(x)}{m.group(0)[m.end('x') - m.start():]}"
    return _DAYS.sub(lambda m: _cap(m.group(0)), _AFTER.sub(up, text))


_SAME = (
    (re.compile(r"^\W*(?:erika\W+)?in\s+wie\s*vielen\s+(?P<u>tagen|wochen)\s+(?:ist|haben\s+wir|beginnt)\s+(?P<x>[\wäöüß. ]{4,40}?)\W*$", _I), lambda m: f"Wie viele {'Wochen' if m['u'].lower() == 'wochen' else 'Tage'} sind es noch bis {m['x']}?"),
    (re.compile(r"^\W*(?:erika\W+)?(?:haben\s+wir|gibt\s+es|ist|sind|steht|stehen)\s+(?:(?:hier|noch|gerade|irgendwo|irgendwelche|ein|zu\s*hause)\s+)*(?P<x>fenster|türen?)\s+(?:(?:noch|gerade|irgendwo)\s+)*(?:offen|auf|geöffnet)\W*$", _I),
     lambda m: "Welche Türen sind offen?" if m["x"].lower().startswith("tür") else "Welche Fenster sind offen?"),
)


def smooth(text: str) -> str:
    t = " ".join((text or "").split())
    if not t or len(t) > 200:
        return text
    out = places(t)
    for rx, say in _SAME:
        if m := rx.match(out):
            return say(m)
    return out if out != t else text
