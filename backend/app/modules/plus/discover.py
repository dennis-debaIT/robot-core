"""Was Erika Plus in genau diesem Haushalt bringt: genutzt, noch nicht ausprobiert, oder ohne Lizenz: was dazukäme.

Wer Plus gekauft hat, kannte oft nur einen Teil davon, und in der kostenlosen Fassung stand überall dieselbe allgemeine Liste.
Hier steht nur, was es im Haus auch gibt. Gezählt wird nur, wie oft etwas genutzt wurde, nie Texte oder Namen, und nur auf dem
Gerät. Ohne Lizenz nennt nichts hier einen Wert, nur Beispiele zum Fragen."""
from __future__ import annotations

import random
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable

_I = re.IGNORECASE
KEY = "plus_used"
KEEP_MONTHS = 3
_lock = threading.Lock()
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")


@dataclass(frozen=True)
class Thing:
    key: str
    feature: str
    label: str                  # Überschrift im Admin und am Display
    benefit: str
    example: str                # genau so sagbar, {car} wird ersetzt
    done: tuple[str, str]       # „eine Geschichte erzählt“, „{n} Geschichten erzählt“
    fits: Callable[[dict[str, Any]], bool] = lambda cfg: True


def _lights(cfg: dict[str, Any]) -> bool:
    return bool((cfg.get("lights") or {}).get("selected_entities")) and (cfg.get("lights") or {}).get("enabled", True) is not False


def _solar(cfg: dict[str, Any]) -> bool:
    from app.services import equipment
    return equipment.solar(cfg)


def _meter(cfg: dict[str, Any]) -> bool:
    from app.services import equipment
    return bool(equipment.meter(cfg))


def _plugs(cfg: dict[str, Any]) -> bool:
    from app.modules.plugs.service import known
    return known()


def _electric(cfg: dict[str, Any]) -> bool:
    from app.services import equipment
    return equipment.electric_cars(cfg)


def _fuel(cfg: dict[str, Any]) -> bool:
    from app.services import equipment
    return equipment.fuel(cfg)


def _cameras(cfg: dict[str, Any]) -> bool:
    from app.services import equipment
    return equipment.cameras(cfg)


def _bins(cfg: dict[str, Any]) -> bool:
    w = cfg.get("waste") or {}
    return bool(w.get("enabled") and (w.get("calendar_entity") or w.get("bins")))


def _cars(cfg: dict[str, Any]) -> bool:
    from app.modules.vehicles import carfile
    return bool(carfile.items(cfg))


