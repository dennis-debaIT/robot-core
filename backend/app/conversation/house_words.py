"""Wörter, die ständig in Befehlen vorkommen und deshalb kein Interesse belegen.

Wer oft „Licht im Arbeitszimmer aus“ sagt, interessiert sich nicht für das Arbeitszimmer.
"""
from __future__ import annotations

import re

_ROOM = re.compile(r"^(?:\w*zimmer|\w*küche|bad|badezimmer|flur|diele|keller|dachboden|hwr|hauswirtschaftsraum|büro|\w*klo|\w*wc|toilette|"
                   r"balkon|terrasse|garage|\w*raum|treppe\w*|haus|wohnung)$", re.IGNORECASE)
_DO = re.compile(r"^(?:(?:aus|ein|an|ab|um)?(?:schalten|machen|stellen|drehen)|(?:los|vor)?(?:schicken|fahren|lesen)|(?:staub)?saugen|wischen|putzen|dimmen|stoppen|starten|erinnern|verschieben|löschen|eintragen)$", re.IGNORECASE)
_COMMAND = frozenset("""wetter temperatur regen licht lichter lampe lampen beleuchtung timer wecker termin termine kalender einkaufsliste liste
notiz notizen erinnerung erinnerungen tabelle tabellenplatz spielstand punktestand spieltag ergebnis roboter saugroboter staubsauger sauger akku batterie
ladestand strom verbrauch radio musik lied sender rezept rezepte spiel spiele witz witze uhrzeit datum müll mülltonne tonne internet nachricht nachrichten
aufgabe aufgaben auto wagen fahrzeug reichweite kilometer laden szene display update status drucker prozent minuten stunden geburtstag geburtstage erika""".split())


def is_house_word(topic: str) -> bool:
    low = " ".join(str(topic or "").lower().split())
    if not low or low in _COMMAND or _ROOM.match(low) or _DO.match(low):
        return True
    return low in _names()


def _names() -> set[str]:
    """Namen von Räumen, Robotern und Autos aus der gespeicherten Konfiguration."""
    out: set[str] = set()
    try:
        from app.brain.command_tool import _house
        robots, scenes, cars = _house()
        labels = [n for n, _ in robots] + [r for _, rs in robots for r in rs] + scenes + cars
        for label in labels:
            low = label.lower()
            out |= {low, *(w for w in low.split() if len(w) > 3)}
    except Exception:  # noqa: BLE001
        pass
    return out


def clean_facts(facts: list[dict]) -> list[dict]:
    """Gelernte „Interessen“ ohne Haus- und Befehlswörter (nur Anzeige, gespeichert bleibt alles)."""
    return [f for f in facts or [] if f.get("trait_type") != "interest" or not is_house_word(str(f.get("value") or ""))]
