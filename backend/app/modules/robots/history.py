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


def _own_names(entity_id: str) -> dict[str, str]:
    """Name beim Roboter → Name in Erika, über die Raumnummer („Hauswirtschaftsraum“ → „HWR“)."""
    from app.services import equipment
    from .eta import room_ids
    rooms = (((equipment.config().get("robots") or {}).get("vacuum_configs") or {}).get(entity_id) or {}).get("rooms") or []
    mine = {str(x.get("id")): str(x["name"]) for x in rooms if x.get("name")}
    return {name: mine[k] for name, k in room_ids(entity_id).items() if k in mine}


def load(robot: dict[str, Any], days: int = 365) -> list[dict[str, Any]]:
    """Alle echten Reinigungen, älteste zuerst, mit den Raumnamen aus Erika."""
    from . import pace
    from .eta import EtaService, load_runs
    own = _own_names(robot["entity_id"])
    areas = ((EtaService().profile(robot["entity_id"]) or {}).get("pace") or {}).get("areas") or {}
    out = []
    for run in load_runs(robot["entity_id"], days=days):
        minutes = ((run["end"] - run["start"]).total_seconds() - float(run.get("pause_s") or 0)) / 60
        rooms = rooms_done(run)
        if minutes < MIN_RUN_MIN or not rooms:
            continue
        mode = run.get("mode") or ""
        detail = run.get("detail") or {}
        passes = run.get("cycles")
        if not passes and detail.get("area"):
            passes = 1 if detail.get("custom") else pace.cycles_from_area(detail["area"], pace.plan_area(areas, rooms))
        out.append({"robot": str(robot.get("name") or robot["entity_id"]), "start": run["start"], "end": run["end"],
                    "minutes": minutes, "rooms": [own.get(x, x) for x in rooms], "mode": mode, "passes": passes, "deep": detail.get("route") == "deep",
                    "wet": "mop" in mode, "dry": mode != "mopping",
                    "area": detail.get("area")})
    return out


def by_floor(runs: list[dict[str, Any]], floors: dict[str, str]) -> list[dict[str, Any]]:
    """Den Flur gibt es oben und unten: gleiche Namen auf verschiedenen Etagen auseinanderhalten.
    ``floors``: Robotername → „oben“."""
    seen: dict[str, set[str]] = {}
    for run in runs:
        for room in run["rooms"]:
            seen.setdefault(room, set()).add(floors.get(run["robot"], ""))
    twice = {room for room, where in seen.items() if len(where - {""}) > 1}
    return [{**run, "rooms": [f"{x} {floors[run['robot']]}" if x in twice and floors.get(run["robot"]) else x for x in run["rooms"]]} for run in runs]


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


MODES = {"sweeping": "saugen", "mopping": "wischen", "sweeping_and_mopping": "saugen und wischen",
         "mopping_after_sweeping": "erst saugen, dann wischen", "sweeping_then_mopping": "erst saugen, dann wischen"}


def usual(runs: list[dict[str, Any]], rooms: list[str], dry: bool = False, wet: bool = False) -> list[tuple[str, float, int]]:
    """(Art, übliche Minuten, Anzahl) je Reinigungsart für genau diese Räume, häufigste zuerst."""
    from statistics import median
    groups: dict[str, list[float]] = {}
    # Ohne Fläche ist unklar, ob einfach oder doppelt geputzt wurde: nur nehmen, wenn es nichts anderes gibt
    same = [r for r in runs if set(r["rooms"]) == set(rooms)]
    for run in [r for r in same if r.get("passes")] or same:
        if run["mode"] not in MODES or (wet and not run["wet"]) or (dry and not wet and run["wet"]):
            continue
        name = MODES[run["mode"]]
        if (run.get("passes") or 1) > 1:
            name = f"{'zweimal' if run['passes'] == 2 else 'dreimal'} {name}"
        groups.setdefault(name + (" mit gründlichem Wischen" if run.get("deep") and run["wet"] else ""), []).append(run["minutes"])
    return sorted(((k, median(v), len(v)) for k, v in groups.items()), key=lambda x: -x[2])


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