THINGS: tuple[Thing, ...] = (
    Thing("wishes", "wishes", "Stimmungen", "Erika schlägt Licht und Musik vor und wartet auf dein Ja.", "Mach es gemütlich",
          ("eine Stimmung gezaubert", "{n} Stimmungen gezaubert"), _lights),
    Thing("day", "week_review", "Tagesrückblick", "Was heute im Haus los war, aus euren eigenen Daten.", "Was war heute los?",
          ("einmal auf den Tag zurückgeblickt", "{n}-mal auf den Tag zurückgeblickt")),
    Thing("week", "week_review", "Wochenrückblick", "Strom, Roboter, Auto und Termine der Woche in ein paar Sätzen.", "Wie war unsere Woche?",
          ("einmal auf die Woche zurückgeblickt", "{n}-mal auf die Woche zurückgeblickt")),
    Thing("month", "month_report", "Monatsbericht", "Stromkosten, Ersparnis und alles Wichtige des Monats, als eigene Ansicht.", "Zeig mir den Monatsbericht",
          ("einmal den Monatsbericht gezeigt", "{n}-mal den Monatsbericht gezeigt")),
    Thing("presence", "presence", "Regeln fürs Gehen und Heimkommen", "Erika erkennt am Handy, ob du zu Hause bist. Einschalten in der App unter Einstellungen, Für dich.",
          "Wenn ich nicht zu Hause bin, schalte alle Lichter aus", ("eine Regel angelegt", "{n} Regeln angelegt"), _lights),
    Thing("routines", "routines", "Abläufe", "Licht, Roboter und Auto zu einer Uhrzeit, nur wenn eine Bedingung stimmt. Einmal, werktags oder jeden Tag.",
          "Wenn es dunkel ist, schalte jeden Tag um 18 Uhr das Licht im Flur an", ("einen Ablauf angelegt", "{n} Abläufe angelegt"), _lights),
    Thing("habits", "habits", "Gewohnheiten", "Erika merkt, welches Licht ihr jeden Tag zur selben Zeit schaltet, und bietet an, das zu übernehmen.",
          "Welche Gewohnheiten hast du bemerkt?", ("eine Gewohnheit übernommen", "{n} Gewohnheiten übernommen"), _lights),
    Thing("receipts", "receipts", "Belege und Garantien", "Kassenbon in der App fotografieren. Erika hebt ihn auf und erinnert, bevor die Garantie endet.",
          "Welche Garantien laufen bald ab?", ("einen Beleg gefunden", "{n} Belege gefunden")),
    Thing("documents", "documents", "Dokumentenmappe", "Verträge, Bescheide und Anleitungen in der App ablegen. Erika beantwortet Fragen dazu, erinnert an die Kündigung und vergleicht zwei Fassungen.",
          "Was steht im Mietvertrag zur Kündigung?", ("einmal in der Mappe nachgesehen", "{n}-mal in der Mappe nachgesehen")),
    Thing("car_file", "car_file", "Auto-Akte", "TÜV, Inspektion, Reifen und Versicherung für jedes Auto, auch ein altes. Erika meldet sich rechtzeitig.",
          "Wann muss das Auto zum TÜV?", ("einmal in der Auto-Akte nachgesehen", "{n}-mal in der Auto-Akte nachgesehen"), _cars),
    Thing("meal_plan", "meal_plan", "Essensplan", "Abendessen für die ganze Woche, an vollen Tagen etwas Schnelles. Die Zutaten kommen auf die Einkaufsliste.",
          "Plane das Essen für die Woche", ("einmal das Essen geplant", "{n}-mal das Essen geplant")),
    Thing("why", "why", "Warum-Fragen", "Erika sagt, wer oder was das Licht oder den Roboter eingeschaltet hat.",
          "Warum ging das Licht an?", ("einmal eine Warum-Frage beantwortet", "{n} Warum-Fragen beantwortet"), _lights),
    Thing("holiday", "holiday", "Urlaubsmodus", "Abends geht Licht an wie sonst, und Erika meldet sich, wenn zu Hause etwas passiert.",
          "Urlaubsmodus bis Sonntag", ("einmal im Urlaub aufgepasst", "{n}-mal im Urlaub aufgepasst"), lambda cfg: _lights(cfg) or _cameras(cfg)),
    Thing("moderation", "moderation", "Morgensendung", "Wetter und Termine als kleine Radiosendung.", "Mach deine Morgensendung",
          ("eine Morgensendung gemacht", "{n} Morgensendungen gemacht")),
    Thing("stories", "stories", "Gutenachtgeschichten", "Mit euren Namen und Fortsetzung am nächsten Abend.", "Erzähl uns eine Gutenachtgeschichte",
          ("eine Geschichte erzählt", "{n} Geschichten erzählt")),
    Thing("character", "character", "Charakter", "Herzlich, trocken, frech oder norddeutsch.", "Sei ein bisschen frecher",
          ("einmal den Charakter gewechselt", "{n}-mal den Charakter gewechselt")),
    Thing("pv_stats", "pv_stats", "Rückblick der Solaranlage", "Jeder Zeitraum, Ersparnis und Autarkie.", "Was hat die Solaranlage letzte Woche gebracht?",
          ("eine Frage zu vergangenen Solartagen beantwortet", "{n} Fragen zu vergangenen Solartagen beantwortet"), _solar),
    Thing("energy_costs", "energy_costs", "Stromkosten", "Was der Strom wirklich kostet, nicht nur Kilowattstunden.", "Was hat uns der Strom gestern gekostet?",
          ("eine Frage zu den Stromkosten beantwortet", "{n} Fragen zu den Stromkosten beantwortet"), _meter),
    Thing("power_check", "energy_costs", "Stromcheck", "Reicht der Abschlag, was läuft nachts dauernd, was kostet der Monat am Ende.", "Mach einen Stromcheck",
          ("einen Stromcheck gemacht", "{n} Stromchecks gemacht"), _meter),
    Thing("device_power", "energy_costs", "Stromfresser-Detektiv", "Was jedes Gerät kostet, und eine Meldung, wenn eins plötzlich mehr braucht.", "Wer ist der größte Stromfresser?",
          ("eine Frage zum Strom einzelner Geräte beantwortet", "{n} Fragen zum Strom einzelner Geräte beantwortet"), _plugs),
    Thing("forecast", "forecast", "Sonnenprognose", "Wann die Sonne für Auto, Waschmaschine und Trockner reicht.", "Wann soll ich die Waschmaschine anmachen?",
          ("eine Sonnenprognose gegeben", "{n} Sonnenprognosen gegeben"), _solar),
    Thing("fuel_forecast", "forecast", "Tipp zum Tanken", "Zu welcher Uhrzeit eure Tankstelle meist günstig ist.", "Wann soll ich tanken?",
          ("einen Tipp zum Tanken gegeben", "{n} Tipps zum Tanken gegeben"), _fuel),
    Thing("vehicle_history", "vehicle_history", "Ladeverlauf", "Wann und wie viel das Auto geladen hat.", "Wann hat der {car} zuletzt geladen?",
          ("eine Frage zum Ladeverlauf beantwortet", "{n} Fragen zum Ladeverlauf beantwortet"), _electric),
    Thing("camera_events", "camera_events", "Klingel und Bewegung im Rückblick", "Auch wer nicht da war, erfährt, wann etwas los war.", "Hat es gestern geklingelt?",
          ("eine Frage zu Klingel und Kameras beantwortet", "{n} Fragen zu Klingel und Kameras beantwortet"), _cameras),
    Thing("waste", "waste", "Abfuhrkalender", "Erika erinnert am Vorabend an die richtige Tonne.", "Welche Tonne ist als Nächstes dran?",
          ("eine Frage zur Müllabfuhr beantwortet", "{n} Fragen zur Müllabfuhr beantwortet"), _bins),
)
_BY_KEY = {t.key: t for t in THINGS}


