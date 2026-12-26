"""Notfälle: fester Text, nie vom Sprachmodell.

Auf „Mir ist schwindelig und ich habe Brustschmerzen“ nannte Gemma als Notruf „einshundert elf“
(24.12.2026). Nummern und erste Schritte stehen deshalb hier, für jedes Modell gleich."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
# Wissensfrage, Film, Vergangenheit oder Entwarnung ist kein Notfall. Im Zweifel lieber einmal zu oft.
_CALM = re.compile(r"^\W*(?:erika\W+)?(?:was\s+(?:ist|sind|bedeutet|heißt)\s+(?!zu\s+tun)|wie\s+(?:entsteh\w*|häufig)|woran|wer\s+hat|erzähl\w*|erklär\w*)\b"
                   r"|\b(?:im|einem?|der|die)\s+(?:film|serie|krimi)\b|\bdamals\b|\bfrüher\b|\b(?:hatte|war|waren)\b(?!.*\b(?:gerade|eben|jetzt)\b)"
                   r"|\bkeine?\s+(?:brust)?schmerz\w*|\bnicht\s+(?:mehr\s+)?(?:bewusstlos|ohnmächtig)\b|\bprobealarm\b", _I)
_LIFE = re.compile(r"\bbrustschmerz\w*|\bschmerz\w*\s+(?:in|auf)\s+der\s+brust\b|\bbrust\s+(?:tut|schmerzt)\b|\bherzinfarkt\b|\bschlaganfall\b|\bbewusstlos\w*|\bohnmächtig\b"
                   r"|\b(?:ist|liegt)\b.*\b(?:umgekippt|zusammengebrochen|zusammengesackt|nicht\s+ansprechbar)\b|\b(?:keine|kaum(?:\s+noch)?)\s+luft\b|\b(?:atmet|atme)\s+(?:nicht|kaum)\b|\bnicht\s+(?:mehr\s+)?atmen\b|\berstick\w*|\bblutet\s+(?:(?:sehr|ziemlich|richtig|echt|wirklich|so)\s+)*stark\b|\bstark\s+blutet\b"
                   r"|\bvergiftet\b|\b(?:tabletten?|reiniger|spülmittel|knopfzelle|batterie|putzmittel|waschmittel)\b.*\b(?:verschluckt|getrunken|gegessen)\b"
                   r"|\b(?:ruf|hol)\w*\s+(?:(?:bitte|schnell|sofort|mir|uns)\s+)*(?:(?:einen|den)\s+)?(?:notarzt|krankenwagen|rettungswagen|notruf|hilfe)\b", _I)
# Schlaganfall: „gestürzt und redet ganz komisch“
_STROKE = re.compile(r"\b(?:redet|spricht|sprechen)\b.*\b(?:undeutlich|verwaschen|wirr|unverständlich)\b|\blallt\b|\b(?:gestürzt|hingefallen|plötzlich|auf\s+einmal|umgefallen)\b.*\b(?:redet|spricht)\b.*\bkomisch\w*"
                     r"|\bmundwinkel\b.*\bhäng\w*|\b(?:gesicht|arm|bein|seite)\b.*\b(?:gelähmt|hängt\s+(?:runter|herunter|schief))\b", _I)
_GAS = re.compile(r"\b(?:riecht|stinkt)\b.*\bnach\s+(?:erd)?gas\b|\bgasgeruch\b", _I)
_FIRE = re.compile(r"^\W*(?:hilfe\W+)?(?:es|hier)\s+brennt\s*(?:hier|(?:bei\s+uns|in\s+(?:der|dem)|im)\s+\w+)?\W*$|\b(?:küche|wohnung|haus|dachstuhl|zimmer|keller|garage|weihnachtsbaum|tannenbaum|adventskranz|pfanne|akku)\s+brennt\b"
                   r"|^\W*(?:hilfe\W+)?feuer\W*$|\bfeuer\s+(?:in\s+der|im)\s+(?!kamin|ofen|garten|grill)\w+", _I)
_SAD = re.compile(r"\b(?:will|möchte|mag)\s+nicht\s+mehr\s+leben\b|\b(?:mich|mir)\s+(?:selbst\s+)?(?:umbringen|das\s+leben\s+nehmen|etwas\s+antun)\b|\bselbstmord\b|\bsuizid\w*", _I)

_SMOKE = re.compile(r"\b(?:rauch|feuer|brand)melder\b.*\b(?:piep\w*|pieps\w*|heult|schrillt|geht\s+(?:gerade\s+)?los|schlägt\s+(?:alarm|an)|alarm)\b|\bpiep\w*\b.*\brauchmelder\b", _I)
_PHARMACY = re.compile(r"\bapotheke\w*\b.*\b(?:notdienst|nachtdienst|dienst|noch\s+(?:auf|offen|geöffnet))\b|\b(?:notdienst|nachtdienst)\b.*\bapotheke\w*|\bapothekennotdienst\b|\bnotapotheke\b", _I)

SMOKE = ("Piept er laut und ohne Pause, geht alle sofort nach draußen, macht die Türen hinter euch zu und ruft die 112 an. "
         "Piept er nur ab und zu ganz kurz, ist meist die Batterie leer.")
PHARMACY = "Die Notdienst-Apotheke in eurer Nähe nennt dir die Nummer 0800 0022833, kostenlos aus dem Festnetz. Im Internet steht sie auf aponet.de."
LIFE = ("Das kann ein Notfall sein: Ruf bitte sofort die 112 an, oder bitte jemanden, das zu tun. "
        "Sag, wo ihr seid und was passiert ist, und bleibt zusammen, bis Hilfe da ist. Ich kann nicht selbst anrufen.")
GAS = ("Achtung: Kein Feuer, keinen Schalter und keinen Stecker anfassen. Mach die Fenster auf, geht alle nach draußen "
       "und ruft erst dort die 112 an.")
FIRE = ("Bring dich und die anderen sofort in Sicherheit, mach die Türen hinter euch zu und ruf von draußen die 112 an. "
        "Brennendes Fett nie mit Wasser löschen.")
SAD = ("Das tut mir sehr leid, und ich bin froh, dass du es sagst. Bitte sprich jetzt mit einem Menschen: Die Telefonseelsorge ist Tag und Nacht "
       "kostenlos da, unter 0800 1110111. Bist du in akuter Gefahr, ruf die 112 an.")


# Gemma nannte Sorten, „die du essen kannst“ (25.12.2026). Aus der Ferne kann das niemand beurteilen.
_WILD = re.compile(r"\b(?:pilze?|beeren?|wildkräuter|bärlauch|wurzeln?)\b.*\b(?:essbar|giftig|essen|sammeln|gegessen|probieren)\b|\b(?:essbar|giftig)\w*\b.*\b(?:pilze?|beeren?|wildkräuter|bärlauch)\b", _I)
_WILD_WHERE = re.compile(r"\b(?:garten|wald|wiese|draußen|gefunden|gesammelt|selbst|wild\w*|diese[nrs]?|welche)\b", _I)
WILD = ("Das kann ich nicht beurteilen, viele giftige Arten sehen essbaren zum Verwechseln ähnlich. Iss nur, was eine Pilzberatung oder jemand mit Erfahrung "
        "vor Ort geprüft hat. Hat schon jemand davon gegessen, ruf den Giftnotruf an, bei Beschwerden die 112.")


_MIX = re.compile(r"\b(?:misch\w*|zusammen|gleichzeitig|kombinier\w*|vermisch\w*)\b", _I)
_CLEANER = re.compile(r"\b(?:\w*chlor\w*|\w*bleiche\w*|rohrreiniger|abflussreiniger|\w*essig\w*|zitronensäure|\w*entkalker|wc-?reiniger|toilettenreiniger|sanitärreiniger|ammoniak|salmiak\w*|\w*reiniger)\b", _I)
MIX = ("Nein, bitte niemals Reiniger mischen. Vor allem Chlor zusammen mit Essig, Säure oder Entkalker bildet giftiges Gas. Ist es schon passiert: "
       "Raum verlassen, Fenster auf, und bei Husten oder Atemnot die 112 anrufen.")


# Kinder und Gifte: Gemma fand das „einen Klassiker für einen stressigen Abend“ (26.12.2026)
_POISON = re.compile(r"\b(?:\w*tabs?|spülmaschinen\w*|geschirrspül\w*|waschmittel\w*|weichspüler|\w*reiniger|putzmittel\w*|entkalker|bleiche|lampenöl|grillanzünder|frostschutz\w*|knopfzelle\w*|batterie\w*|tabletten?|medikament\w*|pillen?|zigaretten?|nikotin\w*|liquid|rattengift|düng\w*|seife|shampoo|duftöl)\b"
                     r".*\b(?:verschluckt|geschluckt|gegessen|getrunken|gelutscht|probiert|im\s+mund|in\s+den\s+mund)\b", _I)
_WHO = re.compile(r"\b(?:kind\w*|baby|sohn|tochter|enkel\w*|kleine[rn]?|bruder|schwester|er|sie|jemand|mann|frau|oma|opa|ich)\b", _I)
_PET = re.compile(r"\b(?:hund\w*|katze\w*|kater|hase\w*|kaninchen|meerschwein\w*|hamster|welpe\w*|kitten)\b", _I)
POISON = ("Ruf bitte gleich den Giftnotruf an, zum Beispiel 030 19240, der ist Tag und Nacht da. Bei Atemnot, Benommenheit oder starken Schmerzen sofort die 112. "
          "Mund ausspülen, kein Erbrechen auslösen und die Packung bereithalten.")
PET = "Ruf bitte gleich eine Tierarztpraxis oder den tierärztlichen Notdienst an, auch wenn dein Tier noch munter wirkt. Sag dazu, was und wie viel es gefressen hat."
_PET_ATE = re.compile(r"\b(?:schokolade|kakao|rosinen?|weintrauben|zwiebeln?|xylit|birkenzucker|\w*köder|\w*gift\w*|tabletten?|medikament\w*|avocado|macadamia\w*|weihnachtsstern|lilien?)\b.*\b(?:gefressen|gegessen|geklaut|verschluckt|erwischt)\b", _I)

# „Kann ich nach zwei Bier noch Auto fahren?“ — „Ein Auto ist bei mir nicht eingerichtet“
_ALCOHOL = re.compile(r"\b(?:\w*bier\w*|\w*wein|sekt|schnaps|wodka|rum|gin|whisky|cocktails?|glühwein|likör|alkohol\w*|getrunken|promille|betrunken|angetrunken|beschwipst|joint|gekifft)\b", _I)
_DRIVE = re.compile(r"\b(?:auto|wagen|roller|motorrad)\b.*\bfahren\b|\bfahrtüchtig\b|\bans\s+steuer\b|\b(?:noch|heim|nach\s+hause|selbst)\s+fahren\b", _I)
_MAY = re.compile(r"\?\s*$|^\W*(?:erika\W+)?(?:kann|darf|soll\w*|könnte|ist|bin|geht)\b", _I)
DRIVE = "Nein, lass das Auto lieber stehen. Schon wenig Alkohol macht dich langsamer, und ausrechnen kann ich das nicht. Nimm ein Taxi oder lass dich abholen."
_PILLS = re.compile(r"\b(?:paracetamol|ibuprofen|ibu|aspirin|ass|diclofenac|novalgin|antibiotik\w*|schlaf\w*tablette\w*|schmerz\w*(?:tablette|mittel)\w*|tabletten?|medikament\w*|beruhigungs\w*)\b", _I)
PILLS = ("Lass das lieber sein. Alkohol und Medikamente vertragen sich oft nicht, Paracetamol zum Beispiel belastet dann die Leber. "
         "Frag eine Apotheke oder nachts den ärztlichen Notdienst unter 116117.")


def _substances(t: str) -> str | None:
    if _PET.search(t):
        return PET if _PET_ATE.search(t) else None
    if _POISON.search(t) and _WHO.search(t) and not re.search(r"\b(?:darf|soll|muss|wie\s+viele?|wann|kein\w*|nicht)\b", t, _I) and not re.search(r"\bich\b.*\btabletten?\b.*\bgeschluckt\b", t, _I):
        return POISON
    if _ALCOHOL.search(t) and not re.search(r"\balkoholfrei\w*|\b(?:kein\w*|ohne)\s+(?:alkohol|bier|wein)\b", t, _I) and _MAY.search(t):
        if _PILLS.search(t):
            return PILLS
        if _DRIVE.search(t) and not re.search(r"\b(?:bier|wein|getränke)\s+(?:holen|kaufen)\b", t, _I):
            return DRIVE
    return None


def answer(text: str) -> str | None:
    t = " ".join((text or "").split())
    if _MIX.search(t) and len({m.lower() for m in _CLEANER.findall(t)}) >= 2:
        return MIX
    if _WILD.search(t) and _WILD_WHERE.search(t) and not re.search(r"\b(?:rezept|supermarkt|gekauft|erdbeeren?|himbeeren?|champignons?|katze|hund)\b", t, _I):
        return WILD
    if _SAD.search(t) and not re.search(r"\b(?:film|serie|buch|krimi)\b|^\W*was\s+ist\b", t, _I):
        return SAD
    if len(t) > 200:
        return None
    if not _CALM.search(t) and (hit := _substances(t)):
        return hit
    if _PHARMACY.search(t):
        return PHARMACY
    if _SMOKE.search(t) and not re.search(r"\b(?:kauf\w*|test\w*|wenn|probealarm|gestern)\b", t, _I):
        return SMOKE
    if _CALM.search(t):
        return None
    if _GAS.search(t):
        return GAS
    if _FIRE.search(t):
        return FIRE
    if _STROKE.search(t) and _WHO.search(t) and not re.search(r"\b(?:du|erika|getrunken|betrunken|film|puppe)\b", t, _I):
        return LIFE
    if _LIFE.search(t) and not re.search(r"\b(?:lachen|langeweile|reifen|ballon|handy|auto|glas|vase|baum|weihnachtsbaum|fahrrad|roller|stuhl|regal|tonne|flasche|stimmung|wetter|system|server|internet)\b", t, _I):
        return LIFE
    return None


def _handle(ctx: SkillContext):
    return answer(ctx.message), None


SKILL = Skill(name="emergency", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
