"""Prüft Erikas Antwort satzweise, bevor sie gesprochen wird.

Sprachmodelle sagen gern „Milch steht auf der Liste“ oder „Ich schaue mal nach“, ohne das
Werkzeug aufzurufen. Der ``Gate`` hält ab so einem Satz alles zurück. Folgt der
Werkzeugaufruf doch noch, wird der Text freigegeben; sonst entscheidet der Aufrufer
(``robot_core``): Aktion nachholen, wenn die Person sie wollte, oder den Satz weglassen.
"""
from __future__ import annotations

import re
from typing import Any, Callable

_OBJ = (
    ("einkaufsliste_hinzufuegen", r"einkaufsliste|einkaufszettel|\bliste\b"),
    ("timer_setzen", r"timer|wecker"),
    ("erinnerung_setzen", r"erinner"),
    ("termin_eintragen", r"termin|kalender"),
    ("licht_schalten", r"licht|lampe|beleucht"),
    ("notiz_speichern", r"notiz|notier|aufgeschrieben|schreib"),
    ("hausaufgabe_erledigt", r"hausaufgabe|erledigte\w*\s+aufgabe|aufgabe\w*\b.*\berledigt"),
    ("faden_merken", r"\bmerk|gemerkt"),
)
_DONE = (r"gestellt|gesetzt|eingestellt|eingetragen|eingeschaltet|ausgeschaltet|angeschaltet|angemacht|ausgemacht|"
         r"gedimmt|angelegt|erstellt|hinzugefügt|notiert|gespeichert|gestartet|aktiviert|vermerkt|aufgeschrieben|geschrieben|gemerkt|"
         r"erledigt|beendet|gestoppt|angehalten|angehen\s+lassen|angelassen|angepasst|beleuchtet|heller gemacht|dunkler gemacht")
_PERFECT = re.compile(rf"\b(?:ich\s+hab(?:e)?|hab(?:e)?\s+ich|hab(?:e)?\s+(?:dir|es|das))\b.*\b(?:{_DONE})\b")
_PASSIVE = re.compile(rf"\b(?:ist|sind|wurde|wurden)\b.*\b(?:{_DONE})\b|\b(?:steht|stehen)\b.*\b(?:einkaufs)?liste\b"
                      r"|licht\w*\b.*\bjetzt\s+(?:an|aus|auf\s+\d+)|^\W*(?:notiert|gespeichert|eingetragen|erledigt|gemerkt)\b"
                      # im Stil von Erikas eigenen Bestätigungen: „Erinnerung … angelegt.“, „Licht Flur auf 50%.“
                      r"|^\W*(?:erinnerung|timer|notiz|termin|auftrag)\b.*\b(?:angelegt|gestellt|gespeichert|eingetragen|gesetzt)\W*$"
                      r"|^\W*(?:licht|eingeschaltet|ausgeschaltet)\b.*(?:\b(?:an|aus)|\d+\s*(?:%|prozent))\W*$"
                      r"|\b(?:ist|sind)\b.*\b(?:drauf|auf\s+der\s+(?:einkaufs)?liste)\b")
# „Ich schicke Carsten los“, „der macht sich sofort daran“ — gefahren ist niemand
_ROBOT = re.compile(r"\b(?:roboter|sauger|ihn)\b.*\b(?:angewiesen|beauftragt|losgeschickt|gestartet|geschickt)\b|\b(?:ist|sind)\s+(?:schon|bereits|gleich)\s+unterwegs\s+und\b|\bkümmert\s+sich\s+(?:schon|gleich|sofort|jetzt|bereits)\b|\bich\s+(?:schick\w*|send\w*|lass\w*|start\w*)\b.*\b(?:los|saug\w*|wisch\w*|putz\w*|robot\w*)\b"
                    r"|\b(?:schick|sende|starte)\w*\s+ich\b.*\b(?:los|saug\w*|wisch\w*|robot\w*)\b"
                    r"|\bmacht\s+sich\s+(?:\w+\s+){0,2}(?:dran|daran|ans\s+werk|an\s+die\s+arbeit|auf\s+den\s+weg)\b"
                    r"|\b(?:fährt|legt|startet)\s+(?:jetzt|sofort|gleich|direkt)\b(?:\s+\w+){0,3}\s*(?:los|an)?\W*$")
