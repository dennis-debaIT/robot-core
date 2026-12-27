"""„Lohnt es sich gerade, die Waschmaschine anzumachen / das Auto zu laden?“

Das rechnet Erika selbst: Sprachmodelle sagten „Ja, absolut“ und begründeten es mit Netzbezug."""
from __future__ import annotations

import random
import re
from datetime import timedelta

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ASK = re.compile(r"\blohnt\b|\bsinnvoll\b|\b(?:guter|richtiger|günstiger)\s+(?:zeitpunkt|moment)\b|\bsoll(?:te)?\s+ich\b.*\b(?:jetzt|gerade|schon|lieber|laden|anmachen|anstellen)\b"
                  r"|\b(?:kann|könnte|darf)\s+(?:ich|man|wir)\b.*\b(?:an(?:machen|stellen|schmeißen|werfen|schalten)|starten|laufen\s+lassen|laden)\b"
                  r"|\b(?:genug|reicht)\b.*\b(?:sonne|solar\w*|pv|strom)\b", _I)
_DEVICE = re.compile(r"\b(?P<d>waschmaschine|trockner|spülmaschine|geschirrspüler|backofen|(?:wäsche\s+)?zu\s+waschen(?!.*\bauto))\b|\b(?P<car>(?:auto|wagen|{cars})\b.*\blad\w*|lad\w*\b.*\b(?:auto|wagen|{cars}))\b".replace("{cars}", "e-auto"), _I)
_NIGHT = re.compile(r"\b(?:heute\s+)?(?:abend\w*|nacht\w*)\b", _I)
_LATER = re.compile(r"\b(?:morgen|übermorgen|später|nachher|abends?|nachts?|wochenende|kaufen|\w+tags?)\b", _I)


def advice(state: dict, car: bool) -> str | None:
    """Antwort aus den Messwerten (W, Netz: + = Einspeisung). None, wenn die Anlage nichts meldet."""
    def num(key: str) -> float | None:
        entry = state.get(key) or {}
        try:
            return float(entry.get("value"))
        except (TypeError, ValueError):
            return None

    def watt(x: float) -> str:
        return f"{round(x / 1000, 1):g} Kilowatt".replace(".", ",") if x >= 1000 else f"{round(x / 10) * 10:g} Watt"

    power, house, grid, battery = num("power"), num("house_consumption"), num("grid"), num("battery")
    if power is None or grid is None and house is None:
        return None if power is None else "Die Solaranlage liefert gerade nichts, der Strom käme aus dem Netz." if power < 50 \
            else f"Die Anlage liefert gerade {watt(power)}. Wie viel das Haus davon schon braucht, weiß ich nicht, dafür fehlt der Stromzähler."
    over = grid if grid is not None else power - house
    need = 1400 if car else 800
    if over >= need:
        return random.choice((f"Ja, jetzt passt es gut: Gerade sind {watt(over)} Sonnenstrom übrig.",
                              f"Ja, leg los. Die Anlage hat gerade {watt(over)} mehr, als das Haus braucht."))
    if not car and battery is not None and battery >= 50 and over > -500:
        return f"Das geht. Die Sonne allein reicht nicht, aber der Hausakku ist zu {round(battery)} Prozent voll und kann einspringen."
    if over >= 250:
        return f"Teilweise: {watt(over)} Sonnenstrom sind übrig, der Rest käme aus dem Netz."
    if power < 50:
        return random.choice(("Mit Sonnenstrom wird das gerade nichts, die Anlage liefert im Moment nichts. Der Strom käme aus dem Netz.",
                              "Eher nicht, die Solaranlage steht gerade still. Wenn es warten kann, warte auf Sonne."))
    used = f", das Haus braucht schon {watt(house)}" if house is not None else ""
    return random.choice((f"Gerade eher nicht: Die Anlage liefert {watt(power)}{used}. Der Strom käme fast ganz aus dem Netz.",
                          f"Wenn es warten kann, lieber später. Im Moment kommen nur {watt(power)} vom Dach{used}."))


def stale_since(state: dict) -> str | None:
    """Uhrzeit des letzten Stands („12:26“), wenn der Wechselrichter gerade nicht antwortet."""
    old = [str(v.get("as_of") or "") for k in ("power", "grid") if isinstance(v := state.get(k), dict) and v.get("stale")]
    return min(old)[11:16] if old and min(old) else None


