"""Was zu Erika Plus gehört, und was Erika sagt, wenn es fehlt.

Eine Stelle für Sprache, Endpunkte, Lagebild und Hintergrundmeldungen: Maßgeblich ist immer die eingetragene Lizenz
(``FeatureService.has_feature``), nie die Vorschau im Admin. Grundsatz: Das Kostenlose bleibt brauchbar (Live-Werte, Schalten,
Verbrauch), bezahlt wird Rückblick, Auswertung und alles, was Erika persönlich macht. Eine gesperrte Frage bekommt eine ehrliche
Absage, nie halbe Werte und nie eine Schätzung."""
from __future__ import annotations

import random
import re
from typing import Any

_I = re.IGNORECASE


def has(feature: str) -> bool:
    from app.services.feature_service import FeatureService
    try:
        return FeatureService().has_feature(feature)
    except Exception:  # noqa: BLE001 — Lizenz nicht lesbar zählt als keine Lizenz
        return False


def require(feature: str) -> Any:
    """Für ``dependencies=[Depends(premium.require("pv_stats"))]``."""
    def check() -> None:
        if not has(feature):
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="Diese Funktion gehört zu Erika Plus")
    return check


# Quelle im Lagebild → Funktion, ohne die das Sprachmodell sie nicht sehen darf
SITUATION = {"waste": "waste", "chores": "chores"}

TEXT: dict[str, tuple[str, ...]] = {
    "pv_stats": ("Der Rückblick auf eure Solaranlage gehört zu Erika Plus. Was sie gerade liefert und heute geschafft hat, sage ich dir gern.",
                 "Vergangene Tage der Solaranlage werte ich in Erika Plus aus. Den Stand von heute kannst du mich jederzeit fragen."),
    "energy_costs": ("Die Kosten rechne ich in Erika Plus aus. Euren Verbrauch in Kilowattstunden kann ich dir sagen.",),
    "waste": ("Der Abfuhrkalender gehört zu Erika Plus. Ich kann dich aber zu einer festen Zeit an die Tonne erinnern.",
              "Welche Tonne wann dran ist, weiß ich mit Erika Plus. Eine Erinnerung zu einer festen Uhrzeit stelle ich dir auch so."),
    "chores": ("Der Aufgabenplan mit Punkten gehört zu Erika Plus. An einzelne Aufgaben erinnere ich dich gern auch so.",),
    "vehicle_history": ("Wo das Auto war und wann es geladen hat, sehe ich in Erika Plus. Den aktuellen Stand sage ich dir gern.",),
    "camera_events": ("Den Rückblick auf Klingel und Bewegungen gibt es in Erika Plus.",),
    "liga_plus": ("Marktwerte, Transfers und Spielerprofile gehören zu Erika Plus. Spielplan und Ergebnisse sage ich dir gern.",),
    "wishes": ("Eine Stimmung aus Licht und Musik stelle ich dir mit Erika Plus zusammen. Einzeln geht es auch so, sag zum Beispiel: Licht im Wohnzimmer auf 30 Prozent.",),
    "moderation": ("Die Morgensendung gehört zu Erika Plus. Frag mich gern nach dem Wetter oder deinen Terminen.",),
    "character": ("Meinen Charakter kannst du mit Erika Plus einstellen.",),
    "stories": ("Eigene Gutenachtgeschichten erzähle ich mit Erika Plus.",),
    "forecast": ("Wann die Sonne für Auto, Waschmaschine und Trockner reicht, sage ich mit Erika Plus voraus. Was die Anlage gerade liefert, kannst du mich jederzeit fragen.",),
    "presence": ("Regeln für Gehen und Heimkommen gibt es mit Erika Plus. Das Licht schalte ich dir gern auch so, sofort oder zu einer Uhrzeit.",),
    "month_report": ("Den Monatsbericht mit Kosten und Ersparnis gibt es mit Erika Plus.",),
    "robot_history": ("Den Rückblick auf vergangene Reinigungen gibt es mit Erika Plus. Was heute geputzt wurde und wann ein Raum zuletzt dran war, sage ich dir gern.",),
    "photo_notes": ("Briefe und Rechnungen vom Foto lese ich mit Erika Plus.",),
    "routines": ("Regelmäßige Abläufe mit Bedingung gibt es mit Erika Plus. Einmal mache ich das gern auch so.",),
    "habits": ("Eure Gewohnheiten erkenne und übernehme ich mit Erika Plus. Das Licht schalte ich dir gern auch so, zum Beispiel zu einer Uhrzeit.",),
    "receipts": ("Belege hebe ich mit Erika Plus auf und erinnere, bevor die Garantie endet.",),
    "documents": ("Unterlagen hebe ich mit Erika Plus in der Mappe auf und beantworte Fragen dazu.",),
    "car_file": ("An TÜV, Inspektion und Reifenwechsel denke ich mit Erika Plus.",),
    "why": ("Warum Licht oder Roboter angesprungen sind, erkläre ich mit Erika Plus. Was gerade an ist, sage ich dir gern.",),
    "holiday": ("Den Urlaubsmodus gibt es mit Erika Plus. Einzelne Lichter schalte ich dir gern auch so zu einer Uhrzeit.",),
    "meal_plan": ("Den Essensplan für die Woche und neue Rezeptideen gibt es mit Erika Plus. Rezepte zeigen und mit dir kochen kann ich auch so.",),
    "week_review": ("Den Rückblick auf Tag und Woche gibt es mit Erika Plus.",),
}


