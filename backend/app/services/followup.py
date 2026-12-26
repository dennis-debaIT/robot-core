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
_COST = re.compile(r"^\W*(?:und\s+)?(?:was|wie\s*viel|wie\s+teuer)\s+(?:(?:kostet|kosten|ist|war|macht|sind)\s+)(?:(?:uns|mich|das|es|dann|denn|in\s+euro|an\s+geld)\W*)+$", _I)
_LIST_THAT = re.compile(r"^\W*(?:(?:ja|gut|ok|okay|dann|super|bitte)\W+)*(?:setz|pack|schreib|tu|nimm|mach)\w*\s+(?:mir\s+|bitte\s+|dann\s+)*(?:das|die|es|sie|alles|diese|den\s+rest|die\s+(?:zutaten|sachen|artikel)|alle\s+zutaten)(?:\s+(?:alles|auch|noch|mit|bitte|da|alle|fehlenden|zutaten|dann|dafür))*\s+(?:drauf|dazu|rauf|auf\s+(?:die|den|unsere)\s+(?:einkaufs)?(?:liste|zettel))\W*$", _I)
_REST_TOO = re.compile(r"^\W*(?:und\s+)?(?:(?:den|der)\s+rest|die\s+(?:anderen|übrigen|restlichen)|alle\s+anderen)(?:\s+(?:auch|noch|bitte|aus))*\W*$", _I)
_BALL = re.compile(r"\b(?:platz|spiel\w*|gegen\s+wen|punkte|tore|gewonnen|verloren|steigen|tabelle|meister|anpfiff|trainer)\b", _I)
_THEY = re.compile(r"\b(?P<v>stehen|spielen|haben|sind|steigen|werden|steht|spielt|hat|ist)\s+(?P<p>die|sie|er|der)\b", _I)
_SINGULAR = {"stehen": "steht", "spielen": "spielt", "haben": "hat", "sind": "ist", "steigen": "steigt", "werden": "wird"}
_ROBOT_ASK = re.compile(r"\b(?:zuletzt|gebraucht|gefahren|gereinigt|gesaugt|gewischt|geschafft|unterwegs|fertig)\b", _I)
# „und was könnte drin sein?“ nach der Frage, was die Solaranlage heute schafft
_SUN_MORE = re.compile(r"^\W*(?:(?:und|aber|ok|okay|hm+|na|ja)\W+)*(?:was|wie\s*viel)\s+(?:(?:könnte|kann|wäre|ist|wird|würde|geht|kommt|käme|schafft\s+(?:sie|die)|dürfte)\b)(?:\s+(?:es|das|da|denn|sie|heute|noch|insgesamt|maximal|ungefähr|etwa|so|voraussichtlich|am\s+ende))*"
                       r"(?:\s+(?:drin|möglich|werden|sein|schaffen|zusammen\w*|dazu\w*|rein\w*|rauskommen|kommen|rum\w*))+\W*$|^\W*(?:und\s+)?wie\s*viel\s+(?:kommt|wird|geht)\s+(?:da\s+|es\s+)?(?:heute\s+)?noch(?:\s+(?:dazu|rein))?\W*$", _I)
_SUN_TALK = re.compile(r"\b(?:solar\w*|pv\S*|photovoltaik\w*|sonnenstrom)\b|\bstrom\b.*\b(?:produzier\w*|erzeug\w*)", _I)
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
    return words[-1] if words else None


def complete(text: str, person: str | None, core: Any) -> str | None:
    """Der vollständige Satz oder None, wenn nichts zu ergänzen ist."""
    t = " ".join((text or "").split())
    if not t or len(t) > 90 or len(t.split()) > 12:
        return None
    from app.services import lookup_offer, robot_speech
    if robot_speech.is_yes(t) or re.match(r"^\W*(?:ja\W+)?(?:such|schau|guck|sieh)\w*(?:\s+(?:bitte|mal|doch|das|nach|raus|heraus))+\W*$", t, _I):
        said, replies = _earlier(person)
        what = lookup_offer.query(replies[0], [x for x in said if x.strip() != text.strip()]) if replies else None
        return f"Suche im Internet nach {what}" if what else None
    if _SUN_MORE.match(t):
        base, reply = _before(person, t)
        if _SUN_TALK.search(f"{base} {reply}") and not re.search(r"verbrauch|\bakku\b|\bgestern\b|\bletzte", base, _I):
            day = re.search(r"\b(?:morgen|übermorgen)\b", base, _I)
            return f"Wie viel Strom könnte die Solaranlage {day.group(0).lower() if day else 'heute'} noch produzieren?"
        return None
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