def _state() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        kept = read_state(conn, KEY, {}) or {}
    return kept if isinstance(kept, dict) else {}


def _save(state: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, KEY, state)


def _now() -> Any:
    from app.services.situation_service import now_local
    return now_local()


def note(key: str) -> None:
    """Einmal genutzt. Darf nie eine Antwort aufhalten."""
    if key not in _BY_KEY:
        return
    try:
        with _lock:
            state, month = _state(), f"{_now():%Y-%m}"
            months = dict(state.get("months") or {})
            months[month] = {**(months.get(month) or {}), key: int((months.get(month) or {}).get(key) or 0) + 1}
            state["months"] = {m: months[m] for m in sorted(months)[-KEEP_MONTHS:]}
            _save(state)
    except Exception:  # noqa: BLE001
        pass


def _example(thing: Thing, cfg: dict[str, Any]) -> str:
    if "{car}" not in thing.example:
        return thing.example
    from app.services import equipment
    names = [str(v.get("label") or v.get("id")) for v in equipment.cars(cfg) if v.get("battery_entity")]
    name = names[0] if names else "Wagen"
    return equipment.car_grammar(thing.example.replace("{car}", name), [name])


def _config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if cfg is not None:
        return cfg
    from app.services import equipment
    return equipment.config()


def for_house(cfg: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Was in diesem Haushalt geht, mit Beispielsatz. Enthält nie Werte, darf also auch ohne Lizenz gezeigt werden."""
    cfg = _config(cfg)
    return [{"key": t.key, "feature": t.feature, "label": t.label, "benefit": t.benefit, "example": _example(t, cfg)} for t in THINGS if t.fits(cfg)]


def overview(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    state, now = _state(), _now()
    months = state.get("months") or {}
    here, ever = months.get(f"{now:%Y-%m}") or {}, {k for m in months.values() for k in m}
    rows = [{**r, "used": int(here.get(r["key"]) or 0), "new": r["key"] not in ever} for r in for_house(cfg)]
    return {"month": _MONTHS[now.month - 1], "items": rows}


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} und {parts[-1]}"


def used_line(cfg: dict[str, Any] | None = None) -> str | None:
    data = overview(cfg)
    used = sorted((r for r in data["items"] if r["used"]), key=lambda r: -r["used"])[:4]
    if not used:
        return None
    said = [_BY_KEY[r["key"]].done[0 if r["used"] == 1 else 1].format(n=r["used"]) for r in used]
    return f"Im {data['month']} habe ich mit Erika Plus {_join(said)}."


def tip(cfg: dict[str, Any] | None = None, remember: bool = False) -> str | None:
    """Etwas, das in diesem Haus ginge und noch nie genutzt wurde. ``remember``: von selbst erzählt, dann nur einmal je Punkt."""
    from app.services import premium
    told = list(_state().get("told") or [])
    fresh = [r for r in overview(cfg)["items"] if r["new"] and premium.has(r["feature"]) and not (remember and r["key"] in told)]
    if not fresh:
        return None
    pick = fresh[0] if remember else random.choice(fresh)
    if remember:
        with _lock:
            _save({**_state(), "told": [*told, pick["key"]]})
    return f"„{pick['example'].rstrip('?')}{'?' if pick['example'].endswith('?') else ''}“"


_NEW = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:was\s+(?:kann|könnte|soll(?:te)?)\s+ich\s+(?:mal\s+|noch\s+|bei\s+dir\s+|mit\s+dir\s+|alles\s+)*(?:neues\s+)?ausprobieren"
                  r"|(?:zeig|sag|verrat)\s+(?:mir|uns)\s+(?:mal\s+)?(?:was|etwas)\s+neues(?:,?\s+das\s+du\s+kannst)?|was\s+kannst\s+du\s+(?:denn\s+)?neues"
                  r"|(?:hast\s+du|gib\s+mir)\s+(?:noch\s+)?(?:einen\s+|ein\s+paar\s+)?tipps?(?:\s+für\s+(?:mich|uns))?(?:,?\s+was\s+ich\s+(?:noch\s+)?ausprobieren\s+kann)?)\W*$", _I)
VALUE = re.compile(r"\b(?:gebracht|genutzt|benutzt|geholfen|lohnt|gelohnt|bringt|nützt|hilft|wert|davon|vorteil\w*)\b", _I)


def value(cfg: dict[str, Any] | None = None) -> str:
    """„Was bringt mir Erika Plus?“ Mit Lizenz: was war und was noch geht. Ohne: was in diesem Haus dazukäme."""
    from app.services import premium
    if premium.has("wishes"):
        used, new = used_line(cfg), tip(cfg)
        more = f" Noch nicht ausprobiert habt ihr zum Beispiel {new}." if new else ""
        if used:
            return used + more
        return f"In diesem Monat habe ich dazu noch nichts gezählt.{more or ' Frag mich zum Beispiel: Was war heute los?'}"
    rows = for_house(cfg)
    own = [r for r in rows if r["key"] in ("pv_stats", "energy_costs", "vehicle_history", "camera_events", "waste", "wishes")][:3]
    if len(own) < 3:
        own += [r for r in rows if r not in own][:3 - len(own)]
    asks = [f"„{r['example']}“" for r in own]
    return f"Bei euch kämen mit Erika Plus zum Beispiel dazu: {_join([r['label'] for r in own])}. Dann kannst du sagen: {' oder '.join(asks[:2])}"


def handle(text: str, before: str = "") -> str | None:
    t = " ".join((text or "").split())
    if len(t) > 90 or not _NEW.match(t):
        return None
    if re.search(r"\btipps?\W*$", t, _I) and before and not re.search(r"\b(?:tipps?|ausprobier\w*|erika)\b", before, _I):
        return None                             # „Ich kann nicht schlafen“ — „Hast du einen Tipp?“
    from app.services import capabilities, premium
    if premium.has("wishes") and (new := tip()):
        return f"Probier mal {new}."
    return capabilities.answer(None, "Was kannst du?")        # ohne Lizenz: Beispiele, die frei sind