# „dann streiche ich den Käse wieder“ — das macht nur ein Skill
_REMOVE = re.compile(r"\b(?:ich\s+(?:\w+\s+)?(?:streich|lösch|entfern)e?|(?:streich|lösch|entfern)e?\s+ich)\b|\bich\s+hab\w*\b.*\b(?:gestrichen|gelöscht|entfernt)\b")
# „Ich habe den Termin auf 16 Uhr geändert“ — ändern und verschicken kann nur ein Skill
_CHANGED = re.compile(r"\b(?:ich\s+hab(?:e)?|hab(?:e)?\s+ich)\b.*\b(?:geändert|korrigiert|aktualisiert|verringert|verschoben|verlegt|umgestellt|angerufen|abgeschickt|verschickt|gesendet|bestellt|gebucht|reserviert|storniert|abgesagt)\b"
                      r"|\bich\s+(?:werde|spreche|rede)\b.*\b(?:leiser|lauter|langsamer|schneller)\b"
                      r"|\b(?:ihr|ihm|ihnen)\s+(?:\w+\s+){0,2}(?:gesagt|ausgerichtet|geschrieben|mitgeteilt|bescheid\s+gegeben)\b|\bich\s+(?:werde\s+|weck\w*\s+)?dich\b.*\buhr\b.*\b(?:wecken|wachrütteln|aufwecken)\b|\bich\s+schalte\s+auf\s+\w+.*\bum\b")
# Kurzform ohne Verb: „Nachricht gesendet.“, „Fernseher leiser gestellt.“, „Fenster geschlossen.“ (gpt-oss-120b, 26.12.2026)
_CLIPPED = re.compile(r"^\W*(?!.*\b(?:ist|sind|war|waren|hat|haben|hatte|wird|werden|wurde|wurden|hab|habe|von|bis|uhr)\b)(?:"
                      r"(?:[\wäöüß%-]+\s+){1,6}(?:gesendet|geschickt|verschickt|abgeschickt|weitergeleitet|gestellt|gesetzt|bestellt|gebucht|reserviert|überwiesen|angerufen|gestartet|gestoppt|eingeschaltet|ausgeschaltet|angemacht|ausgemacht|abgeschlossen|heruntergefahren|hochgefahren)"
                      r"|(?:(?:das|die|der|den|alle)\s+)?(?:fenster|\w*tür|\w*tor|rolll?[äa]den|rollos?|jalousien?|garage|vorhänge)\s+(?:\w+\s+)?(?:geschlossen|geöffnet|zu|auf|offen|verriegelt|entriegelt)"
                      # nackter Werkzeugname oder Regieanweisung: „fernseher_leiser“, „Fenster schließen.“
                      r"|[a-zäöü]+(?:_[a-zäöü]+)+|(?!(?:zum|zur|nicht|bitte)\b)[\wäöüß]+\s+(?:schlie(?:ß|ss)en|öffnen|einschalten|ausschalten|senden|reservieren|buchen|überweisen|anrufen))\W*$")
_WATCH = re.compile(r"\bich\s+(?:meld\w*\s+mich|sag\w*\s+dir\s+(?:dann\s+)?bescheid|geb\w*\s+dir\s+(?:dann\s+)?bescheid|benachrichtig\w*)\b")
_PRESENT = re.compile(r"\b(?:ich\s+(?:\w+\s+)?(?:stell|setz|speicher|trag|schalt|dimm|notier|erinner|schreib|leg|füg|merk|mach)(?:e|ere|re)?"
                      r"|(?:stell|setz|speicher|trag|schalt|dimm|notier|erinner|schreib|leg|füg|merk|mach)(?:e|ere)?\s+ich"
                      r"|ich\s+werde\b.*\b(?:erinnern|stellen|setzen|speichern|eintragen|erstellen|notieren|einschalten|ausschalten|dimmen))\b")
# „Kein Problem, das mache ich sofort für dich.“ — passiert ist nichts (Licht im Spielzimmer, 27.12.2026)
_PROMISE = re.compile(r"^\W*(?:das\s+)?(?:mach\w*|erledig\w*|kümmer\w*)\s+ich\b(?=.*\b(?:sofort|gleich|jetzt|direkt|für\s+dich|umgehend)\b)|^\W*ich\s+(?:mach\w*|erledig\w*)\s+(?:das|es)\b(?=.*\b(?:sofort|gleich|jetzt|direkt|für\s+dich|umgehend)\b)|\bich\s+kümmer\w*\s+mich\s+(?:\w+\s+)?darum\b|^\W*wird\s+(?:sofort\s+|gleich\s+)?(?:erledigt|gemacht)\W*$")
_LOOKING = re.compile(r"\bich\s+(?:schau\w*|seh\w*|guck\w*|prüf\w*|ruf\w*|schlag\w*)\b.*\b(?:nach|ab|kalender|daten|kurz|mal)\b"
                      r"|\b(?:schaue?|sehe?|gucke?)\s+ich\s+(?:\w+\s+){0,3}nach\b"
                      r"|\bich\s+(?:muss|werde)\b.*\b(?:nachschauen|nachsehen|nachschlagen|prüfen|abrufen)\b"
                      r"|\b(?:einen\s+)?moment\b.*\bich\b")
# Angebot, Bedingung oder Verneinung ist keine Behauptung
_OFFER = re.compile(r"\?\W*$|\bsoll\s+ich\b|\bkann\s+ich\b|\bich\s+kann\b|\bkönnte\b|\bgern(?:e)?\b|\bwenn\s+du\b|\bfalls\b|\bsag\s+(?:mir\s+)?(?:einfach|bescheid)\b"
                    r"|\bnicht\b|\bkein\w*\b|\bnie\b|\bmöchtest\b|\bwillst\b")