def _too_old(state: dict) -> bool:
    from datetime import datetime, timedelta, timezone
    for k in ("power", "grid"):
        v = state.get(k)
        if isinstance(v, dict) and v.get("stale"):
            try:
                if datetime.now(timezone.utc) - datetime.fromisoformat(str(v.get("as_of"))) > timedelta(minutes=90):
                    return True
            except (TypeError, ValueError):
                return True
    return False


def wants(text: str, cars: list[str] = ()) -> str | None:
    """'geraet', 'auto' oder None."""
    if not _ASK.search(text) or _LATER.search(text):
        return None
    if re.search(r"\blad\w*\b", text, _I) and any(re.search(rf"\b{re.escape(c)}\b", text, _I) for c in cars if c):
        return "auto"
    m = _DEVICE.search(text)
    return None if not m else "auto" if m["car"] else "geraet"


# „Reicht der Speicher über die Nacht?“ meint den Hausakku; Gemma sprach von großen Dateien
_BATTERY = re.compile(r"\b(?:reicht|hält|schafft)\b.{0,30}\b(?:speicher|hausakku|stromspeicher|hausbatterie|batterie|akku\s+vom\s+haus)\b.*\b(?:nacht|abend|morgen|früh)\b"
                      r"|\breicht\s+(?:der|unser)\s+strom\b.*\b(?:nacht|morgen|früh)\b|\bwie\s+lange\b.*\b(?:reicht|hält|schafft)\b.*\b(?:speicher|hausakku|stromspeicher|hausbatterie)\b", _I)


def overnight(state: dict) -> str | None:
    try:
        level = float((state.get("battery") or {}).get("value"))
    except (TypeError, ValueError):
        return None
    try:
        house = f", das Haus braucht im Moment {round(float((state.get('house_consumption') or {}).get('value')) / 10) * 10} Watt"
    except (TypeError, ValueError):
        house = ""
    if level <= 15:
        return f"Nicht mehr lange, der Hausakku ist nur noch zu {round(level)} Prozent voll{house}. Danach kommt der Strom aus dem Netz."
    return f"Der Hausakku ist zu {round(level)} Prozent voll{house}. " + (
        "Ob das bis morgen früh reicht, hängt davon ab, was nachts noch läuft." if level >= 50 else "Für die ganze Nacht wird das vermutlich nicht reichen.")


_PRICE = re.compile(r"^\W*(?:erika\W+)?(?!.*\b(?:am|pro|im)\s+(?:tag|monat|jahr|woche)\b)was\s+(?:kostet|zahlen\s+wir\s+für)\s+(?:(?:gerade|aktuell|jetzt|bei\s+uns|uns|eigentlich|denn)\s+)*(?:der|den|die|eine?)?\s*(?:strom|kilowattstunde(?:\s+strom)?)\b[^,]{0,25}$"
                    r"|\bwie\s+(?:hoch|teuer)\s+ist\s+(?:(?:gerade|aktuell|bei\s+uns|unser|der|denn)\s+)*strom(?:preis)?\b", _I)


_NOW = re.compile(r"^\W*(?:erika\W+)?wie\s*viel\s+(?:verbrauchen|brauchen|ziehen)\s+wir\s+(?:(?:gerade|jetzt|aktuell|im\s+moment|momentan)\W*)+$|^\W*(?:erika\W+)?wie\s*viel\s+strom\s+(?:verbrauchen|brauchen|ziehen)\s+wir\s+(?:(?:gerade|jetzt|aktuell|im\s+moment|momentan)\W*)+$|^\W*wie\s+hoch\s+ist\s+(?:gerade\s+|der\s+|unser\s+)*(?:strom)?verbrauch(?:\s+(?:gerade|jetzt|aktuell))?\W*$", _I)


_SAVED = re.compile(r"^\W*(?:erika\W+)?(?:was|wie\s*viel)\s+(?:geld\s+|strom\s+)?haben\s+wir\b.*\b(?:heute|gestern|woche|monat)\b.*\bgespart\W*$|\bheute\b.*\b(?:strom|geld|solar\w*)\b.*\bgespart\b|\b(?:strom|geld|solar\w*)\b.*\bheute\b.*\bgespart\b", _I)
_BILL = re.compile(r"\b(?:was|wie\s*viel)\s+(?:kostet|zahlen|kosten|hat)\b.*\bstrom\b.*\bmonat\b", _I)


