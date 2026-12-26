"""Meint ein Satz einen Reinigungsauftrag für die Saugroboter?

„Sauge die Küche“ ist eindeutig, genauso oft heißt es aber „die Küche muss gesaugt werden“
(losfahren), „ich muss noch das Bad putzen“ oder „im Flur liegen Krümel“ (anbieten). Dagegen
darf bei „ich putze gerade die Küche“, „Küche bitte nicht saugen“ oder „die Fenster in der
Küche müssen geputzt werden“ nichts losfahren.
"""
from __future__ import annotations

import re

_I = re.IGNORECASE
_VERB = re.compile(r"\b(?:staub|auf|durch|ab|aus)?(?:saug(?:e|en|t)?|wisch(?:e|en|t)?|putz(?:e|en|t)?|reinig(?:e|en|t)?|säuber(?:e|n|t)?|fege?n?)\b"
                   r"|\bsauber\s*(?:zu\s*)?mach\w*|\bmach\w*\b.*\bsauber\b", _I)
_DONE_FORM = re.compile(r"\b(?:staub|auf|durch|ab|aus)?ge(?:saugt|wischt|putzt|säubert|reinigt|fegt)\b|\bgereinigt\b|\bsauber\s*gemacht\b", _I)
_SEND = re.compile(r"\b(?:schick\w*|send[e]?|lass|fahr(?:e|en)?|starte?n?|leg\w*\s+los|losfahren|loslegen|loslassen)\b", _I)
_GENERIC = re.compile(r"\b(?:saug|wisch|putz)?robot\w*|\b(?:staub)?sauger\b|\breinigung\w*|\bihn\b", _I)
_OBLIGED = re.compile(r"\b(?:muss|müsste\w*|müssen|soll\w*|kann|könnt\w*|gehört|darf|dürfte|bitte|möcht\w*|will|hätte|brauch\w*|wäre)\b", _I)
_NOT = re.compile(r"\b(?:nicht|kein\w*|nie|niemals|ohne)\b", _I)
_POLITE_NOT = re.compile(r"\b(?:kannst|könntest|willst|magst)\s+du\s+nicht\b", _I)
_UNCLEAN = re.compile(r"\b(?:nicht\s+(?:mehr\s+)?(?:ganz\s+|so\s+|richtig\s+|sehr\s+|wirklich\s+)*sauber|unsauber|(?:ver)?dreckig\w*|verdreckt|schmutzig\w*|staubig|krümelig|eklig|versifft|siffig|klebrig|klebt|matschig)\b"
                      r"|\b(?:\w*gekleckert|\w*gekrümelt|verschüttet|ausgekippt|sauerei)\b"
                      r"|\bvoll(?:er)?\s+(?:krümel\w*|staub|dreck|schmutz|haare?|sand|katzenhaare)\b"
                      r"|\b(?:lieg\w*|sind|überall|viele)\b.*\b(?:krümel(?!\s*knecht)|haare|staub|dreck|sand|katzenhaare|wollmäuse)\b", _I)
# „Lass Willi heute stehen“, „der Roboter soll aufhören“: gerade kein Auftrag
_REST = re.compile(r"\b(?:lass|lasst)\b.*\b(?:stehen|drin|drinnen|in\s+ruhe|ausruhen|schlafen|parken|bleiben)\b|\bsoll\w*\b.*\b(?:aufhören|anhalten|stoppen|stehen\s*bleiben|warten|drin\w*\s*bleiben)\b", _I)
_STILL_OPEN = re.compile(r"\b(?:ist|sind|wurde|wurden)\b.*\b(?:noch|lange|ewig|wieder)\s+nicht\b", _I)
# Möbel, Fenster, Sanitär: das kann kein Saugroboter („unter dem Tisch“ schon)
_OBJECT = re.compile(r"(?<!unter )(?<!unterm )(?<!um )(?<!vor )(?<!neben )(?<!hinter )\b(?:(?:der|die|das|den|dem|unter|vor)\s+)?"
                     r"\w*(?:fenster|scheiben?|spüle|herd|ofen|arbeitsplatten?|tisch|schr[aä]nke?|dusche|badewanne|wanne|spiegel|"
                     r"waschbecken|fliesen|sofa|regale?|lampen?|türen?|geschirr|auto|zähne|schuhe|treppen?)\b", _I)
_UNDER = re.compile(r"\b(?:unter|unterm|um|vor|vorm|neben|hinter|hinterm)\s+(?:(?:der|die|das|den|dem)\s+)?\w+", _I)
_SELF_NOW = re.compile(r"\b(?:ich|wir)\s+(?:\w+\s+){0,2}?(?:staub)?(?:sauge|wische|putze|reinige|saugen|wischen|putzen|reinigen)\b"
                       r"|\b(?:sauge|wische|putze|reinige|saugen|wischen|putzen|reinigen)\s+(?:ich|wir)\b"
                       r"|\b(?:ich|wir)\s+bin\b|\bbeim\s+(?:saugen|wischen|putzen)\b", _I)
