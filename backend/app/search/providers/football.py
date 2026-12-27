"""
OpenLigaDB Provider — strukturierte Fußballdaten für deutschen Profifußball.

Liefert Tabellenstände und Spielergebnisse aus 1. Bundesliga, 2. Bundesliga
und 3. Liga. Kein API-Key erforderlich.

API-Docs: https://api.openligadb.de
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any

from app.search.providers import football_facts


_TEAMS_CACHE_KEY = "football_teams_cache"
# Letzter erfolgreicher OpenLigaDB-Abruf je Endpunkt — Fallback bei Ausfall/Timeout
_LASTGOOD_PREFIX = "football_lastgood:"


def _slim_match(m: dict) -> dict:
    goals = [[g.get("goalGetterName"), g.get("matchMinute"), g.get("scoreTeam1"), g.get("scoreTeam2"), bool(g.get("isOwnGoal"))] if isinstance(g, dict) else g
             for g in m.get("goals") or [] if isinstance(g, list) or isinstance(g, dict) and g.get("goalGetterName")]
    """Nur die Felder eines Spiels, die die Antworten brauchen (spart Platz im Fallback-Speicher)."""
    return {
        "team1": {k: (m.get("team1") or {}).get(k) for k in ("teamName", "shortName")},
        "team2": {k: (m.get("team2") or {}).get(k) for k in ("teamName", "shortName")},
        "matchIsFinished": m.get("matchIsFinished"),
        "matchDateTimeUTC": m.get("matchDateTimeUTC"),
        "matchResults": m.get("matchResults") or [],
        **({"goals": goals} if goals else {}),
    }


def stale_note(at: datetime) -> str:
    """'Stand von 14:05 Uhr' bzw. 'Stand vom 18.12. 14:05 Uhr' (Ortszeit)."""
    import os
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(os.environ.get("TZ", "Europe/Berlin"))
    except Exception:
        tz = timezone.utc
    loc = at.astimezone(tz)
    if loc.date() == datetime.now(tz).date():
        return f"Stand von {loc:%H:%M} Uhr"
    return f"Stand vom {loc:%d.%m.} {loc:%H:%M} Uhr"
_TEAM_STOP_WORDS = {
    "der", "die", "das", "und", "von", "für", "aus", "bei", "dem", "den",
    "des", "ein", "eine", "rot", "blau", "wei", "spvgg",
    # Alltagswörter, die auch Vereinsnamen sind („Essen Katzen Mäuse?“, Probelauf 21.12.)
    "essen", "weiss", "weiß", "union", "sport", "verein", "kickers", "fortuna", "viktoria", "jahn",
}


class FootballProvider:
    BASE = "https://api.openligadb.de"

    LEAGUES = [
        ("bl1", "1. Bundesliga"),
        ("bl2", "2. Bundesliga"),
        ("bl3", "3. Liga"),
    ]

    # Klassenweiter Cache für das aufgelöste Saisonjahr (siehe _resolve_season_year) —
    # vermeidet einen zusätzlichen Sondierungs-Request bei jeder Anfrage.
    _season_cache: dict[str, tuple[float, int]] = {}
    _SEASON_CACHE_TTL = 3600  # 1h
    FRESH_S = 60              # so lange gilt ein Abruf als aktuell: Folgefragen brauchen keinen neuen
    _down_until = 0.0         # Dienst nicht erreichbar → so lange gleich den letzten Stand nehmen

    # Erkennungsmuster für Fußball-Anfragen
    _PATTERN = re.compile(
        r"\b(tabellenplatz|tabellenstand|tabelle|bundesliga|2\.\s*bundesliga"
        r"|3\.\s*liga|spielergebnis|letztes\s+spiel|nächstes\s+spiel|auf\s+welche[mn]\s+platz"
        r"|punktestand|liga\s+platz|wie\s+steht|wer\s+hat\s+gewonnen"
        r"|aufstieg|abstieg|meister|spieltag|fußball|fussball"
        r"|wie\s+hat.*gespielt|ergebnis|wie\s+(?:lief|war)\s+das\s+spiel"
        r"|torschütze|tore|gewonnen|verloren|unentschieden|ausgegangen|ergebnisse)\b",
        re.IGNORECASE,
    )

    _MATCH_RESULT_PATTERN = re.compile(
        r"\b(wie\s+hat|wie\s+(?:lief|war)|ergebnis|ergebnisse|letztes?\s+spiel"
        r"|gespielt|gewonnen|verloren|unentschieden|tore|torschütze|ausgegangen)\b",
        re.IGNORECASE,
    )

    # Frage nach dem Spieltag allgemein ("Wie ist Fußball heute ausgegangen?",
    # "Ergebnisse von gestern") statt nach einem Verein oder der Tabelle.
    _DAY_RESULTS_PATTERN = re.compile(
        r"\b(ausgegangen|ergebnisse?|spielergebnisse|gespielt|wer\s+hat\s+gewonnen"
        r"|wie\s+(?:lief|läuft|war|steht\s+es)|heute|gestern|gerade|live)\b",
        re.IGNORECASE,
    )
    _TABLE_PATTERN = re.compile(r"\b(tabelle\w*|platz|punkte\w*|aufstieg|abstieg|meister)\b", re.IGNORECASE)

    _NOT_FOOTBALL = re.compile(r"\b(?:ich|wir|du)\b.{0,30}\bfu(?:ß|ss)ball\s+(?:spielen|gespielt|trainieren)\b"
                               # „Wie lange fährt man nach Berlin?“ ist keine Frage nach Union Berlin
                               r"|\bwie\s+(?:lange|weit)\b.{0,40}\b(?:nach|bis|von)\b|\b(?:fahr\w*|fährt|flieg\w*|fliegt|flug|zug|bahn|stau|reise\w*|angekommen|wohn\w*|hotel\w*|urlaub|tanken|laden|auto|akku)\b",
                               re.IGNORECASE)
    _NEXT_MATCH_PATTERN = re.compile(r"\b(?:gegen\s+wen|wann\s+spiel\w*|nächste[sn]?\s+spiel\w*|anpfiff|spielt\s+\w+\s+als\s+nächstes)\b",
                                     re.IGNORECASE)

    # „Wie viele Tore hat Harry Kane geschossen?“ brachte die Tabelle der 2. Liga
    _SCORER = re.compile(r"\bwie\s*viele\s+(?:tore|treffer)\s+hat\s+(?P<p>.+?)(?:\s+(?:schon|bisher|bis\s+jetzt|diese\s+saison|in\s+dieser\s+saison|geschossen|gemacht|erzielt))*\s*\??\s*$", re.IGNORECASE)
    _TOP_SCORER = re.compile(r"\btorschützenkönig\w*|\btorjäger\w*|\bwer\s+hat\b.*\bmeisten\s+tore\b", re.IGNORECASE)
    _SCHEDULE = re.compile(r"\b(?:welche|was\s+für)\s+(?:fußball\s*)?spiele\b.*\b(?:wochenende|heute|morgen|freitag|samstag|sonntag|spieltag)\b|\bwer\s+spielt\s+(?:am\s+|an\s+)?(?:zweiten\s+weihnachts(?:feier)?tag|silvester|wochenende|heute|morgen|freitag|samstag|sonntag)\b", re.IGNORECASE)
    _NEXT_ANY = re.compile(r"\bnächste\w*\s+(?:bundesliga\s*-?|fußball\s*-?)?(?:spiel|spieltag|partie)\b", re.IGNORECASE)
    # „Gibt es heute Fußball?“, „Hat es heute Bundesliga gegeben?“, „Wann ist Winterpause?“ ergaben die Tabelle oder Erfundenes
    _ANY_TODAY = re.compile(r"\b(?:gibt|gab|kommt|läuft|lief|war|ist|hat|spielen)\b.*\b(?:heute|morgen|wochenende|samstag|sonntag|freitag)\b.*\b(?:bundesliga|fu(?:ß|ss)ball)\b", re.IGNORECASE)
    _BREAK = re.compile(r"\b(?:winterpause|rückrunde)\b(?!.*\b(?:schul\w*|kita|kindergarten|betrieb)\b)", re.IGNORECASE)
    _FATE = re.compile(r"\b(?:steigt|steigen|absteigen|aufsteigen|abstiegs\w*|aufstiegs\w*|klassenerhalt|relegation|(?:wird|werden)\s+.{2,30}\s+meister)\b", re.IGNORECASE)
    # Trainer, Stadion und Wechsel stehen nicht in den Ligadaten
    _NOT_IN_DATA = re.compile(r"\b(?:\w*trainer\w*|stadion\w*|kapitän\w*|torwart|transfer\w*|gewechselt|wechselt|verletzt\w*|kader|aufstellung|gegründet|präsident\w*)\b", re.IGNORECASE)
    _NOT_SCHEDULE = re.compile(r"\b(?:brett\w*|karten\w*|kinder\w*|app|steam|konsole|playstation|musik|film|theater)\b", re.IGNORECASE)

    @staticmethod
    def _local(m: dict) -> datetime | None:
        import os
        from zoneinfo import ZoneInfo
        try:
            return datetime.fromisoformat(str(m["matchDateTimeUTC"]).replace("Z", "+00:00")).astimezone(ZoneInfo(os.environ.get("TZ") or "Europe/Berlin"))
        except (KeyError, ValueError):
            return None

    def _own_league(self) -> tuple[str, str]:
        """Liga des Lieblingsvereins aus den Einstellungen, sonst die 1. Bundesliga."""
        try:
            from app.services.integration_config_service import IntegrationConfigService
            liga = (IntegrationConfigService().get_config() or {}).get("liga") or {}
            team = self.detect_team_in_query(str(liga.get("favorite_team_name") or "")) if liga.get("favorite_team_name") else None
            league = str((team or {}).get("league_id") or (liga.get("leagues") or [""])[0]).lower()
            return next((x for x in self.LEAGUES if x[0] == league), self.LEAGUES[0])
        except Exception:  # noqa: BLE001
            return self.LEAGUES[0]

    def _scorers(self, query: str) -> dict[str, Any] | None:
        """Torjäger der drei Ligen. Namen stehen dort als „H. Kane“ oder „Harry Kane“."""
        year = self._resolve_season_year()
        m = self._SCORER.search(query)
        name = re.sub(r"^(?:der|die|denn|eigentlich)\s+", "", (m["p"] if m else "").strip(), flags=re.IGNORECASE)
        source = {"title": "Torjäger", "url": "https://www.openligadb.de/", "is_stable": False}
        if not name:
            league = self._detect_league(query)
            rows = sorted(self._get_list(f"getgoalgetters/{league[0]}/{year}", timeout=6) or [], key=lambda r: -int(r.get("goalCount") or 0))[:3]
            if not rows:
                return {**source, "snippet": f"Die Torjägerliste der {league[1]} ist gerade nicht abrufbar."}
            return {**source, "snippet": f"In der {league[1]} führt {rows[0]['goalGetterName']} mit {rows[0]['goalCount']} Toren"
                    + (", dahinter " + " und ".join(f"{r['goalGetterName']} mit {r['goalCount']}" for r in rows[1:]) if rows[1:] else "") + "."}
        words = name.lower().split()
        answered = False
        for league in self.LEAGUES:
            rows = self._get_list(f"getgoalgetters/{league[0]}/{year}", timeout=6)
            answered = answered or bool(rows)
            for r in rows or []:
                known = str(r.get("goalGetterName") or "").lower().replace(".", "").split()
                if known and known[-1] == words[-1] and (len(words) < 2 or len(known) < 2 or known[0][0] == words[0][0]):
                    n = int(r.get("goalCount") or 0)
                    return {**source, "snippet": f"{r['goalGetterName']} hat in dieser Saison {n} {'Tor' if n == 1 else 'Tore'} in der {league[1]} geschossen, laut OpenLigaDB."}
        return {**source, "snippet": f"{name} finde ich in dieser Saison nicht unter den Torschützen der drei deutschen Profiligen."} if answered else None

    def _schedule(self, query: str) -> dict[str, Any] | None:
        from datetime import date as date_, timedelta
        low, league = query.lower(), self._detect_league(query)
        whole = bool(self._NEXT_ANY.search(query))
        rows = sorted(((at, m) for m in self._fetch_matchdata(league[0], self._resolve_season_year()) or [] if (at := self._local(m))), key=lambda x: x[0])
        if not rows:
            return None
        today = datetime.now(rows[0][0].tzinfo).date()
        monday = today - timedelta(days=today.weekday())
        names = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
        wd = next((i for i, n in enumerate(names) if n in low), None)
        if re.search(r"\bzweite\w*\s+(?:weihnachts)?(?:feier)?tag\b", low):
            days, label = {date_(today.year, 12, 26)}, "Am zweiten Weihnachtstag"
        elif "silvester" in low:
            days, label = {date_(today.year, 12, 31)}, "An Silvester"
        elif "morgen" in low:
            days, label = {today + timedelta(days=1)}, "Morgen"
        elif "heute" in low:
            days, label = {today}, "Heute"
        elif wd is not None:
            days, label = {today + timedelta(days=(wd - today.weekday()) % 7)}, f"Am {names[wd].capitalize()}"
        else:
            days, label = {monday + timedelta(days=i) for i in (4, 5, 6)}, "Am Wochenende"
        short = lambda m, k: str((m.get(k) or {}).get("shortName") or (m.get(k) or {}).get("teamName") or "?")  # noqa: E731
        hits = [(at, m) for at, m in rows if at.date() in days]
        source = {"title": f"Spiele {league[1]}", "url": "https://www.openligadb.de/", "is_stable": False}
        if whole:
            ahead = [(at, m) for at, m in rows if at > datetime.now(at.tzinfo)]
            if not ahead:
                return {**source, "snippet": f"In der {league[1]} steht gerade kein Spiel mehr im Plan."}
            at, m = ahead[0]
            return {**source, "snippet": f"Das nächste Spiel der {league[1]}: {names[at.weekday()].capitalize()}, {at:%d.%m.}, um {at:%H:%M} Uhr, {short(m, 'team1')} gegen {short(m, 'team2')}."}
        if hits:
            show = [f"{names[at.weekday()].capitalize()} {at:%H:%M} Uhr {short(m, 'team1')} gegen {short(m, 'team2')}" for at, m in hits[:5]]
            more = f" Dazu noch {len(hits) - 5} weitere." if len(hits) > 5 else ""
            return {**source, "snippet": f"{label} in der {league[1]}: {', '.join(show)}.{more}"}
        nxt = next(((at, m) for at, m in rows if at.date() > max(days)), None)
        after = f" Weiter geht es am {names[nxt[0].weekday()].capitalize()}, {nxt[0]:%d.%m.}, mit {short(nxt[1], 'team1')} gegen {short(nxt[1], 'team2')}." if nxt else ""
        return {**source, "snippet": f"{label} ist in der {league[1]} spielfrei.{after}"}

    _WHO_SCORED = re.compile(r"\bwer\s+hat\b.*\b(?:die\s+tore|das\s+tor|getroffen)\b|\bwer\s+hat\s+(?:für\s+.+\s+)?getroffen\b|\btorschützen\b", re.IGNORECASE)

    def _goals(self, query: str) -> dict[str, Any] | None:
        """„Wer hat die Tore geschossen?“ — zum letzten Spiel des genannten Vereins."""
        words = self._extract_team_words(query)
        source = {"title": "Torschützen", "url": "https://www.openligadb.de/", "is_stable": False}
        if not self.detect_team_in_query(query):
            return {**source, "snippet": "Für welches Spiel? Sag mir den Verein dazu."}
        for league_id, _name in self.LEAGUES:
            rows = [(at, m) for m in self._fetch_matchdata(league_id, self._resolve_season_year()) or [] if m.get("matchIsFinished") and (at := self._local(m))
                    and any(self._match_team([m.get(k) or {}], words) for k in ("team1", "team2"))]
            if not rows:
                continue
            at, m = max(rows, key=lambda x: x[0])
            a, b = ((m.get(k) or {}).get("shortName") or (m.get(k) or {}).get("teamName") for k in ("team1", "team2"))
            scored, x, y = [], 0, 0
            for name, minute, s1, s2, own in _slim_match(m).get("goals") or []:
                side = a if (s1 or 0) > x else b
                x, y = s1 or 0, s2 or 0
                if name:
                    scored.append(f"{name}{f' ({minute}.)' if minute else ''}{' per Eigentor' if own else ''} für {side}")
            if not scored:
                return {**source, "snippet": f"Die Torschützen von {a} gegen {b} am {at:%d.%m.} sind bei OpenLigaDB nicht eingetragen."}
            return {**source, "snippet": f"{a} gegen {b} am {at:%d.%m.}: {', '.join(scored[:8])}."}
        return None

    def _last_day(self, query: str) -> dict[str, Any] | None:
        """Ergebnisse des letzten Spieltags. Ohne Liga-Modul kam auf „Hat gestern jemand gewonnen?“ die Tabelle."""
        from datetime import timedelta
        league = self._detect_league(query)
        rows = sorted(((at, m) for m in self._fetch_matchdata(league[0], self._resolve_season_year()) or [] if m.get("matchIsFinished") and (at := self._local(m))), key=lambda x: x[0])
        if not rows:
            return None
        day = rows[-1][0].date()
        if re.search(r"\bletzte\w*|\bvergangene\w*", query, re.IGNORECASE):       # der ganze Spieltag, meist Freitag bis Sonntag
            rows = [(at, m) for at, m in rows if at.date() > day - timedelta(days=4)]
            whole = True
        else:
            rows, whole = [r for r in rows if r[0].date() == day], False
        today = datetime.now(rows[-1][0].tzinfo).date()
        out = []
        for _, m in rows:
            res = m.get("matchResults") or []
            final = next((r for r in res if r.get("resultTypeID") == 2), res[0] if res else None)
            if final:
                out.append(f"{(m.get('team1') or {}).get('shortName')} gegen {(m.get('team2') or {}).get('shortName')} {final.get('pointsTeam1')}:{final.get('pointsTeam2')}")
        if not out:
            return None
        if whole:
            return {"snippet": f"Der letzte Spieltag der {league[1]}: {', '.join(out[:10])}.", "title": f"Ergebnisse {league[1]}", "url": "https://www.openligadb.de/", "is_stable": False}
        asked = "Gestern" if "gestern" in query.lower() else "Heute"
        head = "" if day == (today - timedelta(days=1) if asked == "Gestern" else today) else f"{asked} gab es in der {league[1]} keine Spiele. "
        return {"snippet": f"{head}{'Zuletzt, am ' + f'{day.day}.{day.month}.' if head else asked}: {', '.join(out[:6])}.", "title": f"Ergebnisse {league[1]}", "url": "https://www.openligadb.de/", "is_stable": False}

    def _fate(self, query: str) -> dict[str, Any] | None:
        """„Steigt St. Pauli ab?“ — Platz und Abstand, keine Vorhersage."""
        words, year = self._extract_team_words(query), self._resolve_season_year()
        for league_id, league_name in self.LEAGUES:
            table = self._fetch_table(league_id, year) or []
            entry = self._match_team(table, words) if len(table) >= 16 else None
            if not entry:
                continue
            rank, pts = table.index(entry) + 1, int(entry.get("points") or 0)
            down = 16                                # Relegation; in der 3. Liga steigen ab Platz 17 vier ab
            if league_id == "bl3":
                down = 17
            up = bool(re.search(r"\bauf\W*$|aufst\w*|aufsteig\w*", query, re.IGNORECASE)) and league_id != "bl1"
            count = lambda n: "1 Punkt" if n == 1 else f"{n} Punkte"  # noqa: E731
            head = f"Das steht noch nicht fest. {entry.get('shortName') or entry.get('teamName')} ist mit {count(pts).replace('Punkte', 'Punkten')} auf Platz {rank} der {league_name}"
            title = bool(re.search(r"\bmeister\b", query, re.IGNORECASE))
            if title:
                gap = int(table[0].get("points") or 0) - pts
                tail = f", {count(pts - int(table[1].get('points') or 0))} vor Platz 2" if rank == 1 else f", {count(gap)} hinter {table[0].get('shortName') or table[0].get('teamName')}"
            elif up:
                gap = int(table[2].get("points") or 0) - pts
                tail = ", das wäre ein Aufstiegs- oder Relegationsplatz" if rank <= 3 else f", {count(gap)} hinter Platz 3"
            elif rank >= down:
                tail = f", {count(int(table[down - 2].get('points') or 0) - pts)} hinter dem rettenden Platz {down - 1}"
            else:
                tail = f", {count(pts - int(table[down - 1].get('points') or 0))} vor Platz {down}"
            return {"snippet": f"{head}{tail}.", "title": f"{league_name} Tabelle", "url": "https://www.openligadb.de/", "is_stable": False,
                    "card": self._table_card(table, f"{league_name} {year}/{str(year + 1)[2:]}", rank)}
        return None

    # „Wie viele Einwohner hat Kiel?“ nannte den Tabellenplatz, „Ich habe im Lotto gewonnen“ die Tabelle der 2. Liga
    _CITY = re.compile(r"\b(?:\w*hauptstadt|stadt|mauer(?:fall)?|flughafen|museum|konzert\w*|restaurant\w*|einwohner\w*|bürgermeister\w*|bevölkerung|leute\s+(?:wohnen|leben)|bundesland|postleitzahl|vorwahl|sehenswürdigkeit\w*|altstadt|hafen|geschichte|liegt|gegründet|wie\s+groß\s+ist)\b", re.IGNORECASE)
    # „Wie steht der DAX?“ und die Weltmeisterschaft brachten die Tabelle der 2. Bundesliga
    _ELSEWHERE = re.compile(r"\b(?:dax|dow\s+jones|nasdaq|bitcoin\w*|ethereum|krypto\w*|aktien?\w*|börse\w*|goldpreis|euro-?kurs|dollar\w*|ölpreis\w*|wm|em|\w*weltmeister\w*|\w*europameister\w*|nationalmannschaft|nationalelf|olympia\w*|formel\s*(?:1|eins)|tennis|handball|oscar\w*|nobelpreis\w*|wahl\w*)\b", re.IGNORECASE)
    _OWN_LUCK = re.compile(r"\b(?:lotto\w*|lotterie|los|gewinnspiel|tombola|quiz|kartenspiel|schach|wette|geld|euro|schlüssel|handy|portemonnaie|geduld|lust|kilo)\b.*\b(?:gewonnen|verloren)\b"
                           r"|\b(?:gewonnen|verloren)\b.*\b(?:lotto\w*|lotterie|gewinnspiel|tombola)\b|^\W*(?:erika\W+)?(?:(?:ganz\s+|sehr\s+)?gut\W+|ja\W+|leider\W+)*(?:ich|wir|mein\w*)\b(?!.*\?).*\b(?:gewonnen|verloren)\b", re.IGNORECASE)

    def can_handle(self, query: str) -> bool:
        if self._NOT_IN_DATA.search(query) or self._ELSEWHERE.search(query):
            return False
        if re.search(r"\bwie\s*viel\b.*\b(?:ich|wir)\b.*\b(?:gewonnen|verloren)\b", query, re.IGNORECASE):
            return False                     # Lotto, Kilo, Geld
        if (self._CITY.search(query) or self._OWN_LUCK.search(query)) and not re.search(r"\b(?:tabelle|bundesliga|fu(?:ß|ss)ball|spieltag|verein|tore|abstieg\w*|aufstieg\w*)\b", query, re.IGNORECASE):
            return False
        if re.search(r"\bmein\w*\s+(?:punkte\w*|platz|ergebnis)\b", query, re.IGNORECASE):
            return False                     # „Was ist mein Punktestand?“ im Quiz
        if self._WHO_SCORED.search(query) or football_facts.wanted(query):
            return True
        if (self._ANY_TODAY.search(query) or self._BREAK.search(query)) and not self._NOT_SCHEDULE.search(query):
            return not re.search(r"\b(?:ich|wir)\b.*\b(?:spielen|gespielt|training)\b", query, re.IGNORECASE)
        if self._SCHEDULE.search(query) and not self._NOT_SCHEDULE.search(query) or self._TOP_SCORER.search(query):
            return True
        if re.search(r"\bnächste\w*\s+(?:bundesliga|fußball)", query, re.IGNORECASE):
            return True
        if self._NOT_FOOTBALL.search(query):
            return False
        if self._PATTERN.search(query):
            return True
        if self._NEXT_MATCH_PATTERN.search(query):
            # Fehlt eine Liga in der Vereinsliste (Ausfall beim Abruf), trotzdem im Spielplan nachsehen
            return self.detect_team_in_query(query) is not None or bool(
                re.search(r"\b(?i:wann|gegen\s+wen)\s+(?i:spielt|spielen)\s+(?:(?i:der|die|das)\s+)?(?-i:[A-ZÄÖÜ1])", query))
        # Auch handeln wenn ein bekannter Vereinsname im Query vorkommt
        team = self.detect_team_in_query(query)
        if team is not None and football_facts.about_team(query):
            return True
        if team is not None and re.search(r"\b(?:in|nach|bis|aus|bei|von)\s+[\wäöüß-]+\W*$", query, re.IGNORECASE):
            return False                     # „und nach Kiel?“, „der Fernsehturm in Berlin“ meinen die Stadt
        return team is not None

    def search(self, query: str) -> dict[str, Any] | None:
        """
        Gibt ein dict mit 'snippet', 'title', 'url', 'is_stable' zurück
        oder None wenn kein Treffer.

        Ist OpenLigaDB gerade nicht erreichbar, antwortet der Provider mit dem
        zuletzt abgerufenen Stand und sagt dazu, von wann der ist.
        """
        self._stale_at = None
        result = self._search(query)
        if result and self._stale_at and football_facts.played_since(self, self._stale_at):
            note = stale_note(self._stale_at)
            snippet = (result.get("snippet") or "").rstrip()
            result["snippet"] = f"{snippet} ({note}, die Fußball-Daten sind gerade nicht abrufbar.)"
            result["stale_at"] = self._stale_at.isoformat()
            card = result.get("card")
            if isinstance(card, dict) and card.get("title"):
                card["title"] = f"{card['title']} · {note}"
        return result

    def _search(self, query: str) -> dict[str, Any] | None:
        if self._TOP_SCORER.search(query) or self._SCORER.search(query) and self.detect_team_in_query(query) is None:
            return self._scorers(query)
        if self._WHO_SCORED.search(query):
            return self._goals(query)
        if fact := football_facts.answer(self, query):
            return fact
        if football_facts.wanted(query) and re.search(r"\bwann\b", query, re.IGNORECASE):
            return self._schedule(f"nächstes Spiel {self._detect_league(query)[1]}")
        if self._BREAK.search(query):
            hit = self._schedule("nächstes Bundesligaspiel" if "bundesliga" in query.lower() else "nächstes Spiel")
            return hit and {**hit, "snippet": "Gespielt wird wieder nach der Pause. " + hit["snippet"]}
        if self._FATE.search(query) and (team := self.detect_team_in_query(query)) and (fate := self._fate(query)):
            return fate
        if self._ANY_TODAY.search(query) and not self._TABLE_PATTERN.search(query) and self.detect_team_in_query(query) is None:
            if re.search(r"\bhat\b|\bgab\b|\blief\b|\bwar\b", query, re.IGNORECASE) and (day := self._day_results(query)):
                return day
            return self._schedule(query)
        if re.search(r"\b(?:letzte\w*|vergangene\w*)\s+(?:spieltag|wochenende)\b", query, re.IGNORECASE) and self.detect_team_in_query(query) is None and (last := self._last_day(query)):
            return last
        if self._SCHEDULE.search(query) or self._NEXT_ANY.search(query) and self.detect_team_in_query(query) is None:
            return self._schedule(query)
        # Spieltag allgemein → dieselben Daten wie die Liga-Seite des Displays
        if (self._DAY_RESULTS_PATTERN.search(query) and not self._TABLE_PATTERN.search(query)
                and self.detect_team_in_query(query) is None):
            day = self._day_results(query)
            if day:
                return day
            if re.search(r"\b(?:gewonnen|ausgegangen|ergebnis\w*|gespielt|gestern)\b", query, re.IGNORECASE) and (last := self._last_day(query)):
                return last
            if re.search(r"\b(?:heute|gerade|live|steht\s+es)\b", query, re.IGNORECASE) and (plan := self._schedule("heute")):
                return plan             # sonst kam die Tabelle
            if re.search(r"\bwer\s+hat\b.*\bgewonnen\b", query, re.IGNORECASE):
                return {"snippet": "Ergebnisse habe ich dazu gerade keine.", "title": "Ergebnisse", "url": "https://www.openligadb.de/", "is_stable": False}

        season_year = self._resolve_season_year()
        team_words = self._extract_team_words(query)

        # „Gegen wen / wann spielt Darmstadt?“ → nächstes Spiel
        if self._NEXT_MATCH_PATTERN.search(query):
            for league_id, league_name in self.LEAGUES:
                result = self._next_match(team_words, league_id, season_year, league_name)
                if result:
                    return result
            return None

        # Spielergebnis-Anfragen zuerst versuchen
        if self._MATCH_RESULT_PATTERN.search(query):
            for league_id, league_name in self.LEAGUES:
                result = self._last_match_result(team_words, league_id, season_year, league_name)
                if result:
                    return result

        # Alle Ligen durchsuchen, ersten Treffer zurückgeben
        for league_id, league_name in self.LEAGUES:
            table = self._fetch_table(league_id, season_year)
            if not table:
                continue
            entry = self._match_team(table, team_words)
            if entry:
                rank = table.index(entry) + 1
                name = entry.get("teamName", "Unbekannt")
                points = entry.get("points", "?")
                wins = entry.get("won", entry.get("wins", "?"))
                draws = entry.get("draw", entry.get("draws", "?"))
                losses = entry.get("lost", entry.get("losses", "?"))
                goals = entry.get("goals", "?")
                opp = entry.get("opponentGoals", "?")
                snippet = (
                    f"{name} steht auf Platz {rank} in der "
                    f"{league_name} ({season_year}/{season_year + 1}). "
                    f"{points} Punkte, {wins} Siege, {draws} Unentschieden, {losses} Niederlagen. "
                    f"Tore: {goals}:{opp}."
                )
                return {
                    "snippet": snippet,
                    "title": f"{name} — {league_name} Tabelle",
                    "url": "https://www.openligadb.de/",
                    "is_stable": False,
                    "team_name": name,
                    "league_id": league_id,
                    "card": self._table_card(table, f"{league_name} {season_year}/{str(season_year + 1)[2:]}", rank),
                }

        # Kein Team gefunden — allgemeine Tabellenanfrage?
        league_id, league_name = self._detect_league(query)
        table = self._fetch_table(league_id, season_year)
        if table:
            # Die Tabelle wird angezeigt (App-Karte, Display-Liga-Ansicht), nicht
            # vorgelesen: gesprochen wird nur, wer vorne liegt.
            top = table[0]
            asked = re.search(r"\bplatz\s+(\d{1,2})\b|\b(?P<l>letzte[nrms]?\s+platz|letzter|tabellenende|tabellenletzte[nr]?|schlusslicht|tabellenletzter?)\b", query, re.IGNORECASE)
            rank = len(table) if asked and asked["l"] else int(asked[1]) if asked and asked[1] else 0
            if 1 < rank <= len(table) and not re.search(r"\bmal\b", query):
                e = table[rank - 1]
                snippet = f"{'Letzter' if rank == len(table) else f'Auf Platz {rank}'} in der {league_name} ist {e.get('teamName', '?')} mit {e.get('points', '?')} Punkten."
            else:
                snippet = (
                    f"Hier ist die Tabelle der {league_name}. Vorne liegt "
                    f"{top.get('teamName', '?')} mit {top.get('points', '?')} Punkten."
                )
            return {
                "snippet": snippet,
                "title": f"{league_name} Tabelle",
                "url": "https://www.openligadb.de/",
                "is_stable": False,
                "card": self._table_card(table, f"{league_name} {season_year}/{str(season_year + 1)[2:]}"),
            }

        return None

    @staticmethod
    def _table_card(table: list[dict], title: str, highlight: int | None = None) -> dict[str, Any]:
        """Tabelle als Anzeige-Karte für die App (generisches Tabellenformat)."""
        rows = []
        for i, e in enumerate(table, start=1):
            goals, opp = e.get("goals"), e.get("opponentGoals")
            rows.append([
                str(i),
                str(e.get("shortName") or e.get("teamName") or "?"),
                str(e.get("matches", "")),
                f"{goals}:{opp}" if goals is not None and opp is not None else "",
                str(e.get("points", "")),
            ])
        card: dict[str, Any] = {"type": "table", "title": f"Tabelle {title}",
                                "columns": ["#", "Verein", "Sp", "Tore", "Pkt"], "rows": rows}
        if highlight:
            card["highlight"] = highlight - 1
        return card

    @staticmethod
    def _day_results(query: str) -> dict[str, Any] | None:
        try:
            from app.modules.liga.context import results_answer
            from app.services.integration_config_service import IntegrationConfigService
            text = results_answer(IntegrationConfigService().get_config() or {}, query)
        except Exception:
            return None
        if not text:
            return None
        return {"snippet": text, "title": "Fußball-Ergebnisse",
                "url": "https://www.openligadb.de/", "is_stable": False}

    # ── Team-Cache ───────────────────────────────────────────────────────────

    @staticmethod
    def _team_keywords(name: str, short: str) -> list[str]:
        words = re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", name + " " + short)
        return [w.lower() for w in words if w.lower() not in _TEAM_STOP_WORDS]

    def _load_teams_cache(self) -> dict | None:
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                raw = read_state(conn, _TEAMS_CACHE_KEY)
            if not raw or raw.get("season") != self._resolve_season_year():
                return None
            age = datetime.now(timezone.utc) - datetime.fromisoformat(raw["cached_at"])
            if raw.get("partial") and age.total_seconds() > 600:
                return None
            return raw.get("keywords") if age.days <= 7 else None
        except Exception:
            return None

    def _refresh_teams_cache(self) -> dict:
        season = self._resolve_season_year()
        keywords: dict[str, dict] = {}
        missing: set[str] = set()
        for league_id, league_name in self.LEAGUES:
            table = self._fetch_table(league_id, season)
            if not table:
                missing.add(league_id)
                continue
            for entry in table:
                name = (entry.get("teamName") or "").strip()
                short = (entry.get("shortName") or "").strip()
                info = {"name": name, "short": short,
                        "league_id": league_id, "league_name": league_name}
                for kw in self._team_keywords(name, short):
                    # Längeres Keyword gewinnt (spezifischer)
                    if kw not in keywords or len(kw) > len(max(keywords, key=len, default="")):
                        keywords[kw] = info
        if not keywords:
            return keywords  # Ausfall: alten Cache nicht mit einem leeren überschreiben
        try:
            from app.database.db import get_connection, read_state, write_state
            with get_connection() as conn:
                if missing:
                    # Liga gerade nicht abrufbar (16.12.: nur 3. Liga im Cache, eine Woche lang
                    # kein Darmstadt/Bayern) → alte Einträge behalten, in zehn Minuten neu versuchen
                    old = (read_state(conn, _TEAMS_CACHE_KEY) or {}).get("keywords") or {}
                    for kw, info in old.items():
                        if (info or {}).get("league_id") in missing:
                            keywords.setdefault(kw, info)
                write_state(conn, _TEAMS_CACHE_KEY, {
                    "season": season,
                    "cached_at": datetime.now(timezone.utc).isoformat(),
                    "keywords": keywords,
                    "partial": bool(missing),
                })
        except Exception:
            pass
        return keywords

    def _get_teams(self) -> dict:
        teams = self._load_teams_cache() or self._refresh_teams_cache()
        if teams:
            return teams
        # Kein Abruf möglich: lieber einen älteren Vereins-Cache (auch aus der
        # Vorsaison) nutzen, als Vereinsnamen gar nicht mehr zu erkennen.
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                raw = read_state(conn, _TEAMS_CACHE_KEY)
            return (raw or {}).get("keywords") or {}
        except Exception:
            return {}

    def detect_team_in_query(self, query: str) -> dict | None:
        """Findet den am besten passenden Verein im Query via Team-Cache."""
        teams = self._get_teams()
        if not teams:
            return None
        q = query.lower()
        best: dict | None = None
        best_len = 0
        for kw, info in teams.items():
            if kw in _TEAM_STOP_WORDS:
                continue   # auch in älteren Caches („essen“)
            if re.search(r"\b" + re.escape(kw) + r"\b", q) and len(kw) > best_len:
                best_len = len(kw)
                best = info
        return best

    # ── Interne Hilfsmethoden ────────────────────────────────────────────────

    def _resolve_season_year(self) -> int:
        """Aktuelles Saison-Startjahr — probiert das laufende Kalenderjahr und
        fällt nur zurück aufs Vorjahr, wenn dafür noch keine Tabelle existiert.

        Ersetzt die frühere feste August-Stichtag-Logik (now.month >= 8): die
        hinkte der Realität hinterher, sobald eine neue Saison schon früher
        veröffentlicht wurde, und lieferte dann wochenlang noch die fertige
        Tabelle der abgelaufenen Saison (gleicher Fix wie in
        openligadb_liga._season_years_to_try, hier dupliziert weil dieser
        Provider dieselbe API eigenständig anspricht, für konsistente
        Ergebnisse zwischen Sprachsuche und Display). Ergebnis wird 1h
        gecacht, um nicht bei jeder Anfrage einen zusätzlichen Sondierungs-
        Request auszulösen."""
        import time as _time
        cached = FootballProvider._season_cache.get("y")
        if cached and (_time.time() - cached[0]) < FootballProvider._SEASON_CACHE_TTL:
            return cached[1]
        candidate = datetime.now().year
        year = candidate if self._fetch_table(self.LEAGUES[0][0], candidate) else candidate - 1
        FootballProvider._season_cache["y"] = (_time.time(), year)
        return year

    @staticmethod
    def _extract_team_words(query: str) -> list[str]:
        """Extrahiert bedeutsame Wörter für den Team-Abgleich."""
        stopwords = {
            "wie", "was", "wer", "wo", "wann", "auf", "ist", "sind", "hat",
            "haben", "steht", "stehen", "der", "die", "das", "den", "dem",
            "aktuell", "aktuelle", "aktueller", "gerade", "derzeit", "platz",
            "tabellenplatz", "liga", "bundesliga", "tabelle", "spieltag",
            "gegen", "wen", "spielt", "spielen", "spiel", "nächste", "nächstes", "nächsten", "anpfiff",
            "als", "welchem", "welchen", "zuletzt", "letzte", "letztes", "gespielt",
        }
        words = re.findall(r"[A-Za-zÄÖÜäöüß0-9]{2,}", query)
        return [w.lower() for w in words if w.lower() not in stopwords and len(w) >= 3]

    @staticmethod
    def _match_team(table: list[dict], query_words: list[str]) -> dict | None:
        """Findet das Team mit den meisten übereinstimmenden Wörtern."""
        best: dict | None = None
        best_score = 0
        for entry in table:
            name = (entry.get("teamName") or "").lower()
            short = (entry.get("shortName") or "").lower()
            combined = name + " " + short
            score = sum(1 for w in query_words if w in combined)
            if score > best_score:
                best_score = score
                best = entry
        return best if best_score > 0 else None

    def _detect_league(self, query: str) -> tuple[str, str]:
        """Erkennt welche Liga angefragt wird, sonst die eigene (Lieblingsverein) oder die 1. Bundesliga."""
        q = query.lower()
        for i, number in enumerate((r"(?<!\d)1\.|erste[nr]?", r"(?<!\d)2\.|zweite[nr]?", r"(?<!\d)3\.|dritte[nr]?")):
            if re.search(rf"(?:{number})\s*(?:fußball\s*-?)?(?:bundes)?liga\b", q):
                return self.LEAGUES[i]
        if "bundesliga" in q:
            return self.LEAGUES[0]
        return self._own_league()

    def _next_match(self, team_words: list[str], league_id: str, season_year: int,
                    league_name: str) -> dict[str, Any] | None:
        """Nächstes noch nicht beendetes Spiel des Vereins."""
        matches = self._fetch_matchdata(league_id, season_year)
        if not isinstance(matches, list):
            return None
        now = datetime.now(timezone.utc).isoformat()[:19]

        def has_team(m: dict) -> bool:
            return any(self._match_team([{"teamName": (m.get(k) or {}).get("teamName", ""),
                                          "shortName": (m.get(k) or {}).get("shortName", "")}], team_words)
                       for k in ("team1", "team2"))
        upcoming = sorted((m for m in matches if not m.get("matchIsFinished") and has_team(m)
                           and str(m.get("matchDateTimeUTC") or "")[:19] >= now[:10]),
                          key=lambda m: m.get("matchDateTimeUTC") or "")
        if not upcoming:
            return None
        m = upcoming[0]
        t1, t2 = (m.get("team1") or {}).get("teamName", "?"), (m.get("team2") or {}).get("teamName", "?")
        when = ""
        try:
            from zoneinfo import ZoneInfo
            import os
            dt = datetime.fromisoformat(str(m["matchDateTimeUTC"]).replace("Z", "+00:00"))
            dt = dt.astimezone(ZoneInfo(os.environ.get("TZ") or "Europe/Berlin"))
            wd = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][dt.weekday()]
            when = f" am {wd}, {dt:%d.%m.}, um {dt:%H:%M} Uhr"
        except Exception:  # noqa: BLE001
            pass
        return {"snippet": f"Nächstes Spiel: {t1} gegen {t2}{when} ({league_name}).",
                "title": f"{t1} vs {t2} — {league_name}", "url": "https://www.openligadb.de/", "is_stable": False}

    def _last_match_result(
        self, team_words: list[str], league_id: str, season_year: int, league_name: str
    ) -> dict[str, Any] | None:
        """Sucht das letzte abgeschlossene Spiel des Teams."""
        matches = self._fetch_matchdata(league_id, season_year)
        if not isinstance(matches, list):
            return None

        # Abgeschlossene Spiele des gesuchten Teams, neuestes zuerst
        finished = [
            m for m in matches
            if m.get("matchIsFinished")
            and (
                self._match_team(
                    [{"teamName": m.get("team1", {}).get("teamName", ""),
                      "shortName": m.get("team1", {}).get("shortName", "")}],
                    team_words,
                )
                or self._match_team(
                    [{"teamName": m.get("team2", {}).get("teamName", ""),
                      "shortName": m.get("team2", {}).get("shortName", "")}],
                    team_words,
                )
            )
        ]

        if not finished:
            return None

        # Letztes Spiel
        last = sorted(
            finished,
            key=lambda m: m.get("matchDateTimeUTC", ""),
            reverse=True,
        )[0]

        t1 = last.get("team1", {}).get("teamName", "?")
        t2 = last.get("team2", {}).get("teamName", "?")
        results = last.get("matchResults", [])
        # Endstand bevorzugen (resultTypeID 2), sonst erstes Ergebnis
        final = next((r for r in results if r.get("resultTypeID") == 2), results[0] if results else None)
        if not final:
            return None

        g1, g2 = final.get("pointsTeam1", "?"), final.get("pointsTeam2", "?")
        played = self._local(last)
        date_str = f"{played:%d.%m.}" if played else last.get("matchDateTimeUTC", "")[:10]

        # Halbzeitergebnis wenn vorhanden
        ht = next((r for r in results if r.get("resultTypeID") == 1), None)
        ht_str = f" (Halbzeit: {ht['pointsTeam1']}:{ht['pointsTeam2']})" if ht else ""

        snippet = (
            f"Letztes Spiel {t1} gegen {t2} am {date_str} "
            f"({league_name}): Endstand {g1}:{g2}{ht_str}."
        )
        return {
            "snippet": snippet,
            "title": f"{t1} vs {t2} — {league_name}",
            "url": "https://www.openligadb.de/",
            "is_stable": False,
        }

    def get_team_display_data(self, team_name: str) -> dict[str, Any] | None:
        """
        Liefert strukturierte Anzeige-Daten für ein Team:
        - Letztes Spielergebnis mit Logo-URLs
        - Aktuelle Tabellenposition mit Umfeld (±2 Plätze)
        - Liga und Saison

        Wird vom /football/{team} Endpoint genutzt.
        """
        from datetime import datetime as _dt
        season_year = self._resolve_season_year()
        team_words = self._extract_team_words(team_name)

        for league_id, league_name in self.LEAGUES:
            table = self._fetch_table(league_id, season_year)
            if not table:
                continue
            entry = self._match_team(table, team_words)
            if not entry:
                continue

            rank = table.index(entry) + 1

            # Letztes Spiel
            last_match = self._fetch_last_match(team_words, league_id, season_year)

            # Vollständige Tabelle
            full_table = []
            for i, row in enumerate(table, start=1):
                full_table.append({
                    "rank": i,
                    "teamName": row.get("teamName", ""),
                    "shortName": row.get("shortName", ""),
                    "iconUrl": row.get("teamIconUrl", ""),
                    "points": row.get("points", 0),
                    "matches": row.get("matches", 0),
                    "wins": row.get("won", row.get("wins", 0)),
                    "draws": row.get("draw", row.get("draws", 0)),
                    "losses": row.get("lost", row.get("losses", 0)),
                    "goals": row.get("goals", 0),
                    "opponentGoals": row.get("opponentGoals", 0),
                    "isHighlighted": i == rank,
                })

            return {
                "team": {
                    "name": entry.get("teamName", ""),
                    "shortName": entry.get("shortName", ""),
                    "iconUrl": entry.get("teamIconUrl", ""),
                },
                "league": {
                    "name": league_name,
                    "leagueId": league_id,
                    "season": f"{season_year}/{season_year + 1}",
                },
                "table": {
                    "rank": rank,
                    "points": entry.get("points", 0),
                    "matches": entry.get("matches", 0),
                    "wins": entry.get("won", entry.get("wins", 0)),
                    "draws": entry.get("draw", entry.get("draws", 0)),
                    "losses": entry.get("lost", entry.get("losses", 0)),
                    "goals": entry.get("goals", 0),
                    "opponentGoals": entry.get("opponentGoals", 0),
                    "goalDiff": entry.get("goals", 0) - entry.get("opponentGoals", 0),
                    "full_table": full_table,
                },
                "lastMatch": last_match,
                "updatedAt": _dt.utcnow().isoformat() + "Z",
            }

        return None

    def _fetch_last_match(
        self, team_words: list[str], league_id: str, season_year: int
    ) -> dict[str, Any] | None:
        matches = self._fetch_matchdata(league_id, season_year)
        if not isinstance(matches, list):
            return None

        finished = [
            m for m in matches
            if m.get("matchIsFinished")
            and (
                self._match_team([{
                    "teamName": m.get("team1", {}).get("teamName", ""),
                    "shortName": m.get("team1", {}).get("shortName", ""),
                }], team_words)
                or self._match_team([{
                    "teamName": m.get("team2", {}).get("teamName", ""),
                    "shortName": m.get("team2", {}).get("shortName", ""),
                }], team_words)
            )
        ]

        if not finished:
            return None

        last = sorted(finished, key=lambda m: m.get("matchDateTimeUTC", ""), reverse=True)[0]

        t1 = last.get("team1", {})
        t2 = last.get("team2", {})
        results = last.get("matchResults", [])
        final = next((r for r in results if r.get("resultTypeID") == 2), results[0] if results else None)
        ht = next((r for r in results if r.get("resultTypeID") == 1), None)

        if not final:
            return None

        g1 = final.get("pointsTeam1", 0)
        g2 = final.get("pointsTeam2", 0)

        # Prüfen ob gesuchtes Team Heim oder Gast war
        is_home = bool(self._match_team([{
            "teamName": t1.get("teamName", ""),
            "shortName": t1.get("shortName", ""),
        }], team_words))

        my_goals = g1 if is_home else g2
        opp_goals = g2 if is_home else g1

        if my_goals > opp_goals:
            result_label = "win"
            summary_verb = "gewonnen"
        elif my_goals < opp_goals:
            result_label = "defeat"
            summary_verb = "verloren"
        else:
            result_label = "draw"
            summary_verb = "unentschieden gespielt"

        my_name  = t1.get("teamName", "?") if is_home else t2.get("teamName", "?")
        opp_name = t2.get("teamName", "?") if is_home else t1.get("teamName", "?")
        short_opp = opp_name.split()[-1]
        summary = f"{my_name} hat zuletzt {my_goals}:{opp_goals} gegen {short_opp} {summary_verb}."

        return {
            "date": last.get("matchDateTimeUTC", "")[:10],
            "homeTeam": {
                "name": t1.get("teamName", ""),
                "shortName": t1.get("shortName", ""),
                "iconUrl": t1.get("teamIconUrl", ""),
                "score": g1,
            },
            "awayTeam": {
                "name": t2.get("teamName", ""),
                "shortName": t2.get("shortName", ""),
                "iconUrl": t2.get("teamIconUrl", ""),
                "score": g2,
            },
            "halfTime": {"home": ht["pointsTeam1"], "away": ht["pointsTeam2"]} if ht else None,
            "isHome": is_home,
            "result": result_label,
            "summary": summary,
        }

    def _fetch_table(self, league_id: str, season_year: int) -> list[dict] | None:
        return self._get_list(f"getbltable/{league_id}/{season_year}", timeout=6)

    def _fetch_matchdata(self, league_id: str, season_year: int) -> list[dict] | None:
        return self._get_list(f"getmatchdata/{league_id}/{season_year}", timeout=6, slim=_slim_match)

    @staticmethod
    def _saved(key: str) -> tuple[datetime, list[dict]] | None:
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                raw = read_state(conn, key)
            return (datetime.fromisoformat(raw["at"]), raw["data"]) if isinstance(raw, dict) and isinstance(raw.get("data"), list) and raw["data"] else None
        except Exception:  # noqa: BLE001
            return None

    def _get_list(self, path: str, timeout: float, slim=None) -> list[dict] | None:
        """Holt eine Liste von OpenLigaDB. Erfolg → als „letzter guter Stand"
        merken; Ausfall/Timeout → diesen Stand liefern und ``self._stale_at``
        setzen, damit die Antwort sagt, von wann die Daten sind."""
        key = _LASTGOOD_PREFIX + path
        if self.FRESH_S and (saved := self._saved(key)):
            age, parts = (datetime.now(timezone.utc) - saved[0]).total_seconds(), path.split("/")
            # Ohne Spiel seit dem Abruf stimmt der Stand noch. Neu holen hieße bei jeder ersten Frage bis zu 10 s warten
            if 0 <= age < self.FRESH_S or 0 <= age < 6 * 3600 and len(parts) == 3 and not football_facts.played_since(self, saved[0], parts[1], parts[2]):
                return saved[1]
        try:
            # Gerade erst ausgefallen: nicht je Liga erneut volle Zeit warten (gemessen: 15 s bis zur Antwort)
            from app.services import openligadb_liga as shared
            if time.monotonic() < FootballProvider._down_until or shared.paused():
                raise TimeoutError("Pause nach Ausfall")
            from app.services.health_service import mark_attempt, mark_success
            mark_attempt("football")
            req = urllib.request.Request(f"{self.BASE}/{path}", headers={"User-Agent": "robot-core/0.2"})
            # Etwa jeder vierte Verbindungsaufbau hängt, der nächste klappt sofort (siehe openligadb_liga._fetch)
            for last_try in (False, True):          # zusammen nicht länger als bisher
                try:
                    with urllib.request.urlopen(req, timeout=timeout / 2) as resp:
                        data = json.loads(resp.read().decode())
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 429:
                        shared.too_many()
                    raise
                except OSError:
                    if last_try:
                        raise
            if not isinstance(data, list):
                return None
            mark_success("football")
            if data:
                try:
                    from app.database.db import get_connection, write_state
                    stored = [slim(x) for x in data if isinstance(x, dict)] if slim else data
                    with get_connection() as conn:
                        write_state(conn, key, {"at": datetime.now(timezone.utc).isoformat(), "data": stored})
                except Exception:
                    pass
            return data
        except Exception as exc:
            paused = time.monotonic() < FootballProvider._down_until or shared.paused()
            if not paused and isinstance(exc, OSError) and not isinstance(exc, urllib.error.HTTPError):
                FootballProvider._down_until = time.monotonic() + 60
            from app.audit.service import AuditService
            if not paused:
                AuditService().log_warn(source="football", message=f"openligadb.de nicht erreichbar ({path.split('/')[0]}): {type(exc).__name__}: {exc}")
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                raw = read_state(conn, key)
            if isinstance(raw, dict) and isinstance(raw.get("data"), list) and raw["data"]:
                at = datetime.fromisoformat(raw["at"])
                prev = getattr(self, "_stale_at", None)
                self._stale_at = at if prev is None or at < prev else prev
                return raw["data"]
        except Exception:
            pass
        return None