def _price(cfg: dict) -> float:
    try:
        return float(((cfg.get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
    except (TypeError, ValueError):
        return 0.0


def _de(x: float, n: int = 1) -> str:
    return f"{x:.{n}f}".replace(".", ",")


def saved_in(text: str, cfg: dict) -> str | None:
    """Ersparnis für gestern, Woche oder Monat aus der Strombilanz; das Modell nannte dafür die ganze Erzeugung."""
    from app.brain.compact_prompt import _power_history
    from app.modules.pv import past
    from app.services import equipment
    from app.services.period import parse
    if (asked := parse(text)) and asked.label != "Heute" and (said := past.answer(f"Was haben wir {asked.label.lower()} mit der Solaranlage gespart?", cfg)):
        return said                 # der Kurzzeitspeicher reicht nur zehn Tage zurück
    if not equipment.solar(cfg):
        return "Eine Solaranlage ist bei mir nicht eingerichtet, eine Ersparnis kann ich deshalb nicht ausrechnen."
    if not equipment.feeds_in(cfg):
        return "Das kann ich nicht ausrechnen, dafür brauche ich Solaranlage und Stromzähler."
    rows = _power_history(text)
    line = next((r for r in rows if "Summe" in r), "") or (rows[0] if len(rows) == 1 else "")
    values = {k: float(m[1].replace(".", "").replace(",", ".")) for k in ("PV", "Einspeisung") if (m := re.search(k + r"\s+([\d.]*\d(?:,\d+)?)\s*kWh", line))}
    if "PV" not in values:
        return "Für diesen Zeitraum habe ich keine Stromdaten."
    own = max(0.0, values["PV"] - values.get("Einspeisung", 0.0))
    low = text.lower()
    when = "Gestern" if "gestern" in low else ("Letzten" if re.search(r"letzte\w* monat", low) else "Diesen") + " Monat" if "monat" in low else ("Letzte" if re.search(r"letzte\w* woche", low) else "Diese") + " Woche"
    gap = re.search(r"nur für (\d+) von (\d+) Tagen", line)
    cost = f", das sind rund {_de(own * _price(cfg) / 100, 2)} Euro" if _price(cfg) else ""
    return f"{when} habt ihr etwa {_de(own)} Kilowattstunden eigenen Sonnenstrom genutzt{cost}." + (f" Daten habe ich nur für {gap[1]} von {gap[2]} Tagen." if gap else "")


def saved(cfg: dict) -> str | None:
    """Selbst genutzter Sonnenstrom von heute mal Strompreis."""
    from app.modules.pv.today import today_energy
    from app.services import equipment
    if not equipment.solar(cfg):
        return None
    e = today_energy(cfg) or {}
    if e.get("pv_kwh") is None or not equipment.feeds_in(cfg):
        return "Das kann ich nicht ausrechnen, dafür brauche ich Solaranlage und Stromzähler."
    own = max(0.0, float(e["pv_kwh"]) - float(e.get("export_kwh") or 0))
    if own < 0.1:
        return "Heute noch nichts, die Solaranlage hat bisher kaum Strom geliefert."
    cost = f", das sind rund {_de(own * _price(cfg) / 100, 2)} Euro" if _price(cfg) else ""
    return f"Heute habt ihr etwa {_de(own)} Kilowattstunden eigenen Sonnenstrom genutzt{cost}."


_CO2 = re.compile(r"\bco(?:2|₂)\b.*\b(?:ein)?(?:gespart|sparen)\b", _I)
_MORE = re.compile(r"\bverbrauch\w*\b.*\b(?:mehr|weniger)\b.*\b(?:letzte\w*|vorige\w*)\s+woche\b", _I)


def co2(cfg: dict) -> str | None:
    """Deutscher Strommix rund 360 g je kWh (Umweltbundesamt, 2024), bewusst nur als grobe Zahl."""
    from app.modules.pv.today import today_energy
    from app.services import equipment
    if not equipment.solar(cfg):
        return None
    made = (today_energy(cfg) or {}).get("pv_kwh")
    if made is None:
        return "Das kann ich gerade nicht ausrechnen, die Solaranlage liefert mir keinen Tageswert."
    if float(made) < 0.1:
        return "Heute noch nichts, die Solaranlage hat bisher kaum Strom geliefert."
    return f"Heute hat eure Anlage {_de(float(made))} Kilowattstunden geliefert. Gegenüber dem deutschen Strommix spart das grob {_de(float(made) * 0.36)} Kilo CO₂."


def compare_weeks(cfg: dict) -> str | None:
    """Durchschnitt je Tag mit Aufzeichnung, sonst wäre eine halbe Woche immer weniger."""
    from app.brain.compact_prompt import _power_history
    from app.services import equipment
    if not equipment.meter(cfg):
        return None

    from app.modules.pv import past
    from app.services.situation_service import now_local
    today = now_local().date()
    monday = today - timedelta(days=today.weekday())
    long = past.load(cfg, monday - timedelta(days=7), today) or {}

    def mean(period: str) -> tuple[float, int] | None:
        first = monday if period == "diese woche" else monday - timedelta(days=7)
        span = [(first + timedelta(days=i)).isoformat() for i in range(7) if first + timedelta(days=i) < today]
        used = [long["imp"][d] + max(0.0, long["pv"].get(d, 0.0) - long["exp"].get(d, 0.0)) for d in span if d in (long.get("imp") or {})]
        if used:
            return sum(used) / len(used), len(used)
        days = []
        for row in _power_history(period):
            if "Summe" in row or "bis jetzt" in row:
                continue
            if m := re.search(r"Verbrauch\s+(\d+(?:[.,]\d+)?)\s*kWh", row):
                days.append(float(m[1].replace(",", ".")))
        days = [d for d in days if d > 0.3]
        return (sum(days) / len(days), len(days)) if days else None
    now, before = mean("diese woche"), mean("letzte woche")
    if not now or not before:
        return f"Das kann ich nicht vergleichen, für {'diese' if not now else 'die letzte'} Woche fehlen mir die Aufzeichnungen."
    diff = (now[0] - before[0]) / before[0] * 100
    word = "ungefähr gleich viel" if abs(diff) < 5 else f"{abs(diff):.0f} Prozent {'mehr' if diff > 0 else 'weniger'}"
    return f"Pro Tag {word}: diese Woche im Schnitt {_de(now[0])} Kilowattstunden, letzte Woche {_de(before[0])}." + (
        f" Von letzter Woche kenne ich nur {before[1]} {'Tag' if before[1] == 1 else 'Tage'}." if before[1] < 6 else "")


def bill(text: str, cfg: dict) -> str | None:
    """„Was kostet uns der Strom im Monat?“ — bisher aus dem Netz bezogen mal Preis, ohne Grundgebühr."""
    from app.brain.compact_prompt import _power_history
    from app.services import equipment
    if not equipment.meter(cfg):
        return None
    last = bool(re.search(r"\bletzte\w*\s+monat\b", text, _I))
    from app.modules.pv import past
    if last and (said := past.answer("Was hat der Strom letzten Monat gekostet?", cfg)):
        return said                 # „keine Stromdaten“ für November, obwohl die Zählerstände seit Mai da sind
    rows = _power_history("letzten monat" if last else "diesen monat")
    line = next((r for r in rows if "Summe" in r), "")
    m = re.search(r"Netzbezug\s+([\d.,]+)\s*kWh", line) or re.search(r"Verbrauch\s+([\d.,]+)\s*kWh", line)
    if not m:
        return "Für diesen Zeitraum habe ich keine Stromdaten."
    kwh = float(m[1].rstrip(".,").replace(".", "").replace(",", "."))
    if kwh < 0.5:
        return "Für diesen Zeitraum habe ich keine Stromdaten."
    gap = re.search(r"nur für (\d+) von (\d+) Tagen", line)
    if not _price(cfg):
        return f"{'Letzten' if last else 'Diesen'} Monat waren es {_de(kwh, 0)} Kilowattstunden aus dem Netz. Einen Strompreis habe ich nicht hinterlegt."
    return (f"{'Letzten Monat' if last else 'Diesen Monat bisher'} {_de(kwh, 0)} Kilowattstunden aus dem Netz, das sind rund {_de(kwh * _price(cfg) / 100, 0)} Euro ohne Grundgebühr."
            + (f" Daten habe ich nur für {gap[1]} von {gap[2]} Tagen." if gap else ""))


_FEEDS = re.compile(r"\bspeis\w*\b.*\b(?:anlage|strom|netz|wir)\b.*\bein\W*$", _I)


def feeding(cfg: dict) -> str | None:
    from app.services import equipment
    if not equipment.feeds_in(cfg):
        return None
    from app.modules.pv.router import get_pv_state
    state = (get_pv_state() or {}).get("state") or {}
    try:
        grid = float((state.get("grid") or {}).get("value"))
    except (TypeError, ValueError):
        return None
    if _too_old(state):
        return None
    amount = f"{abs(grid) / 1000:.1f} Kilowatt".replace(".", ",") if abs(grid) >= 1000 else f"{round(abs(grid) / 10) * 10} Watt"
    return f"Ja, gerade gehen {amount} ins Netz." if grid > 20 else f"Nein, gerade kommen {amount} aus dem Netz." if grid < -20 else "Nein, im Moment gleicht es sich aus."


def current_use(cfg: dict) -> str | None:
    """Mit Solaranlage aus deren Werten, sonst vom Zähler allein."""
    from app.services import equipment
    de = lambda x: f"{round(x / 1000, 1):g} Kilowatt".replace(".", ",") if x >= 1000 else f"{round(x / 10) * 10:g} Watt"  # noqa: E731
    if equipment.solar(cfg):
        from app.modules.pv.router import get_pv_state
        state = (get_pv_state() or {}).get("state") or {}
        if _too_old(state):
            return None
        try:
            house = float((state.get("house_consumption") or {}).get("value"))
        except (TypeError, ValueError):
            return None
        try:
            grid = float((state.get("grid") or {}).get("value"))
        except (TypeError, ValueError):
            return f"Gerade braucht das Haus {de(house)}."
        if grid >= 0:
            return f"Gerade braucht das Haus {de(house)}, alles aus eigenem Strom."
        return f"Gerade braucht das Haus {de(house)}, " + ("alles davon aus dem Netz." if -grid >= house * 0.97 else f"davon {de(-grid)} aus dem Netz.")
    if not (grid_id := equipment.meter(cfg)):
        return None
    from app.services.homeassistant_service import HomeAssistantService
    s = HomeAssistantService().get_state(grid_id) or {}
    try:
        value = abs(float(s.get("state")))
    except (TypeError, ValueError):
        return "Der Stromzähler meldet sich gerade nicht."
    if str((s.get("attributes") or {}).get("unit_of_measurement") or "W").lower() == "kw":
        value *= 1000
    return f"Gerade braucht das Haus {de(value)}."


_CAUSE = re.compile(r"^\W*(?:und\s+)?(?:woran\s+(?:liegt|kann)\s+(?:das|es)(?:\s+liegen)?|warum\s+(?:so|ist\s+das\s+so)\s+(?:viel|hoch|wenig)|(?:was|welches?\s+geräte?|wer)\s+(?:verbraucht|zieht|braucht)\s+(?:(?:denn|gerade|da|jetzt|so|am\s+meisten|viel|strom|den|alles)\s*)+)\W*$|\bwarum\s+(?:ist|haben\s+wir)\b.*\b(?:strom)?verbrauch\b.*\b(?:hoch|viel)\b", _I)


def cause(ctx: SkillContext, cfg: dict) -> str | None:
    """„Woran liegt das?“ — Gemma ließ Waschmaschine und Backofen laufen. Genannt wird nur, was einen eigenen Sensor hat."""
    from importlib import import_module
    from app.services import equipment
    from app.services.homeassistant_service import HomeAssistantService
    if not equipment.meter(cfg):
        return None
    if not re.search(r"strom|verbrauch|\bgerät", ctx.message, _I) and not re.search(r"braucht das Haus|Kilowattstunden", import_module("app.skills.004_never_mind").last_reply(ctx.person_name)):
        return None
    rows = []
    for s in (cfg.get("energy") or {}).get("sensors") or []:
        if not isinstance(s, dict) or s.get("role") == "grid" or not s.get("entity_id"):
            continue
        state = HomeAssistantService().get_state(str(s["entity_id"])) or {}
        try:
            watt = abs(float(state.get("state"))) * (1000 if str((state.get("attributes") or {}).get("unit_of_measurement") or "").lower() == "kw" else 1)
        except (TypeError, ValueError):
            continue
        if str((state.get("attributes") or {}).get("unit_of_measurement") or "W").lower() in ("w", "kw"):
            rows.append((watt, str(s.get("label") or s["entity_id"])))
    now = current_use(cfg) or ""
    if re.search(r"^(?:Diese[nr]? |Letzte[nr]? |Gestern|Heute)", import_module("app.skills.004_never_mind").last_reply(ctx.person_name)):
        now = ""                                # die Frage gilt dem Zeitraum davor, nicht dem Moment
        if not rows:
            return "Das kann ich nicht aufschlüsseln: Ich messe nur den Verbrauch vom ganzen Haus, nicht die einzelnen Geräte."
    if not rows:
        return f"{now} Welche Geräte das sind, sehe ich nicht, einzeln gemessen wird bei euch keins.".strip()
    busy = [f"{n} mit {round(w / 10) * 10:g} Watt" for w, n in sorted(rows, reverse=True) if w >= 20][:4]
    return f"{now} Davon messe ich einzeln: {', '.join(busy)}. Den Rest kann ich nicht zuordnen.".strip() if busy else f"{now} Von den einzeln gemessenen Geräten läuft gerade keins, den Rest kann ich nicht zuordnen.".strip()


def _handle(ctx: SkillContext):
    if _CAUSE.search(ctx.message or ""):
        from app.services import equipment
        if said := cause(ctx, equipment.config()):
            return said, None
    from app.services.integration_config_service import IntegrationConfigService
    if _SAVED.search(ctx.message or ""):
        cfg = IntegrationConfigService().get_config() or {}
        return (saved(cfg) if re.search(r"\bheute\b", ctx.message, _I) else saved_in(ctx.message, cfg)), None
    if _CO2.search(ctx.message or ""):
        return co2(IntegrationConfigService().get_config() or {}), None
    if _MORE.search(ctx.message or ""):
        return compare_weeks(IntegrationConfigService().get_config() or {}), None
    if _BILL.search(ctx.message or ""):
        return bill(ctx.message, IntegrationConfigService().get_config() or {}), None
    if _FEEDS.search(ctx.message or ""):
        return feeding(IntegrationConfigService().get_config() or {}), None
    if _NOW.match(ctx.message or ""):
        return current_use(IntegrationConfigService().get_config() or {}), None
    if _PRICE.search(ctx.message or ""):
        try:
            ct = float((((IntegrationConfigService().get_config() or {}).get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
        except (TypeError, ValueError):
            ct = 0
        return (f"Hinterlegt sind {f'{ct:.2f}'.rstrip('0').rstrip('.').replace('.', ',')} Cent pro Kilowattstunde aus dem Netz." if ct else None), None
    if _BATTERY.search(ctx.message or "") and ((IntegrationConfigService().get_config() or {}).get("pv") or {}).get("enabled"):
        from app.modules.pv.router import get_pv_state
        state = (get_pv_state() or {}).get("state") or {}
        if not _too_old(state) and (said := overnight(state)):
            return said, None
    if not _ASK.search(ctx.message):
        return None, None
    cfg = IntegrationConfigService().get_config() or {}
    cars = [str(v.get("label") or "") for v in ((cfg.get("vehicles") or {}).get("items") or []) if isinstance(v, dict)]
    kind = wants(ctx.message, cars)
    if not kind and (cfg.get("pv") or {}).get("enabled") and _NIGHT.search(ctx.message) and wants(_NIGHT.sub("jetzt", ctx.message), cars):
        from app.services import equipment
        source = "aus dem Netz oder dem Hausakku" if equipment.house_battery(cfg) else "aus dem Netz"
        return f"Abends kommt der Strom {source}. Mit eigenem Sonnenstrom geht es besser tagsüber.", None
    if not kind or not (cfg.get("pv") or {}).get("enabled"):
        return None, None
    from app.modules.pv.router import get_pv_state
    state = (get_pv_state() or {}).get("state") or {}
    reply = None if _too_old(state) else advice(state, kind == "auto")
    if not reply:
        return "Das kann ich gerade nicht sagen, die Solaranlage liefert mir im Moment keine Werte.", None
    if not re.match(r"Ja|Das geht|Teilweise", reply):
        from app.modules.plus import forecast
        try:
            if more := forecast.later(kind, cfg):
                reply = re.sub(r"^Wenn es warten kann, lieber später\.\s*|\s*Wenn es warten kann, warte auf Sonne\.$|\s*Der Strom käme [^.]*\.$", "", reply) + f" {more}"
        except Exception:  # noqa: BLE001 — dann bleibt es bei der Antwort für jetzt
            pass
    since = stale_since(state)
    return (f"Der letzte Stand der Solaranlage ist von {since} Uhr. {reply}" if since else reply), None


SKILL = Skill(name="power_advice", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
