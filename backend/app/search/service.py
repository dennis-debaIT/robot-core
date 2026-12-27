"""
SearchService — Orchestrator für alle Such-Provider.

Routing-Logik:
  1. FootballProvider  → strukturierte Daten aus OpenLigaDB (Bundesliga/3. Liga)
  2. WeatherProvider   → Open-Meteo (aktuelles Wetter, kein API-Key)
  3. WebProvider       → Google/Bing über ddgs (allgemeiner Fallback)

Stabile Fakten (historische Daten) werden als Memory-Kandidaten markiert.
Flüchtige Fakten (Sport, Wetter, News) werden nur für die aktuelle Antwort genutzt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.search.providers.football import FootballProvider
from app.search.providers.groq_search import GroqSearchProvider
from app.search.providers.homeassistant import HomeAssistantProvider
from app.search.providers.weather import WeatherProvider
from app.search.providers.web import WebProvider
from app.search.providers.wikipedia import WikipediaProvider


@dataclass
class SearchResult:
    query: str
    snippet: str
    title: str
    url: str
    is_stable: bool
    memory_content: str | None
    meta: dict | None = None


class SearchService:
    # ── Suche überhaupt nötig? ───────────────────────────────────────────────

    _NEEDS_SEARCH_PATTERNS: list[re.Pattern[str]] = [
        re.compile(
            r"\b(letzt(?:es?|en?|er?|em?)\s+(?:spiel|partie|match|begegnung|spieltag)"
            r"|tabellenplatz|tabelle\s+(?:von|der|des)|punktestand"
            r"|hat\s+gewonnen|haben\s+gewonnen|hat\s+verloren"
            r"|wer\s+hat\s+(?:heute|gestern|zuletzt)\s+(?:gewonnen|gespielt)"
            r"|wie\s+(?:hat|hatte|lief|war)\s+(?:das\s+)?(?:spiel|partie|match)"
            r"|wie\s+(?:hat|hatte)\s+.{3,30}\s+gespielt"
            r"|hat\s+.{3,25}\s+(?:gewonnen|verloren|gespielt|unentschieden)"
            r"|ergebnis\s+(?:von|des|der)|spielstand|bundesliga|champions.?league"
            r"|wie\s+(?:steht|läuft)\s+es\s+(?:mit|bei|für|um)"
            r"|aktuell(?:e|er|es|en)?\s+(?:stand|platz|rang|ergebnis)"
            r"|auf\s+(?:welchem|welchen)\s+platz"
            r"|(?:wie\s+viele?|wieviele?)\s+punkte\s+hat"
            r"|wer\s+(?:führt|ist)\s+(?:die\s+)?(?:tabelle|liga|bundesliga)"
            r"|(?:wer|welche[rs]?)\s+(?:ist|steht)\s+(?:auf\s+)?platz\s*\d"
            # Ohne Daten erfand Gemma Gegner und Datum
            r"|(?:wann|gegen\s+wen)\s+(?:spielt|spielen)\s+(?!(?:wir|ich|ihr|sie|er|die\s+kinder)\b)\w+"
            r"|3\.\s*liga|2\.\s*bundesliga|1\.\s*bundesliga)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bwas\s+(?:war|passierte|geschah|ist\s+passiert)\s+am\s+\d"
            r"|\bwas\s+(?:war|ist)\s+am\s+\d+\.?\s*\w+\.?\s*\d{4}"
            r"|\bwann\s+(?:wurde|war|ist|hat)\s+.{3,40}\s+(?:gegründet|geboren|gestorben|erfunden|entdeckt|gebaut)\b"
            r"|\bwer\s+(?:war|ist)\s+.{3,40}\s+\d{4}\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(wetter|temperatur|regen|schnee|wind|sonnig|bewölkt|nebel|gewitter"
            r"|wie\s+warm|wie\s+kalt|brauche\s+(?:schirm|jacke))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(aktuelle[rns]?\s+news|was\s+(?:ist|passiert)\s+(?:gerade|aktuell|heute|gestern)"
            r"|was\s+(?:gibt\s+es\s+)?neues\s+(?:über|zu|bei|mit)"
            r"|heute\s+(?:passiert|gemeldet|bekannt|angekündigt))\b",
            re.IGNORECASE,
        ),
        # „Wann hat der Weihnachtsmarkt heute auf?“ — das Modell fragte erst, ob es suchen soll
        re.compile(
            r"\böffnungszeit\w*|\bwann\s+(?:hat|haben|macht|machen|ist|sind)\s+(?!.*\b(?:\w*tür\w*|\w*tor|fenster\w*|\w*ll[äa]den|garage\w*|licht\w*|wir|ich|du)\b).{3,60}\b(?:geöffnet|auf|zu|offen)\W*$",
            re.IGNORECASE,
        ),
        re.compile(r"\bwann\s+(?:öffnet|schließt)\s+(?!.*\b(?:tür\w*|tor|fenster|garage\w*)\b).{3,60}|\bwie\s*viele\s+(?:einwohner|menschen|leute)\b.*\b(?:hat|haben|wohnen|leben)\b", re.IGNORECASE),
        # „Ab wann kann ich Feuerwerk kaufen?“: Fristen und Regeln erfand das Modell
        re.compile(
            r"\b(?:ab|bis)\s+wann\s+(?:kann|können|darf|dürfen|muss|müssen|gilt|gelten|gibt\s+es)\b"
            r"(?!.*\b(?:\w*auto|wagen|akku|laden|licht\w*|roboter|saug\w*|wisch\w*|mäh\w*|wäsche|waschmaschine|trockner|müll|tonne\w*|solar\w*|strom|speicher|termin\w*|besuch)\b).{6,80}"
            r"|\bdarf\s+man\b.{8,80}", re.IGNORECASE),
        # Faktenfragen: Wer/Was ist X, Wie alt/groß/hoch, Wann wurde X gegründet/geboren
        re.compile(
            # „wer sind denn wir?“ meint die Leute im Haus, nicht Wikipedia
            r"\bwer\s+(?:ist|war|sind|waren)\s+(?!(?:(?:denn|eigentlich|überhaupt|nochmal|noch|mal|alles?)\s+)*"
            r"(?:du|ich|wir|ihr|er|sie|das|hier|da|dran|mein\w*|dein\w*|unser\w*|euer|eure\w*)\b).{2,50}"
            r"|\bwas\s+(?:ist|war|bedeutet|heißt)\s+(?!(?:(?:denn|eigentlich)\s+)*(?:du|dein|los|passiert|hier|da)\b).{2,50}"
            r"|\bwie\s+funktioniert\s+.{2,50}"
            # Das Modell nannte den Bundeskanzler von früher
            r"|\bwie\s+heißt\s+(?:der|die)\s+(?:aktuelle\s+|neue\s+|deutsche\s+)*(?:\w*kanzler|\w*präsident|\w*minister|papst|könig)(?:in)?\b.{0,40}"
            r"|\bwie\s+(?:alt|groß|hoch|lang|weit)\s+ist\s+.{2,50}"
            r"|\bwann\s+(?:wurde|ist|hat)\s+.{2,40}\s+(?:geboren|gegründet|erfunden|gebaut|entdeckt|gestorben|erschienen)\b",
            re.IGNORECASE,
        ),
        # Explizite Info/Erklär-Anfragen
        re.compile(
            r"\b(?:erkläre?\s+(?:mir\s+)?|was\s+weißt\s+du\s+(?:über|zu|von)\s+"
            r"|erzähl\s+(?:mir\s+)?(?:etwas\s+)?(?:über|von)\s+"
            r"|informier(?:e|iere)\s+(?:mich\s+)?(?:über|zu)\s+)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:suche?\s+(?:mal\s+)?(?:im\s+internet|online|im\s+web|im\s+netz)"
            r"|schau\s+(?:mal\s+)?(?:im\s+internet|online|im\s+web|im\s+netz)"
            r"|guck\s+(?:mal\s+)?(?:im\s+internet|online)"
            r"|recherchiere?\s+(?:mal\s+)?(?:nach|zu|über|im\s+internet)?"
            r"|google\s+(?:mal|doch|das|nach)?"
            r"|such\s+(?:mal\s+)?(?:im\s+internet|online)"
            r"|im\s+internet\s+(?:suche?n?|nachschau|recherchier)"
            r"|schlag\s+(?:mal\s+)?nach)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(was\s+liegt\s+(heute|morgen)?\s*an"
            r"|liegt\s+(?:\w+\s+){0,5}an\b"
            r"|was\s+(?:haben\s+wir|passiert|ist|steht)\s+(?:heute|morgen|diese\s+woche)"
            r"|steht\s+(?:\w+\s+){0,5}an\b"
            r"|ansteh\w+"
            r"|(?:\w+\s+){0,3}(?:heute|morgen)\s+(?:\w+\s+){0,3}an\b"
            r"|anstehende?\s+termine?"
            r"|(?:meine\s+)?termine?(?:\s+(?:heute|morgen|diese\s+woche))?"
            r"|was\s+(?:gibt\s+es|gibt'?s|kommt)\s+(?:heute|morgen|diese\s+woche)"
            r"|nächste[rn]?\s+termin"
            r"|hab(?:e)?\s+ich\s+(?:heute|morgen)\s+(?:etwas|was|einen?\s+termin))\b",
            re.IGNORECASE,
        ),
    ]

    # ── Stabile Fakten (dauerhaft merkenswert) ───────────────────────────────

    _STABLE_PATTERNS: list[re.Pattern[str]] = [
        re.compile(r"\bwas\s+(?:war|passierte|geschah)\s+am\s+\d", re.IGNORECASE),
        re.compile(r"\bwann\s+(?:wurde|war)\s+.+\s+(?:geboren|gestorben|gegründet|erfunden|entdeckt)\b", re.IGNORECASE),
        re.compile(r"\bwer\s+(?:war|ist)\s+.+\s+\d{4}\b", re.IGNORECASE),
        re.compile(r"\d{1,2}\.\s*(?:januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)\s+\d{4}", re.IGNORECASE),
    ]

    _VOLATILE_PATTERNS: list[re.Pattern[str]] = [
        re.compile(
            r"\b(letzt(?:es?|en?|er?)|aktuell|heute|gestern|diese\s+woche"
            r"|tabellenplatz|punktestand|spielstand|wetter|kurs|preis"
            r"|gerade|momentan|im\s+moment|derzeit)\b",
            re.IGNORECASE,
        ),
    ]

    _QUERY_CLEANUP = re.compile(
        r"^(?:kannst\s+du\s+mir\s+(?:sagen|etwas\s+(?:sagen|erzählen))[,\s]*(?:über|zu|von|mit)?\s*"
        r"|weißt\s+du\s+(?:etwas\s+)?(?:über|zu|von|mit)?\s*"
        r"|was\s+weißt\s+du\s+(?:über|zu|von|mit)?\s*"
        r"|was\s+kannst\s+du\s+mir\s+(?:über|zu|von|mit)?\s*(?:sagen|erzählen)?\s*"
        r"|erzähl\s+(?:mir\s+)?(?:etwas\s+)?(?:über|von|zu)?\s*"
        r"|suche?\s+(?:im\s+internet|online|im\s+web|im\s+netz)(?:\s+(?:mal|doch|bitte))?\s+nach[,\s]*"
        r"|suche?\s+(?:mal\s+)?(?:im\s+internet|online|im\s+web|im\s+netz)(?:\s+danach)?\s*"
        r"|recherchiere?\s+(?:mal\s+)?(?:nach|zu|über)[,\s]*"
        r"|ich\s+würde\s+gern\s+wissen[,\s]*"
        r"|bitte\s+sag\s+mir[,\s]*"
        r"|sag\s+mir[,\s]*)",
        re.IGNORECASE,
    )

    # Artikel am Anfang nach Cleanup entfernen ("den Lauf..." → "Lauf...")
    _QUERY_ARTICLE = re.compile(
        r"^(?:der|die|das|den|dem|des|ein|eine|einer|einem|einen)\s+",
        re.IGNORECASE,
    )

    # Verweisworte die alleine keinen Suchbegriff ergeben
    _REFERENCE_WORDS: frozenset[str] = frozenset({
        "danach", "das", "es", "davon", "dazu", "darüber", "daran",
        "darum", "dabei", "dadurch", "dafür", "dagegen", "damit",
        "darin", "darauf", "darunter", "daraus", "dem", "den",
        "dies", "dieses", "diesem", "diesen", "dessen",
    })

    def __init__(self) -> None:
        self._providers = [
            FootballProvider(),
            WeatherProvider(),
            HomeAssistantProvider(),  # Kalender-Anfragen via HA
            WikipediaProvider(),      # Faktenfragen (wer/was ist X)
            WebProvider(),            # immer letzter (Fallback)
        ]

    def needs_search(self, message: str) -> bool:
        return any(p.search(message) for p in self._NEEDS_SEARCH_PATTERNS)

    def is_stable_fact(self, message: str) -> bool:
        if any(p.search(message) for p in self._VOLATILE_PATTERNS):
            return False
        return any(p.search(message) for p in self._STABLE_PATTERNS)

    _QUERY_SUBJECT = re.compile(
        r"^(?:wer|was|wie|wann|welche[rs]?)\s+"
        r"(?:ist|war|sind|waren|bedeutet|heißt|funktioniert"
        r"|alt|groß|hoch|lang|weit|wurde|hat)\s+(?:der|die|das|ein|eine|der\s+|die\s+|das\s+)?",
        re.IGNORECASE,
    )

    # Indirekte Frage nach „such im Internet, …“: „was der Tankrabatt ist“
    _INDIRECT_QUESTION = re.compile(
        r"^(?:was|wer)\s+(?:der|die|das|ein|eine)?\s*(.+?)\s+(?:ist|sind|war|waren|bedeutet|heißt)$",
        re.IGNORECASE,
    )

    _OFFICE = re.compile(r"^(?:\w*kanzler(?:in)?|\w*präsident(?:in)?|\w*minister(?:in)?|papst|\w*könig(?:in)?|\w*trainer(?:in)?|\w*bürgermeister(?:in)?|\w*chef(?:in)?)\b", re.IGNORECASE)

    def extract_query(self, message: str) -> str:
        cleaned = self._QUERY_CLEANUP.sub("", message.strip()).strip(" ,?!.")
        m = self._INDIRECT_QUESTION.match(cleaned)
        if m and len(m.group(1).strip()) >= 3:
            cleaned = m.group(1).strip(" ,?!.")
        # Führenden Artikel entfernen ("den Lauf zwischen..." → "Lauf zwischen...")
        cleaned = re.sub(r"^wie\s+(?P<k>alt|hoch|groß|lang|tief|schwer|breit)\s+(?:ist|war|sind)\s+(?:(?:der|die|das|ein|eine)\s+)?(?P<x>.+)$", lambda m: f"{m['x']} {'Geburtsdatum' if m['k'].lower() == 'alt' and re.search(r'[A-ZÄÖÜ]\w+ [A-ZÄÖÜ]', m['x']) else {'alt': 'Alter', 'hoch': 'Höhe', 'groß': 'Größe', 'lang': 'Länge', 'tief': 'Tiefe', 'schwer': 'Gewicht', 'breit': 'Breite'}[m['k'].lower()]}", cleaned, flags=re.IGNORECASE)
        cleaned = self._QUERY_ARTICLE.sub("", cleaned).strip(" ,?!.")
        # Für Faktenfragen: Kernbegriff extrahieren (bessere DDG/Wikipedia-Treffer)
        core = self._QUERY_SUBJECT.sub("", cleaned).strip(" ,?!.")
        if core and len(core) >= 3 and len(core) < len(cleaned):
            # „Bundeskanzler“ allein liefert das Amt, nicht den Namen
            return f"wer ist aktuell {core}" if self._OFFICE.search(core) and re.match(r"\W*(?:erika\W+)?(?:und\s+)?(?:wer\s+ist|wie\s+heißt)\b", message, re.IGNORECASE) else core
        return cleaned or message.strip()

    def is_reference_query(self, query: str) -> bool:
        """True wenn der extrahierte Suchbegriff nur ein Pronomen/Verweiswort ist."""
        return query.lower().strip(" ,?!.") in self._REFERENCE_WORDS or not query.strip()

    def search(self, query: str) -> SearchResult | None:
        stable = self.is_stable_fact(query)
        wiki_tried = False
        for provider in self._providers:
            if not provider.can_handle(query):
                continue
            wiki_tried = wiki_tried or isinstance(provider, WikipediaProvider)
            raw = provider.search(query)
            if raw:
                return self._to_result(query, raw, stable)
        # Letzte Rettung: Wikipedia auch ohne „Wer/Was ist“-Muster. Wikipedia
        # ist per IPv6 erreichbar — DuckDuckGo nur per IPv4 und fällt bei
        # IPv4-Störungen des Anschlusses komplett aus.
        if not wiki_tried:
            for provider in self._providers:
                if isinstance(provider, WikipediaProvider):
                    raw = provider.search(query)
                    if raw:
                        return self._to_result(query, raw, stable)
        # Allerletzte Stufe: Websuche über Groq (DuckDuckGo blockt immer wieder
        # mit Ratelimit). Teuer in Tokens → nur hier, mit Cache und Tageslimit.
        raw = GroqSearchProvider().search(query)
        if raw:
            return self._to_result(query, raw, stable)
        return None

    def _to_result(self, query: str, raw: dict[str, Any], stable: bool) -> SearchResult:
        memory_content = (
            self._build_memory_content(query, raw["title"], raw["snippet"])
            if stable else None
        )
        meta = {k: v for k, v in raw.items()
                if k not in ("snippet", "title", "url", "is_stable")}
        return SearchResult(
            query=query,
            snippet=raw["snippet"],
            title=raw["title"],
            url=raw["url"],
            is_stable=stable,
            memory_content=memory_content,
            meta=meta or None,
        )

    def format_prompt_block(self, result: SearchResult) -> str:
        source = "Wikipedia" if "wikipedia.org" in (result.url or "") else "Web-Recherche"
        kind = "stabiler Fakt" if result.is_stable else "aktuelle Information"
        from app.services import lookup_open
        hint = lookup_open.hint(result.query, result.snippet) or self._open_hint(result.query, result.url, result.snippet)
        snippet = self._drop_loose_closed(result.snippet) if hint else result.snippet
        return (
            f"[{source} — {kind}]: {snippet} "
            f"(Quelle: {result.title or result.url}) "
            f"Beantworte die Frage auf Basis dieser Information — fasse sie kurz und natürlich zusammen. "
            f"Angaben wie 'vor 50 Jahren' oder 'heute' stammen vom Tag des Textes: lass sie weg."
            f"{hint or ' Fehlt die Antwort darin, nimm dein Allgemeinwissen, wenn du sicher bist, sonst sag, dass du es nicht weißt. Erwähne den Text nicht.'}"
        )

    _RANGE = re.compile(r"(\d{1,2})\.\s*(?:bis(?:\s+zum)?|-|–)\s*(\d{1,2})\.\s*(Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)", re.IGNORECASE)
    _DATED = re.compile(r"(?:mon|diens|donners|frei|sams|sonn|feier|weihnachts|ruhe)tag|mittwoch|\b(?:mo|di|mi|do|fr|sa|so)\b|\d{1,2}\.\s*(?:\d|jan|feb|mär|apr|mai|jun|jul|aug|sep|okt|nov|dez)|heiligabend|silvester|neujahr", re.IGNORECASE)

    @classmethod
    def _drop_loose_closed(cls, text: str) -> str:
        """„Hallenbad. Öffnungszeiten · Geschlossen“ ohne Tag: Gemma machte daraus viermal von vier „morgen geschlossen“."""
        return re.sub(r"\s*[·:;,-]?\s*\bgeschlossen\b", lambda m: m.group(0) if cls._DATED.search(text[max(0, m.start() - 40):m.end() + 25]) else "", text, flags=re.IGNORECASE)

    @staticmethod
    def _open_hint(query: str, url: str = "", text: str = "") -> str:
        """Bei Öffnungszeiten den Wochentag mitgeben: Aus „24. bis 26. geschlossen“ wurde „morgen geschlossen“ (am 26.)."""
        if not re.search(r"öffnungszeit|geöffnet|öffnet|\bauf\b|\boffen\b|geschlossen", query, re.IGNORECASE):
            return ""
        from datetime import timedelta
        from app.services.period import DAYS
        from app.services.situation_service import now_local
        today = now_local().date()
        day = lambda d: f"{DAYS[d.weekday()]}, {d.day}.{d.month}.{d.year}"  # noqa: E731
        asked = today + timedelta(days=2 if re.search(r"\bübermorgen\b", query, re.IGNORECASE) else 1 if re.search(r"\bmorgen\b", query, re.IGNORECASE) else 0)
        self_ranges = ""
        for a, b, month in SearchService._RANGE.findall(text):            # Gemma zählte den 27. zu „24.-26. Dezember“
            if month.lower()[:3] == ("jan", "feb", "mär", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "dez")[asked.month - 1]:
                inside = int(a) <= asked.day <= int(b)
                self_ranges += f"Der {asked.day}. {month} ({DAYS[asked.weekday()]}) gehört {'' if inside else 'NICHT '}zu „{a}. bis {b}. {month}“. "
        site = re.sub(r"^https?://(?:www\.)?([^/]+).*$", r"\1", url or "")
        return (f" Heute ist {day(today)}, morgen {day(today + timedelta(days=1))}. Nenne nur Zeiten, die dort ausdrücklich für den gefragten Tag oder Wochentag stehen. "
                f"Der Text besteht aus Bruchstücken: Ein „Geschlossen“ ohne Datum oder Wochentag direkt daneben sagt nichts, behaupte dann nicht, es sei geschlossen. "
                f"{self_ranges}Fehlt der gefragte Tag, sag, dass du die Zeiten für diesen Tag nicht sicher gefunden hast{f', und nenne {site} zum Nachsehen' if site else ''}.")

    @staticmethod
    def _build_memory_content(query: str, title: str, snippet: str) -> str:
        short = snippet[:240].rsplit(" ", 1)[0] if len(snippet) > 240 else snippet
        if not short.endswith((".", "!", "?")):
            short += "."
        label = title if title else query
        return f"[Web-Recherche] {label}: {short}"
