"""Nachfragen vervollständigen, bevor irgendetwas anderes sie sieht.

„Wie viel Strom haben wir heute verbraucht?“ — „und gestern?“ wird zu „Wie viel Strom haben wir gestern verbraucht?“.
Danach greifen dieselben festen Antworten wie bei der ganzen Frage, und jedes Sprachmodell bekommt einen vollständigen
Satz. Im Verlauf steht weiter, was die Person gesagt hat. Nur eindeutige Fälle; sonst bleibt der Satz, wie er ist."""
from __future__ import annotations

import re
import threading
import time
from typing import Any

_I = re.IGNORECASE
TTL_S = 600
_DAYS = r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
_MONTHS = r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember"
_TIME = (r"(?:vorgestern|gestern|heute(?:\s+(?:früh|morgen|abend|nacht|mittag|nachmittag))?|übermorgen|morgen(?:\s+(?:früh|abend|mittag|nachmittag))?"
         r"|(?:diese[nmrs]?|letzte[nmrs]?|vorige[nmrs]?|nächste[nmrs]?|kommende[nmrs]?|vergangene[nmrs]?)\s+(?:woche|monat|jahr|wochenende|" + _DAYS + r")"
         r"|(?:am\s+)?(?:wochenende|" + _DAYS + r")|im\s+(?:" + _MONTHS + r"))")
_AND_TIME = re.compile(rf"^\W*(?:(?:ach|ok|okay|aha)\W+)*(?P<and>und\s+)?(?:wie\s+(?:war|ist|sieht)\s+(?:es|das)\s+)?(?:(?:für|in|von)\s+)?(?P<t>{_TIME})(?:\s+(?:aus|so|denn))*\W*$", _I)
_SAME_SPAN = re.compile(r"^\W*und\s+(?:(?:in\s+)?(?:der|die|den)\s+)?(?P<w>letzte|vorige|vergangene|diese|nächste|kommende)[nrms]?\W*$", _I)      # „und letzte?“ nach „… diese Woche“
_DAY_AFTER = re.compile(r"^\W*und\s+(?:am\s+)?(?:tag\s+(?:danach|darauf|drauf)|nächsten\s+tag|tag\s+später)\W*$", _I)
_QUESTION = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:was|wie|wer|wo|wann|welche\w*|warum|ist|sind|hat|haben|hab|habe|gibt|regnet|schneit|wird|werden|kommt|kommen|muss|müssen|kann|steht|stehen|scheint|reicht|läuft|zeig\w*|sag)\b", _I)
_ORDER = re.compile(r"^\W*(?:erika\W+)?(?:erinner\w*|stell\w*|mach\w*|schalt\w*|trag\w*|setz\w*|spiel\w*|saug\w*|schick\w*|weck\w*|notier\w*|merk\w*)\b", _I)
_FEAST = r"ostern|ostersonntag|ostermontag|karfreitag|pfingsten|pfingstmontag|himmelfahrt|christi\s+himmelfahrt|weihnachten|heiligabend|silvester|neujahr|nikolaus|halloween|muttertag|vatertag|rosenmontag|aschermittwoch|fasching|karneval|fronleichnam|valentinstag|erster\s+advent"
_AND_WORD = re.compile(r"^\W*(?:und|was\s+ist\s+mit)\s+(?:(?P<p>nach|in|bis|bei|für|von|mit)\s+)?(?:(?:der|die|das|den|dem)\s+)?(?P<x>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)\W*$", _I)
_COST = re.compile(r"^\W*(?:und\s+)?(?:was|wie\s*viel|wie\s+teuer)\s+(?:(?:kostet|kosten|ist|war|macht|sind)\s+)(?:(?:uns|mich|das|es|dann|denn|in\s+euro|an\s+geld)\W*)+$|^\W*(?:und\s+)?(?:was|wie\s*viel)\s+(?:hat|haben)\s+(?:uns\s+|mich\s+)?(?:das|es|die)\s+(?:uns\s+|denn\s+|so\s+)*gekostet\W*$", _I)
_LIST_THAT = re.compile(r"^\W*(?:(?:ja|gut|ok|okay|dann|super|bitte)\W+)*(?:setz|pack|schreib|tu|nimm|mach)\w*\s+(?:mir\s+|bitte\s+|dann\s+)*(?:das|die|es|sie|alles|diese|den\s+rest|die\s+(?:zutaten|sachen|artikel)|alle\s+zutaten)(?:\s+(?:alles|auch|noch|mit|bitte|da|alle|fehlenden|zutaten|dann|dafür))*\s+(?:drauf|dazu|rauf|auf\s+(?:die|den|unsere)\s+(?:einkaufs)?(?:liste|zettel))\W*$", _I)
_REST_TOO = re.compile(r"^\W*(?:und\s+)?(?:(?:den|der)\s+rest|die\s+(?:anderen|übrigen|restlichen)|alle\s+anderen)(?:\s+(?:auch|noch|bitte|aus))*\W*$", _I)
_BALL = re.compile(r"\b(?:platz|spiel\w*|gegen\s+wen|punkte|tore|gewonnen|verloren|steigen|tabelle|meister|anpfiff|trainer)\b", _I)
_THEY = re.compile(r"\b(?P<v>stehen|spielen|haben|sind|steigen|werden|steht|spielt|hat|ist)\s+(?P<p>die|sie|er|der)\b", _I)
_SINGULAR = {"stehen": "steht", "spielen": "spielt", "haben": "hat", "sind": "ist", "steigen": "steigt", "werden": "wird"}
_ROBOT_ASK = re.compile(r"\b(?:zuletzt|gemacht|gebraucht|gefahren|gereinigt|gesaugt|gewischt|geschafft|unterwegs|fertig)\b", _I)
# „und was könnte drin sein?“ nach der Frage, was die Solaranlage heute schafft
_SUN_MORE = re.compile(r"^\W*(?:(?:und|aber|ok|okay|hm+|na|ja)\W+)*(?:was|wie\s*viel)\s+(?:(?:könnte|kann|wäre|ist|wird|würde|geht|kommt|käme|schafft\s+(?:sie|die)|dürfte)\b)(?:\s+(?:es|das|da|denn|sie|heute|noch|insgesamt|maximal|ungefähr|etwa|so|voraussichtlich|am\s+ende))*"
                       r"(?:\s+(?:drin|möglich|werden|mehr|sein|schaffen|zusammen\w*|dazu\w*|rein\w*|rauskommen|kommen|rum\w*))+\W*$|^\W*(?:und\s+)?(?:wird|kommt)\s+(?:das|es|da|die)\s+(?:(?:heute|noch|etwas|was|dann|denn)\s+)*(?:mehr|besser|dazu)\W*$|^\W*(?:und\s+)?wie\s*viel\s+(?:kommt|wird|geht)\s+(?:da\s+|es\s+)?(?:heute\s+)?noch(?:\s+(?:dazu|rein))?\W*$", _I)
