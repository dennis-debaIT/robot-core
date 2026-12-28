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


def _ask(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"^\W*(?:erika\W+)?(?:bitte\s+)?(?:{pattern})(?:\s+(?:bitte|eigentlich|denn))?\W*$", _I)


_SAME = (
    (re.compile(r"^\W*(?:erika\W+)?in\s+wie\s*vielen\s+(?P<u>tagen|wochen)\s+(?:ist|haben\s+wir|beginnt)\s+(?P<x>[\wäöüß. ]{4,40}?)\W*$", _I), lambda m: f"Wie viele {'Wochen' if m['u'].lower() == 'wochen' else 'Tage'} sind es noch bis {m['x']}?"),
    (re.compile(r"^\W*(?:erika\W+)?(?:haben\s+wir|gibt\s+es|ist|sind|steht|stehen)\s+(?:(?:hier|noch|gerade|irgendwo|irgendwelche|ein|zu\s*hause)\s+)*(?P<x>fenster|türen?)\s+(?:(?:noch|gerade|irgendwo)\s+)*(?:offen|auf|geöffnet)\W*$", _I),
     lambda m: "Welche Türen sind offen?" if m["x"].lower().startswith("tür") else "Welche Fenster sind offen?"),
    # Probelauf 28.12.2026: gleiche Bedeutung, andere Worte
    (_ask(r"wie\s*viel\s+strom\s+(?:machen|produzieren|erzeugen)\s+wir(?:\s+(?:gerade|jetzt|aktuell|im\s+moment))*"), lambda m: "Wie viel Strom erzeugt die Solaranlage gerade?"),
    (_ask(r"(?:haben|hab)\s+(?:wir|ich)\s+heute\s+(?P<w>mehr|weniger)\s+(?:strom\s+)?(?:erzeugt|produziert|geerntet)\s+als\s+gestern"), lambda m: f"Hat die Solaranlage heute {m['w']} geliefert als gestern?"),
    (_ask(r"wie\s*viel\s+(?:strom\s+)?(?:verbrauchen|brauchen)\s+wir\s+(?:(?:so|denn|etwa|ungefähr|im\s+(?:schnitt|durchschnitt)|durchschnittlich|normalerweise|am|pro)\s+)*tag(?:\s+(?:im\s+(?:schnitt|durchschnitt)|durchschnittlich))?"
          r"|wie\s+hoch\s+ist\s+(?:unser|der)\s+(?:(?:durchschnittliche|tägliche)\s+)*(?:tagesverbrauch|stromverbrauch\s+(?:am|pro)\s+tag)(?:\s+im\s+(?:schnitt|durchschnitt))?"), lambda m: "Wie viel Strom haben wir in den letzten 30 Tagen verbraucht?"),
    (_ask(r"was\s+(?:zahlen|bezahlen)\s+wir\s+(?:dieses\s+jahr|im\s+jahr|in\s+diesem\s+jahr)\s+(?:insgesamt\s+)?für\s+(?:den\s+)?strom"), lambda m: "Muss ich Strom nachzahlen?"),
    (_ask(r"wie\s*viel\s+(?:sprit|benzin|diesel)\s+(?:ist|hat)\s+(?:(?:denn|noch)\s+)*(?:(?:in|im)\s+)?(?:(?:dem|der|den)\s+)?(?P<x>[\wäöüß-]+)(?:\s+(?:noch|drin|im\s+tank))*"), lambda m: f"Wie voll ist der Tank vom {m['x']}?"),
    (_ask(r"wie\s+wird\s+es\s+(?:denn\s+)?(?P<w>(?:nächste|kommende|diese)\s+woche|(?:am|nächstes)\s+wochenende)"), lambda m: f"Wie wird das Wetter {m['w']}?"),
    (_ask(r"(?:wird|ist)\s+es\s+(?P<w>(?:nächste|kommende|diese)\s+woche|am\s+wochenende|am\s+\w+tag|morgen|heute)\s+(?:schön|gut|gutes\s+wetter|schönes\s+wetter)"), lambda m: f"Wie wird das Wetter {m['w']}?"),
    (_ask(r"wie\s+hell\s+ist\s+(?:es\s+)?(?:(?:das|im|in\s+der|die|der)\s+)(?P<x>\w*zimmer|bad|flur|büro|küche|keller)"), lambda m: f"Wie hell ist das Licht {'in der' if m['x'].lower() == 'küche' else 'im'} {_cap(m['x'])}?"),
    (_ask(r"wie\s+weit\s+ist\s+(?:der|mein)\s+(?:3d-?\s?)?(?:druck|drucker)|wann\s+ist\s+(?:der|mein)\s+(?:3d-?\s?)?druck\s+fertig|wie\s+lange\s+(?:dauert|braucht)\s+der\s+(?:3d-?\s?)?druck(?:er)?\s+noch"), lambda m: "Wann ist der Drucker fertig?"),
    (_ask(r"was\s+(?:soll|darf|muss)\s+ich\s+(?:heute\s+)?nicht\s+vergessen|woran\s+(?:soll|muss)\s+ich\s+(?:noch\s+|heute\s+)*denken"), lambda m: "Welche Erinnerungen habe ich?"),
    (_ask(r"was\s+(?:brauchen|müssen)\s+wir\s+(?:noch\s+|alles\s+)*(?:vom|beim|zum|für\s+den)\s+(?:einkaufen|einkauf|supermarkt)(?:\s+(?:holen|kaufen|mitnehmen|mitbringen))?"), lambda m: "Was steht auf der Einkaufsliste?"),
    (_ask(r"hat\s+(?P<x>[A-ZÄÖÜ][\wäöüß-]+)\s+(?P<d>heute|morgen|übermorgen|am\s+\w+)\s+(?:frei|zeit|was\s+vor|etwas\s+vor)"), lambda m: f"Welche Termine hat {m['x']} {m['d']}?"),
    (_ask(r"(?:soll|muss)\s+ich\s+(?:lieber\s+)?(?:heute\s+oder\s+(?:erst\s+)?morgen|jetzt\s+oder\s+(?:später|morgen|heute\s+abend))\s+tanken"), lambda m: "Wann soll ich tanken?"),
    (_ask(r"kann\s+ich\s+(?:morgen\s+|heute\s+)?mit\s+(?:dem|der)\s+(?P<x>[\wäöüß-]+)\s+(?:morgen\s+|heute\s+)?(?P<y>(?:nach|bis)\s+[\wäöüß-]+(?:\s+und\s+(?:wieder\s+)?zurück)?)\s+(?:fahren|kommen)"), lambda m: f"Reicht der Akku vom {m['x']} {re.sub(r'^nach', 'bis', m['y'], flags=_I)}?" if m["x"].lower() not in ("bus", "bahn", "zug", "rad", "fahrrad") else m[0]),
    (_ask(r"lies\s+(?:mir\s+)?(?:bitte\s+)?die\s+(?P<n>erste|zweite|dritte|letzte)\s+(?:meldung|nachricht|schlagzeile)(?:\s+vor)?"), lambda m: f"Was steht in der {m['n']}n Meldung?"),
    (_ask(r"(?:eine\s+)?neue\s+notiz\s*[:,–-]?\s+(?P<x>\S.{3,})"), lambda m: f"Notiere: {m['x']}"),
    (_ask(r"(?:einen\s+)?wecker\s+(?P<x>(?:morgen\s+(?:früh\s+)?|heute\s+)?(?:um|auf|für)\s+\S.*)"), lambda m: f"Stell einen Wecker {m['x']}"),
    (_ask(r"(?:setz|pack|schreib|tu)\w*\s+(?:(?:mir|uns|bitte|noch)\s+)*(?:für\s+(?:die|den|das|unsere)\s+[\wäöüß-]+\s+)(?P<x>.+?)\s+(?:drauf|dazu|auf\s+die\s+(?:einkaufs)?liste)"), lambda m: f"Setz {m['x']} auf die Einkaufsliste"),
    (re.compile(r"^\W*(?P<a>(?=.*\b(?:saug|wisch|putz|reinig|mach)\w*\b)(?!.*\b(?:um|erinner\w*|timer)\b).*?)\s+nach\s+dem\s+(?:mittag|abend)?(?:essen|frühstück|kochen|brot)\b(?P<b>.*\b(?:sauber|sauger|saugen|wischen|putzen)\b.*|)\W*$", _I),
     lambda m: f"{m['a']}{m['b']} heute Abend" if re.search(r"\b(?:saug|wisch|putz|reinig|sauber)", m[0], _I) and not re.search(r"licht|radio|\?", m[0], _I) else m[0]),
)


