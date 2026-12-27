"""Fußballfragen, die gerechnet statt nachgeschlagen werden: Abstand zu einem Platz, Abstiegszone, zwei Vereine
gegeneinander, die letzten Spiele eines Vereins. Daten holt der ``FootballProvider``."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

_I = re.IGNORECASE
_SOURCE = {"url": "https://www.openligadb.de/", "is_stable": False}
_GAP = re.compile(r"\b(?:rückstand|vorsprung|abstand\b(?=.*(?:platz|abstieg|aufstieg|spitze|punkt|relegation))|(?:punkte?|zähler)\s+(?:\w+\s+){0,3}(?:hinter|vor|trennen|fehlen))\b|\bfehlen\b.*\bpunkte\b", _I)
_ZONE = re.compile(r"\bwer\s+(?:steigt|würde|muss|ist)\b.*\b(?P<d>ab|auf|absteigen|aufsteigen)(?:gestiegen)?\W*$|\b(?:wer|welche\s+\w+)\b.*\b(?P<z>abstiegs|aufstiegs)(?:plätzen?|platz|rängen?|zone)\b", _I)
_LAST_FEW = re.compile(r"\b(?:letzten|vergangenen)\s+(?:(?P<n>drei|vier|fünf|[3-5])\s+)?(?:spiele|partien|ergebnisse)\b|\bform\b", _I)
_N = {"drei": 3, "vier": 4, "fünf": 5}
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def wanted(query: str) -> bool:
    """Fragen, die ohne Vereinsnamen schon nach Tabelle klingen."""
    return bool(re.search(r"\btabellen(?:letzte\w*|führer\w*|spitze|ende)\b|\bschlusslicht\b|\bspitzenreiter\b", query, _I)
                or (m := _ZONE.search(query)) and (m["z"] or not re.search(r"\b(?:bus|zug|bahn|treppe|flug\w*|auto|leiter|pferd|fahrrad)\b", query, _I))
                or re.search(r"\bwann\s+(?:geht|beginnt|startet|spielt)\b.*\b(?:\w*liga|fu(?:ß|ss)ball)\b.*\b(?:weiter|wieder|los)\b", query, _I))


def about_team(query: str) -> bool:
    """Klingt auch mit „… von Kiel“ am Ende nach dem Verein, nicht nach der Stadt."""
    return bool(_GAP.search(query) or re.search(r"\b(?:letzten|vergangenen)\s+(?:\w+\s+)?(?:spiele|partien)\b", query, _I))


def teams(provider: Any, query: str) -> list[dict[str, Any]]:
    """Alle genannten Vereine in der Reihenfolge der Frage; je Verein zählt das längste Stichwort."""
    from .football import _TEAM_STOP_WORDS
    best: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {}
    for kw, info in (provider._get_teams() or {}).items():
        if kw not in _TEAM_STOP_WORDS and (m := re.search(rf"\b{re.escape(kw)}\b", query, _I)):
            best[m.span()] = (len(kw), info)
    out: list[dict[str, Any]] = []
    for _, (_, info) in sorted(best.items()):
        if info["name"] not in [i["name"] for i in out]:
            out.append(info)
    return out


def _points(n: int) -> str:
    return "1 Punkt" if n == 1 else f"{n} Punkte"


def _short(e: dict[str, Any]) -> str:
    return str(e.get("shortName") or e.get("teamName") or "?")


def _score(m: dict[str, Any]) -> tuple[int, int] | None:
    res = m.get("matchResults") or []
    final = next((r for r in res if r.get("resultTypeID") == 2), res[0] if res else None)
    return (int(final["pointsTeam1"]), int(final["pointsTeam2"])) if final and final.get("pointsTeam1") is not None else None


def _has(m: dict[str, Any], name: str) -> bool:
    return name in ((m.get("team1") or {}).get("teamName"), (m.get("team2") or {}).get("teamName"))


def _gap(provider: Any, query: str, named: list[dict[str, Any]], year: int) -> dict[str, Any] | None:
    first = named[0]
    table = provider._fetch_table(first["league_id"], year) or []
    rank = next((i for i, e in enumerate(table) if e.get("teamName") == first["name"]), None)
    if rank is None:
        return None
    last_safe = 16 if first["league_id"] == "bl3" else 15
    m = re.search(r"\bplatz\s+(\d{1,2})\b", query, _I)
    if len(named) > 1:
        other = next((i for i, e in enumerate(table) if e.get("teamName") == named[1]["name"]), None)
        if other is None:
            return {**_SOURCE, "title": "Tabelle", "snippet": f"{first['short'] or first['name']} und {named[1]['short'] or named[1]['name']} spielen in verschiedenen Ligen."}
        where = _short(table[other])
    elif m and 1 <= int(m[1]) <= len(table):
        other, where = int(m[1]) - 1, f"Platz {int(m[1])}"
    elif re.search(r"\babstieg\w*|\brelegation\w*", query, _I):
        other = last_safe if rank < last_safe else last_safe - 1
        where = f"Platz {other + 1}" if rank < last_safe else f"dem rettenden Platz {other + 1}"
    elif re.search(r"\baufstieg\w*", query, _I) and first["league_id"] != "bl1":
        other, where = 2, "Platz 3"
    else:
        other, where = (0, _short(table[0])) if rank else (1, "Platz 2")
    if other == rank:
        text = f"{_short(table[rank])} steht selbst auf Platz {rank + 1}."
    else:
        diff = int(table[rank].get("points") or 0) - int(table[other].get("points") or 0)
        how = "punktgleich mit" if not diff else f"{_points(abs(diff))} {'vor' if diff > 0 else 'hinter'}"
        text = f"{_short(table[rank])} ist auf Platz {rank + 1}, {how} {where}."
    name = first["league_name"]
    return {**_SOURCE, "title": f"{name} Tabelle", "snippet": text, "card": provider._table_card(table, f"{name} {year}/{str(year + 1)[2:]}", rank + 1)}


def _zone(provider: Any, query: str, m: re.Match[str], year: int) -> dict[str, Any] | None:
    league, name = provider._detect_league(query)
    table = provider._fetch_table(league, year) or []
    if len(table) < 16:
        return None
    up = (m["d"] or m["z"] or "").lower().startswith("auf")
    if up and league == "bl1":
        return {**_SOURCE, "title": name, "snippet": "Aus der 1. Bundesliga steigt niemand auf. Vorne liegt gerade " + _short(table[0]) + "."}
    names = lambda rows: " und ".join(x for x in (", ".join(_short(e) for e in rows[:-1]), _short(rows[-1])) if x)  # noqa: E731
    if up:
        text = f"Auf den Aufstiegsplätzen der {name} stehen gerade {names(table[:2])}, auf Platz 3 {_short(table[2])}."
    elif league == "bl3":
        text = f"Auf den Abstiegsplätzen der {name} stehen gerade {names(table[-4:])}."
    else:
        text = f"Auf den Abstiegsplätzen der {name} stehen gerade {names(table[-2:])}, auf dem Relegationsplatz {_short(table[-3])}."
    return {**_SOURCE, "title": f"{name} Tabelle", "snippet": text, "card": provider._table_card(table, f"{name} {year}/{str(year + 1)[2:]}")}


def _duel(provider: Any, query: str, a: dict[str, Any], b: dict[str, Any], year: int) -> dict[str, Any]:
    sa, sb = a["short"] or a["name"], b["short"] or b["name"]
    source = {**_SOURCE, "title": f"{sa} gegen {sb}"}
    if a["league_id"] != b["league_id"]:
        return {**source, "snippet": f"{sa} und {sb} spielen in verschiedenen Ligen, ein Ligaspiel gibt es da nicht."}
    rows = sorted(((at, m) for m in provider._fetch_matchdata(a["league_id"], year) or [] if _has(m, a["name"]) and _has(m, b["name"]) and (at := provider._local(m))), key=lambda x: x[0])
    if not rows:
        return {**source, "snippet": f"{sa} gegen {sb} finde ich im Spielplan gerade nicht."}
    now = datetime.now(rows[0][0].tzinfo)
    past = [f"am {at:%d.%m.} ging {_short(m['team1'])} gegen {_short(m['team2'])} {s[0]}:{s[1]} aus" for at, m in rows if m.get("matchIsFinished") and (s := _score(m))]
    ahead = [f"am {_DAYS[at.weekday()]}, {at:%d.%m.}, um {at:%H:%M} Uhr spielt {_short(m['team1'])} gegen {_short(m['team2'])}" for at, m in rows if not m.get("matchIsFinished") and at > now - timedelta(hours=3)]
    back = re.search(r"\b(?:ausgegangen|gespielt|gewonnen|verloren|war|ging|lief|ergebnis)\b", query, _I)
    parts = (past[-1:] + ahead[:1] if back else ahead[:1] + past[-1:]) or [f"{sa} gegen {sb} steht im Plan, aber noch ohne Ergebnis"]
    return {**source, "snippet": " ".join(f"{p[0].upper()}{p[1:]}." for p in parts)}


def _last_few(provider: Any, team: dict[str, Any], n: int, year: int) -> dict[str, Any] | None:
    rows = sorted(((at, m) for m in provider._fetch_matchdata(team["league_id"], year) or [] if m.get("matchIsFinished") and _has(m, team["name"]) and _score(m) and (at := provider._local(m))),
                  key=lambda x: x[0], reverse=True)[:n]
    if not rows:
        return None
    won = drawn = 0
    said = []
    for at, m in rows:
        home = (m["team1"] or {}).get("teamName") == team["name"]
        x, y = _score(m) if home else reversed(_score(m))
        won, drawn = won + (x > y), drawn + (x == y)
        said.append(f"{'zu Hause' if home else 'auswärts'} gegen {_short(m['team2'] if home else m['team1'])} {x}:{y}")
    lost = len(rows) - won - drawn
    bits = [f"{k} {one if k == 1 else more}" for k, one, more in ((won, "Sieg", "Siege"), (drawn, "Unentschieden", "Unentschieden"), (lost, "Niederlage", "Niederlagen")) if k]
    count = "Das letzte Spiel" if len(rows) == 1 else f"Die letzten {len(rows)} Spiele"
    return {**_SOURCE, "title": f"Letzte Spiele {team['short'] or team['name']}", "snippet": f"{count} von {team['short'] or team['name']}: {', '.join(bits)}. Zuletzt {'; davor '.join(said)}."}


def answer(provider: Any, query: str) -> dict[str, Any] | None:
    named = teams(provider, query)
    zone, few = _ZONE.search(query) if not named else None, _LAST_FEW.search(query)
    if not (zone or named and (len(named) > 1 or few or _GAP.search(query))):
        return None
    year = provider._resolve_season_year()
    if zone:
        return _zone(provider, query, zone, year)
    if _GAP.search(query):
        return _gap(provider, query, named, year)
    if len(named) == 2 and re.search(r"\bgegen\b", query, _I):
        return _duel(provider, query, named[0], named[1], year)
    if few and len(named) == 1:
        said = (few["n"] or "").lower()
        return _last_few(provider, named[0], _N.get(said) or int(said or 3), year)
    return None


def played_since(provider: Any, at: datetime, league: str = "", year: str = "") -> bool:
    """Kann sich seit diesem Stand etwas geändert haben? Ohne gespeicherten Spielplan: ja."""
    from app.database.db import get_connection, read_state
    from .football import _LASTGOOD_PREFIX
    try:
        year = year or provider._resolve_season_year()
        with get_connection() as conn:
            plans = [read_state(conn, f"{_LASTGOOD_PREFIX}getmatchdata/{code}/{year}") for code, _ in provider.LEAGUES if league in ("", code)]
    except Exception:  # noqa: BLE001
        return True
    if not all(isinstance(p, dict) and p.get("data") for p in plans):
        return True
    now = datetime.now(at.tzinfo)
    return any(at - timedelta(hours=3) <= t <= now for p in plans for m in p["data"] if (t := provider._local(m)))
