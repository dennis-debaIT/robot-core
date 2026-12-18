"""Lagebild-Zeile: Lieblingsverein — nächstes Spiel und letzte Ergebnisse."""
from __future__ import annotations

from datetime import datetime
from typing import Any

_RESULT = {"S": "Sieg", "N": "Niederlage", "U": "Unentschieden"}


def _focus(config: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    liga = config.get("liga") or {}
    team_id = liga.get("favorite_team_id")
    if not (liga.get("enabled") and team_id):
        return None
    from app.services.liga_service import LigaService
    key = liga.get("api_key") or ((config.get("tournament") or {}).get("api_key")) or ""
    focus = LigaService(key).get_team_focus(int(team_id)) or {}
    return str(liga.get("favorite_team_name") or "Lieblingsverein"), focus


def _when(utc: str) -> tuple[str, datetime] | None:
    from app.services.situation_service import local_tz, now_local, relative_day
    try:
        dt = datetime.fromisoformat(str(utc).replace("Z", "+00:00")).astimezone(local_tz())
    except ValueError:
        return None
    return f"{relative_day(dt.date(), now_local().date())} um {dt:%H:%M} Uhr", dt


def situation_line(config: dict[str, Any]) -> str | None:
    got = _focus(config)
    if not got:
        return None
    team, focus = got
    parts = []
    nxt = focus.get("next_match") or {}
    when = _when(nxt.get("utcDate", "")) if nxt else None
    if when:
        parts.append(f"nächstes Spiel {when[0]}: {nxt.get('home')} gegen {nxt.get('away')}"
                     + (f" ({nxt['competition']})" if nxt.get("competition") else ""))
    last = list(focus.get("last5") or [])[-3:]
    if last:
        res = [f"{m.get('home')} – {m.get('away')} {m.get('score')} ({_RESULT.get(m.get('result'), m.get('result'))})"
               for m in reversed(last)]
        parts.append("zuletzt: " + "; ".join(res))
    return f"Fußball, {team}: " + ", ".join(parts) + "." if parts else None


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: Spiel heute."""
    got = _focus(config)
    if not got:
        return None
    team, focus = got
    nxt = focus.get("next_match") or {}
    when = _when(nxt.get("utcDate", "")) if nxt else None
    from app.services.situation_service import now_local
    if when and when[1].date() == now_local().date():
        return f"Fußball: {team} spielt {when[0]} ({nxt.get('home')} gegen {nxt.get('away')})."
    return None
