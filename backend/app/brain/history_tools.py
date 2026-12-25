"""Lese-Werkzeuge für Vergangenes: Erika schaut selbst in Home Assistant nach.

Das Lagebild kennt nur den Stand von jetzt. Fragen wie „Wie viel Strom
gestern?“, „Wie warm war es letzte Nacht im Bad?“ oder „Wann hat Krümel
zuletzt gesaugt?“ beantwortet das Sprachmodell mit diesen Werkzeugen. Sie
lesen nur (HA-Verlauf), schalten nichts und liefern „DATEN: …“.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.brain.tools import Tool, ToolContext, local_tz, parse_local_datetime

MAX_DAYS = 7
MAX_MATCHES = 4
_DOMAINS = ("sensor", "binary_sensor", "climate", "vacuum", "lawn_mower", "water_heater")
_BAD = ("unavailable", "unknown", "", None)


def _fold(text: Any) -> str:
    t = str(text or "").lower().replace("ß", "ss")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _num(v: Any) -> float | None:
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def find_entities(states: list[dict], query: str) -> list[dict]:
    """Beste Treffer für einen Namen ("Bad Temperatur", "Krümel"), höchstens MAX_MATCHES."""
    words = [w for w in _fold(query).split() if len(w) >= 2]
    if not words:
        return []
    scored = []
    for s in states or []:
        eid = str(s.get("entity_id", ""))
        if eid.split(".", 1)[0] not in _DOMAINS:
            continue
        hay = f" {_fold((s.get('attributes') or {}).get('friendly_name'))} {_fold(eid.replace('_', ' '))} "
        hits = sum(1 for w in words if f" {w}" in hay)
        if hits:
            scored.append((hits, -len(hay), s))
    if not scored:
        return []
    best = max(h for h, _, _ in scored)
    if best < max(1, math.ceil(len(words) * 0.6)):
        return []
    top = sorted((x for x in scored if x[0] == best), key=lambda x: (-x[0], x[1]))
    return [s for _, _, s in top[:MAX_MATCHES]]


def _parse_range(von: Any, bis: Any, now: datetime) -> tuple[datetime, datetime]:
    def one(value: Any, end: bool) -> datetime | None:
        s = str(value or "").strip()
        if not s:
            return None
        dt = parse_local_datetime(s)
        if end and len(s) <= 10:          # nur Datum → bis Tagesende
            dt += timedelta(days=1)
        return dt.astimezone(timezone.utc)
    start = one(von, False) or now - timedelta(hours=24)
    end = min(one(bis, True) or now, now)
    if end <= start:
        raise ValueError("Zeitraum ist leer oder liegt in der Zukunft")
    if end - start > timedelta(days=MAX_DAYS):
        start = end - timedelta(days=MAX_DAYS)
    return start, end


def _t(raw: Any) -> str:
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(local_tz())
        return f"{dt:%d.%m. %H:%M}"
    except ValueError:
        return "?"


def describe_history(state: dict, rows: list[dict], start: datetime, end: datetime) -> str:
    a = state.get("attributes") or {}
    name = a.get("friendly_name") or state.get("entity_id")
    unit = a.get("unit_of_measurement") or ""
    head = f"{name} ({state.get('entity_id')}), {_t(start.isoformat())} bis {_t(end.isoformat())}:"
    nums = [(r.get("last_changed") or r.get("last_updated"), _num(r.get("state"))) for r in rows]
    nums = [(t, v) for t, v in nums if v is not None]
    if nums and len(nums) >= max(1, len(rows) // 2):
        lo = min(nums, key=lambda x: x[1])
        hi = max(nums, key=lambda x: x[1])
        avg = sum(v for _, v in nums) / len(nums)
        return (f"{head} niedrigster Wert {lo[1]:g} {unit} ({_t(lo[0])}), höchster {hi[1]:g} {unit} ({_t(hi[0])}), "
                f"Mittel {avg:.1f} {unit}, zuletzt {nums[-1][1]:g} {unit} ({_t(nums[-1][0])}).").replace("  ", " ")
    changes, last = [], object()
    for r in rows:
        st = r.get("state")
        if st != last:
            changes.append(f"{_t(r.get('last_changed') or r.get('last_updated'))} {st}")
            last = st
    if not changes:
        return f"{head} keine Werte im Zeitraum (aktuell: {state.get('state')})."
    shown = changes[-15:]
    more = f" ({len(changes) - 15} frühere Wechsel ausgelassen)" if len(changes) > 15 else ""
    return f"{head} Zustandswechsel{more}: " + "; ".join(shown) + f". Aktuell: {state.get('state')}."


def _sensor_history(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.search.providers.homeassistant import HomeAssistantProvider
    query = " ".join(str(args.get("name") or "").split())[:80]
    if not query:
        return "FEHLER: Name des Sensors oder Geräts fehlt."
    now = datetime.now(timezone.utc)
    try:
        start, end = _parse_range(args.get("von"), args.get("bis"), now)
    except ValueError as exc:
        return f"FEHLER: {exc}."
    ha = HomeAssistantProvider()
    states = ha._get("/states") or []
    matches = find_entities(states, query)
    if not matches:
        return f"DATEN: Kein Sensor oder Gerät passt zu „{query}“."
    from app.services import premium
    from app.services.integration_config_service import IntegrationConfigService
    cfg, lines = IntegrationConfigService().get_config() or {}, []
    for st in matches:
        if missing := premium.private_history(st["entity_id"], cfg, st):
            lines.append(f"Nicht freigeschaltet: {premium.refusal(missing)}")
            continue
        rows = ha.get_history(st["entity_id"], start, end, chunk_hours=24) or []
        lines.append(describe_history(st, rows, start, end))
    return "DATEN:\n" + "\n".join(lines)


def _day(value: Any, default: date) -> date:
    s = str(value or "").strip()
    if not s:
        return default
    return parse_local_datetime(s[:10]).date()


def _energy(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.modules.pv.today import energy_summary
    from app.services.integration_config_service import IntegrationConfigService
    today = datetime.now(timezone.utc).astimezone(local_tz()).date()
    try:
        first = _day(args.get("von"), today)
        last = _day(args.get("bis"), first)
    except ValueError as exc:
        return f"FEHLER: Datum nicht verstanden ({exc})."
    if last < first:
        first, last = last, first
    text = energy_summary(IntegrationConfigService().get_config(), first, last)
    return "DATEN:\n" + text


SENSOR_HISTORY_TOOL = Tool(
    name="verlauf_abfragen", label="Verlauf aus Home Assistant lesen",
    description=("Liest den Verlauf eines Sensors oder Geräts aus Home Assistant (nur lesen): Temperaturen, "
                 "Luftfeuchte, Leistung, Füllstände, Zustände von Saugrobotern, Türen, Fenstern … "
                 "Für Fragen nach der Vergangenheit ('letzte Nacht', 'gestern', 'wann zuletzt'). "
                 "Höchstens 7 Tage. Für Stromverbrauch/PV-Ertrag lieber 'strombilanz'."),
    parameters={"properties": {
        "name": {"type": "string", "description": "Raum und/oder Gerät, z. B. 'Bad Temperatur', 'Krümel Knecht', 'Haustür'"},
        "von": {"type": "string", "description": "Beginn, lokale Zeit ISO (2026-12-19T22:00) oder Datum; leer = vor 24 Stunden"},
        "bis": {"type": "string", "description": "Ende, lokale Zeit ISO oder Datum (ganzer Tag); leer = jetzt"},
    }},
    required=("name",), run=_sensor_history,
)

ENERGY_TOOL = Tool(
    name="strombilanz", label="Strombilanz nachschlagen",
    description=("Stromverbrauch des Hauses, PV-Ertrag, Netzbezug und Einspeisung in kWh je Tag (nur lesen) — "
                 "für 'wie viel Strom gestern/letzte Woche/am 3.12.'. Höchstens 31 Tage."),
    parameters={"properties": {
        "von": {"type": "string", "description": "Erster Tag, Datum ISO (2026-12-14)"},
        "bis": {"type": "string", "description": "Letzter Tag, Datum ISO; leer = gleicher Tag wie 'von'"},
    }},
    required=("von",), run=_energy,
)