_WHOLE = r"(?:schick|send|lass)\w*\s+(?:bitte\s+)?alle\s+(?:saug)?roboter\s+(?:los|saugen|putzen|fahren)|starte?\s+alle\s+(?:saug)?roboter|saug\w*\s+(?:bitte\s+)?(?:alles|überall|das\s+(?:ganze|komplette)\s+haus|die\s+ganze\s+wohnung)"
_SAME += (
    # Probelauf 28.12.2026, zweite Runde
    (_ask(_WHOLE), lambda m: "Saug alle Räume"),
    (_ask(r"(?:läuft|fährt|saugt|putzt|arbeitet)\s+(?:(?:gerade|jetzt|noch)\s+)*(?:ein|irgendein)\s+(?:saug)?roboter(?:\s+gerade)?|was\s+(?:machen|tun)\s+(?:(?:gerade|denn)\s+)*(?:die|unsere)\s+(?:saug)?roboter(?:\s+(?:gerade|jetzt|so))*"), lambda m: "Wo sind die Roboter?"),
    (_ask(r"wo\s+hat\s+(?P<x>[\wäöüß-]+)\s+(?P<d>heute|gestern)\s+(?:schon\s+)?(?P<v>gesaugt|gewischt|geputzt)"), lambda m: f"Welche Räume hat {m['x']} {m['d']} {m['v']}?"),
    (_ask(r"wie\s*viel\s+strom\s+(?:kaufen|ziehen|beziehen|holen|brauchen)\s+wir\s+(?:(?:gerade|jetzt|aktuell|im\s+moment)\s+)+(?:ein|dazu|zu|aus\s+dem\s+netz|vom\s+netz)"
          r"|wie\s*viel\s+strom\s+kommt\s+(?:gerade|jetzt|aktuell)\s+(?:aus\s+dem|vom)\s+netz|wie\s+hoch\s+ist\s+(?:gerade\s+|aktuell\s+)?(?:der|unser)\s+(?:aktuelle\s+)?netzbezug(?:\s+(?:gerade|jetzt|aktuell))?"
          r"|kommt\s+(?:der|unser)\s+strom\s+(?:gerade|jetzt|aktuell)\s+(?:von\s+der\s+sonne|vom\s+dach|aus\s+dem\s+netz|von\s+der\s+solaranlage)|reicht\s+die\s+sonne\s+(?:gerade|jetzt)\s+für\s+(?:das\s+(?:ganze\s+)?haus|alles)"), lambda m: "Wie viel Strom verbrauchen wir gerade?"),
    (_ask(r"was\s+(?:ist|haben\s+wir|steht)\s+im\s+(?P<x>januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)(?:\s+(?:so|los|alles|an))*"), lambda m: f"Welche Termine haben wir im {_cap(m['x'])}?"),
    (_ask(r"wann\s+(?:bin\s+ich|habe?\s+ich)\s+(?P<d>heute|morgen)\s+(?:fertig|feierabend|schluss|frei)"), lambda m: f"Welche Termine habe ich {m['d']}?"),
    (_ask(r"wie\s*viele?\s+(?:sachen|artikel|dinge|einträge|teile)\s+(?:stehen|sind)\s+(?:(?:noch|gerade)\s+)*auf\s+der\s+(?:einkaufs)?(?:liste|zettel)"), lambda m: "Was steht auf der Einkaufsliste?"),
    (_ask(r"(?:(?:wir|ich)\s+(?:haben|habe|hab)\s+)?alles\s+(?:eingekauft|gekauft|besorgt)"), lambda m: "Leere die Einkaufsliste"),
    (_ask(r"(?:schreib|setz|pack)\w*\s+(?:bitte\s+)?auf\s+(?:die|den|unsere)\s+(?:einkaufs)?(?:liste|zettel)\s*[:,–-]?\s+(?P<x>[^?]{2,60})"), lambda m: f"Setz {m['x']} auf die Einkaufsliste"),
    (_ask(r"(?:setz|pack|schreib)\w*\s+(?P<x>[^?]{2,60}?),?\s+(?:aber|und)\s+keine?n?\s+[\wäöüß-]+\s+auf\s+(?:die|den|unsere)\s+(?:einkaufs)?(?:liste|zettel)"), lambda m: f"Setz {m['x']} auf die Einkaufsliste"),
    (_ask(r"(?:setz|schreib|pack)\w*\s+(?:(?:bitte|noch)\s+)*(?P<x>(?!das\b|es\b|sie\b|die\s+sachen\b|noch\b)[^?:]{2,60}?)\s+(?:mit\s+)?drauf"), lambda m: f"Setz {'noch ' if re.search(r'\bnoch\b', m[0], _I) else ''}{m['x']} auf die Einkaufsliste"),
    (_ask(r"(?:hat|ist)\s+(?P<n>[\wäöüß-]+)\s+(?:(?:mit\s+)?(?P<a>das|die|den|dem|der)\s+|im\s+)(?P<y>[\wäöüß-]*zimmer|bad|flur|büro|küche|diele)\s+(?:(?:heute|schon)\s+)*fertig"), lambda m: f"Wann hat {_cap(m['n'])} zuletzt {'die' if m['y'].lower() in ('küche', 'diele') else 'den' if m['y'].lower() == 'flur' else 'das'} {_cap(m['y'])} gesaugt?"),
    (_ask(r"(?P<x>im|in\s+der)\s+(?P<y>[\wäöüß-]*zimmer|bad|flur|büro|küche|keller|diele)\s+ist\s+es\s+(?:mir\s+)?(?:viel\s+)?zu\s+hell"), lambda m: f"Mach das Licht {m['x'].lower()} {_cap(m['y'])} dunkler"),
    # ohne Richtung heißt „um eine Stunde verschieben“ später
    (re.compile(r"^\W*(?P<a>(?:erika\W+)?(?:bitte\s+)?(?:verschieb|verleg)\w*\s+(?!.*\b(?:timer|wecker|alarm|erinnerung)\b).+?\s+um\s+(?:\d{1,3}|ein\w*(?:\s+halbe)?|zwei|drei|vier|fünf|zehn|fünfzehn|zwanzig|dreißig)\s+(?:minuten?|stunden?|viertelstunde|tage?|wochen?))\W*$", _I), lambda m: f"{m['a']} später"),
)


