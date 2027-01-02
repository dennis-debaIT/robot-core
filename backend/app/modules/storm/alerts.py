"""Warnungen des Deutschen Wetterdienstes holen und in Alltagssprache bringen.

Quelle: https://api.brightsky.dev/alerts (offene Daten des DWD). Übertragen wird nur der auf etwa einen Kilometer gerundete Ort."""
from __future__ import annotations

import re
import threading
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

URL = "https://api.brightsky.dev/alerts"
FRESH_S = 9 * 60
KEEP_S = 3 * 3600                        # so lange gilt der letzte Stand, wenn der Dienst nicht antwortet
RANK = {"minor": 1, "moderate": 2, "severe": 3, "extreme": 4}
ICON = {"storm": "🌪️", "thunder": "⛈️", "rain": "🌧️", "snow": "❄️", "ice": "🧊", "frost": "🥶", "fog": "🌫️", "heat": "🥵", "other": "⚠️"}
_KINDS = (("thunder", r"GEWITTER"), ("ice", r"GL[ÄA]TTE|GLATTEIS|GEFRIEREND"), ("snow", r"SCHNEE"), ("heat", r"HITZE|W[ÄA]RMEBELASTUNG"), ("rain", r"REGEN|TAUWETTER"),
          ("storm", r"STURM|ORKAN|B[ÖO]E|WIND"), ("frost", r"FROST"), ("fog", r"NEBEL"))
_ADJ = re.compile(r"^(?:schwer|stark|heftig|extrem|ergiebig|leicht|orkanartig|streng|markant|hoh|groß|gefrierend|langanhaltend)(?:e[mnrs]?)?$|^(?:mit|und|oder|sehr|vor)$", re.I)
_HIGH = re.compile(r"oberhalb\s+(?:von\s+)?(\d{3,4})\s*m\b")
_cache: dict[tuple[float, float], tuple[float, list["Alert"] | None]] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class Alert:
    kind: str
    rank: int
    what: str                # „schweren Sturmböen“, steht hinter „warnt vor“
    start: datetime
    end: datetime | None
    detail: str = ""         # „bis 85 km/h“
    advice: str = ""         # Verhaltenshinweis des DWD
    above: int = 0           # gilt nur oberhalb dieser Höhe (Meter)