_SUN_TALK = re.compile(r"\bvom\s+dach\b|\b(?:solar\w*|pv\S*|photovoltaik\w*|sonnenstrom)\b|\bstrom\b.*\b(?:produzier\w*|erzeug\w*)", _I)
_full: dict[str, tuple[float, str, str]] = {}
_lock = threading.Lock()


def remember(person: str | None, said: str, full: str) -> None:
    """Die ganze Frage merken, damit auch die Nachfrage zur Nachfrage passt („und heute?“, „und letzte Woche?“)."""
    with _lock:
        if len(_full) > 100:
            _full.clear()
        _full[(person or "").lower()] = (time.monotonic(), said, full)


def _earlier(person: str | None) -> tuple[list[str], list[str]]:
    """(Fragen, Antworten) der letzten zehn Minuten, neueste zuerst — für Bezüge über einen Zwischensatz hinweg."""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(seconds=TTL_S)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT role, message FROM conversation_messages WHERE lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 8", (person or "", since)).fetchall()
    return [str(r["message"]) for r in rows if r["role"] == "user"], [str(r["message"]) for r in rows if r["role"] == "assistant"]


def _before(person: str | None, text: str) -> tuple[str, str]:
    """(letzte vollständige Frage der Person, Erikas letzte Antwort) aus den vergangenen zehn Minuten."""
    from datetime import datetime, timedelta, timezone
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(seconds=TTL_S)).isoformat()
    with get_connection() as conn:
        rows = conn.execute("SELECT role, message FROM conversation_messages WHERE lower(coalesce(person_name,''))=lower(?) AND created_at>=? ORDER BY id DESC LIMIT 6", (person or "", since)).fetchall()
    rows = [(r["role"], str(r["message"])) for r in rows]
    if rows and rows[0][0] == "user" and rows[0][1].strip() == text.strip():
        rows = rows[1:]
    reply = rows[0][1] if rows and rows[0][0] == "assistant" else ""
    asked = next((m for role, m in rows if role == "user"), "")
    with _lock:
        at, said, full = _full.get((person or "").lower(), (0.0, "", ""))
    return (full if full and said.strip() == asked.strip() and time.monotonic() - at < TTL_S else asked), reply