_SELF_MUST = re.compile(r"\b(?:ich|wir)\s+(?:muss|müssen|müsste\w*|soll\w*|will|wollte\w*|wollen|gehe?n?|kann|können|darf)\b"
                        r"|\b(?:muss|müssen|müsste\w*|soll\w*|will|wollte\w*|wollen|kann|können|darf)\s+(?:ich|wir)\b", _I)
_PAST = re.compile(r"\b(?:hab|habe|haben|hat|habt|hast|hatte\w*|wurde|wurden|war|waren)\b", _I)
_ASKING = re.compile(r"^\W*(?:erika\W+)?(?:muss|müssen|müsste\w*|soll|sollen|sollte\w*)\b", _I)
_PASSIVE_END = re.compile(r"\b(?:werden|wird)\b", _I)

# „wenn das geht“, „das wäre nett“, „kannst du gerne machen“ — höfliche Formen für Ja
POLITE_YES = (r"^\W*(?:(?:ja|jo|ok|okay|gern|gerne|oh|sehr gern|sehr gerne|au ja)\W+)*(?:wenn (?:das|es) (?:geht|möglich ist|klappt)|wenn (?:du|sie) (?:das |es |so )?(?:kannst|magst|möchtest|willst|nett bist)"
              r"|(?:das |es )?wäre (?:(?:sehr|echt|wirklich|ganz) )?(?:nett|super|toll|gut|lieb|prima|klasse|schön|hilfreich|spitze)(?: von dir)?"
              r"|(?:das )?(?:kannst|darfst) du (?:das |es )?(?:(?:gern|gerne|ruhig|mal) )*(?:machen|tun)|sehr gerne?|warum nicht|von mir aus|gute idee|ich bitte darum)(?:\W+(?:bitte|danke|gern|gerne|ja))*\W*$")
_POLITE = re.compile(POLITE_YES, _I)
_YES = re.compile(r"^\W*(?:ja|jo|jep|gern|gerne|ok|okay|klar|bitte|mach|natürlich|unbedingt|auf jeden fall|super|er soll|soll er|los|genau)\b"
                  r"(?:[\s,]+(?:ja|bitte|gern|gerne|mach|machen|tu|das|es|mal|klar|doch|danke|er|soll|sofort|los|jetzt|fahren|losfahren|ihn|schick|sehr))*\W*$", _I)

# Wörter ohne eigene Ortsangabe — bleibt sonst etwas übrig, ist ein unbekannter Ort oder etwas anderes gemeint
_FILLER = frozenset("""bitte mal wieder dringend noch jetzt gleich sofort schon es er sie muss müsste soll sollte kann kannst könntest könnte du
den die das der dem zum zur nur und auch einmal zweimal dreimal doppelt los werden wird erika hey ok okay ja dann heute um zu machen
hier mir mich uns einfach staub ganz richtig ordentlich losschicken roboter saugroboter staubsauger sauger""".split())

STEER = (
    ("return_to_base", re.compile(r"\b(?:nach\s+hause|heim|zur\s+(?:basis|station|ladestation)|in\s+die\s+(?:basis|station|ladestation)|zurück\w*|aufladen)\b", _I)),
    ("pause", re.compile(r"\b(?:pausier\w*|pause|anhalten|halt(?:e)?\b.*\ban|warten)\b", _I)),
    ("stop", re.compile(r"\b(?:stopp?e?n?|aufhören|hör\w*\s+auf|abbrechen|brich\b.*\bab)\b", _I)),
)


# „Saug alles außer Linas Zimmer“ reinigte genau dieses Zimmer
EXCEPT = re.compile(r"\b(?:außer|ausser|bis\s+auf|ausgenommen|(?:aber|nur|bloß)\s+nicht(?!\s+(?:so|zu|mehr|nass|feucht|saug\w*|wisch\w*)\b))\b", _I)
# „Saug die Küche, aber nicht wischen“
_ONLY = re.compile(r"[\s,]*\b(?:(?:und|aber)\s+)?(?:bitte\s+)?nicht\s+(?:saugen|wischen)\b", _I)
_PLACE_WORDS = re.compile(r"\b(?:zimmer(?:\s+von)?|raum|räume|im|in|bei|beim|von|dem|den|der|die|das|und|oder|auch)\b", _I)
# „Saug heute nicht“, „Saug nicht bei Lina“
REFUSED = re.compile(r"^\W*(?:erika\W+)?(?:(?:bitte|heute|jetzt|morgen)\s+)*(?:saug|wisch|putz|reinig)\w*\b.*\bnicht\b(?!\s+(?:nur|so)\b)", _I)