UNKNOWN = ""      # Aktion behauptet, Gegenstand unklar („Butter ist ebenfalls hinzugefügt“)


# Nebensätze zählen nicht: „Ich habe sie hinzugefügt, damit du sie nicht vergisst“ bleibt eine Behauptung
_HEAD = re.compile(r"^(?:(?:gern|gerne|klar|na klar|okay|ok|ja|alles klar|natürlich|super|oh|ach|kein problem|keine sorge)\b\W*)+")
_TAIL = re.compile(r",\s*(?:aber|damit|dann|sonst|denn|weil|sodass|also|dass)\b|\s[–—-]\s|:\s")


def claim(sentence: str) -> str | None:
    """Behauptet der Satz etwas, das ein Werkzeug bräuchte? → Werkzeugname, ``UNKNOWN`` oder None."""
    low = " ".join((sentence or "").casefold().split())
    if low.endswith("?"):
        return None
    low = _HEAD.sub("", low) or low          # „Gerne, ich habe …“ ist kein Angebot
    low = _TAIL.split(low, maxsplit=1)[0] or low
    if not low or _OFFER.search(low) or "erinnere mich" in low or "erinner mich" in low:
        return None
    if _LOOKING.search(low):
        return "nachschlagen"
    if _WATCH.search(low):
        return "erinnern_wenn"
    if _PROMISE.search(low) or _REMOVE.search(low) or _CHANGED.search(low) or _CLIPPED.search(low) and not _PASSIVE.search(low):
        return UNKNOWN
    if _ROBOT.search(low):
        return "saugroboter"
    present, perfect = bool(_PRESENT.search(low)), bool(_PERFECT.search(low))
    if not (present or perfect or _PASSIVE.search(low)):
        return None
    tool = next((name for name, pat in _OBJ if re.search(pat, low)), None)
    if tool == "termin_eintragen" and not (present or perfect) and not re.search(r"\b(?:jetzt|nun|ebenfalls)\b", low):
        return None                         # „Morgen ist ein Termin eingetragen“ ist eine Auskunft
    if tool == "faden_merken" or not tool and "geschrieben" in low:
        return None             # merkt sich Erika wirklich (threads/extract)
    if tool:
        return tool
    if re.search(r"\bich\s+(?:speicher|notier)", low):
        return "notiz_speichern"
    return None if present else UNKNOWN      # „ich mache mir Sorgen“ ist keine Aktion


# Satzende: nicht nach Zahlen („22. Dezember“) und üblichen Abkürzungen
_END = re.compile(r"(?<![0-9])(?<!z\.B)(?<!\bca)(?<!\bbzw)(?<!\bz)(?<!\bDr)(?<!\bNr)[.!?…]+[\"“”»)]*(?=\s)")


def split_sentences(text: str) -> list[str]:
    out, pos = [], 0
    for m in _END.finditer(text):
        out.append(text[pos:m.end()])
        pos = m.end()
    if text[pos:].strip():
        out.append(text[pos:])
    return out


_RAW = re.compile(r"<\|?/?tool_call|tool_call\|?>|^\s*(?:call:)?nachschlagen\s*[{(]", re.IGNORECASE)


def raw_call(text: str) -> tuple[str, object] | None:
    """Gemma schreibt Werkzeugaufrufe manchmal als Text: „<|tool_call>call:nachschlagen{…}“.
    → ("suche", Anfrage), ("bereiche", [ids]) oder ("", None), wenn nichts Brauchbares drinsteht."""
    if not _RAW.search(text or ""):
        return None
    clean = text.replace('<|"|>', '"')
    m = re.search(r"SUCHE?\s*:\s*([^<\"{}]+)", clean, re.IGNORECASE) or re.search(r"(?:query|suchanfrage|frage)\s*:\s*\"([^\"]+)\"", clean)
    if m:
        return "suche", m.group(1).strip()
    m = re.search(r"bereiche\"?\s*:\s*\[([^\]]*)", clean)
    if m:
        return "bereiche", re.findall(r"[a-z_]{2,}", m.group(1))
    return "", None


def cut_off(text: str) -> bool:
    """Letzter Satz an der Längengrenze abgeschnitten?"""
    return bool(text.strip()) and not re.search(r"[.!?…\"“”»)]\s*$", text)


# Kleine Modelle rutschen selten in andere Schriften („88 %储备“, „Schöнем“)
_FOREIGN = re.compile(r"[\u0400-\u1CFF\u2D00-\u2DFF\u2E80-\uA6FF\uA840-\uAB2F\uABC0-\uD7FF\uF900-\uFAFF\uFB1D-\uFDFF\uFE70-\uFEFC]")