def _swap_time(base: str, new: str) -> str:
    new = new.strip()
    if re.fullmatch(_DAYS + "|wochenende", new, _I):
        new = f"am {new}"
    out, n = re.subn(rf"\b(?:{_TIME})\b", new, base, count=1, flags=_I)
    return out if n else f"{base.rstrip(' ?!.')} {new}?"


def _day_after(base: str) -> str | None:
    m = re.search(rf"\b(?:{_TIME})\b", base, _I)
    word = m.group(0).lower() if m else ""
    follow = {"heute": "morgen", "morgen": "übermorgen", "gestern": "heute"}.get(word)
    if not follow and (d := re.search(_DAYS, word)):
        names = _DAYS.split("|")
        follow = "am " + names[(names.index(d.group(0)) + 1) % 7].capitalize()
    return _swap_time(base, follow) if follow else None


def _swap_word(base: str, m: re.Match[str], names: list[str]) -> str | None:
    word, prep = m["x"].strip(), (m["p"] or "").lower()
    if re.fullmatch(_FEAST, word, _I) and re.search(rf"\b(?:{_FEAST})\b", base, _I):
        return re.sub(rf"\b(?:{_FEAST})\b", word, base, count=1, flags=_I)
    person = next((n for n in names if n.lower() == word.lower()), None)
    if person:
        if re.search(r"\bwer\s+ist\b.*\b(?:zu\s*hause|da|daheim)\b", base, _I):
            return f"Ist {person} zu Hause?"
        old = next((n for n in names if n.lower() != word.lower() and re.search(rf"\b{re.escape(n)}\b", base, _I)), None)
        return re.sub(rf"\b{re.escape(old)}\b", person, base, count=1, flags=_I) if old else None
    if prep in ("in", "für", "bei") and word[:1].isupper() and re.search(r"\b(?:wetter|regnet|schneit|temperatur|warm|kalt|regen\w*|schirm|sonne|wind)\b", base, _I):
        day = re.search(rf"\b(?:{_TIME})\b", base, _I)           # das Modell riet hier jedes Mal andere Gradzahlen
        return f"Wie wird das Wetter {day.group(0) if day else 'heute'} in {word}?"
    if prep in ("nach", "in", "bis") and word[:1].isupper() and (old := re.search(rf"\b{prep}\s+(?P<o>[A-ZÄÖÜ][\wäöüß-]+(?:\s+[A-ZÄÖÜ][\wäöüß-]+)?)", base)):
        return base[:old.start("o")] + word + base[old.end("o"):]
    bin_ = re.search(r"\b(?:die\s+|der\s+)?(?:\w+e\s+tonne|\w*tonne|restmüll|biomüll|altpapier|altglas|papier|sperrmüll|gelbe[rn]?\s+sack)\b", base, _I)
    if bin_ and re.search(r"\b(?:wann|welche)\b", base, _I) and re.fullmatch(r"(?:gelbe|blaue|grüne|braune|schwarze|graue)n?|\w*tonne|restmüll|biomüll|bio|altpapier|papier|altglas|glas|sperrmüll|gelbe[rn]?\s+(?:tonne|sack)", word, _I):
        colour = re.fullmatch(r"(?:gelbe|blaue|grüne|braune|schwarze|graue)n?", word, _I)
        return f"Wann kommt {'die ' if colour or 'tonne' in word.lower() else 'der ' if 'müll' in word.lower() else ''}{word}{' Tonne' if colour else 'tonne' if word.lower() == 'bio' else ''}?"
    return None


def _team(base: str) -> str | None:
    from app.search.providers.football import FootballProvider
    provider = FootballProvider()
    if not provider.detect_team_in_query(base):
        return None
    words = [w for w in re.findall(r"[A-ZÄÖÜ][\wäöüß.-]+(?:\s+[A-ZÄÖÜ][\wäöüß-]+)?|\bhsv\b|\bbvb\b", base) if provider.detect_team_in_query(w)]
    if not words:                                          # klein getippt: „wie hat darmstadt gespielt“
        words = [w.capitalize() for w in re.findall(r"[a-zäöüß]{4,}", base) if provider.detect_team_in_query(w)]
    return words[-1] if words else None


