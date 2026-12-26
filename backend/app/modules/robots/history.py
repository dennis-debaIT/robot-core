"""Was die Saugroboter wann gemacht haben, aus dem Reinigungsprotokoll.

Ein Raum zählt nur, wenn dort wirklich geputzt wurde. Steht die Station im
Flur, fährt der Roboter bei jeder Reinigung ein paar Minuten hindurch — im
Wochenrückblick war deshalb immer der Flur vorn.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

MIN_RUN_MIN = 3                # kürzer = gleich wieder abgebrochen
MIN_PLANNED_S = 60             # geplanter Raum: war er überhaupt dort?
MIN_UNPLANNED_S = 5 * 60       # Plan unbekannt: so lange dauert keine Durchfahrt


def rooms_done(run: dict[str, Any]) -> list[str]:
    seen = run.get("rooms") or {}
    planned = run.get("planned") or []
    if planned:
        return [r for r in planned if seen.get(r, 0) >= MIN_PLANNED_S]
    return [r for r, secs in seen.items() if secs >= MIN_UNPLANNED_S]


def load(robot: dict[str, Any], days: int = 365) -> list[dict[str, Any]]:
    """Alle echten Reinigungen, älteste zuerst."""
    from .eta import load_runs
    out = []
    for run in load_runs(robot["entity_id"], days=days):
        minutes = ((run["end"] - run["start"]).total_seconds() - float(run.get("pause_s") or 0)) / 60
        rooms = rooms_done(run)
        if minutes < MIN_RUN_MIN or not rooms:
            continue
        mode = run.get("mode") or ""
        out.append({"robot": str(robot.get("name") or robot["entity_id"]), "start": run["start"], "end": run["end"],
                    "minutes": minutes, "rooms": rooms, "wet": "mop" in mode, "dry": mode != "mopping",
                    "area": (run.get("detail") or {}).get("area")})
    return out


def between(runs: list[dict[str, Any]], start: datetime, end: datetime) -> list[dict[str, Any]]:
    return [r for r in runs if start <= r["start"] < end]


def last_by_room(runs: list[dict[str, Any]], wet: bool = False) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for run in sorted(runs, key=lambda r: r["start"]):
        if wet and not run["wet"]:
            continue
        for room in run["rooms"]:
            out[room] = run
    return out


def catch_up(entity_id: str) -> int:
    """Eben beendete Reinigung gleich eintragen (gelernt wird sonst nur alle 6 Stunden)."""
    from datetime import timezone
    from . import eta as E
    now = datetime.now(timezone.utc)
    svc = E.EtaService()
    slug = (svc.profile(entity_id) or {}).get("slug")
    if not slug:
        return 0
    return E.store_runs(entity_id, svc.finished_jobs(entity_id, slug, now - timedelta(hours=E.LIVE_HOURS), now, E.LIVE_HOURS))