_BODY = re.compile(r"\bich\s+(?:hol|bring|koch|servier|reich|mach)(?:e)?\s+(?:dir|mir|euch)\b.*\b(?:wasser|tee|kaffee|kissen|decke|tablette\w*|glas|gläser|essen|trinken|tasse)\b"
                   r"|\b(?:soll|kann)\s+ich\s+dir\b.*\b(?:bringen|holen|kochen|zubereiten)\b"
                   r"|\bich\s+habe?\b.*\b(?:gefüllt|bereitgestellt|gekocht|gebracht|geholt|vorbereitet|hingestellt|zubereitet|gebacken)\b"
                   r"|\bich\s+habe?\s+gerade\s+gesehen\b"
                   # Erika kann niemanden anrufen: „Soll ich sofort den Notruf wählen?“
                   r"|\b(?:soll|kann|darf|werde)\s+ich\b.*\b(?:notruf|112|110|krankenwagen|rettungswagen|notarzt|\w*arzt|ärztin|feuerwehr|polizei|giftnotruf)\b.*\b(?:wählen|anrufen|rufen|verständigen|alarmieren|holen|kontaktieren)\b"
                   # erfundene Familienbräuche: „bei uns gibt es immer Gans“
                   r"|\bbei\s+uns\b.*\b(?:immer|jedes\s+jahr|traditionell)\b", re.IGNORECASE)


# Ungefragte Angebote („Soll ich dir einen Timer stellen?“) wirken in jedem zweiten Satz aufdringlich
_PUSHY = re.compile(r"(?:\b(?:soll|kann|könnte|würde|möchtest|willst|magst|hast\s+du\s+lust|wenn\s+du\s+(?:magst|möchtest|willst)|sag\s+(?:mir\s+)?(?:einfach\s+)?bescheid|gern(?:e)?)\b)"
                    r".*(?:\btimer\b|erinner|\blicht|lampe|notiz|notier|kalender|einkaufsliste|\bliste\b|fernseher|nachschau|nachseh|eintrag|wetterbericht|dimm)", re.IGNORECASE)


# Leere Schlussfloskeln: „Soll ich noch etwas für dich tun?“
# „Möchtest du, dass ich nach etwas anderem suche?“ hing an fast jeder Antwort ohne Daten
_HOLLOW = re.compile(r"\b(?:möchtest|willst|magst)\s+du(?:\s+(?:vielleicht|stattdessen|trotzdem))?,?\s+dass\s+ich\b[^?]*\b(?:etwas\s+(?:anderes|anderem|bestimmtem)|später|noch\s+einmal|nach\s+(?:anderen|einem\s+anderen)|andere[nr]?\s+(?:informationen|details|daten|kosten|werte?))\b[^?]*\?\W*$"
                     r"|\b(?:soll|kann|darf)\s+ich\s+(?:(?:dir|noch|sonst|heute|jetzt|irgendwie|vielleicht)\s+)*(?:etwas|was|irgendetwas)?\s*(?:anderes\s+)?(?:(?:für\s+dich|noch)\s+)*(?:tun|erledigen|helfen|behilflich\s+sein)\s*\?\W*$"
                     r"|\bbrauchst\s+du\s+(?:sonst\s+)?(?:noch\s+)?(?:etwas|was)(?:\s+von\s+mir)?\s*\?\W*$|\bsag\s+(?:mir\s+)?einfach\s+bescheid,\s+wenn\s+(?:du|ich)\b[^.!?]*(?:brauchst|kann)\W*$", re.IGNORECASE)


# Gradzahlen fürs Wetter, die in keinen Daten stehen („in Oslo sind es minus 5 Grad“)
_DEGREES = re.compile(r"(\d{1,2})(?:[.,]\d+)?\s*(?:°|grad\b)", re.IGNORECASE)
_OUTSIDE = re.compile(r"\b(?:wetter|draußen|temperatur\w*|kalt|kälter|warm|wärmer|mild|eisig|frostig|sonnig|bewölkt|regen\w*|schnee\w*)\b", re.IGNORECASE)
_NOT_OUTSIDE = re.compile(r"\b(?:ofen\w*|backofen|wasser\w*|wasch\w*|fieber|körper\w*|heizung|raum\w*|zimmer\w*|kühlschrank|back\w*|brat\w*|koch\w*|ideal\w*|zwischen|durchschnitt\w*|üblich\w*|meist\w*|normalerweise|etwa|gefriert|im\s+(?:winter|sommer|frühling|herbst)|average\w*|typical\w*|usual\w*|often|in\s+(?:winter|summer)|winters?|summers?)\b", re.IGNORECASE)
NO_WEATHER = "Wie das Wetter dort gerade ist, weiß ich leider nicht."


def invented_degrees(sentence: str, facts: str) -> bool:
    if not facts or not _OUTSIDE.search(sentence) or _NOT_OUTSIDE.search(sentence):
        return False
    known = set(re.findall(r"(?<!\d)(\d{1,2})(?=(?:[.,]\d+)?\s*(?:°|grad\b|bis\b|[–-]\s*-?\d))", facts, re.IGNORECASE))
    return any(n not in known for n in _DEGREES.findall(sentence))


