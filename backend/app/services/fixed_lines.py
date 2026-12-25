"""Feste Meldungstexte in mehreren Fassungen, für Haushalte ohne Sprachmodell und für den Fall, dass es gerade fehlt.

Ohne sie stand auf dem Display jedes Mal derselbe Satz. Alle Zahlen und Namen kommen vom Aufrufer; hier wird nichts hinzugefügt."""
from __future__ import annotations

from typing import Any

LINES: dict[str, list[str]] = {
    "fuel_low": ["{label} ist gerade günstig: {price} Euro pro Liter{at}, etwa {cents} Cent unter dem Wochenschnitt.",
                 "Tanken lohnt sich jetzt: {label} kostet{at} {price} Euro pro Liter, so wenig wie die ganze Woche nicht.",
                 "Gut zu wissen: {label} liegt{at} bei {price} Euro pro Liter, das ist der tiefste Stand der Woche.",
                 "Wer tanken muss: {price} Euro pro Liter {label}{at}, rund {cents} Cent weniger als im Schnitt."],
    "fuel_near_low": ["{label}: aktuell {price} Euro pro Liter, nahe dem Wochentief.", "{label} kostet gerade {price} Euro pro Liter, viel tiefer lag der Preis diese Woche nicht.",
                      "Kein schlechter Moment zum Tanken: {label} steht bei {price} Euro pro Liter."],
    "fuel_high": ["{label}: aktuell {price} Euro pro Liter, spürbar teurer als der Wochentiefstwert.", "{label} ist mit {price} Euro pro Liter gerade eher teuer. Wer kann, wartet noch.",
                  "Tanken hat Zeit, wenn es geht: {label} kostet im Moment {price} Euro pro Liter."],
    "pv_surplus": ["Die Solaranlage liefert gerade {watt} Watt mehr, als ihr braucht. Ein guter Moment für Waschmaschine oder Geschirrspüler.", "{watt} Watt Sonnenstrom sind gerade übrig, das reicht gut für ein größeres Gerät.",
                   "Gerade gehen {watt} Watt ins Netz. Wer noch waschen oder spülen will: jetzt.", "Überschuss auf dem Dach: {watt} Watt. Passt gut für alles, was viel Strom zieht."],
    "weather": ["Morgen: {what}, {low} bis {high} Grad.{tip}", "Für morgen ist {what} angesagt, bei {low} bis {high} Grad.{tip}", "Das Wetter morgen: {what}, zwischen {low} und {high} Grad.{tip}"],
    "robot_note": ["{label} ist fertig. Hinweis: {why}.", "{label} hat seine Runde beendet und meldet: {why}.", "Runde geschafft. {label} meldet noch: {why}."],
    "robot_problem": ["{label} braucht Hilfe: {why}.", "{label} meldet: {why}.", "Bitte einmal nach {label} sehen: {why}.", "{label} kommt nicht weiter: {why}."],
    "vehicle_charged": ["{label} ist fertig geladen, der Akku steht bei {pct} Prozent. Das Kabel steckt noch.", "{label}: Laden beendet bei {pct} Prozent, noch eingesteckt.", "{pct} Prozent im Akku: {label} lädt nicht mehr und kann abgesteckt werden."],
    "vehicle_low": ["{label} hat nur noch {pct} Prozent Akku und lädt gerade nicht.", "{label} steht bei {pct} Prozent. Vor der nächsten Fahrt besser anstecken.", "Der Akku wird knapp: {label} hat noch {pct} Prozent und hängt nicht am Laden."],
    "appliance": ["{name} ist fertig{dur}.", "Fertig: {name}{dur}.", "{name} hat das Programm beendet{dur}.", "{name} ist durch{dur} und kann ausgeräumt werden."],
    "appointment": ["Gleich steht ein Termin an: {title} um {time} Uhr.", "Nicht vergessen: {title} beginnt um {time} Uhr.", "Um {time} Uhr geht es los: {title}.", "Kleine Erinnerung: {title}, {time} Uhr."],
}


def say(kind: str, key: str = "", **values: Any) -> str:
    """Eine Fassung, die zuletzt nicht dran war; der Verlauf liegt in der Datenbank und übersteht Neustarts."""
    from app.services import narration
    options = LINES[kind]
    history = f"fixed:{kind}:{key}" if key else f"fixed:{kind}"
    try:
        used = narration.recent(history, limit=len(options) - 1)
    except Exception:  # noqa: BLE001
        used = []
    import random
    template = random.choice([o for o in options if o not in used] or options)
    try:
        narration.record(history, template)
    except Exception:  # noqa: BLE001 — Abwechslung ist Beiwerk, die Meldung nicht
        pass
    return template.format(**values)


def weather_tip(low: Any, high: Any, rain: Any) -> str:
    """Ein praktischer Satz, nur aus den Werten: erst Glätte, dann Regen, Kälte, Hitze."""
    try:
        low, high, rain = float(low), float(high), float(rain or 0)
    except (TypeError, ValueError):
        return ""
    if low <= 0 and rain > 0:
        return " Es kann glatt werden."
    if rain >= 1:
        return " Schirm nicht vergessen."
    if low <= 0:
        return " Morgens muss man vielleicht kratzen."
    if high <= 5:
        return " Zieht euch warm an."
    return " Viel trinken nicht vergessen." if high >= 28 else ""