_TV_PCT = re.compile(r"(?P<p>\d+(?:,\d+)?)\s*(?:%|prozent)\s+von\s+(?P<n>[\d.,]+)", _I)
_RANK = re.compile(r"^\W*(?:und\s+)?wer\s+(?:ist|steht)\s+(?:auf\s+)?(?:(?P<l>letzter|schlusslicht|ganz\s+unten|auf\s+dem\s+letzten\s+platz)|(?P<w>zweiter|dritter|vierter|platz\s+\d{1,2}))\W*$", _I)
_HOW_LONG = re.compile(r"^\W*(?:und\s+)?wie\s+(?P<k>lange|weit)\s+(?:brauch\w*|fahr\w*|dauert|ist|sind)\s+(?:(?:ich|wir|man|das|es|die\s+fahrt|denn|da|dann|etwa|ungefähr)\s*)*(?:da|dahin|dorthin|hin|bis\s+dahin)?\W*$", _I)
_GOAL = re.compile(r"\b(?:nach|bis)\s+(?P<x>[A-ZÄÖÜ][\wäöüß-]{2,})")
_THERE = re.compile(r"^\W*(?:und\s+)?(?:wie\s+(?:ist|wird)\s+(?:das|es)?\s*(?:wetter\s+)?|regnet\s+es\s+)(?:heute\s+|gerade\s+|morgen\s+|das\s+wetter\s+|denn\s+)*(?:da|dort)(?:\s+(?:heute|morgen|gerade|so))?\W*$", _I)
_CITY = re.compile(r"\b(?i:in|nach|ist|bis|von)\s+(?P<x>[A-ZÄÖÜ][a-zäöüß]{3,}(?:\s+[A-ZÄÖÜ][a-zäöüß]{3,})?)(?=\s+(?:leben|wohnen|hat|ist|liegt)\b|\W*$|[.,?])")
_PRICE = re.compile(r"^\W*(?:und\s+)?(?:was|wie\s*viel)\s+kostet\s+(?:(?:da|dort|denn|der)\s+)*(?:eintritt|es|das|ein\s+ticket|eine\s+karte)(?:\s+(?:da|dort|denn))*\W*$|^\W*(?:und\s+)?(?:wie\s+teuer\s+ist\s+(?:der\s+)?eintritt|eintrittspreise?)\W*$", _I)
_LEFT = re.compile(r"^\W*(?:und\s+)?was\s+(?:ist|steht|bleibt|gibt\s+es)\s+(?:(?:denn|jetzt|sonst|heute|da)\s+)*noch(?:\s+(?:alles|zu\s+tun|offen|übrig|an|zu\s+erledigen))+\W*$", _I)
_REGULAR = re.compile(r"\b(?:jeden\s+(?:tag|morgen|werktag)|täglich|unter\s+der\s+woche|werktags|wochentags|(?:von\s+)?montags?\s+bis\s+freitags?|am\s+wochenende)\b", _I)
_DONE_YET = re.compile(r"^\W*(?:und\s+)?(?P<a>wann\s+(?:ist|wird)|ist|läuft|wie\s+lange\s+(?:läuft|braucht|dauert))\s+(?:sie|er|die|der)\s+(?P<b>(?:denn\s+|noch\s+|schon\s+)*(?:fertig|noch))?\W*$", _I)
_MACHINE = re.compile(r"\b(?:waschmaschine|trockner|geschirrspüler|spülmaschine)\b", _I)


_STATION = re.compile(r"^\W*(?:(?:und|oder|dann|lieber|nein|doch|jetzt|bitte)\W+)*(?P<s>(?:n-?joy|ndr|wdr|swr|hr|mdr|br|rbb|sr|ffn|antenne|r\.?\s?sh|radio|rock|delta|bayern|1\s?live|dlf|deutschlandfunk|energy|ffh|bigfm|klassik)\b[\wäöüß .-]{0,20})\W*$", _I)
_MATH = re.compile(r"^\W*(?:(?:und|dann|das|jetzt|noch)\W+)*(?P<o>geteilt\s+durch|durch|mal|plus|minus|mal\s+genommen\s+mit)\s+(?P<n>\d+(?:,\d+)?)\W*$", _I)
_CAR_IT = re.compile(r"\b(?:ist|wird)\s+(?P<e>es|er|sie)\s+(?:(?:denn|eigentlich|gerade|schon|noch|auch|wieder)\s+)*(?:voll|abgeschlossen|zu|offen|geladen|angesteckt|fertig(?:\s+geladen)?)\W*$", _I)
_HE = re.compile(r"\b(?:wie\s+alt\s+(?:ist|war|wurde)|(?:wann|wo)\s+(?:ist|wurde)|ist|lebt|mit\s+wem\s+ist)\s+(?P<e>er|sie)\b(?=.*\b(?:geboren|gestorben|verheiratet|noch)\b|\W*$)", _I)
_FULL_NAME = re.compile(r"\b(?P<x>[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?\s+(?:(?:von|van|de|der)\s+)?[A-ZÄÖÜ][a-zäöüß]{2,})\b")
_FACT = re.compile(r"^(?P<h>\W*(?:erika\W+)?(?:und\s+)?wie\s+(?:hoch|groß|alt|lang|schwer|tief|breit|viele\s+(?:einwohner|menschen|leute)|schnell)\s+(?:ist|sind|hat|wird|wohnen\s+in|leben\s+in)\s+)(?P<x>.+?)\W*$", _I)
_AND_X = re.compile(r"^\W*(?i:und)\s+(?P<x>(?:(?:der|die|das|in)\s+)?[A-ZÄÖÜ][\wäöüß-]+(?:\s+(?:(?:in|von|der|am)\s+)*[A-ZÄÖÜ][\wäöüß-]+)*)\W*$")


