"""OpenLigaDB-Backend für das Liga-Display-Modul (BL1/BL2/BL3).

Identische Datenquelle wie der FootballProvider (Voice-Suche), damit
Display und Sprachanfragen immer konsistent sind.
Kein API-Key. Bei zu vielen Anfragen antwortet der Dienst mit 429, siehe ``too_many``.

Liefert Daten im gleichen Format wie LigaService (football-data.org),
sodass das Frontend keine Änderungen braucht.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = "https://api.openligadb.de"

# football-data.org Code → OpenLigaDB Kürzel
_FDORG_TO_OLDB: dict[str, str] = {
    "BL1": "bl1",
    "BL2": "bl2",
    "BL3": "bl3",
}

COMPETITION_NAMES: dict[str, str] = {
    "BL1": "1. Bundesliga",
    "BL2": "2. Bundesliga",
    "BL3": "3. Liga",
}

STATE_TTL    = 55    # Live-Daten
TABLE_TTL    = 300   # Tabelle 5 Min
TEAMS_TTL    = 21600 # Teams 6h
LAST5_TTL    = 300   # Letzte 5 Spiele: 5 Min
RETRY_AFTER_FAIL_S = 60  # nach Fehlschlag so lange nicht neu fragen

_state_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_table_cache: dict[str, tuple[float, list[dict]]]     = {}
_teams_cache: dict[str, tuple[float, list[dict]]]     = {}
_last5_cache: dict[str, tuple[float, list[dict]]]     = {}


def _norm_team(name: str) -> str:
    n = unicodedata.normalize("NFKD", (name or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", n)


def _team_matches(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    return len(s) >= 5 and s in l


_pause = {"until": 0.0}          # „zu viele Anfragen“: alle Abfragen kurz ruhen lassen


def paused() -> bool:
    return time.time() < _pause["until"]


def too_many() -> None:
    """429 von OpenLigaDB: Display, Sprache und Turniere pausieren gemeinsam. Kommt gleich nach der
    Pause wieder 429, länger warten: 2, 4, 8 … höchstens 30 Minuten."""
    if paused():
        return
    again = time.time() - _pause["until"] < 600
    _pause["wait"] = min(1800, _pause.get("wait", 60) * 2) if again else 120
    _pause["until"] = time.time() + _pause["wait"]
    if _pause["wait"] >= 900:           # kurze Pausen merkt niemand, solange zeigt Erika den letzten Stand
        from app.audit.service import AuditService
        AuditService().log_info(source="openligadb", message=f"OpenLigaDB nimmt gerade keine weiteren Anfragen an. Pause {_pause['wait'] // 60} Minuten, solange gilt der letzte Stand.")


def _fetch(url: str) -> Any:
    if paused():
        return None
    # Etwa jeder 4. Verbindungsaufbau zu OpenLigaDB hängt aus dem Container
    # heraus (TCP/TLS-Handshake, Dez. 2026 gemessen), der nächste klappt sofort.
    # Daher kurzer erster Versuch und eine Wiederholung statt 5 s Warten + Fehler.
    last_exc: Exception | None = None
    for timeout in (3, 5):
        try:
            req = Request(url, headers={"User-Agent": "robot-core/1.0"})
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except json.JSONDecodeError as exc:
            last_exc = exc
            break
        except HTTPError as exc:         # der Dienst hat geantwortet, sofort nochmal fragen macht es nur schlimmer
            last_exc = exc
            if exc.code == 429:
                too_many()
                return None
            if exc.code < 500:
                break
        except Exception as exc:  # noqa: BLE001 — Timeout/Netz: einmal wiederholen
            last_exc = exc
    from app.audit.service import AuditService
    AuditService().log_warn(source="openligadb", message=f"OpenLigaDB-Abruf fehlgeschlagen ({url}): {type(last_exc).__name__}: {last_exc}")
    return None


_groups: dict[str, tuple[float, dict]] = {}


def _current_group(oldb_code: str) -> Any:
    """Laufender Spieltag, zehn Minuten gemerkt: Er wechselt einmal die Woche, wurde aber für jede Mannschaft neu gefragt."""
    at, hit = _groups.get(oldb_code, (0.0, None))
    if hit and time.time() - at < 600:
        return hit
    group = _fetch(f"{BASE}/getcurrentgroup/{oldb_code}")
    if isinstance(group, dict):
        _groups[oldb_code] = (time.time(), group)
    return group


def _season_years_to_try() -> list[int]:
    """Kandidaten für das OpenLigaDB-Saisonjahr, neueste zuerst.

    Vorher wurde die Saison starr über einen August-Stichtag geraten
    (now.month >= 8) — das hinkt der Realität hinterher, sobald der Spielplan
    einer neuen Saison schon früher veröffentlicht wird (z.B. Mitte Juli),
    und lieferte dann noch wochenlang die fertige Tabelle der abgelaufenen
    Saison. Stattdessen wird jetzt einfach das aktuelle Kalenderjahr zuerst
    versucht und nur bei leerem/fehlendem Ergebnis auf das Vorjahr
    zurückgefallen — das passt sich automatisch an, sobald OpenLigaDB die
    neue Saison führt, unabhängig vom genauen Veröffentlichungsdatum."""
    now = datetime.now()
    return [now.year, now.year - 1]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _kicked_off_minutes_ago(match: dict[str, Any]) -> float:
    """Minuten seit Anstoß; negativ vor dem Anstoß, -inf ohne gültiges Datum."""
    utc = match.get("utcDate")
    if not utc:
        return float("-inf")
    try:
        kickoff = datetime.fromisoformat(utc.replace("Z", "+00:00"))
    except ValueError:
        return float("-inf")
    return (_utc_now() - kickoff).total_seconds() / 60


def _infer_live(match: dict[str, Any]) -> bool:
    """Zeitbasierte Live-Erkennung (OpenLigaDB hat keinen IN_PLAY-Status)."""
    if match.get("status") in {"IN_PLAY", "PAUSED"}:
        return True
    if match.get("status") != "SCHEDULED":
        return False
    return 0 <= _kicked_off_minutes_ago(match) <= 130


def _oldb_to_match(m: dict[str, Any], fdorg_code: str) -> dict[str, Any]:
    """Konvertiert OpenLigaDB-Match in das LigaService/football-data.org-Format."""
    t1 = m.get("team1") or {}
    t2 = m.get("team2") or {}

    # Score aus matchResults
    ht_score = ft_score = None
    for r in m.get("matchResults") or []:
        if r.get("resultTypeID") == 1:
            ht_score = {"home": r.get("pointsTeam1"), "away": r.get("pointsTeam2")}
        elif r.get("resultTypeID") == 2:
            ft_score = {"home": r.get("pointsTeam1"), "away": r.get("pointsTeam2")}

    # Status
    if m.get("matchIsFinished"):
        status = "FINISHED"
    else:
        status = "SCHEDULED"  # _infer_live() erkennt laufende Spiele zeitbasiert

    # Goals aus OpenLigaDB-Format konvertieren
    goals: list[dict[str, Any]] = []
    home_short = t1.get("shortName") or t1.get("teamName") or ""
    away_short = t2.get("shortName") or t2.get("teamName") or ""
    prev_s1 = prev_s2 = 0
    for g in sorted(m.get("goals") or [], key=lambda x: x.get("matchMinute") or 0):
        s1 = g.get("scoreTeam1", prev_s1) or prev_s1
        s2 = g.get("scoreTeam2", prev_s2) or prev_s2
        team_short = home_short if s1 > prev_s1 else (away_short if s2 > prev_s2 else "")
        prev_s1, prev_s2 = s1, s2
        minute = g.get("matchMinute")
        comment = g.get("comment") or ""
        goal_type = (
            "PENALTY"   if g.get("isPenalty")
            else "OWN_GOAL" if g.get("isOwnGoal")
            else "REGULAR"
        )
        goals.append({
            "minute":     minute,
            "injuryTime": int(comment.lstrip("+")) if comment.startswith("+") and comment[1:].isdigit() else None,
            "scorer":     {"name": g.get("goalGetterName") or ""},
            "team":       {"shortName": team_short},
            "type":       goal_type,
        })

    utc_date = m.get("matchDateTimeUTC") or ""
    if utc_date and not utc_date.endswith("Z") and "+" not in utc_date:
        utc_date += "Z"

    return {
        "id":       m.get("matchID"),
        "utcDate":  utc_date,
        "status":   status,
        "matchday": (m.get("group") or {}).get("groupOrderID"),
        "stage":    "REGULAR_SEASON",
        "homeTeam": {
            "id":        t1.get("teamId"),
            "name":      t1.get("teamName") or "",
            "shortName": t1.get("shortName") or t1.get("teamName") or "",
            "tla":       (t1.get("shortName") or "")[:3].upper(),
            "crest":     t1.get("teamIconUrl") or "",
        },
        "awayTeam": {
            "id":        t2.get("teamId"),
            "name":      t2.get("teamName") or "",
            "shortName": t2.get("shortName") or t2.get("teamName") or "",
            "tla":       (t2.get("shortName") or "")[:3].upper(),
            "crest":     t2.get("teamIconUrl") or "",
        },
        "score": {
            "fullTime": ft_score or {"home": None, "away": None},
            "halfTime": ht_score or {"home": None, "away": None},
        },
        "goals":    goals,
        "bookings": [],
    }


def _get_current_matches(oldb_code: str) -> list[dict[str, Any]]:
    """Aktueller Spieltag von OpenLigaDB.

    Zuerst explizit über getcurrentgroup → /getmatchdata/{liga}/{saison}/{spieltag}.
    Der Kurz-Endpunkt /getmatchdata/{liga} ohne Saison liefert einen alten,
    zwischengespeicherten Stand ohne Ergebnisse (Dez. 2026: letzte Änderung
    im November, Bayern–Bremen live ohne Tore, beendete Spiele ohne
    Endergebnis, teils sogar Spiele eines anderen Spieltags) und wird deshalb
    nicht mehr benutzt. Schlägt die Abfrage fehl, kommt eine leere Liste
    zurück und get_state zeigt den letzten guten Stand weiter."""
    group = _current_group(oldb_code)
    if isinstance(group, dict):
        gid = group.get("groupOrderID") or group.get("groupOrderId")
        if gid is not None:
            for season in _season_years_to_try():
                data = _fetch(f"{BASE}/getmatchdata/{oldb_code}/{season}/{gid}")
                if isinstance(data, list) and data:
                    return data
    return []


def get_state(fdorg_code: str) -> dict[str, Any] | None:
    """Liefert Spieltag-State im LigaService-Format. None bei Fehler."""
    from app.services.tournament_service import _resolve_matchday

    oldb_code = _FDORG_TO_OLDB.get(fdorg_code)
    if not oldb_code:
        return None

    now = time.time()
    cached = _state_cache.get(fdorg_code)
    if cached and (now - cached[0]) < STATE_TTL:
        return cached[1]

    raw = _get_current_matches(oldb_code)
    if not raw:
        # Fehlschlag merken: frühestens nach RETRY_AFTER_FAIL_S neu fragen.
        # Sonst löste jeder Display-Aufruf bei hängender API bis zu vier
        # Abrufe à Timeout aus.
        fallback = cached[1] if cached else None
        _state_cache[fdorg_code] = (now - STATE_TTL + RETRY_AFTER_FAIL_S, fallback)
        return fallback

    matches = [_oldb_to_match(m, fdorg_code) for m in raw]

    matchday_nr, matchday_matches = _resolve_matchday(matches, None)
    matchday_matches.sort(key=lambda m: m.get("utcDate") or "")

    # OpenLigaDB kennt nur "beendet" oder nicht. Laufende Spiele bekommen den
    # Status IN_PLAY, sonst zeigt die Spielkarte "vs" statt des Live-Stands.
    # Spiele, die länger als die Live-Spanne her sind und ein Ergebnis haben,
    # gelten als beendet, auch wenn OpenLigaDB matchIsFinished noch nicht setzt.
    for m in matchday_matches:
        if m.get("status") != "SCHEDULED":
            continue
        if _infer_live(m):
            m["status"] = "IN_PLAY"
        elif _kicked_off_minutes_ago(m) > 130 and (m.get("score") or {}).get("fullTime", {}).get("home") is not None:
            m["status"] = "FINISHED"

    live = [m for m in matchday_matches if m.get("status") in {"IN_PLAY", "PAUSED"}]

    # Live-Score aus Goals ableiten wenn fullTime noch null
    for m in live:
        ft = m.get("score", {}).get("fullTime", {})
        if ft.get("home") is None and m.get("goals"):
            last = m["goals"][-1]
            # Score rückrechnen aus letztem Tor-Eintrag des raw-Matches
            raw_m = next((r for r in raw if r.get("matchID") == m.get("id")), None)
            if raw_m:
                raw_goals = sorted(raw_m.get("goals") or [], key=lambda g: g.get("matchMinute") or 0)
                if raw_goals:
                    lg = raw_goals[-1]
                    ft["home"] = lg.get("scoreTeam1", 0)
                    ft["away"] = lg.get("scoreTeam2", 0)

    result: dict[str, Any] = {
        "code":         fdorg_code,
        "name":         COMPETITION_NAMES.get(fdorg_code, fdorg_code),
        "matchday_nr":  matchday_nr,
        "matches":      matchday_matches,
        "live":         live,
    }
    _state_cache[fdorg_code] = (now, result)
    return result


def get_standings(fdorg_code: str) -> dict[str, Any] | None:
    """Tabelle im LigaService-Format. None bei Fehler."""
    oldb_code = _FDORG_TO_OLDB.get(fdorg_code)
    if not oldb_code:
        return None

    now = time.time()
    cached = _table_cache.get(fdorg_code)
    if cached and (now - cached[0]) < TABLE_TTL:
        return {
            "code":  fdorg_code,
            "name":  COMPETITION_NAMES.get(fdorg_code, fdorg_code),
            "table": cached[1],
        }

    data = None
    for season in _season_years_to_try():
        candidate = _fetch(f"{BASE}/getbltable/{oldb_code}/{season}")
        if isinstance(candidate, list) and candidate:
            data = candidate
            break
    if not isinstance(data, list):
        if cached:
            return {"code": fdorg_code, "name": COMPETITION_NAMES.get(fdorg_code, fdorg_code), "table": cached[1]}
        return None

    table = []
    for i, e in enumerate(data, start=1):
        table.append({
            "position":      i,
            "team": {
                "id":        e.get("teamInfoId"),
                "name":      e.get("teamName") or "",
                "shortName": e.get("shortName") or e.get("teamName") or "",
                "crest":     e.get("teamIconUrl") or "",
            },
            "playedGames":   e.get("matches", 0),
            "won":           e.get("won", 0),
            "draw":          e.get("draw", 0),
            "lost":          e.get("lost", 0),
            "points":        e.get("points", 0),
            "goalsFor":      e.get("goals", 0),
            "goalsAgainst":  e.get("opponentGoals", 0),
            "goalDifference": e.get("goals", 0) - e.get("opponentGoals", 0),
        })

    _table_cache[fdorg_code] = (now, table)
    return {
        "code":  fdorg_code,
        "name":  COMPETITION_NAMES.get(fdorg_code, fdorg_code),
        "table": table,
    }


def get_team_last5(fdorg_code: str, team_name: str, current_matchday: int | None = None) -> list[dict[str, Any]]:
    """Letzte 5 abgeschlossene Spiele eines Teams — Spieltag für Spieltag rückwärts.

    Gibt Liste im get_team_focus-Format zurück (ältestes zuerst), ergänzt um matchday_nr.
    """
    oldb_code = _FDORG_TO_OLDB.get(fdorg_code)
    if not oldb_code:
        return []

    key = f"{fdorg_code}:{team_name.lower().strip()}"
    now = time.time()
    cached = _last5_cache.get(key)
    if cached and (now - cached[0]) < LAST5_TTL:
        return cached[1]

    name_norm = _norm_team(team_name)
    results: list[dict[str, Any]] = []

    start_md = int(current_matchday) if current_matchday else None
    if not start_md:
        group = _current_group(oldb_code)
        if isinstance(group, dict):
            start_md = int(group.get("groupOrderID") or group.get("groupOrderId") or 34)
        else:
            start_md = 34

    # Saison für den ersten Spieltag der Rückwärtssuche ermitteln (neueste
    # zuerst versuchen) und für die restliche Schleife beibehalten — vermeidet
    # pro Spieltag erneut raten zu müssen.
    season = _season_years_to_try()[0]
    for candidate in _season_years_to_try():
        probe = _fetch(f"{BASE}/getmatchdata/{oldb_code}/{candidate}/{start_md}")
        if isinstance(probe, list) and probe:
            season = candidate
            break

    for md in range(start_md, max(0, start_md - 7), -1):
        if len(results) >= 5:
            break
        data = _fetch(f"{BASE}/getmatchdata/{oldb_code}/{season}/{md}")
        if not isinstance(data, list):
            continue
        for m in data:
            if not m.get("matchIsFinished"):
                continue
            t1 = m.get("team1") or {}
            t2 = m.get("team2") or {}
            t1n = _norm_team(t1.get("teamName") or t1.get("shortName") or "")
            t2n = _norm_team(t2.get("teamName") or t2.get("shortName") or "")
            if not (_team_matches(name_norm, t1n) or _team_matches(name_norm, t2n)):
                continue
            ft: dict[str, Any] | None = None
            for r in m.get("matchResults") or []:
                if r.get("resultTypeID") == 2:
                    ft = {"home": r.get("pointsTeam1"), "away": r.get("pointsTeam2")}
                    break
            hg = (ft or {}).get("home")
            ag = (ft or {}).get("away")
            is_home = _team_matches(name_norm, t1n)
            if hg is not None and ag is not None:
                if is_home:
                    res = "S" if hg > ag else ("U" if hg == ag else "N")
                else:
                    res = "S" if ag > hg else ("U" if ag == hg else "N")
            else:
                res = "?"
            utc_date = m.get("matchDateTimeUTC") or ""
            if utc_date and not utc_date.endswith("Z") and "+" not in utc_date:
                utc_date += "Z"
            results.append({
                "result":      res,
                "home":        t1.get("shortName") or t1.get("teamName") or "",
                "away":        t2.get("shortName") or t2.get("teamName") or "",
                "score":       f"{hg}:{ag}" if hg is not None else "–",
                "utcDate":     utc_date,
                "matchday_nr": md,
            })
            break  # Pro Spieltag max. ein Spiel dieses Teams

    results.reverse()  # Chronologisch: ältestes zuerst
    result_final = results[:5]
    _last5_cache[key] = (now, result_final)
    return result_final


def get_team_next_match(fdorg_code: str, team_name: str) -> dict[str, Any] | None:
    """Nächstes noch nicht gespieltes Spiel eines Teams — Fallback für BL2/BL3,
    wo football-data.org (Free Tier) keine Team-Spiele liefert. Sucht im
    aktuellen Spieltag (saisonlos über _get_current_matches ermittelt, daher
    von der Saison-Rateproblematik der anderen Funktionen hier unberührt) —
    dieselbe Quelle, die auch der Spielplan-Bereich im Display nutzt."""
    oldb_code = _FDORG_TO_OLDB.get(fdorg_code)
    if not oldb_code:
        return None

    name_norm = _norm_team(team_name)
    raw = _get_current_matches(oldb_code)
    for m in raw:
        t1 = m.get("team1") or {}
        t2 = m.get("team2") or {}
        t1n = _norm_team(t1.get("teamName") or t1.get("shortName") or "")
        t2n = _norm_team(t2.get("teamName") or t2.get("shortName") or "")
        if not (_team_matches(name_norm, t1n) or _team_matches(name_norm, t2n)):
            continue
        if m.get("matchIsFinished"):
            continue
        match = _oldb_to_match(m, fdorg_code)
        return {
            "utcDate": match.get("utcDate"),
            "home": (match.get("homeTeam") or {}).get("shortName"),
            "away": (match.get("awayTeam") or {}).get("shortName"),
            "competition": COMPETITION_NAMES.get(fdorg_code, fdorg_code),
        }
    return None


def get_teams(fdorg_code: str) -> list[dict[str, Any]]:
    """Teams aus getbltable ableiten (getteams-Endpoint existiert nicht bei OpenLigaDB)."""
    oldb_code = _FDORG_TO_OLDB.get(fdorg_code)
    if not oldb_code:
        return []

    now = time.time()
    cached = _teams_cache.get(fdorg_code)
    if cached and (now - cached[0]) < TEAMS_TTL:
        return cached[1]

    data = None
    for season in _season_years_to_try():
        candidate = _fetch(f"{BASE}/getbltable/{oldb_code}/{season}")
        if isinstance(candidate, list) and candidate:
            data = candidate
            break
    if not isinstance(data, list):
        return cached[1] if cached else []

    teams = [
        {
            "id":           e.get("teamInfoId"),
            "name":         e.get("teamName") or "",
            "shortName":    e.get("shortName") or e.get("teamName") or "",
            "tla":          (e.get("shortName") or "")[:3].upper(),
            "crest":        e.get("teamIconUrl") or "",
            "league_code":  fdorg_code,
            "league_name":  COMPETITION_NAMES.get(fdorg_code, fdorg_code),
        }
        for e in data
    ]
    teams.sort(key=lambda t: t.get("name") or "")
    _teams_cache[fdorg_code] = (now, teams)
    return teams