def refusal(feature: str) -> str:
    return random.choice(TEXT[feature])


_PAST = (r"(?:\b(?:vor)?gestern\w*\b|\b(?:letzte|vorige|vergangene|diese)[nmrs]?\s+(?:\w+\s+)?(?:woche|monat|jahr|tage?n?|winter|sommer|frühling|herbst|wochenende|"
         r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)\w*\b"
         r"|\b(?:am|im|seit|vom)\s+(?:letzten\s+)?(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|sommer|winter|jahr|monat)\b"
         r"|\b(?:am|vom|seit(?:\s+dem)?)\s+\d{1,2}\.|\bvor\s+(?:\w+)\s+(?:tag|woche|monat|jahr)\w*\b|\b(?:insgesamt|bisher\s+(?:im|dieses)|jemals|rekord\w*|statistik\w*|verlauf\w*|"
         r"durchschnitt\w*|im\s+schnitt|pro\s+(?:tag|woche|monat|jahr)|beste\w*\s+tag|meisten|vergleich\w*|jahres\w*|monats\w*|wochen\w*|20\d\d)\b|\b(?:woche|monat|jahr)\b)")
_PAST_RX = re.compile(_PAST, _I)
_SUN = re.compile(r"\b(?:haben|hatten)\s+wir\b.*\b(?:erzeugt|produziert|geerntet)\b|\b(?:tages|monats|jahres|gesamt)?ertrag\b|\b(?:solar\w*|pv\w*|photovoltaik\w*|sonnenstrom\w*|sonnenenergie|balkonkraftwerk\w*|wechselrichter\w*|einspeis\w*|eingespeist\w*|speisen\s+wir)\b"
                  r"|\bvom\s+dach\b|\bmit\s+der\s+sonne\b|\bvon\s+der\s+sonne\b|\b(?:strom|energie|kwh|kilowattstunden|ertrag|erträge)\w*\b.*\b(?:produzier\w*|erzeug\w*|gemacht|gewonnen|geerntet|geliefert)\b"
                  r"|\b(?:produzier\w*|erzeug\w*)\b.*\b(?:strom|energie|kwh)\b|\bstrom(?:ertrag|produktion|erzeugung)\w*\b"
                  r"|\bsonne\b.*\b(?:geerntet|eingefangen|eingesammelt|ertrag)\b|\b(?:die|unsere)\s+anlage\b.*\b(?:gebracht|gemacht|geliefert|geschafft|produziert|erzeugt)\b", _I)
