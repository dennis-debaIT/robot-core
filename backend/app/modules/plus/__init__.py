"""Modul „Erika Plus“: Erika denkt mit. Alles hier braucht eine Lizenz (app/services/premium.py).

* ``character.py``    – Charakter: herzlich, trocken, frech, norddeutsch
* ``wishes.py``       – freie Wünsche („Mach es gemütlich“): Vorschlag, Rückfrage, Lernen, „wie vorher“
* ``moderation.py``   – Morgensendung aus Wetter, Terminen und Hausdaten
* ``stories.py``      – Gutenachtgeschichten mit den Namen aus dem Haus, mit Fortsetzung
* ``forecast.py``     – wann die Sonne für Auto und Geräte reicht, wann Tanken meist günstig ist
* ``month_report.py`` – Monatsbericht in Euro, als Ansicht und kurz gesprochen
* ``photo_talk.py``   – dasselbe im Gespräch: Erika schlägt Einträge vor und fragt nach
* ``photo_note.py``   – Brief oder Rechnung fotografieren: Termine, Fristen, Betrag (nur Modell auf dem eigenen PC)
* ``holiday.py``      – Urlaubsmodus: Licht wie sonst, aufpassen und melden
* ``documents.py``    – Dokumentenmappe: Verträge und Anleitungen behalten, dazu fragen, an Kündigungen erinnern, Fassungen vergleichen (compare.py)
* ``receipts.py``     – Belege fotografieren, wiederfinden, vor Ende der Garantie erinnern
* ``why.py``          – „Warum ging das Licht an?“ aus eigenen Befehlen und dem Protokoll von Home Assistant
* ``habits.py``       – Gewohnheiten beim Licht erkennen, vorschlagen, übernehmen
* ``week_review.py``  – Wochenrückblick, auf Nachfrage und sonntags

Grundsatz: Zahlen, Namen und Aktionen kommen immer aus festem Code; das Sprachmodell formuliert nur. Alles funktioniert auch
ohne Sprachmodell (feste Fassungen im Wechsel) und in Haushalten, denen Geräte fehlen."""
from __future__ import annotations

import re
from typing import Any

from app.modules import ModuleSpec

from .character import CHARACTERS
from .loop import week_review_loop
from .router import router


def _licensed() -> bool:
    from app.services import premium
    return premium.has("month_report")


def _hm(value: Any, default: str) -> str:
    at = str(value or "")
    return at if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", at) else default


def warranty_months(section: dict[str, Any]) -> int:
    """Garantie, wenn auf dem Beleg nichts steht. 24 Monate sind die gesetzliche Gewährleistung."""
    try:
        n = int(section.get("warranty_months", 24))
    except (TypeError, ValueError):
        return 24
    return n if 0 <= n <= 120 else 24


def lamp_ids(value: Any) -> list[str] | None:
    """Selbst gewählte Lampen für den Urlaubsmodus. ``None``: noch nie gewählt, eine leere Liste: bewusst keine."""
    if not isinstance(value, list):
        return None
    return list(dict.fromkeys(x for x in value if isinstance(x, str) and len(x) < 120 and x.startswith(("light.", "switch."))))[:100]


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    who = str(section.get("character") or "normal")
    at = str(section.get("week_review_time") or "18:30")
    ok = len(at) == 5 and at[2] == ":" and at.replace(":", "").isdigit() and int(at[:2]) < 24 and int(at[3:]) < 60
    return {
        "character": who if who in CHARACTERS else "normal",
        "moderation": bool(section.get("moderation", True)),
        "week_review": bool(section.get("week_review", True)),
        "week_review_time": at if ok else "18:30",
        "forecast_morning": bool(section.get("forecast_morning", True)),
        "habits": bool(section.get("habits", True)),
        "holiday_light": bool(section.get("holiday_light", True)),
        "holiday_watch": bool(section.get("holiday_watch", True)),
        "holiday_motion": bool(section.get("holiday_motion", False)),
        "holiday_own": bool(section.get("holiday_own", False)),
        "holiday_lamps": lamp_ids(section.get("holiday_lamps")),
        "month_report": bool(section.get("month_report", True)),
        "warranty_months": warranty_months(section),
        "month_report_time": _hm(section.get("month_report_time"), "10:00"),
    }


MODULE = ModuleSpec(
    id="plus",
    name="Erika Plus",
    routers=(router,),
    loops=(week_review_loop,),
    display_enabled=lambda cfg: _licensed(),
    widgets=(("plus_month", "Monatsbericht"), ("plus_forecast", "Prognose"), ("plus_power", "Stromcheck")),
    config_defaults={"character": "normal", "moderation": True, "week_review": True, "week_review_time": "18:30", "month_report": True, "month_report_time": "10:00", "forecast_morning": True, "habits": True, "holiday_light": True, "holiday_watch": True, "holiday_motion": False, "holiday_own": False, "holiday_lamps": None, "warranty_months": 24},
    normalize_config=normalize_config,
)