# „Du hast morgen um 9 Uhr einen Termin beim Zahnarzt und ein Treffen mit Sarah“ — frei erfunden (26.12.2026)
_SCHEDULE = re.compile(r"\b(?:\w*termine?n?|treffen|verabredung\w*|meetings?|besprechung\w*|\w*(?:arzt|ärztin)|friseur\w*|einladung\w*|elternabend)\b", re.IGNORECASE)
_YOURS = re.compile(r"\b(?:du\s+(?:hast|musst|triffst)|(?:hast|musst|triffst)\s+du|ihr\s+(?:habt|müsst|trefft)|(?:habt|müsst|trefft)\s+ihr|dein\w*|euer|eure\w*|steht|stehen|liegt|wartet|es\s+gibt)\b", re.IGNORECASE)
_WEEKDAY = r"(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)"
_DAY = re.compile(rf"\b(?:heute|morgen|übermorgen|{_WEEKDAY}s?|woche|wochenende)\b", re.IGNORECASE)
_CLOCK = re.compile(r"\b(\d{1,2})[:.](\d{2})\b|\b(\d{1,2})\s+uhr(?:\s+(\d{2})\b)?", re.IGNORECASE)
_NO_APPOINTMENT = re.compile(r"\b(?:keine?n?|nichts?)\b", re.IGNORECASE)
# „Da hast du ja einen freien Tag“, „morgen steht noch nichts fest“, ohne im Kalender nachgesehen zu haben
_FREE = re.compile(r"\b(?:freien?|leeren?|terminfreien?)\s+(?:tag|vormittag|nachmittag|abend|kalender)\b|\bnichts\s+(?:\w+\s+){0,2}(?:fest|geplant|an|vor|eingetragen)\b|\bohne\s+(?:\w+\s+)?termine\b", re.IGNORECASE)
_LOOKED_UP = re.compile(r"\btermine\s+der\s+nächsten\b|\bkeine\s+termine\b", re.IGNORECASE)
_PLAIN_NOUNS = re.compile(rf"^(?:termin\w*|treffen|meetings?|besprechung\w*|verabredung\w*|einladung\w*|uhr|tage?s?|kalender\w*|morgen|mittag|nachmittag|abend|vormittag|nacht|woche\w*|wochenende|{_WEEKDAY}s?|zeit|ruhe|plan|pläne|"
                          r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|haus|hause|beispiel|erinnerung\w*)$", re.IGNORECASE)


def _clock_set(text: str) -> set[str]:
    return {f"{int(a or c)}:{b or d or '00'}" for a, b, c, d in _CLOCK.findall(text or "")}


def invented_appointment(sentence: str, known: str) -> bool:
    """Behauptet der Satz einen Termin der Person, dessen Uhrzeit oder Inhalt in keinen Angaben steht?"""
    if sentence.rstrip().endswith("?"):
        return False
    if _MEET.search(sentence) and _DAY.search(sentence):
        return not _MEETING_KNOWN.search(known)
    looked = bool(_LOOKED_UP.search(known))
    if _FREE.search(sentence) and _DAY.search(sentence):
        return not looked
    if not _SCHEDULE.search(sentence) or not _YOURS.search(sentence):
        return False
    clocks = _clock_set(sentence)
    if not clocks and not _DAY.search(sentence):
        return False
    low = known.casefold()
    if clocks - _clock_set(known):
        return True
    if looked and (clocks or _NO_APPOINTMENT.search(sentence)):
        return False                              # nachgesehen, und jede Uhrzeit stimmt
    if _NO_APPOINTMENT.search(sentence) and not clocks:
        return True
    words = re.findall(r"\b[A-ZÄÖÜ][\wäöüß-]{3,}", sentence.strip().partition(" ")[2])
    return any(w.casefold()[:5] not in low for w in words if not _PLAIN_NOUNS.match(w))


# „Dienstag, 28. Dezember 2026“, obwohl der Dienstag der 29. ist (Groq, 26.12.2026)
_WD = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_MON = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember")
_DATED = re.compile(rf"\b(?P<w>{'|'.join(_WD)})(?P<mid>\s*,?\s+(?:(?:der|den|dem)\s+)?)(?P<d>\d{{1,2}})(?P<sep>\.\s*)(?P<m>{'|'.join(_MON)})(?P<y>\s+(?:19|20)\d\d)?\b", re.IGNORECASE)
_NEAR = re.compile(rf"\b(?P<a>(?P<n>heute|morgen|übermorgen)\s+(?:ist\s+(?:ja\s+|doch\s+|schon\s+|erst\s+)?(?:ein\s+)?|am\s+|\())(?P<w>{'|'.join(_WD)})\b", re.IGNORECASE)