def _named(t: str, person: str | None) -> str | None:
    """Bezüge, bei denen das Falsche geschah: „Schick ihn nach Hause“ traf einen anderen Roboter, „und dass sie nicht warten soll“
    wurde nur behauptet, „NDR 2“ nach dem Radio ebenso."""
    him = re.search(r"\b(?:ihn|dem|er)\b", t, _I) and re.match(r"^\W*(?:(?:dann|bitte|und|ok|okay)\W+)*(?:schick|stopp|halt|lass|ruf|hol)\w*\s+(?P<h>ihn|den)\b", t, _I)
    rooms = re.match(r"^\W*(?:und\s+)?welche\s+(?:räume|zimmer)\s+hat\s+er\b", t, _I)
    tell = re.match(r"^\W*und\s+(?:sag\s+(?:ihr|ihm)\s+(?:auch\s+)?(?:noch\s+)?,?\s*)?(?:auch\s+)?dass\s+(?P<x>.+)$", t, _I)
    station, math, car, he, more = _STATION.match(t), _MATH.match(t), _CAR_IT.search(t), _HE.search(t), _AND_X.match(t)
    drop = re.match(r"^\W*(?:und\s+|bitte\s+)*(?:lösch|streich|entfern)\w*\s+(?:bitte\s+)?die\s+(?P<n>erste|zweite|dritte|letzte)\W*$", t, _I)
    average = re.search(r"\bstrom\w*\b", t, _I) and re.search(r"\b(?:durchschnitt\w*|im\s+schnitt)\b", t, _I) and re.search(r"verbrauch\w*|\bbrauch\w*", t, _I)
    better = re.match(r"^\W*(?:und\s+)?wann\s+(?:(?:denn|dann|ist\s+es|wäre\s+es|wird\s+es)\s+)*(?:besser|am\s+besten|sonst)\W*$", t, _I)
    if average and not re.search(r"\b(?:nacht\w*|deutschland|haushalt\w*|person\w*|monat|woche|jahr)\b", t, _I):
        return "Wie viel Strom haben wir letzten Monat verbraucht?"          # nennt den Schnitt am Tag
    if not any((him, rooms, tell, station, math, car, he, more, drop, better)) and not re.search(r"\bmach\w*\s+(?:es|das)\s+(?:bitte\s+)?(?:an|aus)\W*$", t, _I):
        return None
    base, reply = _before(person, t)
    asked, replies = _earlier(person)
    if him or rooms:
        try:
            from app.services import equipment
            names = [r["name"] for r in [*equipment.robots(equipment.config()), *equipment.robots(equipment.config(), "lawn_mower")]]
        except Exception:  # noqa: BLE001
            names = []
        for line in [reply, base, *replies[1:3], *asked[1:3]]:
            hit = [n for n in names if n.lower() in line.lower()]
            if len(hit) == 1:
                return re.sub(r"\b(?:ihn|den|er)\b", hit[0], t, count=1, flags=_I)
        return None
    if tell and (m := re.match(r"Ist unterwegs an (?P<n>[^:]+):", reply)):
        return f"Sag {m['n']}, dass {tell['x']}"
    if station and re.match(r"Ich spiele ", reply):
        return f"Spiel {station['s'].strip()}"
    if math and (m := re.match(r"Das ergibt (?P<n>-?[\d.]+(?:,\d+)?)\.", reply)):
        return f"Was ist {m['n'].replace('.', '')} {' '.join(math['o'].lower().split())} {math['n']}?"
    if car and re.search(r"\b(?:auto|wagen)\b", f"{base} {reply}", _I) and not re.search(r"\bwaschmaschine|trockner\b", base, _I):
        if re.match(r"\W*(?:und\s+)?wann\b", t, _I):
            return "Lädt das Auto gerade?"                # die Antwort nennt Akkustand und, wenn es lädt, die Restzeit
        return f"{t[:car.start('e')]}das Auto{t[car.end('e'):]}"
    if he:
        who = next((m["x"] for r in [reply, *replies[1:2]] if (m := _FULL_NAME.search(re.sub(r"^\w+\s", "", r)))), None)
        return f"{t[:he.start('e')]}{who}{t[he.end('e'):]}" if who and not re.match(r"(?:Der|Die|Das|In|Am|Im)\b", who) else None
    if more and (m := _FACT.match(base)):
        return f"{re.sub(r'^\W*(?:und )?', '', m['h'], flags=_I)}{more['x']}?"
    if drop and (m := re.match(r"Deine Erinnerungen: (?P<x>.+)$", reply)):
        rows = [x.strip(" .•") for x in re.split(r"[;•]|,\s+(?=\S+.*?\b(?:um|morgen|heute|am)\b)", m["x"]) if x.strip(" .•")]
        i = {"erste": 0, "zweite": 1, "dritte": 2, "letzte": -1}[drop["n"].lower()]
        if -1 <= i < len(rows):
            text = re.split(r"\s+(?:heute|morgen|übermorgen|am|um|in)\s+", rows[i])[0]
            return f"Lösche die Erinnerung {re.sub(r'^(?:den|die|das|der|dem) ', '', text)}"
    if (off := re.match(r"^\W*(?:(?:dann|bitte|ok|okay)\W+)*mach\w*\s+(?:es|das)\s+(?:bitte\s+)?(?P<w>an|aus)\W*$", t, _I)) and (m := re.search(r"\b(?P<p>im|in\s+der)\s+(?P<r>[A-ZÄÖÜ][\wäöüß-]+)\b.*\blicht", base, _I)):
        return f"Mach das Licht {m['p']} {m['r']} {off['w']}"
    if better and (m := _MACHINE.search(base)):
        return f"Wann soll ich {'den' if m.group(0).lower() in ('trockner', 'geschirrspüler') else 'die'} {m.group(0)} anmachen?"
    return None