def without_places(text: str, rooms: list[str]) -> str:
    """Was hinter „außer“ außer den Räumen noch steht: „… dem Bad um 20 Uhr saugen“ → „um 20 Uhr saugen“."""
    for r in sorted(rooms, key=len, reverse=True):
        text = re.sub(r"\b" + re.escape(r.lower()) + r"\w*", " ", text, flags=_I)
    return " ".join(_PLACE_WORDS.sub(" ", text).split())


def without_other_mode(text: str) -> str:
    rest = _ONLY.sub(" ", text).strip()
    return rest if rest != text and _VERB.search(rest) and not _POLITE_NOT.search(text) else text


def is_yes(text: str) -> bool:
    return bool(_YES.match(text or "") or _POLITE.match(text or ""))


def wants_cleaning(text: str) -> bool:
    """Geht es überhaupt ums Reinigen? (Hinweis fürs Sprachmodell)"""
    return bool(_VERB.search(text) or _DONE_FORM.search(text) or _UNCLEAN.search(text))


def steer(text: str) -> str | None:
    """„nach Hause“, „Pause“, „stopp“ für einen genannten Roboter."""
    if _NOT.search(text) or _PAST.search(text) or _VERB.search(text):
        return None
    return next((cmd for cmd, rx in STEER if rx.search(text)), None)


def intent(text: str, room_words: list[str] = (), persons: list[str] = (), robot_named: bool = False,
           times: bool = False) -> str | None:
    """'start' = losfahren, 'offer' = erst fragen, None = kein Auftrag an die Saugroboter."""
    q = " ".join((text or "").split())
    if _REST.search(q):
        return None
    if _UNCLEAN.search(q) and not q.endswith("?"):
        return "offer"
    if _STILL_OPEN.search(q) and _DONE_FORM.search(q):
        return "offer"
    if _NOT.search(q) and not _POLITE_NOT.search(q):
        return None
    bare = _UNDER.sub(" ", q)
    for w in room_words:                          # Raumname „Gästeklo“ o. Ä. ist kein Möbel
        bare = re.sub(r"\b" + re.escape(w) + r"\b", " ", bare, flags=_I)
    if _OBJECT.search(bare):
        return None
    done, verb = bool(_DONE_FORM.search(q)), bool(_VERB.search(q))
    if done and not verb and (_PAST.search(q) or not _OBLIGED.search(q)):
        return None                               # „Carsten hat das Bad gesaugt“
    if done and _PAST.search(q):
        return None
    if not robot_named:
        if _SELF_NOW.search(q):
            return None
        for name in persons:                      # „Jonas soll die Küche saugen“ gilt Jonas
            if re.match(r"^\W*(?:erika\W+)?" + re.escape(name) + r"\s+(?:muss|soll\w*|kann|könnte|will|möchte|hat|geht|darf)\b", q, _I) \
                    and not (done and _PASSIVE_END.search(q)):
                return None
        if _SELF_MUST.search(q) and (verb or done) and not re.search(r"\b(?:dass|damit)\b", q, _I):
            return "offer"
    if (verb or done) and _ASKING.search(q):
        return "offer"
    meant = robot_named or _GENERIC.search(q)       # „lass uns in der Küche essen“ schickt keinen los
    if verb or done or (meant and (_SEND.search(q) or _OBLIGED.search(q))):
        return "start"
    if times and len(q.split()) <= 6:             # abgeschnitten: „die Küche muss doppelt“
        return "offer"
    return None


def leftover(text: str, names: list[str]) -> list[str]:
    """Wörter, die weder Roboter noch Reinigung noch Füllwort sind („… zum Einkaufen“, „… die Treppe“)."""
    rest = text
    for rx in (_VERB, _DONE_FORM, _SEND):
        rest = rx.sub(" ", rest)
    parts = {p for n in names for p in re.split(r"\s+", n.lower())} | {"".join(n.lower().split()) for n in names} | {n.lower() for n in names}
    return [w for w in re.findall(r"[a-zäöüß]+", rest.lower()) if w not in _FILLER and w not in parts]


def mode_words(text: str) -> tuple[bool, bool]:
    """(saugen, wischen) — auch „gesaugt“, „staubsaugen“, „durchgewischt“, aber nicht „Saugroboter“."""
    saug = re.search(r"\b(?:staub|auf|durch|ab|aus)?(?:ge)?saug(?!rob|er\b)", text, _I) is not None
    wisch = re.search(r"\b(?:staub|auf|durch|ab|aus)?(?:ge)?wisch", text, _I) is not None
    return saug, wisch
