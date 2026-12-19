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


# ── Ergebnis-Antwort für Chat/Sprache ─────────────────────────────────────────
# Dieselben Daten wie die Liga-Seite des Displays (LigaService.get_state), damit
# "Wie ist Fußball heute ausgegangen?" in App und am Display dasselbe ergibt.

_LIVE = {"IN_PLAY", "PAUSED", "LIVE"}


def _score(m: dict[str, Any]) -> str | None:
    ft = ((m.get("score") or {}).get("fullTime") or {})
    h, a = ft.get("home"), ft.get("away")
    return f"{h}:{a}" if h is not None and a is not None else None


def _team(m: dict[str, Any], side: str) -> str:
    t = m.get(side) or {}
    return str(t.get("shortName") or t.get("name") or "?")


def _match_text(m: dict[str, Any]) -> str:
    pair = f"{_team(m, 'homeTeam')} gegen {_team(m, 'awayTeam')}"
    status = m.get("status") or ""
    score = _score(m)
    if status == "FINISHED" and score:
        return f"{pair} {score}"
    if status == "PAUSED" and score:
        return f"{pair} steht zur Halbzeit {score}"
    if status in _LIVE and score:
        return f"{pair} steht gerade {score}"
    if status in _LIVE:
        return f"{pair} läuft gerade, Spielstand noch nicht gemeldet"
    when = _when(m.get("utcDate", ""))
    if status in ("SCHEDULED", "TIMED") and when:
        return f"{pair} beginnt um {when[1]:%H:%M} Uhr"
    if status in ("POSTPONED", "CANCELLED", "SUSPENDED"):
        return f"{pair} fällt aus"
    return pair


_QUERY_STOP = {
    "fußball", "fussball", "heute", "gestern", "ausgegangen", "ergebnis", "ergebnisse",
    "spielergebnisse", "gespielt", "spiele", "spiel", "liga", "bundesliga", "gerade",
    "live", "gewonnen", "läuft", "lief", "steht", "sind", "haben", "eigentlich",
}


def _names_team(leagues: list[dict[str, Any]], query: str) -> bool:
    import re
    words = [w for w in re.findall(r"[a-zäöüß]{4,}", (query or "").lower()) if w not in _QUERY_STOP]
    if not words:
        return False
    names = set()
    for lg in leagues:
        for m in lg.get("matches") or []:
            for side in ("homeTeam", "awayTeam"):
                t = m.get(side) or {}
                names.add(f"{t.get('name') or ''} {t.get('shortName') or ''}".lower())
    return any(re.search(r"\b" + re.escape(w) + r"\b", n) for w in words for n in names)


def results_answer(config: dict[str, Any], query: str = "") -> str | None:
    """Ergebnisse des Tages (oder 'gestern') aus allen eingestellten Ligen.
    Gibt es am gefragten Tag keine Spiele, die letzten gespielten Spiele des
    aktuellen Spieltags. None, wenn das Liga-Modul aus ist oder nichts vorliegt."""
    liga = config.get("liga") or {}
    codes = [c for c in (liga.get("leagues") or []) if c in ("BL1", "BL2", "BL3")]
    if not (liga.get("enabled") and liga.get("api_key") and codes):
        return None
    from datetime import timedelta
    from app.services.liga_service import LigaService
    from app.services.situation_service import local_tz, now_local

    leagues = LigaService(liga["api_key"]).get_state(codes) or []
    if _names_team(leagues, query):
        return None  # Frage nach einem Verein → Vereinsantwort, nicht der ganze Spieltag
    today = now_local().date()
    want = today - timedelta(days=1) if "gestern" in (query or "").lower() else today

    def day(m: dict[str, Any]):
        try:
            return datetime.fromisoformat(str(m.get("utcDate", "")).replace("Z", "+00:00")).astimezone(local_tz()).date()
        except ValueError:
            return None

    def block(lg: dict[str, Any], matches: list[dict[str, Any]]) -> str:
        ms = sorted(matches, key=lambda m: m.get("utcDate", ""))
        return f"{lg.get('name') or lg.get('code')}: " + ", ".join(_match_text(m) for m in ms) + "."

    label = "Heute" if want == today else "Gestern"
    parts = []
    for lg in leagues:
        ms = [m for m in (lg.get("matches") or []) if day(m) == want]
        if ms:
            parts.append(block(lg, ms))
    if parts:
        return f"{label} im Fußball: " + " ".join(parts)

    # Am gefragten Tag kein Spiel → letzter Spieltag mit Ergebnissen
    for lg in leagues:
        played = [m for m in (lg.get("matches") or []) if m.get("status") == "FINISHED" and _score(m)]
        if played:
            days = [d for d in (day(m) for m in played) if d]
            if not days:
                continue
            last_day = max(days)
            parts.append(block(lg, [m for m in played if day(m) == last_day]))
    if parts:
        none = "Heute gibt es" if want == today else "Gestern gab es"
        return f"{none} keine Spiele. Zuletzt gespielt: " + " ".join(parts)
    return None