def _at(raw: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def words(loud: str) -> str:
    """„SCHWEREN STURMBÖEN“ → „schweren Sturmböen“. Was nicht in Großbuchstaben kommt, bleibt."""
    def one(w: str) -> str:
        return w if not w.isupper() else w.lower() if _ADJ.match(w) else w[:1] + w[1:].lower()
    return " ".join("-".join(one(p) for p in w.split("-")) for w in loud.split())


def _numbers(text: str, unit: str) -> list[float]:
    return [float(x.replace(",", ".")) for x in re.findall(rf"(\d+(?:,\d+)?)\s*{unit}", text)]


def detail(kind: str, text: str) -> str:
    """Die eine Zahl, auf die es ankommt: das Höchste, was erwartet wird."""
    said = []
    if kind in ("storm", "thunder") and (v := _numbers(text, r"km/h")):
        said.append(f"Böen bis {max(v):.0f} Kilometer pro Stunde")
    if kind in ("rain", "thunder") and (v := _numbers(text, r"l/m(?:²|2|\^2)")):
        said.append(f"bis {max(v):.0f} Liter Regen pro Quadratmeter")
    if kind == "snow" and (v := _numbers(text, r"cm")):
        said.append(f"bis {max(v):.0f} Zentimeter Schnee")
    if kind == "frost" and (v := re.findall(r"(-\s?\d+)\s*(?:°|Grad)", text)):
        said.append(f"bis {min(int(x.replace(' ', '')) for x in v)} Grad")
    if m := _HIGH.search(text):
        said.append(f"oberhalb von {m[1]} Metern")
    return ", ".join(said)


def read(rows: list[dict[str, Any]], now: datetime) -> list[Alert]:
    """Nur echte, noch gültige Warnungen; je Art und Zeitraum die stärkste."""
    out: list[Alert] = []
    for a in rows or []:
        event = str(a.get("event_de") or "").upper()
        start, end = _at(a.get("onset")) or _at(a.get("effective")), _at(a.get("expires"))
        if not event or start is None or a.get("status") == "test" or a.get("response_type") == "allclear" or end and end <= now or "VORABINFORMATION" in event:
            continue
        kind = next((k for k, rx in _KINDS if re.search(rx, event)), "other")
        # Nur der erste Satz zählt: „In Hochlagen oberhalb 600 m bis 110 km/h“ ist bloß ein Zusatz
        high = _HIGH.search(re.split(r"(?<=[a-zäöüß\)])\.\s", str(a.get("description_de") or ""))[0])
        head = re.search(r"\bvor\s+(.+)$", str(a.get("headline_de") or ""), re.I)
        out.append(Alert(kind, RANK.get(str(a.get("severity") or "").lower(), 1), words(head[1].strip(" .!")) if head else words(event), start, end,
                         detail(kind, str(a.get("description_de") or "")), re.sub(r"\b(?:Hinweis auf|(?:Mögliche )?Handlungsempfehlungen)\s*:\s*", "", " ".join(str(a.get("instruction_de") or "").split())), int(high[1]) if high else 0))
    out.sort(key=lambda x: (x.start, -x.rank))

    def covers(o: Alert, x: Alert) -> bool:
        return o.kind == x.kind and o.rank >= x.rank and o.above <= x.above and o.start <= x.start and (o.end is None or x.end is not None and o.end >= x.end)
    keep: list[Alert] = []
    for x in sorted(out, key=lambda x: -x.rank):
        if not any(covers(o, x) for o in keep):
            keep.append(x)
    return sorted(keep, key=lambda x: (x.start, -x.rank))


def fetch(lat: float, lon: float, now: datetime | None = None) -> list[Alert] | None:
    """``None``: der Dienst antwortet nicht oder kennt den Ort nicht (außerhalb Deutschlands)."""
    from app.services.web_json import get_json
    key, now = (round(lat, 2), round(lon, 2)), now or datetime.now(timezone.utc)
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < FRESH_S:
            return None if hit[1] is None else [a for a in hit[1] if a.end is None or a.end > now]
        try:
            data = get_json(f"{URL}?{urllib.parse.urlencode({'lat': key[0], 'lon': key[1]})}", {"User-Agent": "erika"})
            rows = read(data["alerts"], now)
            _cache[key] = (time.monotonic(), rows)
            if len(_cache) > 30:
                _cache.pop(next(iter(_cache)))
            return rows
        except Exception:  # noqa: BLE001 — kurz weg heißt nicht „keine Warnung“
            if hit and hit[1] is not None and time.monotonic() - hit[0] < KEEP_S:
                return [a for a in hit[1] if a.end is None or a.end > now]
            if not hit or hit[1] is None:
                _cache[key] = (time.monotonic() - FRESH_S + 120, None)    # in zwei Minuten noch einmal
            return None


def elevation(lat: float, lon: float) -> float | None:
    """Höhe des Wohnorts in Metern, einmal nachgesehen und gemerkt."""
    from app.database.db import get_connection, read_state, write_state
    key = f"{lat:.2f},{lon:.2f}"
    with get_connection() as conn:
        kept = read_state(conn, "storm_height", {}) or {}
    if kept.get("at") == key:
        return kept.get("m")
    from app.services.web_json import get_json
    try:
        m = float(get_json(f"https://api.open-meteo.com/v1/elevation?latitude={lat:.2f}&longitude={lon:.2f}", {"User-Agent": "erika"})["elevation"][0])
    except Exception:  # noqa: BLE001 — dann gilt jede Warnung
        return None
    with get_connection() as conn:
        write_state(conn, "storm_height", {"at": key, "m": m})
    return m


def here(rows: list[Alert], height: float | None) -> list[Alert]:
    """Ohne Warnungen, die nur für Berge weit über dem eigenen Haus gelten."""
    return [a for a in rows if not a.above or height is None or height >= a.above - 50]


def peek(lat: float, lon: float, now: datetime) -> list[Alert]:
    """Nur, was schon da ist: Wetterkarte und Lagebild warten nicht aufs Internet, die Schleife hält den Stand frisch."""
    hit = _cache.get((round(lat, 2), round(lon, 2)))
    return [a for a in hit[1] if a.end is None or a.end > now] if hit and hit[1] and time.monotonic() - hit[0] < KEEP_S else []