_SUN_ALWAYS = re.compile(r"\bautark\w*\b|\beigenverbrauch\w*\b|\b(?:strom|solar\w*|pv\w*|anlage|sonne)\b.*\b(?:ein)?gespart\b|\b(?:ein)?gespart\b.*\b(?:strom|solar\w*|pv\w*|anlage|sonne)\b"
                         r"|\bco(?:2|₂)\b.*\b(?:ein)?(?:gespart|sparen)\b|\b(?:geld|verdien\w*)\b.*\b(?:solar\w*|pv\w*|sonne|einspeis\w*)\b|\b(?:solar\w*|pv\w*|sonne|einspeis\w*)\b.*\b(?:geld|verdien\w*)\b", _I)
_CAR = re.compile(r"\b(?:auto|wagen|e-?auto|fahrzeug{cars})\b", _I)
_CAR_PAST = re.compile(r"\b(?:war|waren|stand|gestanden|geladen|lud|gefahren|unterwegs|geparkt|kilometer|gewesen|verlauf|ladeverlauf|verbraucht)\b", _I)
_CAR_LAST = re.compile(r"\b(?:wann|wie\s+oft)\b.*\b(?:zuletzt|letztes\s+mal|letzte\s+mal|oft)\b.*\b(?:geladen|gefahren|unterwegs|(?:lade)?säule|steckdose)\b|\bladeverlauf\b|\bstandortverlauf\b", _I)
# Ladeverlauf ohne das Wort „Auto“: „Wie teuer war das Laden diesen Monat?“
_CHARGED = re.compile(r"\bladekosten\b|\b(?:wie\s+teuer|was|wie\s*viel|wie\s+oft|wann)\b.*\b(?:laden|ladung|aufladen|geladen|aufgeladen)\b", _I)
_CHARGED_PAST = re.compile(r"\b(?:war|waren|hat|haben|habe|wurde|gekostet|zuletzt|ladekosten)\b", _I)
_OTHER_BATTERY = re.compile(r"\b(?:handy|telefon|tablet|laptop|speicher|batterie|hausakku|roller|fahrrad|e-?bike|foto|datei|seite|app)\b", _I)
_SEEN = re.compile(r"\bkameras?\b.*\b(?:gesehen|aufgenommen|aufgezeichnet|erkannt|bemerkt|entdeckt|gefilmt)\b", _I)
_WASTE_SORT = re.compile(r"\b(?:gehört|darf|kommt|muss|wohin|wirf\w*|werfe\w*)\b.*\b(?:in|im|rein|hinein)\b|\bwohin\b|\bweihnachtsbaum\b|\btannenbaum\b", _I)
_WASTE_ASK = re.compile(r"\b(?:wann|welche\w*|was|ist|sind|kommt|wird|werden|muss|müssen|steht|haben|nächste\w*)\b", _I)
_WASTE = re.compile(r"\b(?:\w*müll|müllabfuhr|müllkalender|abfallkalender|abfuhr\w*|\w*tonnen?|gelbe[rn]?\s+s[aä]ck\w*|altpapier|sperrmüll)\b|\b(?:papier|bio|restmüll|glas|gelb\w*|sack)\b.*\bdran\b", _I)
_LIGA = re.compile(r"\b(?:marktwert\w*|kaderwert\w*|spielerprofil\w*|transfers?|neuzugäng\w*|zugänge|abgänge)\b", _I)
_NOT = re.compile(r"\b(?:erinner\w*|merk\s+dir|notier\w*|liste|termin\w*|bescheid|wenn|sobald|falls|witz|geschichte|kaufen|anschaffen|kostet\s+(?:ein|eine|einen)|erklär\w*|"
                  r"funktionier\w*|was\s+(?:ist|sind|bedeutet)\s+(?:ein|eine)\s)", _I)
_ALL_WASTE = re.compile(r"\b(?:rausgebracht|draußen|erledigt|rausgestellt)\b", _I)


