"""Werkzeuge für das Sprachmodell: Erika handelt im Gespräch selbst.

Bisher erkannten nur feste Satzmuster (Skills) Befehle — „Schreib Milch auf
die Liste“ ging, „Wir brauchen noch Milch“ nicht. Das Sprachmodell bekommt
jetzt Werkzeuge (OpenAI-„tools“), die es selbst aufruft, egal wie etwas
formuliert ist. Die Skills bleiben der schnelle Weg davor.

* Kern-Werkzeuge stehen hier (Erinnerung, Timer, Notiz, Einkaufsliste).
* Module bringen eigene mit: ``ModuleSpec.tools`` (``config -> [Tool]``),
  z. B. Termin eintragen, Licht schalten, Hausaufgabe abhaken.
* Jedes Werkzeug liefert einen kurzen Ergebnistext für das Sprachmodell; ein
  Fehler wird als „FEHLER: …“ zurückgegeben (nie als Ausnahme), damit Erika
  ehrlich sagen kann, dass etwas nicht geklappt hat.
* Lese-Werkzeug „nachschlagen“: holt Details aus dem Lagebild (Wetter-
  vorhersage, Termine, Fahrzeug mit Standort …). Sein Ergebnis beginnt mit
  „DATEN:“ — danach formuliert das Sprachmodell die Antwort selbst.
* Jede Ausführung landet im Protokoll.
* Im Admin (Erweiterungen → Lagebild & Aktionen) lassen sich alle oder
  einzelne Werkzeuge abschalten: ``config["situation"]["actions_enabled"]``,
  ``config["situation"]["actions"] = {name: bool}``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

# Sprechbare Dauer: gemeinsam mit den lokalen Sprach-Skills (app/services/time_parse_de.py)
from app.services.time_parse_de import format_duration_de  # noqa: F401

MAX_ROUNDS = 2      # höchstens zwei Werkzeug-Runden pro Nachricht


@dataclass
class ToolContext:
    person_name: str | None = None
    core: Any = None
    user_message: str = ""          # letzte Nutzeräußerung (z. B. für Verneinungs-Schutz)


def last_user_text(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages or []):
        if m.get("role") == "user":
            c = m.get("content")
            text = c if isinstance(c, str) else " ".join(
                str(p.get("text") or "") for p in (c or []) if isinstance(p, dict))
            # Mit Rechercheblock davor: nur die eigentliche Frage (prompt_builder)
            return text.rsplit("Meine Frage:", 1)[-1].strip()
    return ""


@dataclass(frozen=True)
class Tool:
    name: str
    label: str                       # für den Admin
    description: str                 # für das Sprachmodell
    parameters: dict[str, Any]       # JSON-Schema
    run: Callable[[dict[str, Any], ToolContext], str]
    required: tuple[str, ...] = field(default=())

    def schema(self) -> dict[str, Any]:
        params = dict(self.parameters)
        params.setdefault("type", "object")
        if self.required:
            params["required"] = list(self.required)
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": params}}


class ToolCalls(list):
    """Vom Sprachmodell angeforderte Werkzeugaufrufe (im Stream ein eigenes
    „Fragment“ statt Text). Einträge im OpenAI-Format:
    ``{"id", "type": "function", "function": {"name", "arguments"}}``."""


# ------------------------------------------------------------ Hilfen

def local_tz() -> Any:
    from app.services.situation_service import local_tz as _tz
    return _tz()


def parse_local_datetime(value: Any) -> datetime:
    """'2026-12-15T17:30' (lokal) → aware datetime. Wirft ValueError."""
    s = str(value or "").strip().replace(" ", "T")
    if not s:
        raise ValueError("Zeitpunkt fehlt")
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz())
    return dt


def _person_id(core: Any, person_name: str | None) -> int | None:
    if not person_name or core is None:
        return None
    try:
        p = core.profile.get_person(person_name)
        return int(p["id"]) if p else None
    except Exception:  # noqa: BLE001
        return None


def _when(dt: datetime) -> str:
    from app.services.situation_service import relative_day
    local = dt.astimezone(local_tz())
    return f"{relative_day(local.date())} um {local:%H:%M} Uhr"


# ------------------------------------------------------- Kern-Werkzeuge

_EVERY = re.compile(r"\b(?:jede[nrs]?|täglich|wöchentlich|monatlich|immer|montags|dienstags|mittwochs|donnerstags|freitags|samstags|sonntags)\b", re.IGNORECASE)


def _says_when(text: str) -> bool:
    from app.services import time_parse_de as tp
    when = tp.parse_when(text)
    return bool(when.unsupported or when.at is not None or when.daypart or tp.parse_duration_seconds(text)
                or re.search(r"\b(?:gleich|nachher|später|bald|mittags?|abends?|früh|morgens)\b|\d", text, re.IGNORECASE))


def _reminder(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.database.db import get_connection
    text = " ".join(str(args.get("text") or "").split())[:200]
    if not text:
        return "FEHLER: Text der Erinnerung fehlt."
    if re.search(r"erinner", ctx.user_message or "", re.IGNORECASE) and not _says_when(ctx.user_message):
        return "FEHLER: Die Person hat keine Uhrzeit genannt. Frag, wann du erinnern sollst."      # sonst erfindet das Modell eine
    at = parse_local_datetime(args.get("zeitpunkt"))
    now = datetime.now(timezone.utc)
    from app.services import date_de
    said = ctx.user_message or ""
    if date_de.find(said, now.astimezone(local_tz()).date()) and not re.search(r"\buhr\b|\bum\s|\d:\d\d|abend|morgens|mittag|\bfrüh\b|nacht|\bin\s+\d+\s+(?:minuten|stunden)", said, re.IGNORECASE):
        at = at.astimezone(local_tz()).replace(hour=9, minute=0, second=0, microsecond=0)       # nur ein Datum genannt: Gemma nahm die Uhrzeit von jetzt
    if at < now - timedelta(minutes=1):
        return f"FEHLER: Der Zeitpunkt {at.astimezone(local_tz()):%d.%m. %H:%M} liegt in der Vergangenheit."
    if at > now + timedelta(days=366):
        return "FEHLER: Der Zeitpunkt liegt mehr als ein Jahr in der Zukunft."
    for_whom = " ".join(str(args.get("fuer") or "").split()) or ctx.person_name
    from app.services import repeating
    rule, local = None, at.astimezone(local_tz())
    if hit := repeating.parse(ctx.user_message or ""):
        rule, at = repeating.first(hit[0], local.hour, local.minute, now.astimezone(local_tz()))
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO reminders(text, fire_at, person_name, repeat_rule, notified, dismissed, created_at) VALUES (?,?,?,?,0,0,?)",
            (text, at.astimezone(timezone.utc).isoformat(), for_whom, rule, now.isoformat()),
        )
    who = f" für {for_whom}" if for_whom else ""
    if rule:
        return f"OK: Erinnerung „{text}“{who} {repeating.spoken(rule)} um {local:%H:%M} Uhr angelegt."
    once = " Wiederholen konnte ich hier nicht, das ist nur die nächste." \
        if _EVERY.search(ctx.user_message or "") else ""
    return f"OK: Erinnerung „{text}“{who} {_when(at)} angelegt.{once}"


def _timer(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.api.routers.timer import set_timer
    try:
        seconds = int(round(float(args.get("minuten") or 0) * 60))
    except (TypeError, ValueError):
        return "FEHLER: Dauer nicht verstanden."
    label = " ".join(str(args.get("bezeichnung") or "").split())[:40]
    result = set_timer({"duration_seconds": seconds, "label": label})
    if not result.get("ok"):
        return f"FEHLER: {result.get('error') or 'Timer nicht gesetzt'} (1 Sekunde bis 24 Stunden)."
    dauer = format_duration_de(seconds)
    return f"OK: Timer „{label or 'Timer ' + str(result.get('id'))}“ über {dauer} läuft."


def _note(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.services.note_service import NoteService
    title = " ".join(str(args.get("titel") or "").split())[:60]
    content = str(args.get("inhalt") or "").strip()[:2000]
    if not content:
        return "FEHLER: Inhalt der Notiz fehlt."
    NoteService().create(title=title or content[:40], content=content,
                         person_id=_person_id(ctx.core, ctx.person_name))
    return f"OK: Notiz „{title or content[:40]}“ gespeichert."


def _shopping(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.services.sync_service import create_item, list_items
    raw = args.get("artikel")
    items = raw if isinstance(raw, list) else [raw]
    items = [" ".join(str(i or "").split())[:80] for i in items]
    items = [i[:1].upper() + i[1:] for i in items if i][:15]
    if not items:
        return "FEHLER: Keine Artikel genannt."
    present = {str(i.get("text") or "").strip().lower() for i in (list_items() or [])}
    added, skipped = [], []
    for item in items:
        if item.lower() in present:
            skipped.append(item)
            continue
        create_item(item)
        present.add(item.lower())
        added.append(item)
    if ctx.core is not None and hasattr(ctx.core, "_set_shopping_display_intent"):
        ctx.core._set_shopping_display_intent()
    parts = []
    if added:
        parts.append("auf die Einkaufsliste gesetzt: " + ", ".join(added))
    if skipped:
        parts.append("stand schon drauf: " + ", ".join(skipped))
    return "OK: " + "; ".join(parts) + "."


CORE_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="erinnerung_setzen", label="Erinnerungen anlegen",
        description=("Legt eine Erinnerung an; Erika meldet sich zum Zeitpunkt. Für 'erinnere mich', "
                     "'denk dran', 'vergiss nicht' oder wenn die Person ein Angebot zur Erinnerung annimmt."),
        parameters={"properties": {
            "text": {"type": "string", "description": "Woran erinnert werden soll, kurz, z. B. 'Kuchen aus dem Ofen holen'"},
            "zeitpunkt": {"type": "string", "description": "Lokale Zeit im ISO-Format, z. B. 2026-12-15T17:30 (aus 'Aktuelle Lage' berechnen)"},
            "fuer": {"type": "string", "description": "Name der Person, falls nicht die sprechende Person"},
        }},
        required=("text", "zeitpunkt"), run=_reminder,
    ),
    Tool(
        name="timer_setzen", label="Timer stellen",
        description="Stellt einen Küchen-/Kurzzeit-Timer auf dem Display.",
        parameters={"properties": {
            "minuten": {"type": "number", "description": "Dauer in Minuten (auch 0.5 für 30 Sekunden)"},
            "bezeichnung": {"type": "string", "description": "Kurzer Name, z. B. 'Nudeln'"},
        }},
        required=("minuten",), run=_timer,
    ),
    Tool(
        name="notiz_speichern", label="Notizen speichern",
        description="Speichert eine Notiz (z. B. WLAN-Passwort für Gäste, Schuhgröße, Rezeptidee) für die sprechende Person.",
        parameters={"properties": {
            "titel": {"type": "string", "description": "Kurzer Titel"},
            "inhalt": {"type": "string", "description": "Inhalt der Notiz"},
        }},
        required=("inhalt",), run=_note,
    ),
    Tool(
        name="einkaufsliste_hinzufuegen", label="Einkaufsliste ergänzen",
        description=("Setzt Artikel auf die gemeinsame Einkaufsliste — auch bei 'wir brauchen noch …', "
                     "'… ist alle', '… ist leer'."),
        parameters={"properties": {
            "artikel": {"type": "array", "items": {"type": "string"}, "description": "Artikel, je ein Eintrag, z. B. ['Milch', 'Eier']"},
        }},
        required=("artikel",), run=_shopping,
    ),
)


LOOKUP = "nachschlagen"


def _lookup(args: dict[str, Any], ctx: ToolContext) -> str:
    from app.services.situation_service import lookup
    areas = args.get("bereiche")
    if isinstance(areas, str):
        areas = [areas]
    lines = lookup(areas if isinstance(areas, list) else None)
    if not lines:
        return "DATEN: Dazu liegen gerade keine Daten vor."
    return "DATEN:\n" + "\n".join(lines)


def lookup_tool() -> Tool | None:
    """„nachschlagen“ mit den gerade eingeschalteten Bereichen (sonst None)."""
    from app.services.situation_service import lookup_areas
    areas = lookup_areas()
    if not areas:
        return None
    return Tool(
        name=LOOKUP, label="Hausdaten nachschlagen",
        description=("Holt Hausdaten, die nicht unter 'Aktuelle Lage' stehen (Wettervorhersage, Termine, "
                     "Fahrzeug-Standort mit Adresse …). Bei jeder Frage dazu nutzen statt 'weiß ich nicht'."),
        parameters={"properties": {
            "bereiche": {"type": "array", "items": {"type": "string", "enum": [sid for sid, _ in areas]},
                         "description": "Welche Bereiche"},
        }},
        required=("bereiche",), run=_lookup,
    )


# ---------------------------------------------------------- Registry

def _settings(config: dict[str, Any]) -> dict[str, Any]:
    section = config.get("situation")
    return section if isinstance(section, dict) else {}


def all_tools(config: dict[str, Any] | None = None) -> list[Tool]:
    """Alle Werkzeuge (Kern + Module), unabhängig von den Schaltern."""
    from app.modules import all_modules
    if config is None:
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
    tools: list[Tool] = []
    try:
        lt = lookup_tool()
        if lt is not None:
            tools.append(lt)
    except Exception as exc:  # noqa: BLE001
        _audit("warn", f"Werkzeug nachschlagen nicht ladbar: {type(exc).__name__}: {exc}")
    tools += list(CORE_TOOLS)
    try:
        from app.brain.history_tools import SENSOR_HISTORY_TOOL
        tools.append(SENSOR_HISTORY_TOOL)
    except Exception as exc:  # noqa: BLE001
        _audit("warn", f"Werkzeug Verlauf nicht ladbar: {type(exc).__name__}: {exc}")
    try:
        from app.brain import command_tool
        tools.append(command_tool.tool())
    except Exception as exc:  # noqa: BLE001
        _audit("warn", f"Werkzeug Befehle nicht ladbar: {type(exc).__name__}: {exc}")
    for m in all_modules():
        provider = getattr(m, "tools", None)
        if provider is None:
            continue
        try:
            tools.extend(t for t in (provider(config) or []) if isinstance(t, Tool))
        except Exception as exc:  # noqa: BLE001
            _audit("warn", f"Werkzeuge von Modul '{m.id}' nicht ladbar: {type(exc).__name__}: {exc}")
    return tools


def active_tools(config: dict[str, Any] | None = None) -> list[Tool]:
    """Werkzeuge, die das Sprachmodell gerade bekommt (Schalter im Admin)."""
    if config is None:
        from app.services.integration_config_service import IntegrationConfigService
        config = IntegrationConfigService().get_config()
    settings = _settings(config)
    if not settings.get("actions_enabled", True):
        return []
    chosen = settings.get("actions") or {}
    return [t for t in all_tools(config) if chosen.get(t.name, True)]


def schemas(tools: list[Tool]) -> list[dict[str, Any]]:
    return [t.schema() for t in tools]


def _audit(level: str, message: str) -> None:
    try:
        from app.audit.service import AuditService
        audit = AuditService()
        (audit.log_info if level == "info" else audit.log_warn)(source="assistant.action", message=message)
    except Exception:  # noqa: BLE001
        pass


def execute(call: dict[str, Any], ctx: ToolContext, tools: list[Tool] | None = None) -> str:
    """Führt einen Werkzeugaufruf aus und liefert den Ergebnistext."""
    fn = (call or {}).get("function") or {}
    name = str(fn.get("name") or "")
    available = {t.name: t for t in (tools if tools is not None else active_tools())}
    tool = available.get(name)
    if tool is None:
        return f"FEHLER: Werkzeug '{name}' gibt es nicht oder es ist abgeschaltet."
    raw = fn.get("arguments")
    try:
        args = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        if not isinstance(args, dict):
            raise ValueError("keine Parameter-Liste")
    except (ValueError, TypeError) as exc:
        return f"FEHLER: Parameter nicht lesbar ({exc})."
    try:
        result = str(tool.run(args, ctx) or "OK")
    except Exception as exc:  # noqa: BLE001 — ein Werkzeug darf das Gespräch nicht kippen
        result = f"FEHLER: {type(exc).__name__}: {exc}"
    who = f" ({ctx.person_name})" if ctx.person_name else ""
    _audit("warn" if result.startswith("FEHLER") else "info",
           f"Aktion {name}{who}: {json.dumps(args, ensure_ascii=False)[:300]} → {result[:300]}")
    return result


def run_calls(calls: list[dict[str, Any]], ctx: ToolContext, tools: list[Tool] | None = None
              ) -> list[tuple[dict[str, Any], str]]:
    return [(c, execute(c, ctx, tools)) for c in calls[:6]]


def followup_messages(messages: list[dict[str, Any]], content: str | None,
                      results: list[tuple[dict[str, Any], str]]) -> list[dict[str, Any]]:
    """Gesprächsverlauf + Werkzeugaufrufe + Ergebnisse für die nächste Runde."""
    calls = []
    for i, (call, _) in enumerate(results):
        fn = call.get("function") or {}
        args = fn.get("arguments")
        calls.append({
            "id": str(call.get("id") or f"call_{i}"),
            "type": "function",
            "function": {"name": fn.get("name"),
                         "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)},
        })
    out = list(messages)
    out.append({"role": "assistant", "content": content or "", "tool_calls": calls})
    for c, (_, result) in zip(calls, results):
        out.append({"role": "tool", "tool_call_id": c["id"], "content": result})
    return out


def only_lookups(results: list[tuple[dict[str, Any], str]]) -> bool:
    """Nur gelesen (nachschlagen, Verlauf, Strombilanz) → Antwort ohne weitere Werkzeuge."""
    return bool(results) and all(((c.get("function") or {}).get("name") == LOOKUP) or str(r).startswith("DATEN:")
                                 for c, r in results)


# Still nebenbei gemerkt („morgen habe ich ein Vorstellungsgespräch“): Die Person will darauf eine
# Antwort hören, keine Bestätigung → zweite Runde statt fertigem Satz.
_SILENT = frozenset({"faden_merken", "faden_aendern"})


def all_ok(results: list[tuple[dict[str, Any], str]]) -> bool:
    return bool(results) and all(r.startswith("OK") for _, r in results) and not only_silent(results)


def only_silent(results: list[tuple[dict[str, Any], str]]) -> bool:
    return bool(results) and all((c.get("function") or {}).get("name") in _SILENT for c, _ in results)


def confirm_reply(model_text: str | None, results: list[tuple[dict[str, Any], str]]) -> str:
    """Bestätigung nach erfolgreichen Aktionen, ohne zweite Modell-Anfrage.
    Hat das Modell schon etwas dazu gesagt („Mach ich!“), bleibt das vorn."""
    confirmations = []
    for _, r in results:
        text = r[3:].strip() if r.startswith("OK:") else r.removeprefix("OK").strip()
        text = text.split(" Erwähne das", 1)[0]      # Hinweis nur fürs Modell
        if text:
            confirmations.append(text[:1].upper() + text[1:])
    said = " ".join(str(model_text or "").split())
    body = " ".join(confirmations) or "Erledigt."
    return f"{said} {body}".strip() if said else body


def summary_reply(results: list[tuple[dict[str, Any], str]]) -> str:
    """Notfall-Antwort, falls das Sprachmodell nach den Werkzeugen schweigt."""
    texts = []
    for _, r in results:
        if r.startswith("DATEN:"):
            texts.append(" ".join(r[6:].split())[:400])
            continue
        ok = r[3:].strip().split(" Erwähne das", 1)[0] if r.startswith("OK:") else ""
        texts.append(ok[:1].upper() + ok[1:] if ok else
                     "Das hat leider nicht geklappt: " + r.removeprefix("FEHLER:").strip())
    return " ".join(texts) or "Erledigt."