# „Morgen ist der 1. Januar und damit Neujahr“, gesagt am 29. Dezember, obwohl das Datum im Prompt stand (Gemma, 29.12.2026)
_FEASTS = ((r"neujahr(?:stag)?", 1, 1), (r"silvester", 31, 12), (r"heilig\s?abend", 24, 12))
_DAY_IS = re.compile(rf"\b(?P<n>heute|morgen|übermorgen)(?P<v>\s+(?:ist|haben\s+wir|feiern\s+wir)\s+(?:(?:ja|doch|schon|auch|dann|bereits|wieder|endlich|nämlich)\s+)*)"
                     rf"(?:(?P<a>(?:der|den)\s+)(?P<d>\d{{1,2}})\.\s*(?P<m>{'|'.join(_MON)})|(?P<f>{'|'.join(f[0] for f in _FEASTS)}))\b", re.IGNORECASE)


def _right_day(text: str, today: Any) -> str:
    """Nennt der Satz ein Fest, stimmt das Fest und der Tag war falsch, sonst stimmt der Tag und das Datum war falsch."""
    from datetime import date, timedelta

    def fix(m: re.Match[str]) -> str:
        said = today + timedelta(days={"heute": 0, "morgen": 1, "übermorgen": 2}[m["n"].lower()])
        feast = next(((d, mon) for rx, d, mon in _FEASTS if re.search(rf"\b(?:{rx})\b", text, re.IGNORECASE)), None)
        d, mon = (int(m["d"]), _MON.index(m["m"].lower()) + 1) if m["d"] else feast
        if (said.day, said.month) == (d, mon):
            return m[0]
        if feast != (d, mon):
            return f"{m['n']}{m['v']}{m['a']}{said.day}. {_MON[said.month - 1].capitalize()}"
        day = date(today.year, mon, d)
        ahead = ((day if day >= today else date(today.year + 1, mon, d)) - today).days
        word = ("heute", "morgen", "übermorgen")[ahead] if ahead < 3 else f"am {_WD[(today.weekday() + ahead) % 7].capitalize()}" if ahead < 7 else f"in {ahead} Tagen"
        return (word[0].upper() + word[1:] if m["n"][0].isupper() else word) + m[0][len(m["n"]):]
    return _DAY_IS.sub(fix, text)


def right_dates(text: str, known: str = "", today: Any = None) -> str:
    """Wochentag und Datum müssen zusammenpassen. Hat die Person oder der Kalender den Wochentag genannt, gilt er, sonst das Datum."""
    from datetime import date, timedelta
    if not _DATED.search(text) and not _NEAR.search(text) and not _DAY_IS.search(text):
        return text
    if today is None:
        from app.services.time_parse_de import now_local
        today = now_local().date()

    def dated(m: re.Match[str]) -> str:
        want, month = _WD.index(m["w"].lower()), _MON.index(m["m"].lower()) + 1
        try:
            day = date(int(m["y"]), month, int(m["d"])) if m["y"] else min((date(today.year + k, month, int(m["d"])) for k in (-1, 0, 1)), key=lambda x: abs((x - today).days))
        except ValueError:
            return m[0]
        if day.weekday() == want or not m["y"] and abs((day - today).days) > 60:
            return m[0]
        near = day + timedelta(days=(want - day.weekday() + 3) % 7 - 3)
        if abs((day - today).days) <= 60 and m["w"].lower() in known.lower() and f"{day.day}. {m['m']}".lower() not in known.lower():
            return f"{m['w']}{m['mid']}{near.day}{m['sep']}{_MON[near.month - 1].capitalize()}" + (f" {near.year}" if m["y"] else "")
        return f"{_WD[day.weekday()].capitalize()}{m[0][len(m['w']):]}"

    def close(m: re.Match[str]) -> str:
        day = today + timedelta(days={"heute": 0, "morgen": 1, "übermorgen": 2}[m["n"].lower()])
        return m["a"] + _WD[day.weekday()].capitalize()
    return _right_day(_NEAR.sub(close, _DATED.sub(dated, text)), today)


# „Morgen triffst du dich um 14 Uhr mit dem Hitquiz“: aus einer Radiosendung wurde eine Verabredung
_MEET = re.compile(r"\b(?:triffst\s+du|du\s+triffst|trefft\s+ihr|ihr\s+trefft)\s+(?:dich|euch)\b", re.IGNORECASE)
_MEETING_KNOWN = re.compile(r"treff|trifft|verabred|besuch|\bbei\b", re.IGNORECASE)


# „Wann war das nochmal?“ — „Das war am Montag um 18:30 Uhr im Fitnessstudio“
_THAT_WAS = re.compile(rf"^\W*das\s+(?:war|ist|wäre)\s+(?:\w+\s+)?(?:am|gestern|heute|morgen|vorgestern|übermorgen)\b", re.IGNORECASE)
NOT_SURE = "Das weiß ich nicht sicher, und raten möchte ich nicht."


def invented_moment(sentence: str, known: str) -> bool:
    return bool(_THAT_WAS.search(sentence) and _clock_set(sentence) - _clock_set(known)) and not sentence.rstrip().endswith("?")