def blocked(text: str, cfg: dict[str, Any] | None = None, _has: Any = None) -> str | None:
    """Funktion, die für diese Frage fehlt; ``None``, wenn sie frei ist oder es das Gerät hier gar nicht gibt."""
    t = " ".join((text or "").split())
    if not t or len(t) > 200:
        return None
    has = _has or globals()["has"]
    from app.services import equipment as E
    lazy: list[dict[str, Any]] = []

    def conf() -> dict[str, Any]:
        if not lazy:
            lazy.append(cfg if cfg is not None else E.config())
        return lazy[0]

    knowledge = bool(_NOT.search(t))
    if not knowledge or re.search(r"\b(?:statistik|verlauf|ertrag)\b", t, _I):
        sun = _SUN_ALWAYS.search(t) or _SUN.search(t) and _PAST_RX.search(t)
        if sun and not has("pv_stats") and E.solar(conf()):
            return "pv_stats"
    if not knowledge:
        names = "".join(f"|{re.escape(n)}" for n in E.car_names(conf())) if _CAR_PAST.search(t) or _CAR_LAST.search(t) else ""
        if names and re.search(_CAR.pattern.replace("{cars}", names), t, _I) and (_CAR_LAST.search(t) or _CAR_PAST.search(t) and _PAST_RX.search(t)) and not has("vehicle_history"):
            return "vehicle_history"
        if _CHARGED.search(t) and _CHARGED_PAST.search(t) and not _OTHER_BATTERY.search(t) and not has("vehicle_history") and E.electric_cars(conf()):
            return "vehicle_history"
        if _SEEN.search(t) and not has("camera_events") and E.camera_entities(conf()):
            return "camera_events"
        if _WASTE.search(t) and _WASTE_ASK.search(t) and not _WASTE_SORT.search(t) and not _ALL_WASTE.search(t) and not has("waste"):
            return "waste"
        if _LIGA.search(t) and (conf().get("liga") or {}).get("enabled") and not has("liga_plus"):
            return "liga_plus"
    return None


def prompt_line(text: str) -> str:
    """Für das Sprachmodell, falls eine gesperrte Frage trotzdem bis dorthin kommt."""
    t = text or ""
    missing = [name for rx, feature, name in ((_SUN, "pv_stats", "Rückblick und Ersparnis der Solaranlage"), (_WASTE, "waste", "Abfuhrtermine"),
                                              (re.compile(r"\bstromkosten\b|\bkostet\b.*\bstrom\b", _I), "energy_costs", "Stromkosten"), (_LIGA, "liga_plus", "Marktwerte und Transfers"))
               if rx.search(t) and not has(feature)]
    return f"NICHT FREIGESCHALTET: {', '.join(missing)}. Danach gefragt, sag kurz, dass das zu Erika Plus gehört. Nenne oder schätze dazu keine Werte." if missing else ""


def topic(text: str) -> str | None:
    """Zu welcher Plus-Funktion gehört die Frage, egal ob freigeschaltet?"""
    return blocked(text, _has=lambda _f: False)


def private_history(entity_id: str, cfg: dict[str, Any], state: dict[str, Any] | None = None) -> str | None:
    """Gehört der Verlauf dieses Geräts zu einer Funktion, die hier fehlt?"""
    eid = str(entity_id or "")
    pv = {str(v) for v in ((cfg.get("pv") or {}).get("sensors") or {}).values() if v} - {str(((cfg.get("pv") or {}).get("sensors") or {}).get("daily_consumption") or "-")}
    if (eid in pv or re.search(r"solar|photovolt|\bpv\b|_pv_|\.pv_|wechselrichter|inverter|einspeis", eid, _I)) and not has("pv_stats"):
        return "pv_stats"
    cars = {str(v) for c in (cfg.get("vehicles") or {}).get("items") or [] if isinstance(c, dict) for k, v in c.items() if k.endswith("_entity") and v}
    if eid in cars and not has("vehicle_history"):
        return "vehicle_history"
    if not has("camera_events"):
        from app.services import door_events as D
        if eid.startswith("camera.") or state and (D.is_bell(state) or D.is_motion(state)):
            return "camera_events"
    return None
