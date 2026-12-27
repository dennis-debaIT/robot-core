"""OpenLigaDB-Integration — kostenlose Tor-Events für WM + Bundesliga.

Kein API-Key, keine Rate-Limits. Tore werden innerhalb weniger Minuten
eingetragen. Karten sind in OpenLigaDB nicht verfügbar.

Matching-Strategie:
  1. 3-Letter-Code (WM-Nationalteams: OpenLigaDB shortName == football-data.org tla)
  2. Normierter Namensvergleich (Fallback für Clubteams / abweichende Codes)
"""
from __future__ import annotations

import json
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

BASE_URL = "https://api.openligadb.de"

# football-data.org Wettbewerbs-Code → OpenLigaDB Kürzel
_COMP_MAP: dict[str, str] = {
    "WC":  "wm2026",
    "BL1": "bl1",
    "BL2": "bl2",
    "BL3": "bl3",
}

# Cache: oldb_key → (timestamp, list[match_dict])
_MATCHDAY_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
CACHE_TTL = 90  # etwas länger als football-data.org-Zyklus (kein Rate-Limit-Problem)
STALE_KEEP_S = 900  # bei Abruffehlern letzte gute Liste so lange weiter nutzen


def _fetch_json(url: str) -> Any:
    # Verbindungsaufbau hängt gelegentlich (siehe openligadb_liga._fetch) → 1 Wiederholung
    from app.services import openligadb_liga as shared
    if shared.paused():
        return None
    for timeout in (3, 6):
        try:
            with urlopen(url, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except json.JSONDecodeError:
            return None
        except HTTPError as exc:
            if exc.code == 429:
                shared.too_many()
            if exc.code < 500:
                return None
        except Exception:  # noqa: BLE001
            continue
    return None


def _normalize(name: str) -> str:
    """Lowercase, Umlaute/Akzente entfernen, Sonderzeichen vereinfachen."""
    name = name.lower()
    # Umlaute und Akzente
    nfkd = unicodedata.normalize("NFKD", name)
    name = "".join(c for c in nfkd if not unicodedata.combining(c))
    for src, dst in [("-", " "), (".", ""), ("'", ""), ("ß", "ss")]:
        name = name.replace(src, dst)
    return name.strip()


def _names_match(n1: str, n2: str) -> bool:
    a, b = _normalize(n1), _normalize(n2)
    return a == b or a in b or b in a


def _get_oldb_matches(oldb_code: str) -> list[dict[str, Any]]:
    """Liefert Spiele des aktuellen Spieltags aus OpenLigaDB.

    Gleiche Abfrage wie das Liga-Display (Saison + Spieltag explizit), weil
    der Kurz-Endpunkt /getmatchdata/{code} einen veralteten Stand liefert.
    """
    now = time.time()
    cached = _MATCHDAY_CACHE.get(oldb_code)
    if cached and (now - cached[0]) < CACHE_TTL:
        return cached[1]

    from app.services.openligadb_liga import _get_current_matches
    matches = _get_current_matches(oldb_code)

    if not matches and cached and (now - cached[0]) < STALE_KEEP_S:
        # Abruf gescheitert (Timeouts kommen vor): letzte gute Liste behalten,
        # sonst springt ein Live-Spiel auf den verzögerten football-data.org-
        # Stand zurück (Dez. 2026: Bayern–Bremen kurz 1:0 statt 2:0, ohne Tore).
        # Zeitstempel bleibt alt, damit beim nächsten Aufruf neu gefragt wird.
        return cached[1]
    _MATCHDAY_CACHE[oldb_code] = (now, matches)
    return matches


def _find_oldb_match(
    oldb_matches: list[dict[str, Any]],
    home_tla: str,
    away_tla: str,
    home_name: str,
    away_name: str,
) -> tuple[dict[str, Any], bool] | tuple[None, None]:
    """Findet das passende OpenLigaDB-Spiel per TLA oder Namensvergleich.

    Rückgabe: (match_dict, home_is_team1) — home_is_team1=True wenn team1 das Heimteam ist.
    """
    home_tla_up = (home_tla or "").upper()
    away_tla_up = (away_tla or "").upper()

    for m in oldb_matches:
        t1 = m.get("team1") or {}
        t2 = m.get("team2") or {}
        s1 = (t1.get("shortName") or "").upper()
        s2 = (t2.get("shortName") or "").upper()

        # 1) TLA-Match
        if home_tla_up and away_tla_up:
            if s1 == home_tla_up and s2 == away_tla_up:
                return m, True
            if s1 == away_tla_up and s2 == home_tla_up:
                return m, False

        # 2) Name-Fallback
        n1 = t1.get("teamName") or ""
        n2 = t2.get("teamName") or ""
        if _names_match(home_name, n1) and _names_match(away_name, n2):
            return m, True
        if _names_match(home_name, n2) and _names_match(away_name, n1):
            return m, False

    return None, None


# Ligen ohne Verlängerung: "Halbzeit" ist nur rund um die Pause plausibel.
# Im Turnier (WM/EM) gibt es zusätzlich Pausen vor und in der Verlängerung.
_LEAGUE_CODES = {"BL1", "BL2", "BL3"}
_HALFTIME_WINDOW_MIN = (40, 75)  # Minuten nach Anstoß


def _fix_stale_halftime(match: dict[str, Any]) -> None:
    """football-data.org (Free-Tier, verzögert) meldet teils noch PAUSED, obwohl
    die zweite Halbzeit längst läuft (Dez. 2026: "HZ" in der 75. Minute).
    Außerhalb des Pausenfensters wird daraus IN_PLAY."""
    if match.get("status") != "PAUSED":
        return
    try:
        kickoff = datetime.fromisoformat(str(match.get("utcDate") or "").replace("Z", "+00:00"))
    except ValueError:
        return
    elapsed = (datetime.now(timezone.utc) - kickoff).total_seconds() / 60
    lo, hi = _HALFTIME_WINDOW_MIN
    if not lo <= elapsed <= hi:
        match["status"] = "IN_PLAY"


def _convert_goals(
    raw_goals: list[dict[str, Any]],
    home_short: str,
    away_short: str,
) -> list[dict[str, Any]]:
    """Konvertiert OpenLigaDB-Tore in das football-data.org-Format."""
    result = []
    prev_s1 = prev_s2 = 0
    for g in sorted(raw_goals, key=lambda x: x.get("matchMinute") or 0):
        s1 = g.get("scoreTeam1", prev_s1)
        s2 = g.get("scoreTeam2", prev_s2)
        if s1 > prev_s1:
            team_short = home_short
        elif s2 > prev_s2:
            team_short = away_short
        else:
            team_short = ""
        prev_s1, prev_s2 = s1, s2

        goal_type = (
            "PENALTY"   if g.get("isPenalty")
            else "OWN_GOAL" if g.get("isOwnGoal")
            else "REGULAR"
        )
        minute = g.get("matchMinute")
        comment = g.get("comment") or ""
        result.append({
            "minute":      minute,
            "injuryTime":  int(comment.lstrip("+")) if comment.startswith("+") and comment[1:].isdigit() else None,
            "scorer":      {"name": g.get("goalGetterName") or ""},
            "team":        {"shortName": team_short},
            "type":        goal_type,
        })
    return result


def enrich_goals(
    match: dict[str, Any],
    competition_code: str,
) -> None:
    """Ergänzt match["goals"] und match["score"]["fullTime"] aus OpenLigaDB.

    Modifiziert `match` in-place. Überschreibt Score immer wenn ein passendes
    OpenLigaDB-Spiel gefunden wird (OpenLigaDB ist aktueller als football-data.org
    Free-Tier, der fullTime.home/away während des Spiels null lässt).
    """
    code = (competition_code or "").upper()
    if code in _LEAGUE_CODES:
        _fix_stale_halftime(match)

    oldb_code = _COMP_MAP.get(code)
    if not oldb_code:
        return

    home = match.get("homeTeam") or {}
    away = match.get("awayTeam") or {}
    home_tla  = home.get("tla")  or ""
    away_tla  = away.get("tla")  or ""
    home_name = home.get("name") or home.get("shortName") or ""
    away_name = away.get("name") or away.get("shortName") or ""

    oldb_matches = _get_oldb_matches(oldb_code)
    oldb_match, home_is_team1 = _find_oldb_match(oldb_matches, home_tla, away_tla, home_name, away_name)
    if not oldb_match:
        return

    raw_goals: list[dict] = oldb_match.get("goals") or []

    # Spielstand: OpenLigaDB ist aktueller als der verzögerte Free-Tier von
    # football-data.org — dessen Ergebnis daher überschreiben, wenn vorhanden.
    oldb_ft = next((r for r in oldb_match.get("matchResults") or []
                    if r.get("resultTypeID") == 2), None)
    # Nur Ligen: im Turnier zählen Verlängerung/Elfmeter anders.
    if code in _LEAGUE_CODES and oldb_ft and oldb_ft.get("pointsTeam1") is not None:
        p1, p2 = oldb_ft.get("pointsTeam1"), oldb_ft.get("pointsTeam2")
        full_time = match.setdefault("score", {}).setdefault("fullTime", {})
        full_time["home"] = p1 if home_is_team1 else p2
        full_time["away"] = p2 if home_is_team1 else p1
    if oldb_match.get("matchIsFinished") and match.get("status") in {"IN_PLAY", "PAUSED", "SCHEDULED", "TIMED"}:
        match["status"] = "FINISHED"

    # Sonst Score aus dem letzten Tor, wenn football-data.org null liefert
    ft = (match.get("score") or {}).get("fullTime") or {}
    fdorg_home = ft.get("home") if ft.get("home") is not None else ft.get("homeTeam")
    if fdorg_home is None and raw_goals:
        last = sorted(raw_goals, key=lambda x: x.get("matchMinute") or 0)[-1]
        s1 = last.get("scoreTeam1", 0) or 0
        s2 = last.get("scoreTeam2", 0) or 0
        home_score = s1 if home_is_team1 else s2
        away_score = s2 if home_is_team1 else s1
        score = match.setdefault("score", {})
        full_time = score.setdefault("fullTime", {})
        full_time["home"] = home_score
        full_time["away"] = away_score

    # Goals nur setzen wenn football-data.org nichts geliefert hat
    if not match.get("goals") and raw_goals:
        home_short = (home.get("shortName") or home_name)
        away_short = (away.get("shortName") or away_name)
        # team1/team2 in OpenLigaDB ≠ zwingend home/away — korrekte Zuordnung
        team1_short = home_short if home_is_team1 else away_short
        team2_short = away_short if home_is_team1 else home_short
        match["goals"] = _convert_goals(raw_goals, team1_short, team2_short)
