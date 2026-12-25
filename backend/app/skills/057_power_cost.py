"""„Wie hoch waren meine Stromkosten heute?“ — dieselbe Rechnung wie auf dem Display.

Das Modell sagte „mir fehlen die Preise“, obwohl der Tarif hinterlegt ist (25.12.2026)."""
from __future__ import annotations

import re
import threading
from datetime import timedelta
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_COST = re.compile(r"\bstrom(?:kosten|rechnung)\b|\bkosten\s+(?:für|vom|beim)\s+(?:den\s+)?strom\b|\b(?:was|wie\s*viel|wie\s+teuer)\b.*\bstrom\b.*\b(?:gekostet|bezahlt|ausgegeben|teuer|kosten)\b"
                   r"|\b(?:was|wie\s*viel|wie\s+teuer)\b.*\b(?:kostet|kosten|gekostet|bezahlt|ausgegeben|zahlen)\b.*\bstrom\b.*\b(?:heute|gestern|woche|monat|jahr)\b|\b(?:heute|gestern|woche|monat|jahr)\b.*\bfür\s+(?:den\s+)?strom\b.*\b(?:gekostet|bezahlt|ausgegeben|gezahlt)\b"
                   r"|\bwie\s*viel\s+geld\b.*\b(?:für\s+)?strom\b", _I)
_NOT = re.compile(r"\b(?:solaranlage|pv|speicher|auto|laden|ladung|anbieter\w*|tarif\w*|wechsel\w*|sparen|gespart|verdien\w*|spart|kilowattstunde|vorhersag\w*|erinner\w*|letzte[nrs]?\s+(?:monat|jahr|woche)|vorgestern|waschmaschine|trockner|kühlschrank|fernseher)\b", _I)


def display_data(view: str) -> dict[str, Any]:
    """Die Zahlen des Displays. In einem eigenen Thread, weil die Abfrage asynchron ist."""
    import asyncio
    from app.modules.energy.router import router
    call = next(r.endpoint for r in router.routes if getattr(r, "path", "") == "/ha/energy/history")
    out: dict[str, Any] = {}

    def run() -> None:
        try:
            out.update(asyncio.run(call(view=view)))
        except Exception:  # noqa: BLE001 — keine Sensoren oder Home Assistant weg
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(20)
    return dict(out)


def _de(x: float, n: int = 2) -> str:
    return f"{x:.{n}f}".replace(".", ",")


def answer(text: str) -> str | None:
    t = " ".join((text or "").split())
    if len(t) > 120 or not _COST.search(t) or _NOT.search(t):
        return None
    from app.services import equipment
    from app.services.feature_service import FeatureService
    cfg = equipment.config()
    if not equipment.meter(cfg):
        return "Eure Stromkosten kenne ich nicht, dafür ist kein Stromzähler eingerichtet."
    yesterday = bool(re.search(r"\bgestern\b", t, _I))
    view, label = next(((v, n) for rx, v, n in ((r"\bgestern\b", "7days", "Gestern"), (r"\bwoche\b|\b7\s+tage", "7days", "In den letzten sieben Tagen"), (r"\bmonat\w*\b", "month", "Diesen Monat bisher"), (r"\bjahr\w*\b", "year", "Dieses Jahr bisher"))
                        if re.search(rx, t, _I)), ("today", "Heute bisher"))
    grid = next((s for s in display_data(view).get("sensors") or [] if s.get("role") == "grid"), None)
    if not grid:
        return "Die Stromkosten kann ich gerade nicht abrufen, der Stromzähler liefert mir keine Werte."
    kwh = grid.get("netzbezug") if view == "today" else grid.get("netzbezug_total")
    costs = grid.get("costs") or {}
    fixed = float(costs.get("fixed_costs") or 0)
    if yesterday:
        from app.modules.energy.router import _DE_WEEKDAYS_SHORT
        from app.services.situation_service import now_local
        day = _DE_WEEKDAYS_SHORT[(now_local() - timedelta(days=1)).weekday()]
        values = dict(zip(grid.get("labels") or [], grid.get("netzbezug") or []))
        if day not in values:
            return "Für gestern habe ich keine Stromdaten."
        kwh, fixed = values[day], fixed / 7
    kwh = float(kwh or 0)
    used = f"{label} {_de(kwh, 1)} Kilowattstunden aus dem Netz"
    if not FeatureService().has_feature("energy_costs"):
        return f"{used}. Die Kosten rechne ich in Erika Plus aus."
    price = float(((cfg.get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
    if not price:
        return f"{used}. Für die Kosten fehlt noch der Strompreis, den trägst du im Admin unter Energie ein."
    cost = kwh * price / 100 if yesterday else float(costs.get("netzbezug_cost") or 0)
    out = f"{used}, das kostet {_de(cost)} Euro."
    if fixed >= 0.01:
        out += f" Mit Grundpreis und festen Gebühren sind es {_de(cost + fixed)} Euro."
    if not yesterday and float(costs.get("einspeisung_value") or 0) >= 0.01:
        out += f" Fürs Einspeisen gibt es {_de(float(costs['einspeisung_value']))} Euro zurück."
    return out


_AND = re.compile(r"^\W*und\s+(?:für\s+|in\s+)?(?P<w>gestern|heute|diese(?:n|r|s)?\s+(?:woche|monat|jahr)|(?:den\s+)?letzten\s+(?:7|sieben)\s+tagen?)\W*$", _I)


def _follow(ctx: SkillContext) -> str | None:
    """„und gestern?“ nach einer Antwort zu den Stromkosten"""
    from importlib import import_module
    m = _AND.match(" ".join((ctx.message or "").split()))
    said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name) if m else ""
    return f"Wie hoch waren die Stromkosten {m['w']}?" if m and re.search(r"Kilowattstunden aus dem Netz, das kostet|Für gestern habe ich keine Stromdaten", said) else None


def _handle(ctx: SkillContext):
    try:
        return answer(_follow(ctx) or ctx.message), None
    except Exception:  # noqa: BLE001
        return None, None


SKILL = Skill(name="power_cost", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
