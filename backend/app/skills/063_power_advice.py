"""„Lohnt es sich gerade, die Waschmaschine anzumachen / das Auto zu laden?“

Das rechnet Erika selbst: Sprachmodelle sagten „Ja, absolut“ und begründeten es mit Netzbezug."""
from __future__ import annotations

import random
import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ASK = re.compile(r"\blohnt\b|\bsinnvoll\b|\b(?:guter|richtiger|günstiger)\s+(?:zeitpunkt|moment)\b|\bsoll(?:te)?\s+ich\b.*\b(?:jetzt|gerade|schon|lieber)\b"
                  r"|\b(?:kann|könnte|darf)\s+(?:ich|man|wir)\b.*\b(?:jetzt|gerade|schon)\b.*\b(?:an(?:machen|stellen|schmeißen|werfen|schalten)|starten|laufen\s+lassen|laden)\b"
                  r"|\b(?:genug|reicht)\b.*\b(?:sonne|solar\w*|pv|strom)\b", _I)
_DEVICE = re.compile(r"\b(?P<d>waschmaschine|trockner|spülmaschine|geschirrspüler|backofen)\b|\b(?P<car>(?:auto|wagen|{cars})\b.*\blad\w*|lad\w*\b.*\b(?:auto|wagen|{cars}))\b".replace("{cars}", "e-auto"), _I)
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
                      r"|\bwie\s+lange\b.*\b(?:reicht|hält|schafft)\b.*\b(?:speicher|hausakku|stromspeicher|hausbatterie)\b", _I)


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


_PRICE = re.compile(r"^\W*(?:erika\W+)?was\s+(?:kostet|zahlen\s+wir\s+für)\s+(?:(?:gerade|aktuell|jetzt|bei\s+uns|uns|eigentlich|denn)\s+)*(?:der|den|die|eine?)?\s*(?:strom|kilowattstunde(?:\s+strom)?)\b[^,]{0,25}$"
                    r"|\bwie\s+(?:hoch|teuer)\s+ist\s+(?:(?:gerade|aktuell|bei\s+uns|unser|der|denn)\s+)*strom(?:preis)?\b", _I)


_NOW = re.compile(r"^\W*(?:erika\W+)?wie\s*viel\s+strom\s+(?:verbrauchen|brauchen|ziehen)\s+wir\s+(?:(?:gerade|jetzt|aktuell|im\s+moment|momentan)\W*)+$|^\W*wie\s+hoch\s+ist\s+(?:gerade\s+|der\s+|unser\s+)*(?:strom)?verbrauch(?:\s+(?:gerade|jetzt|aktuell))?\W*$", _I)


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


def _handle(ctx: SkillContext):
    from app.services.integration_config_service import IntegrationConfigService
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
    since = stale_since(state)
    return (f"Der letzte Stand der Solaranlage ist von {since} Uhr. {reply}" if since else reply), None


SKILL = Skill(name="power_advice", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
