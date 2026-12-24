"""„Lohnt es sich gerade, die Waschmaschine anzumachen / das Auto zu laden?“

Das rechnet Erika selbst: Sprachmodelle sagten „Ja, absolut“ und begründeten es mit Netzbezug."""
from __future__ import annotations

import random
import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_ASK = re.compile(r"\blohnt\b|\bsinnvoll\b|\b(?:guter|richtiger|günstiger)\s+(?:zeitpunkt|moment)\b|\bsoll(?:te)?\s+ich\b.*\b(?:jetzt|gerade|schon|lieber)\b"
                  r"|\b(?:genug|reicht)\b.*\b(?:sonne|solar\w*|pv|strom)\b", _I)
_DEVICE = re.compile(r"\b(?P<d>waschmaschine|trockner|spülmaschine|geschirrspüler|backofen)\b|\b(?P<car>(?:auto|wagen|{cars})\b.*\blad\w*|lad\w*\b.*\b(?:auto|wagen|{cars}))\b".replace("{cars}", "e-auto"), _I)
_NIGHT = re.compile(r"\b(?:heute\s+)?(?:abend\w*|nacht\w*)\b", _I)
_LATER = re.compile(r"\b(?:morgen|übermorgen|später|nachher|abends?|nachts?|wochenende|kaufen|\w+tags?)\b", _I)


def advice(state: dict, car: bool) -> str | None:
    """Antwort aus den Messwerten (W, Netz: + = Einspeisung). None, wenn etwas Wichtiges fehlt."""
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
        return None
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


def _handle(ctx: SkillContext):
    from app.services.integration_config_service import IntegrationConfigService
    if not _ASK.search(ctx.message):
        return None, None
    cfg = IntegrationConfigService().get_config() or {}
    cars = [str(v.get("label") or "") for v in ((cfg.get("vehicles") or {}).get("items") or []) if isinstance(v, dict)]
    kind = wants(ctx.message, cars)
    if not kind and (cfg.get("pv") or {}).get("enabled") and _NIGHT.search(ctx.message) and wants(_NIGHT.sub("jetzt", ctx.message), cars):
        return "Abends kommt der Strom aus dem Netz oder dem Hausakku. Mit eigenem Sonnenstrom geht es besser tagsüber.", None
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
