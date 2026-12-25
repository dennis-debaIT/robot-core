"""Lagebild für das Sprachmodell.

Das Sprachmodell bekam bisher im Gespräch nur Akkustand und Display-Status —
weder Datum noch Uhrzeit, Wetter oder Termine. Dieser Dienst liefert:

* **Kurzlage** (``build_situation(brief=True)``) für jeden Gesprächs-Prompt:
  Datum/Uhrzeit und nur, was gerade auffällt oder drängt (Termin in den
  nächsten Stunden, Müll morgen, Aufgabe fällig, Auto-Akku knapp …) —
  ``ModuleSpec.highlight``. Klein, damit jede Anfrage wenig Tokens kostet.
* **Details** (``lookup(bereiche)``) holt das Sprachmodell bei Bedarf über das
  Werkzeug „nachschlagen“ — ``ModuleSpec.context`` (Wettervorhersage, alle
  Termine der Woche, Fahrzeug mit Standort-Adresse …).
* Ist „nachschlagen“ abgeschaltet, bekommt der Prompt wie früher die vollen
  Zeilen (``build_situation()``).

Regeln:

* schnell — die Modulzeilen werden parallel gesammelt, mit Zeitbudget
  (``MODULE_BUDGET_S``); wer zu lange braucht, fehlt diesmal einfach
* die Modulzeilen werden ``CACHE_TTL_S`` lang zwischengespeichert, Datum und
  Uhrzeit sind immer frisch; eine Quelle, die das Budget reißt, liefert ihr
  Ergebnis nach — es wird beim nächsten Mal genutzt (bis ``LATE_MAX_AGE_S``)
* ``config["situation"]`` (Modul „Lagebild“) schaltet das Ganze bzw. einzelne
  Quellen ab — das Sprachmodell kann in der Cloud laufen
* ein Fehler in einem Modul kostet nur dessen Zeile (wird protokolliert)
* jede Zeile wird gekürzt (``MAX_LINE``), damit der Prompt klein bleibt
"""
from __future__ import annotations

import os
import re
import threading
from contextvars import ContextVar
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

MODULE_BUDGET_S = 1.5
LOOKUP_BUDGET_S = 8.0     # beim Nachschlagen darf es länger dauern (z. B. Adresse)
CACHE_TTL_S = 60.0
MAX_LINE = 600
LATE_MAX_AGE_S = 15 * 60

WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember")

# Eigener, dauerhafter Pool: ein hängendes Modul blockiert so weder den
# Aufrufer (kein ``with``, das auf alle Threads wartet) noch spätere Aufrufe.
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="situation")
_lock = threading.Lock()
_cache: dict[str, dict[str, Any]] = {}
# Letzte Zeile je Quelle (monotonic-Zeit, Zeile) — auch von verspäteten Abrufen
_last: dict[str, tuple[float, str | None]] = {}
_lookup: ContextVar[bool] = ContextVar("situation_lookup", default=False)


def is_lookup() -> bool:
    """True, während gezielt nachgeschlagen wird — ein Modul darf dann
    Aufwändigeres liefern (z. B. Fahrzeug-Adresse per Geocoding)."""
    return _lookup.get()


def local_tz() -> Any:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
    except Exception:  # noqa: BLE001
        return timezone.utc


def now_local() -> datetime:
    return datetime.now(local_tz())


def date_line(now: datetime | None = None) -> str:
    now = now or now_local()
    return (f"Jetzt: {WEEKDAYS[now.weekday()]}, {now.day}. {MONTHS[now.month - 1]} "
            f"{now.year}, {now:%H:%M} Uhr.")


def relative_day(day: Any, today: Any | None = None) -> str:
    """'heute', 'morgen', 'übermorgen' oder 'Freitag, 19.12.'."""
    today = today or now_local().date()
    delta = (day - today).days
    if delta == 0:
        return "heute"
    if delta == 1:
        return "morgen"
    if delta == 2:
        return "übermorgen"
    if delta == -1:
        return "gestern"
    return f"{WEEKDAYS[day.weekday()]}, {day.day:02d}.{day.month:02d}."


def short(text: Any, limit: int = 80) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _clip(line: Any) -> str | None:
    if not isinstance(line, str):
        return None
    s = " ".join(line.split())
    if not s:
        return None
    return s if len(s) <= MAX_LINE else s[: MAX_LINE - 1].rstrip() + "…"


