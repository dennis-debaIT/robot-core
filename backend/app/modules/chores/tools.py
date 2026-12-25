"""Werkzeug: Hausaufgabe als erledigt eintragen."""
from __future__ import annotations

from typing import Any

from app.brain.tools import Tool, ToolContext


def _done(args: dict[str, Any], ctx: ToolContext) -> str:
    from datetime import datetime, timedelta, timezone

    from app.database.db import get_connection
    from .service import ChoreService

    from app.brain.tool_select import _NOT_DONE
    if ctx.user_message and (ctx.user_message.rstrip().endswith("?") or _NOT_DONE.search(ctx.user_message)):
        # „Kannst du mir bei den Hausaufgaben helfen?“ hat Punkte eingetragen
        return "FEHLER: Niemand hat gesagt, dass eine Aufgabe erledigt ist. Nichts eingetragen. Antworte einfach auf den Satz."
    svc = ChoreService()
    tasks = svc.list_tasks()
    wanted = " ".join(str(args.get("aufgabe") or "").split()).lower()
    if not wanted:
        return "FEHLER: Welche Aufgabe?"
    exact = [t for t in tasks if str(t.get("name") or "").lower() == wanted]
    hits = exact or [t for t in tasks if wanted in str(t.get("name") or "").lower()
                     or str(t.get("name") or "").lower() in wanted]
    if len(hits) != 1:
        names = ", ".join(str(t.get("name")) for t in (hits or tasks))
        return f"FEHLER: Aufgabe nicht eindeutig. {'Passend' if hits else 'Vorhanden'}: {names}"
    task = hits[0]
    who = " ".join(str(args.get("person") or "").split()) or (ctx.person_name or "")
    with get_connection() as conn:
        rows = conn.execute("SELECT id, name FROM persons").fetchall()
    persons = {str(r["name"]).strip().lower(): (r["id"], str(r["name"]).strip()) for r in rows if r["name"]}
    if who.lower() not in persons:
        return ("FEHLER: Für wen? Frag nach der Person. Bekannt: "
                + ", ".join(v[1] for v in persons.values()))
    pid, name = persons[who.lower()]
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with get_connection() as conn:
        dup = conn.execute("SELECT 1 FROM chore_completions WHERE task_id=? AND person_id=? AND completed_at>=?",
                           (task["id"], pid, since)).fetchone()
    if dup:
        return f"OK: „{task['name']}“ war für {name} schon eingetragen."
    svc.log_completion(task["id"], pid)
    pts = int(task.get("points") or 1)
    return f"OK: „{task['name']}“ für {name} eingetragen ({pts} {'Punkt' if pts == 1 else 'Punkte'})."


def tools(config: dict[str, Any]) -> list[Tool]:
    from app.services import premium
    if not (config.get("chores") or {}).get("enabled", False) or not premium.has("chores"):
        return []
    return [Tool(
        name="hausaufgabe_erledigt", label="Hausaufgaben abhaken",
        description=("Trägt eine erledigte Hausaufgabe ein (Punkte). Nur wenn jemand sagt, dass er sie "
                     "erledigt HAT — nicht bei Fragen, Plänen oder Verneinungen."),
        parameters={"properties": {
            "aufgabe": {"type": "string", "description": "Name der Aufgabe, wie in der Liste"},
            "person": {"type": "string", "description": "Wer sie erledigt hat; leer = sprechende Person"},
        }},
        required=("aufgabe",), run=_done,
    )]
