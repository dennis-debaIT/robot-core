"""„Merk dir, dass ich gern Kaffee mit Hafermilch trinke“: Was jemand über sich selbst sagt, gehört ins Profil.

Klare Vorlieben, Beruf, Größe und Ähnliches kommen unter das passende Merkmal, alles andere bleibt als eigener Satz stehen (``TRAIT``).
Notiz bleibt, was mit einer Zeit, einer Pflicht oder einem Ort zu tun hat, und alles Geheime. Wer um Merken bittet, bekommt es immer
gespeichert: Das Sprachmodell sagte sonst „merke ich mir“, und es stand nirgends."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any

TRAIT = "personal"
MAX_CHARS = 160
_I = re.IGNORECASE
_FILL = r"(?:\s+(?:bitte|mal|doch|auch|noch|einfach|gut))*"
_SAY = re.compile(rf"^\W*(?:erika\W+)?(?:(?:bitte|ja|also|und)\W+)*(?:"
                  rf"(?:merk|speicher)\w*(?:\s+dir)?|(?:kannst|könntest|würdest|sollst|musst|darfst|solltest)\s+du(?:\s+dir)?{_FILL}(?:\s+(?:merken|speichern))?|du\s+(?:kannst|sollst|musst|darfst|solltest)\s+dir{_FILL}\s+(?:merken|speichern)"
                  rf"|vergiss{_FILL}\s+(?:nicht|nie)|behalte?{_FILL}(?:\s+im\s+(?:kopf|hinterkopf))?)(?:\s+dir)?{_FILL}(?:\s+(?:das|folgendes)\b)?{_FILL}\s*[,:]?\s*(?P<dass>dass?\s+)?(?P<x>\S.*)$", _I)
_ME = re.compile(r"^(?:ich|wir|mein\w*|unser\w*|mir|mich|uns)\s+\S", _I)
_ASKED = re.compile(r"\b(?:merk\w*|speicher\w*|vergiss|behalte?)\b", _I)
_NOTE = re.compile(r"\b(?:heute|morgen|übermorgen|gestern|gleich|nachher|später|vorhin|gerade|eben|bald|noch|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|wochenende|nächste\w*|kommende\w*|letzte\w*|uhr|"
                   r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|muss|müssen|soll\w*|will|wollte|brauche?n?|gelegt|gestellt|geparkt|parke|liegt|liegen|steht|stehen|hängt|versteckt|"
                   r"bestellt|gekauft|bezahlt|geliehen|verliehen|termin\w*|pin\w*|puk|passw\w*|kennw\w*|\w*code|\w*schlüssel|wlan\w*|login\w*|benutzername\w*|geheim\w*|zugang\w*|iban|konto\w*|\w*kartennummer|zu\s+hause|unterwegs|nicht\s+(?:da|hier))\b|\d{1,2}\.\s*\d", _I)
_VERB_END = re.compile(r"(?:^|\s)(?:bin|sind|ist|hat|mag|[a-zäöüß]{2,}(?:e|en|t))$")


def _turn(said: str) -> str | None:
    """Nebensatz zu Hauptsatz, auch mit „und“, mit „wenn …“ dahinter und mit Kommazahlen."""
    main_clause = import_module("app.skills.017_tell_person").main_clause
    said = re.sub(r"(?<=\d),(?=\d)", "\u2024", said.strip(" .!"))
    said, comma, rest = said.partition(",")
    who, _, body = said.partition(" ")
    left, und, right = body.partition(" und ")
    if und and who.lower() in ("ich", "wir") and _VERB_END.search(left) and _VERB_END.search(right):
        a, b = main_clause(f"{who} {left}").strip(" ."), main_clause(f"{who} {right}").strip(" .")
        out = f"{a} und {b[0].lower()}{b[1:]}"
    else:
        out = main_clause(said).strip(" .")
    if out.startswith("Es geht darum"):
        return None
    return (out + (f",{rest}" if comma else "")).replace("\u2024", ",")


def request(text: str) -> tuple[bool, str] | None:
    """(mit „dass“, Inhalt), wenn jemand Erika bittet, sich etwas zu merken."""
    t = " ".join((text or "").split())
    m = _SAY.match(t)
    if not m or not _ASKED.search(t[:m.start("x")]) or re.match(r"(?:ob|was|wo|wer|wie|wann|das|es|dich|dir)\b\W*(?:\w+\W*){0,3}$", m["x"], _I):
        return None
    return bool(m["dass"]), m["x"].strip(" .!?")


def parse(text: str) -> str | None:
    """Der gesagte Satz als Hauptsatz („Ich trinke gern Kaffee mit Hafermilch“) oder ``None``, wenn es kein Satz über die Person selbst ist."""
    r = request(text)
    if not r or not _ME.match(r[1]) or len(r[1]) > MAX_CHARS or re.sub(r"\b(?:mon|diens|donners|frei|sams|sonn)tags\b|\bmittwochs\b", "", r[1], flags=_I) and _NOTE.search(r[1]):
        return None
    said = _turn(r[1]) if r[0] else r[1]
    return said[:1].upper() + said[1:] if said and len(said.split()) >= 3 else None


# ── Nebenbei gesagt ─────────────────────────────────────────────────────────

_ASIDE = re.compile(r"\b((?:ich|wir|mein\w*\s+[\wäöüß-]+)\s+(?:bin|sind|mag|mögen|habe?n?|vertrage?n?|spiele?n?|esse?n?|trinke?n?|ist|heißt))\s+(?:(?:eigentlich|übrigens|leider|ja|auch|echt|wirklich|halt|aber|nämlich|jetzt|inzwischen|mittlerweile)\s+)+", _I)
_LASTING = re.compile(r"^(?:mein\w*\s+lieblings(?!essen\b|getränk\b|farbe\b)[\wäöüß]+\s+(?:ist|sind)\s+\S+.*|alle\s+nennen\s+mich\s+\S+|ich\s+bin\s+(?:hoch\s*|stark\s+)?(?:allergisch\s+(?:gegen|auf)\s+\S+.*|vegetarier\w*|veganer\w*|vegetarisch|vegan|linkshänder\w*|diabetiker\w*|farbenblind|schwerhörig)|ich\s+(?:vertrage?|esse?)\s+kein\w*\s+\S+.*"
                      r"|ich\s+habe?\s+(?:eine\s+)?(?:[\wäöüß-]*(?:allergie|intoleranz|unverträglichkeit)\b.*|höhenangst|flugangst|platzangst|diabetes|zöliakie|asthma)"
                      r"|ich\s+spiele?\s+(?:\w+\s+)?(?:gitarre|klavier|schlagzeug|geige|flöte|trompete|bass|saxofon|saxophon|keyboard|orgel|cello|fußball|handball|tennis|volleyball|basketball|schach|golf)\b.*)$", _I)


def tidy(text: str) -> str:
    """„Ich mag eigentlich keinen Fisch mehr“ → „Ich mag keinen Fisch“: Füllwörter verdeckten, was gemeint war."""
    out = _ASIDE.sub(r"\1 ", " ".join((text or "").split()))
    return re.sub(r"(\bkein\w*\s+[\wäöüß-]+)\s+mehr\b", r"\1", out, flags=_I) if re.search(r"\bich\b", out, _I) else out


def aside(text: str) -> str | None:
    """Bleibende Angaben, die jemand einfach so erwähnt: Allergie, Ernährung, Instrument."""
    said = tidy(text).strip(" .!")
    if m := re.search(r"\b(?:alle|die\s+meisten|meine\s+freunde)\s+nennen\s+mich\s+(?:nur\s+|immer\s+)*[A-ZÄÖÜ][\wäöüß-]+$", said):
        said = m[0]                 # „Ich heiße Alexander, aber alle nennen mich Alex“
    if said.endswith("?") or len(said) > 100 or _NOTE.search(said) or "," in said or not _LASTING.match(said):
        return None
    return said[:1].upper() + said[1:]


# ── Speichern ───────────────────────────────────────────────────────────────

def keep(said: str, person: str, core: Any) -> None:
    """Als eigener Satz. „Meine Schuhgröße ist 44“ ersetzt „Meine Schuhgröße ist 43“."""
    if head := re.match(r"^(?:mein|unser)\w*\s+[\wäöüß-]+\s+(?:ist|heißt|sind|heißen)\b", said, _I):
        me = core.profile.get_person(person) or {}
        for f in me.get("facts") or []:
            if f.get("trait_type") == TRAIT and str(f["value"]).lower().startswith(head[0].lower()) and str(f["value"]).lower() != said.lower():
                core.profile.delete_fact(me["id"], f["id"])
    core.profile.upsert_fact(person_name=person, trait_type=TRAIT, value=said, source_memory_id=None, confidence=1.0)


def remember(text: str, person: str | None, core: Any) -> str | None:
    """Trägt es ein und sagt, was gemerkt wurde. Ohne gewählte Person bleibt es eine Notiz: Erika wüsste nicht, wer „ich“ ist."""
    if about := _other(text, person, core):
        return about
    said = parse(text) if person else None
    casual = None if said or not person else aside(text)
    if not (said or casual) or not core.profile.get_person(person):
        return None
    from app.brain.decision_engine import CandidateKind
    from app.modules.kitchen import talk
    said = said or casual
    if m := re.match(r"ich\s+(?:bin\s+keine?|esse\s+nicht(?:\s+mehr)?)\s+(vegetari|vega)", said, _I):      # „Ich bin kein Vegetarier mehr“
        from app.modules.kitchen import service as kitchen
        kitchen.set_prefs(avoid=[a for a in kitchen.prefs()["avoid"] if not (a["who"] == person and a["what"].startswith(m[1].lower()[:4]))])
        me = core.profile.get_person(person)
        for f in me.get("facts") or []:
            if f.get("trait_type") == TRAIT and re.match(rf"ich\s+(?:bin|esse|ernähre\s+mich)\s+{m[1]}", str(f["value"]), _I):
                core.profile.delete_fact(me["id"], f["id"])
    plain = tidy(said)
    if answer := talk.tastes(f"{plain}.", person):           # „ich vertrage keine Milch“ zählt auch beim Kochen
        keep(said, person, core)
        return answer
    known = [c for c in core.decision_engine.analyze_chat(f"{plain}.", person).candidates
             if c.kind == CandidateKind.PROFILE and c.subject == person and c.profile_value and not c.category.startswith(("response_", "interest_"))]
    if len(known) == 1 and " und ich " not in said and not (known[0].category == "preference" and re.search(r"\blieblings", said, _I)):
        c = known[0]
        core.profile.upsert_fact(person_name=person, trait_type=c.category, value=c.profile_value, source_memory_id=None, confidence=c.confidence)
    elif casual and not re.search(r"allerg|intoleranz|unverträglich|vertrag|vega|vegeta|zöliakie|diabet", casual, _I):
        keep(said, person, core)
        return None                                          # Hobbys: gemerkt, und das Gespräch geht normal weiter
    else:
        keep(said, person, core)
    return f"Gemerkt: „{said}.“"


_PROMISE = re.compile(r"\bmerke?\s+(?:es\s+|das\s+)?(?:ich\s+)?mir\b|\b(?:das\s+)?habe?\s+ich\s+mir\s+(?:\w+\s+)?gemerkt\b|\bspeichere?\s+ich\b", _I)
_LEAD = re.compile(r"^(?:(?:nein|nee|ja|doch|also|ach|und|übrigens|das\s+stimmt\s+(?:so\s+)?nicht|stimmt\s+nicht|erika)\W+)+", _I)
_PASSING = re.compile(r"\b(?:traurig|müde|krank|hunger|durst|gestresst|wütend|sauer|kalt|warm|langweilig|genervt|fertig|froh|glücklich|satt|lust|frage|jetzt|grade|glaube|denke|meine\s+ja)\b", _I)


def honour(reply: str, person: str | None, core: Any) -> None:
    """Sagt das Sprachmodell „merke ich mir“, dann stimmt es auch: Der Satz der Person kommt ins Profil, wenn er noch nirgends steht."""
    if not person or not _PROMISE.search(reply or ""):
        return
    said = tidy(_LEAD.sub("", " ".join((core._get_last_user_message(person) or "").split()))).strip(" .!")
    me = core.profile.get_person(person)
    if not me or said.endswith("?") or not _ME.match(said) or len(said.split()) < 3 or len(said) > MAX_CHARS or _NOTE.search(said) or _PASSING.search(said):
        return
    low = said.lower()
    if any(str(f["value"]).lower() in low or low in str(f["value"]).lower() for f in me.get("facts") or []):
        return
    keep(said[:1].upper() + said[1:], person, core)


def _other(text: str, person: str | None, core: Any) -> str | None:
    """„Merk dir, dass Lina gern Pferde mag“ gehört zu Lina."""
    r = request(text)
    if not r:
        return None
    name = next((n for n in core._person_names() if re.match(rf"{re.escape(n)}\s", r[1], _I) and n != person), None)
    m = name and re.match(rf"^{re.escape(name)}\s+(?:(?:gerne?|sehr|total)\s+)*(?P<no>kein\w*\s+)?(?P<x>[\wäöüß][\wäöüß -]{{2,40}}?)(?P<not>\s+nicht)?\s+(?:(?:gerne?|sehr)\s+)*(?:mag|liebt|isst|trinkt)$"
                          if r[0] else rf"^{re.escape(name)}\s+(?:mag|liebt)\s+(?:(?:gerne?|sehr|total)\s+)*(?P<no>kein\w*\s+)?(?P<x>[\wäöüß][\wäöüß -]{{2,40}}?)(?P<not>\s+nicht)?$", r[1], _I)
    if not m or _NOTE.search(r[1]):
        return None
    no = bool(m["no"] or m["not"])
    core.profile.upsert_fact(person_name=name, trait_type="dislike" if no else "preference", value=m["x"].strip(), source_memory_id=None, confidence=0.9)
    return f"Gemerkt: {name} mag {m['x'].strip()}{' nicht' if no else ''}."


def as_note(text: str) -> str | None:
    """Um Merken gebeten, aber kein Fall fürs Profil: wird eine Notiz in ganzen Sätzen."""
    r = request(text)
    if not r or len(r[1].split()) < 2:
        return None
    said = (_turn(r[1]) if r[0] else None) or r[1]
    return said[:1].upper() + said[1:]


# ── Wiederfinden ────────────────────────────────────────────────────────────

_STOP = frozenset("""habe hast hat haben bin bist ist sind mein meine meinen meiner meinem unser unsere unseren mich mir uns ich wir welche welcher welches welchen was wer wie wo wann warum eigentlich
    heißt heißen heiße denn noch gerne gern nicht eine einen einer kein keine keinen über dass weißt sagen sage kannst oder auch immer alle alles groß alt lange viel viele wird werde machen mache macht liebsten""".split())
_ASK_ME = re.compile(r"^\W*(?:erika\W+)?(?:(?:und|weißt\s+du(?:\s+noch)?|sag\s+mal|sag\s+mir)\W+)*(?:was|wer|wie|wo|wann|welche\w*|wen|bin|habe?|mag|trinke|esse|spiele|vertrage|an\s+welch\w*)\b", _I)
_MINE = re.compile(r"\b(?:ich|wir|mein\w*|mich|uns|unser\w*)\b", _I)
_HOUSE = re.compile(r"\b(?:termin\w*|kalender|heute|morgen|gestern|woche|auto|akku|strom|verbrauch\w*|solar\w*|wetter|licht\w*|roboter\w*|sauger\w*|timer|wecker|erinnerung\w*|notiz\w*|aufgabe\w*|müll\w*|punkte|einkauf\w*|rechnung|abschlag|paket\w*|geburtstag)\b", _I)
_TRAITS = ((r"lieblingsessen|\besse\s+ich\s+am\s+liebsten", "favorite_food", "Dein Lieblingsessen ist {v}."), (r"lieblingsgetränk|\btrinke\s+ich\s+am\s+liebsten", "favorite_drink", "Dein Lieblingsgetränk ist {v}."),
           (r"lieblingsfarbe", "favorite_color", "Deine Lieblingsfarbe ist {v}."), (r"\bwie\s+groß\s+bin\s+ich\b", "height", "Du bist {v} groß."),
           (r"\bvon\s+beruf\b|\bberuflich\b|\bmein\s+beruf\b|\bals\s+was\s+arbeite\s+ich\b", "occupation", "Du arbeitest als {v}."), (r"\bwo\s+wohne\s+ich\b", "residence", "Du wohnst in {v}."))


def _stems(text: str) -> set[str]:
    return {w[:max(4, len(w) - 2)] for w in re.findall(r"[\wäöüß]{4,}", text.lower()) if w not in _STOP}


def follow_up(text: str, before: str | None) -> str:
    """„Was ist deine Lieblingsfarbe?“ – „Und was ist meine?“"""
    if re.match(r"^\W*und\s+(?:(?:was|welche\w*|wie)\s+ist\s+)?mein\w*\W*$", text or "", _I) and (m := re.search(r"\bdein(\w*)\s+([\wäöüß-]+)", before or "", _I)):
        return f"Was ist mein{m[1]} {m[2]}?"
    return text


def _to_you(said: str) -> str:
    """„Meine Mutter heißt Renate“ → „Deine Mutter heißt Renate.“ Sätze mit „ich“ werden wörtlich zitiert."""
    if re.search(r"\b(?:ich|wir|mich|mir|uns)\b", said, _I):
        return f"Du hast mir gesagt: „{said}.“"
    you = re.sub(r"\bunser(e\w*)?\b", lambda m: ("Eure" if m[0][0] == "U" else "eure") + (m[1] or "e")[1:] if m[1] else ("Euer" if m[0][0] == "U" else "euer"),
                 re.sub(r"\b([Mm])ein", lambda m: ("D" if m[1] == "M" else "d") + "ein", said))
    return you + "."


_INSTRUMENT = r"\b(?:gitarre|klavier|schlagzeug|geige|flöte|trompete|bass|saxofon|saxophon|keyboard|orgel|cello)\b"


def _plain_list(t: str, facts: list[dict[str, Any]]) -> str | None:
    """Ohne Sprachmodell: Vorlieben, Hobbys und Beruf als einfache Aufzählung."""
    def values(*traits: str) -> list[str]:
        return [str(f["value"]) for f in facts if f.get("trait_type") in traits]

    def joined(items: list[str]) -> str:
        return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} und {items[-1]}"
    own = values(TRAIT)
    if m := re.match(r"^\W*mag\s+ich\s+(?:eigentlich\s+)?([\wäöüß -]+?)\W*$", t, _I):
        what = m[1].strip().lower()
        no = what in map(str.lower, values("dislike"))
        return f"{'Nein, du magst' if no else 'Ja, du magst'} {m[1].strip()}{' nicht' if no else ''}." if no or what in map(str.lower, values("preference")) else None
    if re.search(r"\bwas\s+mag\s+ich\b", t, _I):
        no = bool(re.search(r"\bnicht\b", t, _I))
        got = values("dislike" if no else "preference")[-6:]
        return f"Du magst {joined(got)}{' nicht' if no else ''}." if got else None
    rx = r"\b(?:gern\w*|spiele|liebsten)\b" if re.search(r"\bhobb", t, _I) else _INSTRUMENT if re.search(r"\binstrument", t, _I) else None
    hits = [f"„{v}.“" for v in own if rx and re.search(rx, v, _I)][-4:]
    return f"Du hast mir gesagt: {joined(hits)}" if hits else None


def recall(text: str, facts: list[dict[str, Any]]) -> str | None:
    """Fragen nach der eigenen Person aus dem Profil beantworten, ohne Modell und ohne Internet."""
    t = " ".join((text or "").split())
    if len(t) > 110 or not _ASK_ME.match(t) or not _MINE.search(t):
        return None
    for rx, trait, line in _TRAITS:
        if re.search(rx, t, _I):
            if v := next((str(f["value"]) for f in facts if f.get("trait_type") == trait), None):
                return line.format(v=v)
            break
    if (m := re.search(r"\bwie\s+heißt\s+(?:denn\s+|eigentlich\s+)*(?:mein|unser)\w*\s+([\wäöüß-]+)|\bwer\s+ist\s+(?:mein|unser)\w*\s+([\wäöüß-]+)", t, _I)) and (who := (m[1] or m[2]).lower()):
        for f in facts:
            kind, _, name = str(f["value"]).partition(":")
            if name and f.get("trait_type") in ("pet", "family_relation") and kind.strip().lower() == who:
                return f"{'Deine' if re.search(r'(?:mein|unser)e', m[0], _I) else 'Dein'} {(m[1] or m[2])[0].upper() + (m[1] or m[2])[1:]} heißt {name.strip()}."
    if re.search(r"\bwie\s+groß\s+bin\s+ich\b", t, _I):
        return next((_to_you(str(f["value"])) for f in facts if f.get("trait_type") == TRAIT and re.match(r"ich\s+bin\s+\d.*\bgroß\b", str(f["value"]), _I)), None)
    from app.brain import no_llm
    if no_llm.active() and (said := _plain_list(t, facts)):
        return said
    ask = _stems(t)
    if not ask or _HOUSE.search(t):
        return None
    hits = [f for f in sorted(facts, key=lambda f: -int(f.get("id") or 0)) if f.get("trait_type") == TRAIT and all(any(h.startswith(a) or a.startswith(h) for h in _stems(str(f["value"]))) for a in ask)]
    if hits:
        return _to_you(str(hits[0]["value"]))
    if m := re.search(r"\b(?:mein\w*|unser\w*)\s+(lieblings[\wäöüß]+)\b", t, _I):
        what = m[1][0].upper() + m[1][1:]
        return f"Das hast du mir noch nicht verraten. Sag zum Beispiel: Merk dir, {m[0].split()[0].lower()} {what} ist …"
    return None


# Wann das Gesagte ins Gespräch gehört: Fragen zur eigenen Person, Essen, Freizeit, Rat, Geschenke. Nicht bei Licht und Wetter.
_USEFUL = re.compile(r"\b(?:ess\w*|iss\w*|trink\w*|koch\w*|back\w*|hunger|durst|restaurant|rezept\w*|empfiehl\w*|empfehl\w*|vorschlag\w*|idee\w*|soll\w*|könnte\w*|lieber|langweil\w*|müde|schlaf\w*|urlaub|reise\w*|ausflug|wochenende|"
                     r"unternehm\w*|hobb\w*|sport|film\w*|serie\w*|musik|buch|bücher|lesen|spiel\w*|geschenk\w*|schenk\w*|wünsch\w*|freizeit|feierabend|entspann\w*|gesund\w*|schmerz\w*|fahrstuhl|turm|klettern|kennst|weißt|liebst\w*|größe|schuh\w*|kleid\w*|jacke\w*|hose\w*)\b", _I)


def fits(text: str) -> bool:
    return bool(_USEFUL.search(text or "") or _MINE.search(text or "") and _ASK_ME.match(text or ""))


def related(text: str, facts: list[str]) -> bool:
    words = _stems(text or "")
    return any(words & _stems(f) for f in facts)


def spoken(facts: list[dict[str, Any]], limit: int = 5) -> str | None:
    """Zuletzt Gesagtes zuerst."""
    own = [f"„{f['value']}.“" for f in sorted(facts, key=lambda f: -int(f.get("id") or 0)) if f.get("trait_type") == TRAIT][:limit]
    if not own:
        return None
    return f"Du hast mir gesagt: {own[0] if len(own) == 1 else ', '.join(own[:-1]) + ' und ' + own[-1]}"


def forget(facts: list[dict[str, Any]], about: str) -> dict[str, Any] | None:
    """Der eine eigene Satz, in dem alle wichtigen Wörter vorkommen."""
    turned = _turn(about) or about      # „ich früh aufstehe“ steht als „Ich stehe früh auf“ da
    words = [w.lower()[:max(4, len(w) - 2)] for w in re.findall(r"[\wäöüß]{4,}", turned) if w.lower() not in ("dass", "nicht", "eine", "einen", "keine", "mein", "meine")]
    hits = [f for f in facts if f.get("trait_type") == TRAIT and words and all(w in str(f.get("value")).lower() for w in words)]
    return hits[0] if len(hits) == 1 else None
