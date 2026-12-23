"""
Allgemeine Web-Suche als Fallback, kostenlos und ohne Schlüssel.

Das Paket ``ddgs`` fragt öffentliche Suchseiten ab. DuckDuckGo allein war regelmäßig gesperrt
(Ratelimit, Messung 23.12.2026: 0 von 8), deshalb mehrere nacheinander: Google 8/8, Bing 6/8.
Eine Suchseite, die zweimal nichts liefert, pausiert eine Weile.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from typing import Any

ENGINES = ("google", "bing", "yahoo", "brave")
ENGINE_TIMEOUT_S = 3
HEDGE_S = 1.2             # so lange allein auf eine Suchseite warten
BUDGET_S = 5.0            # insgesamt — im Gespräch wartet jemand
PAUSE_S = 15 * 60
_state: dict[str, list[float]] = {}          # Suchseite → [Fehlschläge in Folge, Pause bis]


_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="websuche")


def _ask(engine: str, query: str) -> list[dict]:
    from ddgs import DDGS
    return list(DDGS(timeout=ENGINE_TIMEOUT_S).text(query, region="de-de", safesearch="moderate",
                                                    max_results=4, backend=engine))


def _search_engines(query: str, deadline: float) -> list[dict]:
    """Erste Suchseite fragen; antwortet sie nicht zügig, die nächste dazunehmen. Der erste Treffer gewinnt."""
    waiting = [e for e in ENGINES if time.monotonic() >= _state.get(e, [0, 0.0])[1]]
    running: dict[Any, str] = {}
    errors = []
    while (waiting or running) and time.monotonic() < deadline:
        if waiting:
            engine = waiting.pop(0)
            running[_pool.submit(_ask, engine, query)] = engine
        left = deadline - time.monotonic()
        done, _ = wait(running, timeout=min(left, HEDGE_S) if waiting else left, return_when=FIRST_COMPLETED)
        for fut in done:
            engine = running.pop(fut)
            try:
                hits = fut.result()
            except Exception as exc:  # noqa: BLE001 — nächste Suchseite
                hits = []
                errors.append(f"{engine}: {type(exc).__name__}")
            if hits:
                _state[engine] = [0, 0.0]
                return hits
            fails = _state.get(engine, [0, 0.0])[0] + 1
            _state[engine] = [0, time.monotonic() + PAUSE_S] if fails >= 2 else [fails, 0.0]
    from app.audit.service import AuditService
    errors += [f"{e}: zu langsam" for e in running.values()]
    AuditService().log_warn(source="web", message=f"Websuche ohne Treffer ({query[:80]}): {', '.join(errors) or 'keine Suchseite verfügbar'}")
    return []


class WebProvider:
    """Allgemeine Web-Suche (Google, Bing …). Greift immer als letzter Provider."""

    _RANK_PATTERN = re.compile(r"\b(\d{1,2})\.\s*(?:platz|rang)\b", re.IGNORECASE)
    _LEAGUE_PATTERN = re.compile(
        r"\b(1\.\s*bundesliga|2\.\s*bundesliga|3\.\s*liga|regionalliga"
        r"|premier\s*league|champions\s*league|europa\s*league"
        r"|serie\s*a|la\s*liga|ligue\s*1)\b",
        re.IGNORECASE,
    )
    _SEASON_PATTERN = re.compile(r"\b(20\d\d)[/-](20?\d\d)\b")
    _SPORTS_QUERY_PATTERN = re.compile(
        r"\b(tabelle|spieltag|torschütze|torschuetze|ergebnis|spielstand|liga|verein|mannschaft)\b",
        re.IGNORECASE,
    )

    def can_handle(self, query: str) -> bool:
        return True  # Immer als Fallback

    def _is_sports_query(self, query: str) -> bool:
        return bool(
            self._LEAGUE_PATTERN.search(query)
            or self._RANK_PATTERN.search(query)
            or self._SPORTS_QUERY_PATTERN.search(query)
        )

    def search(self, query: str) -> dict[str, Any] | None:
        try:
            import ddgs  # noqa: F401
        except ImportError:
            return None

        current_year = str(datetime.now().year)
        prev_year = str(datetime.now().year - 1)

        # Die Jahres-Erweiterung und die Rang/Liga/Aktualitäts-Priorisierung
        # in _pick_best() sind auf Fußball-/Tabellenanfragen zugeschnitten
        # (aktuelle Saison zählt, alte Snippets sind wertlos). Bei
        # allgemeinen Wissensfragen (z.B. aus der reaktiven Websuche) macht
        # das "aktuelles Jahr" erzwingen die Ergebnisse eher schlechter —
        # ein Treffer, der zufällig die Jahreszahl enthält (z.B. ein
        # Branchenbericht "PAPIER 2026"), gewinnt sonst gegen die
        # eigentlich passende, aber undatierte Antwort.
        is_sports_query = self._is_sports_query(query)
        queries = (
            [f"{query} {current_year}", f"{query} aktuell {current_year}", query]
            if is_sports_query
            else [query]
        )

        all_results: list[dict] = []
        deadline = time.monotonic() + BUDGET_S
        for q in queries:
            if all_results and time.monotonic() >= deadline:
                break
            all_results.extend(_search_engines(q, deadline))
            if len(all_results) >= 8:
                break

        if not all_results:
            return None

        # Deduplizieren
        seen: set[str] = set()
        unique = []
        for r in all_results:
            key = r.get("href") or r.get("url", "")
            if key not in seen:
                seen.add(key)
                unique.append(r)

        best = (
            self._pick_best(unique, current_year=current_year, prev_year=prev_year)
            if is_sports_query
            else self._pick_first_substantial(unique)
        )
        if not best:
            return None

        snippet = (best.get("body") or best.get("excerpt") or "").strip()
        if not snippet:
            return None

        confirmed: list[str] = []
        missing_rank = not self._RANK_PATTERN.search(snippet)
        league = self._LEAGUE_PATTERN.search(snippet) or self._LEAGUE_PATTERN.search(best.get("href", ""))
        season = self._SEASON_PATTERN.search(snippet) or self._SEASON_PATTERN.search(best.get("href", ""))

        if league:
            confirmed.append(f"Liga: {league.group(1)}")
        if season:
            confirmed.append(f"Saison: {season.group(1)}/{season.group(2)}")

        hint = ""
        if missing_rank and confirmed:
            hint = "HINWEIS: Genaue Platzierung nicht im Snippet — sage dem Nutzer das offen. "

        confirmed_str = f"Bestätigte Fakten: {' | '.join(confirmed)}. " if confirmed else ""
        # Ein Treffer allein verfehlt die Frage oft knapp → zwei weitere kurz dazu
        extra = "" if is_sports_query else "".join(
            f" | Weitere Quelle, {r.get('title', '')[:60]}: {str(r.get('body') or '')[:250]}"
            for r in unique if r is not best and len(str(r.get("body") or "")) > 40)[:600]
        return {
            "snippet": f"{hint}{confirmed_str}{snippet[:500]}{extra}",
            "title": best.get("title", ""),
            "url": best.get("href") or best.get("url", ""),
            "is_stable": False,
        }

    @staticmethod
    def _pick_first_substantial(results: list[dict]) -> dict | None:
        """Für allgemeine (nicht-sportliche) Anfragen: vertraut der
        Relevanz-Reihenfolge der Suchseite, statt sie mit Jahres-/Rang-Heuristiken
        zu überstimmen — nimmt einfach den ersten Treffer mit brauchbarem
        Snippet."""
        for r in results:
            if len(r.get("body") or r.get("excerpt") or "") > 40:
                return r
        return results[0] if results else None

    def _pick_best(
        self,
        results: list[dict],
        current_year: str = "",
        prev_year: str = "",
    ) -> dict | None:
        if not results:
            return None

        def text_of(r: dict) -> str:
            return (r.get("body") or r.get("excerpt") or "") + " " + (r.get("href") or "")

        def has_rank(r: dict) -> bool:
            return bool(self._RANK_PATTERN.search(text_of(r)))

        def has_league(r: dict) -> bool:
            return bool(self._LEAGUE_PATTERN.search(text_of(r)))

        def is_current(r: dict) -> bool:
            t = text_of(r)
            return bool(current_year and current_year in t) or bool(prev_year and prev_year in t)

        def body_len(r: dict) -> int:
            return len(r.get("body") or r.get("excerpt") or "")

        for r in results:
            if has_rank(r) and is_current(r) and body_len(r) > 40:
                return r
        for r in results:
            if has_league(r) and is_current(r) and body_len(r) > 40:
                return r
        for r in results:
            if is_current(r) and body_len(r) > 40:
                return r
        for r in results:
            if has_league(r) and body_len(r) > 40:
                return r
        for r in results:
            if body_len(r) > 40:
                return r
        return results[0]