def _short(t: str, person: str | None) -> str | None:
    """Nachfragen, die das Modell falsch bezog: Auf „15 Prozent von 240“ und „und 20 Prozent?“ fragte Erika, welches Licht gemeint ist."""
    if said := _named(t, person):
        return said
    if m := re.match(r"^\W*(?:(?:dann|ach|ok|okay|und)\W+)*mach\w*\s+(?:bitte\s+)?(?:daraus|draus)\s+(?:bitte\s+)?(?P<t>(?:halb\s+|viertel\s+\w+\s+)?\w+(?::\d\d)?\s*uhr)\W*$", t, _I):
        shown = re.match(r"^(?:Heute|Morgen|Übermorgen|\w+tag|Mittwoch)[^:;]{0,12} um \d\d:\d\d Uhr (?P<x>[^,;:]{3,60})\.$", (_earlier(person)[1] or [""])[0].strip())
        if shown:                                # „Wann ist Friseur?“ – „Mach daraus 15 Uhr“
            return f"Verschieb {shown['x']} auf {m['t']}"
    if re.match(r"^\W*(?:(?:doch|ok|okay|und)\W+)*(?:lad|mach)\w*\s+(?:(?:bitte|doch|wieder)\s+)*weiter\W*$", t, _I) and any("das Laden gestoppt" in r for r in _earlier(person)[1][:1]):
        return "Lade das Auto weiter"
    pct = re.match(r"^\W*(?:und\s+)?(?:was\s+(?:sind|ist)\s+)?(?:mit\s+|bei\s+)?(?P<p>\d+(?:,\d+)?)\s*(?:%|prozent)\W*$", t, _I)
    rank, far, there, price, left, regular, ready = _RANK.match(t), _HOW_LONG.match(t), _THERE.match(t), _PRICE.match(t), _LEFT.match(t), len(t.split()) <= 7 and _REGULAR.search(t), _DONE_YET.match(t)
    if not any((pct, rank, far, there, price, left, regular, ready)):
        return None
    base, reply = _before(person, t)
    asked, replies = _earlier(person)
    if pct:
        return f"Was ist {pct['p']} Prozent von {m['n'].rstrip('.,')}?" if (m := _TV_PCT.search(base)) else None
    if rank and (m := re.search(r"\b(?:Tabelle|Platz \d+)\b.*?\b(?P<x>(?:[12]\. Bundesliga|3\. Liga|Bundesliga))", reply)):
        return f"Wer steht auf dem letzten Platz der {m['x']}?" if rank["l"] else f"Wer steht auf {({'zweiter': 'Platz 2', 'dritter': 'Platz 3', 'vierter': 'Platz 4'}.get(rank['w'].lower()) or rank['w'].capitalize())} der {m['x']}?"
    if far:
        from app.services.rephrase import places
        goal = next((m["x"] for q in [base, *asked[:3]] if (m := _GOAL.search(places(q)))), None)
        return (f"Wie lange fahre ich nach {goal}?" if far["k"].lower() == "lange" else f"Wie weit ist es nach {goal}?") if goal else None
    if there:
        city = next((m["x"] for q in [reply, base, *asked[:2]] if (m := _CITY.search(q))), None)
        day = re.search(r"\bmorgen\b", t, _I)
        return f"Wie wird das Wetter {'morgen' if day else 'heute'} in {city}?" if city else None
    if price and (m := re.match(r"Suche im Internet nach (?P<x>.+)$", next((q for q in [base] if q), ""))):
        what = re.sub(r"\b(?:Öffnungszeiten|heute|morgen|übermorgen|Wochenende|\w+tag|Mittwoch)\b", " ", m["x"], flags=_I)
        return f"Suche im Internet nach Eintrittspreise {' '.join(what.split())}" if what.strip() else None
    if left and re.search(r"^(?:Eingetragen:|Fällig:|Hausaufgaben:)|\bHausaufgabe", reply):
        return "Welche Hausaufgaben sind fällig?"
    if regular and (m := re.match(r"Wecker\b.*?(\d\d:\d\d) Uhr", reply)):
        return f"Weck mich {regular.group(0)} um {m[1]} Uhr"
    if regular and reply.startswith("Einen Wecker kann ich nur einmal"):
        return f"Weck mich {regular.group(0)} um 6 Uhr"           # dieselbe ehrliche Antwort statt „nenn mir die Tage einzeln“
    if ready and (m := _MACHINE.search(base)):
        head = " ".join(ready["a"].split())
        return f"{head[:1].upper()}{head[1:]} {'der' if m.group(0).lower() in ('trockner', 'geschirrspüler') else 'die'} {m.group(0)[:1].upper()}{m.group(0)[1:]} {ready['b'] or 'noch'}?"
    return None