def _audit_warn(source: str, message: str) -> None:
    try:
        from app.audit.service import AuditService
        AuditService().log_warn(source=source, message=message)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- Kern-Zeilen

def _timer_line() -> str | None:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        timers = read_state(conn, "active_timers")  # wie api/routers/timer.py
    if isinstance(timers, dict) and "started_at" in timers:
        timers = [timers]
    if not isinstance(timers, list) or not timers:
        return None
    now = time.time()
    parts = []
    for t in timers:
        try:
            remaining = float(t["duration_seconds"]) - (now - float(t["started_at"]))
        except (KeyError, TypeError, ValueError):
            continue
        label = short(t.get("label") or "Timer", 40)
        if remaining <= 0:
            parts.append(f"{label} abgelaufen")
        else:
            m, s = divmod(int(remaining), 60)
            parts.append(f"{label} noch {m} Min {s:02d} s" if m < 60
                         else f"{label} noch {m // 60} Std {m % 60} Min")
    return "Timer: " + "; ".join(parts) + "." if parts else None


def _reminder_line(hours: int = 36) -> str | None:
    from app.database.db import get_connection
    tz = local_tz()
    now = datetime.now(timezone.utc)
    until = (now + timedelta(hours=hours)).isoformat()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT text, fire_at, person_name, notified FROM reminders "
            "WHERE dismissed=0 AND fire_at <= ? ORDER BY fire_at ASC LIMIT 6",
            (until,),
        ).fetchall()
    if not rows:
        return None
    today = datetime.now(tz).date()
    parts = []
    for r in rows:
        try:
            at = datetime.fromisoformat(str(r["fire_at"]))
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            at = at.astimezone(tz)
        except (TypeError, ValueError):
            continue
        who = f" (für {r['person_name']})" if r["person_name"] else ""
        when = "fällig" if r["notified"] else f"{relative_day(at.date(), today)} {at:%H:%M}"
        parts.append(f"{short(r['text'], 60)}{who} – {when}")
    return "Erinnerungen: " + "; ".join(parts) + "." if parts else None


_CORE: tuple[tuple[str, Callable[[], str | None]], ...] = (
    ("timer", _timer_line),
    ("reminders", _reminder_line),
)
# Kurzlage: Erinnerungen nur der nächsten 12 Stunden
_CORE_BRIEF: tuple[tuple[str, Callable[[], str | None]], ...] = (
    ("timer", _timer_line),
    ("reminders", lambda: _reminder_line(12)),
)
_CORE_NAMES = {"timer": "Laufende Timer", "reminders": "Erinnerungen"}


def _settings(config: dict[str, Any] | None = None) -> dict[str, Any]:
    if config is None:
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
    section = config.get("situation")
    return section if isinstance(section, dict) else {}


def is_enabled(config: dict[str, Any] | None = None) -> bool:
    return bool(_settings(config).get("enabled", True))


def list_sources() -> list[dict[str, Any]]:
    """Alle Quellen (Kern und Module) mit Namen und Schalterstand."""
    from app.modules import all_modules
    chosen = _settings().get("sources") or {}
    items = [(sid, _CORE_NAMES.get(sid, sid)) for sid, _ in _CORE]
    items += [(m.id, m.name) for m in all_modules() if m.context is not None]
    return [{"id": sid, "name": name, "enabled": bool(chosen.get(sid, True))} for sid, name in items]


# -------------------------------------------------------------- Sammeln

def _sources(brief: bool = False) -> list[tuple[str, Callable[[], str | None]]]:
    """Alle eingeschalteten Quellen: Kern-Zeilen und Module.
    ``brief``: ``ModuleSpec.highlight`` (nur Auffälliges), sonst ``context``."""
    from app.modules import all_modules
    from app.services.integration_config_service import IntegrationConfigService

    config = IntegrationConfigService().get_config()
    if not is_enabled(config):
        return []
    from app.services import premium
    chosen = _settings(config).get("sources") or {}
    sources: list[tuple[str, Callable[[], str | None]]] = list(_CORE_BRIEF if brief else _CORE)
    for m in all_modules():
        fn = m.highlight if brief else m.context
        if fn is not None and (m.id not in premium.SITUATION or premium.has(premium.SITUATION[m.id])):
            sources.append((m.id, (lambda fn=fn: fn(config))))
    return [(sid, fn) for sid, fn in sources if chosen.get(sid, True)]