_CAR = r"(?P<x>(?:(?:das|den|die|mein|meinen|unser|unseren)\s+)?(?!nur\b|bitte\b)[\wäöüß-]+)"
_SAME += (
    # Probelauf 28.12.2026, dritte Runde
    (_ask(r"was\s+(?:muss|soll)\s+(?:diese\s+woche|heute|noch|alles|\s)+\s*(?:geputzt|gemacht|erledigt)\s+werden"), lambda m: "Welche Aufgaben sind diese Woche dran?"),
    (_ask(r"wer\s+hat\s+(?:mir|uns)\s+(?:gerade\s+|heute\s+)?geschrieben|(?:hat|haben)\s+(?:mir\s+|uns\s+)?(?:jemand|wer)\s+(?:mir\s+|uns\s+)?(?:eine|irgendeine|was|etwas)\s*(?:nachricht\s+)?(?:hinterlassen|geschickt|geschrieben)"), lambda m: "Habe ich neue Nachrichten?"),
    (_ask(r"wer\s+hat\s+(?P<d>gestern|am\s+(?:freitag|samstag|sonntag|wochenende|\w+tag))\s+(?:alles\s+)?gewonnen"), lambda m: f"Wie sind die Spiele {m['d']} ausgegangen?"),
    (_ask(rf"lad\w*\s+{_CAR}\s+(?:nur\s+)?(?:mit|bei|aus)\s+(?:der\s+|dem\s+)?(?:eigenem\s+)?(?:sonnenstrom|solarstrom|pv-?strom|sonnenenergie)"), lambda m: f"Lade {m['x']} nur bei Sonne"),
    (_ask(r"lad\w*\s+(?:bitte\s+)?nur\s+(?:mit|bei|aus)\s+(?:der\s+|dem\s+)?(?:eigenem\s+)?(?:sonnenstrom|solarstrom|pv-?strom|sonnenenergie|sonne)"), lambda m: "Lade das Auto nur bei Sonne"),
    # „bis 7 Uhr voll“: jetzt anfangen, nicht erst um 7
    (_ask(rf"(?:lad|mach)\w*\s+{_CAR}\s+bis\s+(?:(?:morgen|heute|früh|abend|mittag|spätestens)\s+)*(?:um\s+)?\d{{1,2}}(?:[:.]\d{{2}})?(?:\s*uhr)?(?:\s+früh)?\s+(?:ganz\s+)?voll(?:\s+auf)?"), lambda m: f"Lade {m['x']}"),
    (_ask(r"wann\s+war\s+(?P<d>heute|gestern)\s+(?:der|unser)\s+(?:höchste|größte)\s+(?:strom)?verbrauch"), lambda m: f"Wann haben wir {m['d']} am meisten Strom verbraucht?"),
    (_ask(r"schreib\w*\s+(?:bitte\s+)?(?P<n>[A-ZÄÖÜ][\wäöüß-]+)\s*[,:]\s*(?P<x>(?:ich|wir|bitte|bring|komm|kauf|ruf|das|dass)\b.{3,120})"), lambda m: f"Schick {m['n']} eine Nachricht: {_cap(m['x'])}"),
    (_ask(r"wie\s*viele?\s+(?:kilometer|km)\s+hat\s+(?P<a>der|die|das|mein|unser)\s+(?P<x>[A-ZÄÖÜ][\wäöüß-]+)(?:\s+(?:drauf|runter|gelaufen|auf\s+dem\s+tacho))?"), lambda m: f"Wie viele Kilometer ist {m['a']} {m['x']} gelaufen?"),
    (_ask(r"wo\s+ist\s+(?P<x>[A-ZÄÖÜ][\wäöüß-]+)\s+(?:gerade|jetzt|eigentlich)"), lambda m: f"Wo ist {m['x']}?"),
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
