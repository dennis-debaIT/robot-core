"""„Möchtest du, dass ich dir die Öffnungszeiten heraussuche?“ — „wenn das geht“: Dann wird auch gesucht.

Das Modell bot es an, sagte nach dem Ja aber nur „ich schaue mal nach“ und rief nichts auf; übrig blieb
„Das weiß ich gerade leider nicht.“ (26.12.2026). Jetzt baut Code aus Angebot und Thema die Suchanfrage."""
from __future__ import annotations

import re

_I = re.IGNORECASE
_ASKS = re.compile(r"\b(?:soll|kann|darf|könnte)\s+ich\b|\b(?:möchtest|willst|magst|soll|wollen|hättest)\s+(?:du|ihr|wir)\b|\bdass\s+ich\b", _I)
_LOOK = re.compile(r"\b(?:(?:her)?aus(?:zu)?such\w*|rausuch\w*|raussuch\w*|such\w*|nach(?:zu)?(?:schau|seh|schlag|guck|les)\w*|recherchier\w*|heraus(?:zu)?find\w*|rausfind\w*|googel\w*|informier\w*)\b"
                   r"|\b(?:schaue?|sehe?|gucke?|schlage?)\b.*\bnach\b|\b(?:im\s+(?:internet|netz|web)|online)\b", _I)
# Das steht nicht im Internet, sondern im Haus; dafür hat Erika eigene Antworten
_HOME = re.compile(r"\b(?:kalender\w*|termin\w*|einkaufs\w*|liste|notiz\w*|timer|wecker|erinner\w*|licht\w*|lampe\w*|akku\w*|speicher\w*|verbrauch\w*|solar\w*|pv\S*|strom\w*|roboter\w*|sauger\w*|"
                   r"heizung\w*|türen?|fenster|kamera\w*|müll\w*|tonne\w*|wetter\w*|regen\w*|temperatur\w*|reichweite|kilometerstand|hausaufgabe\w*|schlüssel|brille|handy)\b", _I)
_STOP = frozenset("""soll sollen kann darf könnte ich du ihr wir uns euch dir dich mir mich möchtest willst magst wollen hättest dass gern gerne mal kurz schnell noch einfach vielleicht eben auch gleich
 jetzt dafür dazu darüber davon damit danach dort da hier dabei etwas was mehr genau genaue genauen genauere genaueren genauer aktuelle aktuellen aktueller passende passenden ein eine einen einem einer eines der die das den dem des
 für zu zum zur nach über von vom im in am an auf aus bei mit um ob und oder aber denn doch ja nein ist sind hat haben gibt es sie er nicht internet netz web online heraus raus finden suchen
 informationen infos info details möglich wäre ok okay bitte lust stattdessen anderes zeit heraussuchen raussuchen nachsehen nachschauen nachschlagen nachgucken recherchieren herausfinden rausfinden googeln
 schaue schau sehe seh gucke guck suche such schlage informiere informieren wenn falls wann wo wie wer welche welcher welches welchen öffnet geöffnet
 will wollte wollten würde würden werde werden wird gehe gehen geht fahre fahren besuchen machen mache schauen gucken eigentlich wohl eher später ganz so mein meine meinen unser unsere unseren ins beim überlege überlegen am""".split())
_KEEP = {"öffnet": "Öffnungszeiten", "geöffnet": "Öffnungszeiten"}
_DAY = re.compile(r"\b(?:heute|morgen|übermorgen|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|wochenende)\b", _I)


def _words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[\wäöüß][\wäöüß.&-]*", text or ""):
        w = _KEEP.get(w.lower(), w).strip(".-")
        if w and (w.lower() not in _STOP) and not _LOOK.fullmatch(w) and w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out


def query(reply: str, said: list[str]) -> str | None:
    """Suchanfrage zu Erikas letztem Angebot oder None. ``said``: Sätze der Person davor, neueste zuerst."""
    questions = re.findall(r"[^.!?]*\?", " ".join((reply or "").split()))
    offer = questions[-1].strip() if questions else ""
    if not offer or not _ASKS.search(offer) or not _LOOK.search(offer) or _HOME.search(offer):
        return None
    words = _words(offer)
    day = next((w for w in words if _DAY.fullmatch(w)), None)
    words = [w for w in words if not _DAY.fullmatch(w)]
    have = {w.lower() for w in words}
    for text in said[:3]:                  # „ja“ und „heute nicht“ sagen nichts, dann zählt der Satz davor
        topic = [w for w in _words(text) if not _DAY.fullmatch(w)]
        if topic:
            if len(topic) <= 8 and not _HOME.search(text):
                nouns = [w for w in topic if w[:1].isupper()]        # „koche“ hilft der Suche nicht, „Kürbis“ schon
                words += [w for w in (nouns if words and nouns else topic) if w.lower() not in have]
            break
    if not words:
        return None
    return " ".join((words + ([day] if day else []))[:10])
