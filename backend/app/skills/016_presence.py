"""„Wer ist zu Hause?“, „Ist Nela schon da?“ — aus den Personen in Home Assistant.

Die Websuche lieferte auf „Wer ist zu Hause?“ ein Lied von Adel Tawil."""
from __future__ import annotations

import re

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_HOME = r"(?:zu\s?hause|daheim|da|im\s+haus)"
_FILL = r"(?:(?:denn|gerade|eigentlich|noch|schon|jetzt|alles?|aktuell|momentan)\s+)*"
_WHO = re.compile(rf"^\W*(?:erika\W+)?wer\s+ist\s+{_FILL}{_HOME}\W*$|^\W*(?:erika\W+)?ist\s+{_FILL}(?:jemand|wer|keiner|niemand)\s+{_FILL}{_HOME}\W*$", _I)
_ONE = re.compile(rf"^\W*(?:erika\W+)?ist\s+(?P<n>[\wäöüß-]+)\s+{_FILL}{_HOME}\W*$", _I)


def people() -> dict[str, bool | None]:
    """{Vorname klein: zu Hause?} — nur was Home Assistant als Person führt. None = unbekannt."""
    from app.search.providers.homeassistant import HomeAssistantProvider
    out: dict[str, bool | None] = {}
    for s in HomeAssistantProvider()._get("/states") or []:
        if str(s.get("entity_id", "")).startswith("person."):
            name = str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"].split(".")[1].replace("_", " ")).split()[0]
            state = str(s.get("state") or "").lower()
            out[name.lower()] = None if state in ("unknown", "unavailable", "") else state == "home"
    return out


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " und " + names[-1]


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    names = ctx.core._person_names()
    one = _ONE.match(text)
    name = next((n for n in names if one and n.lower() == one["n"].lower()), None)
    if not _WHO.match(text) and not name:
        return None, None
    known = people()
    if name:
        at = known.get(name.lower())
        if at is None:
            return f"Das weiß ich nicht, von {name} bekomme ich keinen Standort.", None
        return f"Ja, {name} ist zu Hause." if at else f"Nein, {name} ist gerade unterwegs.", None
    home = [n for n in names if known.get(n.lower()) is True]
    away = [n for n in names if known.get(n.lower()) is False]
    rest = [n for n in names if known.get(n.lower()) is None]
    if not home and not away:
        return "Das weiß ich nicht, ich bekomme von niemandem den Standort.", None
    parts = []
    if home:
        parts.append(f"Zu Hause {'ist' if len(home) == 1 else 'sind'} {_join(home)}.")
    if away:
        parts.append(f"Unterwegs {'ist' if len(away) == 1 else 'sind'} {_join(away)}.")
    if rest:
        parts.append(f"Von {_join(rest)} weiß ich es nicht.")
    return " ".join(parts), None


SKILL = Skill(name="presence", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