def _run(name: str, fn: Callable[[], str | None]) -> str | None:
    try:
        return _clip(fn())
    except Exception as exc:  # noqa: BLE001 — ein Modul darf das Lagebild nicht kippen
        _audit_warn("situation", f"Lagebild-Zeile '{name}' fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None


def collect_lines(budget_s: float = MODULE_BUDGET_S, brief: bool = False) -> list[str]:
    """Zeilen aller Quellen, parallel, mit gemeinsamem Zeitbudget."""
    try:
        sources = _sources(brief)
    except Exception as exc:  # noqa: BLE001
        _audit_warn("situation", f"Lagebild-Quellen nicht ladbar: {type(exc).__name__}: {exc}")
        sources = list(_CORE_BRIEF if brief else _CORE)
    return _gather(sources, budget_s, ("brief:" if brief else "full:"))


def _gather(sources: list[tuple[str, Callable[[], str | None]]], budget_s: float, prefix: str,
            lookup: bool = False) -> list[str]:
    futures = []
    for name, fn in sources:
        fut = _pool.submit(_run_flagged, name, fn, lookup)
        # Auch ein verspätetes Ergebnis merken — es dient beim nächsten Mal
        key = prefix + name
        fut.add_done_callback(lambda f, key=key: _last.__setitem__(key, (time.monotonic(), f.result())))
        futures.append((name, fut))
    # Erst kurz warten; danach nur noch auf Quellen, von denen es keinen brauchbaren Stand gibt
    first = min(budget_s, MODULE_BUDGET_S)
    wait([f for _, f in futures], timeout=first)
    fresh = lambda name: _last.get(prefix + name, (0.0, None))[1] and time.monotonic() - _last[prefix + name][0] <= LATE_MAX_AGE_S  # noqa: E731
    missing = [f for name, f in futures if not f.done() and not fresh(name)]
    if missing and budget_s > first:
        wait(missing, timeout=budget_s - first)
    lines: list[str] = []
    late: list[str] = []
    for name, fut in futures:
        if fut.done():
            line = fut.result()
        else:
            at, line = _last.get(prefix + name, (0.0, None))
            if time.monotonic() - at > LATE_MAX_AGE_S:
                line = None
            late.append(name if line is None else f"{name} (vorheriger Stand genutzt)")
        if line:
            lines.append(line)
    if late:
        _audit_warn("situation", "Lagebild: zu langsam (über " + f"{budget_s:g} s): " + ", ".join(late))
    return lines


def _run_flagged(name: str, fn: Callable[[], str | None], lookup: bool) -> str | None:
    token = _lookup.set(lookup)
    try:
        return _run(name, fn)
    finally:
        _lookup.reset(token)


def build_situation(*, use_cache: bool = True, brief: bool = False) -> str | None:
    """Das Lagebild als ein Textblock (Datum immer frisch, Rest bis 60 s alt).
    ``brief``: nur Auffälliges (Kurzlage). ``None``, wenn im Admin ausgeschaltet."""
    key = ""
    try:
        settings = _settings()
        if not settings.get("enabled", True):
            return None
        # Schalter im Admin geändert → Cache sofort ungültig
        key = repr(sorted((settings.get("sources") or {}).items()))
    except Exception:  # noqa: BLE001 — Konfiguration nicht lesbar: Lagebild trotzdem
        pass
    mode = "brief" if brief else "full"
    now = time.monotonic()
    with _lock:
        entry = _cache.get(mode) or {}
        cached = use_cache and now - entry.get("at", 0.0) < CACHE_TTL_S and entry.get("key") == key
        lines = list(entry.get("lines") or []) if cached else None
    if lines is None:
        lines = collect_lines(brief=brief)
        with _lock:
            _cache[mode] = {"at": time.monotonic(), "lines": list(lines), "key": key}
    return "\n".join([date_line(), *lines])


def lookup_areas() -> list[tuple[str, str]]:
    """Bereiche, die „nachschlagen“ liefern kann: (id, Name), nur eingeschaltete."""
    if not is_enabled():
        return []
    return [(s["id"], s["name"]) for s in list_sources() if s["enabled"]]


def lookup(areas: list[str] | None = None, budget_s: float = LOOKUP_BUDGET_S) -> list[str]:
    """Volle Zeilen der gewünschten Bereiche (leer/None = alle eingeschalteten)."""
    try:
        sources = _sources()
    except Exception as exc:  # noqa: BLE001
        _audit_warn("situation", f"Lagebild-Quellen nicht ladbar: {type(exc).__name__}: {exc}")
        return []
    wanted = {str(a).strip().lower() for a in (areas or []) if str(a).strip()}
    if wanted:
        sources = [(sid, fn) for sid, fn in sources if sid.lower() in wanted]
    return _gather(sources, budget_s, "lookup:", lookup=True)


# Woran man erkennt, welche Details eine Frage braucht (Kleinschreibung,
# Wortanfang). Fahrzeugnamen aus der Konfiguration kommen dazu.
_TOPICS: dict[str, tuple[str, ...]] = {
    "weather": ("wetter", "regen", "regnet", "schirm", "temperatur", "grad", "wind", "sonne", "schnee",
                "frost", "kalt", "warm", "jacke", "gewitter", "sturm", "spazier", "wander", "draußen"),
    "calendar": ("termin", "kalender", "steht an", "stehen an", "vor mir", "geplant", "verabredung"),
    "waste": ("müll", "tonne", "abfall", "abfuhr", "biotonne", "restmüll", "gelber sack"),
    "chores": ("hausaufgabe", "aufgabe", "putzen", "aufräumen", "erledigen"),
    "vehicles": ("auto", "wagen", "fahrzeug", "akku vom", "reichweite", "laden", "geladen", "tank", "steht der",
                 "steht das", "wo ist der", "wo ist das", "geparkt"),
    "pv": ("pv", "solar", "photovoltaik", "einspeis", "strom", "hausakku", "mit der sonne", "von der sonne"),
    "robots": ("roboter", "sauger", "saugt", "saugen", "putzt", "krümel"),
    "timer": ("timer", "wecker", "wie lange noch"),
    "reminders": ("erinner",),
    "fuel_prices": ("sprit", "tank", "diesel", "benzin", "super", "e10", "e5", "kraftstoff", "zapf"),
    "liga": ("fußball", "fussball", "bundesliga", "liga", "spielt", "spiel ", "anpfiff", "tabelle", "verein",
             "gewonnen", "verloren", "unentschieden", "ergebnis", "tor ", "tore"),
    "lights": ("licht", "lampe", "leuchte", "beleuchtung"),
    "printer": ("drucker", "druck", "3d-druck", "3d druck"),
}
PREFETCH_BUDGET_S = 2.0


def _vehicle_names() -> list[str]:
    from app.services.integration_config_service import IntegrationConfigService
    items = ((IntegrationConfigService().get_config().get("vehicles") or {}).get("items")) or []
    return [str(v.get("label") or "").strip().lower() for v in items
            if isinstance(v, dict) and str(v.get("label") or "").strip()]


def topics_for(message: str) -> list[str]:
    """Bereiche, nach denen eine Nachricht offensichtlich fragt."""
    text = f" {' '.join(str(message or '').lower().split())} "
    found = [area for area, words in _TOPICS.items()
             if any(f" {w}" in text or text.startswith(w) for w in words)]
    if "weather" in found and re.search(r"\b(?:mir|uns|ihr|ihm)\s+ist\b|\bist\s+(?:mir|uns)\b", text):
        found.remove("weather")         # „mir ist kalt“
    if "chores" in found and re.search(r"hausaufgabe\w*\b.*\b(?:helf|hilf|erklär)|\b(?:helf|hilf|erklär)\w*\b.*hausaufgabe", text):
        found.remove("chores")          # Schule, nicht die Aufgaben im Haushalt
    try:
        if "vehicles" not in found and any(name and name in text for name in _vehicle_names()):
            found.append("vehicles")
    except Exception:  # noqa: BLE001
        pass
    try:
        if "liga" not in found and any(w and w in text for w in _team_words()):
            found.append("liga")
    except Exception:  # noqa: BLE001
        pass
    return found


def _team_words() -> list[str]:
    """Lieblingsverein als Stichwort: „SV Darmstadt 98" → „darmstadt", „lilien" nicht."""
    from app.services.integration_config_service import IntegrationConfigService
    name = str(((IntegrationConfigService().get_config().get("liga") or {}).get("favorite_team_name")) or "").lower()
    return [w for w in name.replace("-", " ").split() if len(w) >= 5 and not w.isdigit()]


def prefetch_for(message: str) -> list[str]:
    """Details, die die Frage offensichtlich braucht — gleich mitgeschickt,
    damit das Modell nicht erst nachschlagen muss (spart eine Anfrage) und
    sich nicht auf eine alte Antwort im Verlauf verlässt."""
    areas = topics_for(message)
    return lookup(areas, budget_s=PREFETCH_BUDGET_S) if areas else []


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _last.clear()
