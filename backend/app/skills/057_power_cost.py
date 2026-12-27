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
    from app.services import premium
    from app.services.period import parse
    asked = parse(t)
    if asked and asked.label not in ("Heute", "Gestern", "Diese Woche", "Diesen Monat", "Dieses Jahr"):
        return None                     # „im November“ kam als „Heute bisher“ zurück; das rechnet modules/pv/past.py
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
    if not premium.has("energy_costs"):
        return f"{used}. Die Kosten rechne ich in Erika Plus aus."
    from app.modules.plus import discover
    discover.note("energy_costs")
    price = float(((cfg.get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
    if not price:
        return f"{used}. Für die Kosten fehlt noch der Strompreis, den trägst du im Admin unter Energie ein."
    cost = kwh * price / 100 if yesterday else float(costs.get("netzbezug_cost") or 0)
    out = f"{used}, das kostet {_de(cost)} Euro."
    if fixed >= 0.01:
        out += f" Mit Grundpreis und festen Gebühren sind es {_de(cost + fixed)} Euro."
    if not yesterday and float(costs.get("einspeisung_value") or 0) >= 0.01:
        out += f" Die Einspeisevergütung von {_de(float(costs['einspeisung_value']))} Euro kommt getrennt dazu."
    if grid.get("since") and not yesterday:
        from datetime import date
        from app.services.period import MONTHS
        first = date.fromisoformat(str(grid["since"])[:10])
        out += f" Aufgezeichnet ist es erst ab dem {first.day}. {MONTHS[first.month - 1]}."
    return out


_AND = re.compile(r"^\W*und\s+(?:für\s+|in\s+)?(?P<w>gestern|heute|diese(?:n|r|s)?\s+(?:woche|monat|jahr)|(?:den\s+)?letzten\s+(?:7|sieben)\s+tagen?)\W*$", _I)


def _follow(ctx: SkillContext) -> str | None:
    """„und gestern?“ nach einer Antwort zu den Stromkosten"""
    from importlib import import_module
    m = _AND.match(" ".join((ctx.message or "").split()))
    said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name) if m else ""
    return f"Wie hoch waren die Stromkosten {m['w']}?" if m and re.search(r"Kilowattstunden aus dem Netz, das kostet|Für gestern habe ich keine Stromdaten", said) else None


_MUCH = re.compile(r"^\W*(?:und\s+)?(?:ist|war|sind|wäre)\s+(?:das|es)\s+(?:denn\s+|jetzt\s+|eigentlich\s+)*(?:viel|wenig|normal|gut|schlecht|zu\s+viel|hoch|okay|ok|im\s+rahmen)\b[^,]{0,30}$", _I)
_USED = re.compile(r"^(?P<w>Heute|Gestern|Vorgestern|Diese Woche|Letzte Woche|Diesen Monat|Letzten Monat)\b[^.]*?\bhabt ihr\b[^.]*?(?P<k>\d+(?:,\d+)?) Kilowattstunden", _I)


def judge(ctx: SkillContext) -> str | None:
    """„Ist das viel?“ nach dem Verbrauch. Das Modell hielt 200 bis 300 Kilowattstunden pro Woche für üblich."""
    from importlib import import_module
    if not _MUCH.match(" ".join((ctx.message or "").split())):
        return None
    said = import_module("app.skills.004_never_mind").last_reply(ctx.person_name).strip()
    m = _USED.match(said)
    if not m:
        return "Ohne Zahlen kann ich das nicht beurteilen. Zwei Personen brauchen grob 6 bis 8 Kilowattstunden am Tag, vier Personen 10 bis 12, ohne E-Auto und Wärmepumpe." \
            if re.search(r"Stromverbrauch kenne ich nicht|keine Stromdaten", said) else None
    from app.services import equipment
    from app.services.situation_service import now_local
    now, when = now_local(), m["w"].lower()
    today = (now.hour + now.minute / 60) / 24
    if when == "heute" and now.hour < 12:
        return "Das kann ich so früh am Tag noch nicht sagen. Frag mich heute Abend noch einmal."
    days = {"heute": today, "diese woche": now.weekday() + today, "letzte woche": 7.0, "diesen monat": now.day - 1 + today, "letzten monat": float((now.replace(day=1) - timedelta(days=1)).day)}.get(when, 1.0)
    if gap := re.search(r"nur für (\d+) von \d+ Tagen", said):
        days = float(gap[1])
    per_day = float(m["k"].replace(",", ".")) / max(days, 0.4)
    head = "Auf den ganzen Tag hochgerechnet sind das" if when == "heute" else "Das sind" if days == 1.0 else "Das sind im Schnitt"
    verdict = "ziemlich viel" if per_day > 20 else "eher viel" if per_day > 13 else "wenig" if per_day < 5 else "ganz normal"
    extra = " Euer E-Auto lädt da allerdings mit." if per_day > 13 and equipment.electric_cars(equipment.config()) else ""
    return f"{head} rund {round(per_day)} Kilowattstunden{'' if when == 'heute' or days == 1.0 else ' am Tag'}, also {verdict}. Zwei Personen brauchen grob 6 bis 8 am Tag, vier Personen 10 bis 12, ohne E-Auto und Wärmepumpe.{extra}"


def _handle(ctx: SkillContext):
    try:
        if said := judge(ctx):
            return said, None
    except Exception:  # noqa: BLE001
        pass
    try:
        return answer(_follow(ctx) or ctx.message), None
    except Exception:  # noqa: BLE001
        return None, None


SKILL = Skill(name="power_cost", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