def complete(text: str, person: str | None, core: Any) -> str | None:
    """Der vollständige Satz oder None, wenn nichts zu ergänzen ist."""
    t = " ".join((text or "").split())
    from app.services import lookup_offer, lookup_open, robot_speech
    if what := lookup_open.open_query(t):
        return f"Suche im Internet nach {what}"
    if not t or len(t) > 90 or len(t.split()) > 12:
        return None
    if lookup_open.wanted(t) and (what := lookup_open.from_before(t, _earlier(person)[0])):
        return f"Suche im Internet nach {what}"
    if robot_speech.is_yes(t) or re.match(r"^\W*(?:ja\W+)?(?:such|schau|guck|sieh)\w*(?:\s+(?:bitte|mal|doch|das|nach|raus|heraus))+\W*$", t, _I):
        said, replies = _earlier(person)
        what = lookup_offer.query(replies[0], [x for x in said if x.strip() != text.strip()]) if replies else None
        return f"Suche im Internet nach {what}" if what else None
    if said := _short(t, person):
        return said
    if _SUN_MORE.match(t):
        base, reply = _before(person, t)
        if _SUN_TALK.search(f"{base} {reply}") and not re.search(r"verbrauch|\bakku\b|\bgestern\b|\bletzte", base, _I):
            day = re.search(r"\b(?:morgen|übermorgen)\b", base, _I)
            return f"Wie viel Strom könnte die Solaranlage {day.group(0).lower() if day else 'heute'} noch produzieren?"
        return None
    if (m := re.match(rf"^\W*(?:und\s+)(?:am|an|zu|über)\s+(?P<x>{_FEAST})\W*$", t, _I)):
        base, _reply = _before(person, t)
        return _swap_time(base, f"an {m['x'][:1].upper()}{m['x'][1:]}") if base and len(base) < 140 and _QUESTION.search(base) and not _ORDER.match(base) else None
    when, after, word = _AND_TIME.match(t), _DAY_AFTER.match(t), _AND_WORD.match(t)
    they, cost, that, rest = _BALL.search(t) and _THEY.search(t), _COST.match(t), _LIST_THAT.match(t), _REST_TOO.match(t)
    if re.match(r"\W*(?:und\s+)?wer\s+hat\s+(?:da\s+)?(?:die\s+tore|das\s+tor)\b", t, _I):
        team = next((x for q in _earlier(person)[0][:4] if (x := _team(q))), None)                 # „Wer hat die Tore geschossen?“ nach „Wie hat Nord gespielt?“
        return f"Wer hat die Tore geschossen beim Spiel von {team}?" if team and not _team(t) else None
    if (m := re.match(r"\W*(?:und\s+)?(?:wie\s+weit\s+komme?\s+(?:ich|wir)\s+(?:damit|dann|noch)|(?:mit|bei)\s+(?P<p>\d{1,3})\s*(?:%|prozent))\W*$", t, _I)) and any(re.search(r"Akku|Reichweite|Kilometer weit", r) for r in _earlier(person)[1][:1]):
        return f"Wie viel Reichweite hat das Auto bei {m['p']} Prozent?" if m["p"] else "Wie viel Reichweite hat das Auto?"
    him = re.search(r"\ber\b", t, _I) and _ROBOT_ASK.search(t) and _QUESTION.search(t)
    her = re.search(r"\b(?:sie|er)\b", t, _I) and re.search(r"\b(?:geburtstag|alt|kommt|zu\s*hause|unterwegs)\b", t, _I) and _QUESTION.search(t)
    if when and not when["and"] and not t.endswith("?"):
        when = None                                         # „morgen“ allein kann eine Antwort auf Erikas Frage sein
    same = _SAME_SPAN.match(t)
    if not any((same, when, after, word, they, cost, that, rest, him, her)):
        return None
    base, reply = _before(person, t)
    if same:
        old = re.search(r"\b(?:diese|letzte|vorige|vergangene|nächste|kommende)(?P<e>[nrms]?)\s+(?P<u>woche|monat|jahr|wochenende)\b", base, _I)
        return f"{base[:old.start()]}{same['w'].lower()}{old['e']} {old['u']}{base[old.end():]}" if old and not _ORDER.match(base) else None
    if that and (m := re.match(r"Nein, (?P<x>.+?) steht nicht auf der Einkaufsliste", reply)):
        return f"Setz {m['x']} auf die Einkaufsliste"
    if that:
        if reply and len(reply) < 600 and not re.match(r"Auf die Einkaufsliste|Von der Einkaufsliste|Die Einkaufsliste", reply) and re.search(r",|\bund\b", reply):
            return f"Setz auf die Einkaufsliste, was hier genannt wird: {reply}"
        return None
    if rest:
        return "Mach alle Lichter aus" if re.match(r"Licht .+ aus\.$", reply.strip()) else None
    if cost:
        # auch über einen Zwischensatz hinweg: „… verbraucht“ — „ist das viel?“ — „was kostet uns das?“
        used = next((r for r in _earlier(person)[1][:2] if re.search(r"Kilowattstunden Strom verbraucht|habt ihr .*Kilowattstunden verbraucht", r)), "")
        m = re.match(r"(Heute|Gestern|Vorgestern|Diese Woche|Letzte Woche|Diesen Monat|Letzten Monat)", used)
        return f"Wie hoch waren die Stromkosten {m[1][0].lower() + m[1][1:] if m else 'heute'}?" if used else None
    if not base or len(base) > 140:
        return None
    ask = bool(_QUESTION.search(base)) and not _ORDER.match(base)
    if when or after:
        return (_swap_time(base, when["t"]) if when else _day_after(base)) if ask else None
    names = core._person_names()
    if they and not _team(t) and (team := next((x for q in [base, *_earlier(person)[0][:4]] if (x := _team(q))), None)):
        verb = they["v"].lower()
        return f"{t[:they.start()]}{_SINGULAR.get(verb, verb)} {team}{t[they.end():]}"
    if him:
        try:
            from app.services import equipment
            robots = [r["name"] for r in equipment.robots(equipment.config())]
        except Exception:  # noqa: BLE001
            robots = []
        said = [n for n in robots if n.lower() in f"{base} {reply}".lower()]
        if said or re.search(r"\b(?:\w*roboter|\w*sauger)\b", base, _I):
            return re.sub(r"\ber\b", said[0] if len(said) == 1 else "der Saugroboter", t, count=1, flags=_I)
    if her:
        known = [n for n in names if re.search(rf"\b{re.escape(n)}\b", base, _I)]
        return re.sub(r"\b(?:sie|er)\b", known[0], t, count=1, flags=_I) if len(known) == 1 else None
    return _swap_word(base, word, names) if word and ask else None