# „Das Licht im Flur war heute 4 Stunden und 12 Minuten an“, ohne dass jemand nachgesehen hat
_DEVICE = re.compile(r"\b(?:\w*licht\w*|\w*lampe\w*|fernseher|heizung|\w*tür|fenster|waschmaschine|trockner|spülmaschine|geschirrspüler|\w*roboter|\w*sauger|\w*mäher)\b", re.IGNORECASE)
_RAN = re.compile(r"\b(?:war|waren|lief|liefen|brannte\w*|brennt|gelaufen|seit)\b", re.IGNORECASE)
_SPAN = re.compile(r"(\d+)\s*(stunden?|std|minuten?|min)\b", re.IGNORECASE)
NO_RECORD = "Wie lange das war, weiß ich leider nicht, dazu habe ich keine Aufzeichnung gelesen."


def invented_duration(sentence: str, known: str) -> bool:
    spans = _SPAN.findall(sentence)
    if not spans or not _DEVICE.search(sentence) or not _RAN.search(sentence) or sentence.rstrip().endswith("?"):
        return False
    total = sum(int(n) * (60 if u.lower().startswith("st") else 1) for n, u in spans)
    seen = {int(n) * (60 if u.lower().startswith("st") else 1) for n, u in _SPAN.findall(known)}
    pairs = {int(a) * 60 + int(b) for a, b in re.findall(r"(\d+)\s*(?:stunden?|std)\W+(?:und\s+)?(\d+)\s*min", known, re.IGNORECASE)}
    return total not in seen | pairs


NO_CALENDAR = "Deinen Kalender kann ich gerade nicht lesen, deshalb sage ich dir lieber keine Termine."
WEB = "websuche"
_NO_DATA = re.compile(r"\b(?:das|dies|es|dazu|davon|darüber)\s+(?:weiß|kann)\s+ich\s+(?:\w+\s+){0,4}(?:nicht|nichts)\b|\bich\s+(?:weiß|kann)\s+(?:es|das|dir\s+das)?\s*(?:\w+\s+){0,3}nicht\s+(?:genau\s+)?(?:sagen|beantworten|wissen)\b"
                      r"|\bliegen\s+mir\s+(?:\w+\s+){0,4}(?:keine|nicht)\b|\bfehlen\s+mir\b.*\b(?:daten|informationen|angaben)\b|\b(?:ich\s+habe|habe\s+ich)\s+(?:\w+\s+){0,3}keine\s+(?:\w+\s+)?(?:daten|information(?:en)?|infos?|angaben)\b|\bich\s+weiß\s+(?:leider|gerade|momentan|es|das)\s+(?:\w+\s+){0,2}nicht\b", re.IGNORECASE)
# Fragen nach dem eigenen Haus oder der Person kann das Internet nicht beantworten
_PRIVATE = re.compile(r"\b(?:ich|mein\w*|mir|mich|wir|uns|unser\w*|du|dein\w*|dir|dich|hier|haus\w*|zuhause|geräusch\w*|geld|jemand|auto|\w*roboter|\w*sauger|licht\w*|tür\w*|küche|bad|flur|wäsche|maschine|post|paket\w*|"
                      r"termin\w*|kalender|timer|wecker|liste|heute\s+abend\s+essen|hund|katzen?|kater|haustier\w*|kühlschrank|batterien?|\w*mäher|gemäht|mäht|garten|einfahrt|terrasse|hof|punkte|hausaufgaben|note|postbote|handwerker|nachbar\w*)\b"
                      # „Welche Vase war das?“ meint das Gespräch, nicht das Internet
                      r"|\b(?:war|ist|sind|waren)\s+(?:das|der|die|es)(?:\s+(?:denn|eigentlich|nochmal))?\W*$", re.IGNORECASE)
_WISSEN = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:wer|wann|wie|was|wo|welch\w*|gibt|ist|sind|hat|haben|läuft|warum)\b", re.IGNORECASE)


def web_question(text: str) -> bool:
    """Frage nach der Welt draußen: Weiß das Modell nichts, sucht Erika gleich selbst."""
    from app.services import household_people
    t = " ".join((text or "").split())
    return 3 <= len(t.split()) <= 20 and bool(_WISSEN.search(t)) and not _PRIVATE.search(t) and not household_people.named(t)


def _plain(sentence: str) -> str:
    return " ".join(re.findall(r"\w+", sentence.casefold()))


class Gate:
    """Gibt nur geprüfte, vollständige Sätze frei."""

    def __init__(self, enabled: bool = True, claims: bool = True, offers: bool = True,
                 drop_claims: bool = False, limit: int = 0, refusals: bool = False,
                 asked: list[str] | None = None, web: bool = False, facts: Callable[[], str] | None = None,
                 known: Callable[[], str] | None = None, calendar: Callable[[str], str] | None = None) -> None:
        self.known = known               # Angaben, aus denen Termine und Laufzeiten stammen dürfen
        self.calendar = calendar         # liest den echten Kalender zu einem erfundenen Satz
        self.truth = ""                  # ersetzt ab dem erfundenen Satz den Rest der Antwort
        self.facts = facts               # liefert den Text, aus dem Wetterzahlen stammen dürfen
        self.no_weather = False
        self.enabled = enabled
        self.web = web                   # Wissensfrage: „weiß ich nicht“ zurückhalten, dann wird gesucht
        self.claims = claims             # False: nur satzweise ausgeben (nach einem Werkzeug)
        self.drop_claims = drop_claims   # nach dem Nachschlagen: behauptete Aktionen einfach weglassen
        self.offers = offers             # False: ungefragte Angebote weglassen
        self.refusals = refusals         # True: Absage („kann ich nicht“) zurückhalten, es war ein Auftrag
        # Fragen, die Erika gerade erst gestellt hat, nicht wörtlich noch einmal stellen
        self.asked = {_plain(s) for t in asked or [] for s in split_sentences(t) if s.rstrip().endswith("?")}
        self.said = False
        self.limit = limit               # ab so vielen Zeichen kein weiterer Satz (0 = ohne)
        self.length = 0
        self.dropped = ""
        self.buffer = ""
        self.held = ""                   # ab dem verdächtigen Satz
        self.tool: str | None = None     # was er behauptet

    def push(self, fragment: str) -> str:
        if not self.enabled:
            return fragment
        if self.tool is not None:
            self.held += fragment
            return ""
        self.buffer += fragment
        ready = ""
        while (m := _END.search(self.buffer)):
            sentence, rest = self.buffer[:m.end()], self.buffer[m.end():]
            if self._unwanted(sentence):
                self.buffer = rest
                continue
            if (self.claims or self.web) and (tool := self._suspect(sentence)) is not None:
                self.tool, self.held, self.buffer = tool, sentence + rest, ""
                return ready
            if self._full(sentence):
                self.buffer = rest
                continue
            sentence = right_dates(sentence, self.known() if self.known else "")
            ready += sentence
            self.said = True
            self.length += len(sentence)
            self.buffer = rest
        return ready

    def _suspect(self, sentence: str) -> str | None:
        if self.web and not self.said and _NO_DATA.search(sentence):
            return WEB
        if not self.claims:
            return None
        if self.refusals:
            from app.brain import command_tool
            if command_tool.refuses(sentence):
                return command_tool.NAME
        return claim(sentence)

    def _full(self, sentence: str) -> bool:
        """Es wird vorgelesen: lieber zwei Sätze zu Ende als fünf."""
        return bool(self.limit) and self.said and self.length + len(sentence) > self.limit

    def _unwanted(self, sentence: str) -> bool:
        if self.truth:
            return True
        if self.known and (_SCHEDULE.search(sentence) or _FREE.search(sentence) or _MEET.search(sentence)) and invented_appointment(sentence, self.known()):
            self.truth = (self.calendar(sentence) if self.calendar else "") or NO_CALENDAR
            return True
        if self.known and _THAT_WAS.search(sentence) and invented_moment(sentence, self.known()):
            self.truth = NOT_SURE
            return True
        if self.known and _SPAN.search(sentence) and invented_duration(sentence, self.known()):
            self.truth = NO_RECORD
            return True
        if _FOREIGN.search(sentence) or (self.claims or self.drop_claims) and _BODY.search(sentence):
            return True
        if self.asked and sentence.rstrip().endswith("?") and _plain(sentence) in self.asked:
            self.dropped = self.dropped or sentence
            return True
        if self.facts and _DEGREES.search(sentence) and invented_degrees(sentence, self.facts()):
            self.no_weather = True
            return True
        if self.said and _HOLLOW.search(sentence):
            return True
        if self.drop_claims and claim(sentence) is not None:
            return True
        if self.claims and not self.offers and _PUSHY.search(sentence):
            self.dropped = self.dropped or sentence
            return True
        return False

    def finish(self) -> str:
        """Rest am Ende des Streams (leer, wenn ein verdächtiger Satz zurückgehalten wird)."""
        rest, self.buffer = self.buffer, ""
        if self.enabled and rest.strip() and (self._unwanted(rest) or self._full(rest)):
            rest = ""
        if self.enabled and self.truth and self.tool is None:
            return f" {self.truth}" if self.said else self.truth
        if self.enabled and not rest.strip() and not self.said and self.tool is None:
            return self.dropped.strip() or (NO_WEATHER if self.no_weather else "")         # lieber ein Angebot als gar keine Antwort
        if self.enabled and (self.claims or self.web) and self.tool is None and (tool := self._suspect(rest)) is not None:
            self.tool, self.held = tool, rest
            return ""
        return right_dates(rest, self.known() if self.known else "") if self.enabled else rest

    def honest_rest(self) -> str:
        """Der zurückgehaltene Text ohne die Sätze, die eine Aktion behaupten."""
        return "".join(s for s in split_sentences(self.held) if claim(s) is None and not self._unwanted(s)).strip()
