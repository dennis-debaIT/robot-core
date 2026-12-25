"""Eigene Aufzeichnung der Spritpreise und Tipp, wann Tanken meist günstig ist.

Home Assistant behält einzelne Preisänderungen nur etwa zehn Tage, die Langzeitstatistik kennt nur Tageswerte. Erika sammelt die
Änderungen deshalb selbst, in jedem Haushalt mit Tankstelle (es sind öffentliche Preise). Der Tipp daraus gehört zu Erika Plus.

Verfahren: Für jede Tagesstunde der mittlere Abstand zum Tagesmittel, neuere Tage zählen mehr. Aus dem Preis von jetzt und
diesem Muster folgt, was heute und morgen zu erwarten ist. Vorhergesagt wird nur der Verlauf im Tag, nie der Ölpreis."""
from __future__ import annotations

import time
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from typing import Any

KEEP_DAYS = 180
EVERY_S = 1800.0
MIN_DAYS = 5                    # vorher kein Tipp
SURE_DAYS = 21                  # vorher „vorläufig“
OPEN = range(6, 22)
JUMP = 0.06                     # Euro je Liter von einer Stunde zur nächsten
WORTH = 0.03                    # Euro je Liter: darunter lohnt sich kein Warten
_next = 0.0


def ensure_table() -> None:
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS fuel_price_history (entity_id TEXT NOT NULL, at TEXT NOT NULL, price REAL NOT NULL, PRIMARY KEY (entity_id, at))")


def _cards(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    from app.modules.fuel.service import FuelService
    return (FuelService().get_display_data(cfg) or {}).get("cards") or []


def collect(cfg: dict[str, Any], now: datetime | None = None, force: bool = False) -> int:
    """Neue Preisänderungen der ausgewählten Tankstellen holen (halbstündlich; beim ersten Mal so weit zurück, wie es geht)."""
    global _next
    from app.services import equipment
    if not force and time.monotonic() < _next or not equipment.fuel(cfg):
        return 0
    _next = time.monotonic() + EVERY_S
    from app.database.db import get_connection
    from app.search.providers.homeassistant import HomeAssistantProvider
    ensure_table()
    now, ha, added = now or datetime.now(timezone.utc), HomeAssistantProvider(), 0
    entities = dict.fromkeys(str(e.get("entity_id")) for c in _cards(cfg) for e in [c.get("primary") or {}, *(c.get("alternatives") or [])[:3]] if e.get("entity_id"))
    for entity in list(entities)[:6]:
        with get_connection() as conn:
            last = conn.execute("SELECT MAX(at) AS a FROM fuel_price_history WHERE entity_id=?", (entity,)).fetchone()["a"]
        since = max(datetime.fromisoformat(last) if last else now - timedelta(days=10), now - timedelta(days=10))
        rows = []
        for s in ha.get_history(entity, since, now, chunk_hours=48) or []:
            try:
                price = float(str(s.get("state")).replace(",", "."))
                at = datetime.fromisoformat(str(s.get("last_changed") or s.get("last_updated")).replace("Z", "+00:00")).astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
            if 0.3 < price < 5 and at > since:
                rows.append((entity, at.isoformat(timespec="seconds"), price))
        with get_connection() as conn:
            for r in rows:
                added += conn.execute("INSERT OR IGNORE INTO fuel_price_history(entity_id, at, price) VALUES (?,?,?)", r).rowcount
            conn.execute("DELETE FROM fuel_price_history WHERE at < ?", ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
    return added


def _series(entity: str) -> tuple[list[datetime], list[float]]:
    from app.database.db import get_connection
    ensure_table()
    with get_connection() as conn:
        rows = conn.execute("SELECT at, price FROM fuel_price_history WHERE entity_id=? ORDER BY at", (entity,)).fetchall()
    return [datetime.fromisoformat(r["at"]) for r in rows], [float(r["price"]) for r in rows]


def full_days(entity: str, today: date, tz: Any) -> dict[date, dict[int, float]]:
    """{Tag: {Stunde: Preis zur halben Stunde}}, nur vollständige vergangene Tage."""
    times, prices = _series(entity)
    if not times:
        return {}
    out: dict[date, dict[int, float]] = {}
    day = max(times[0].astimezone(tz).date() + timedelta(days=1), today - timedelta(days=60))
    while day < today:
        row, changes = {}, 0
        for h in range(24):
            i = bisect_right(times, datetime(day.year, day.month, day.day, h, 30, tzinfo=tz)) - 1
            if i >= 0:
                row[h] = prices[i]
        lo, hi = datetime(day.year, day.month, day.day, tzinfo=tz), datetime(day.year, day.month, day.day, tzinfo=tz) + timedelta(days=1)
        changes = bisect_right(times, hi) - bisect_right(times, lo)
        if len(row) == 24 and changes:          # ohne eine einzige Änderung war eher der Sensor weg als der Preis stabil
            out[day] = row
        day += timedelta(days=1)
    return out


def pattern(days: dict[date, dict[int, float]], today: date) -> dict[int, float]:
    """Mittlerer Abstand zum Tagesmittel je Stunde; die Gewichte halbieren sich alle zwei Wochen."""
    total, weight = dict.fromkeys(range(24), 0.0), 0.0
    for day, row in days.items():
        w = 0.5 ** ((today - day).days / 14)
        mean = sum(row[h] for h in OPEN) / len(OPEN)
        for h in range(24):
            total[h] += w * (row[h] - mean)
        weight += w
    return {h: v / weight for h, v in total.items()} if weight else {}


def benefit(days: dict[date, dict[int, float]]) -> float:
    """Rückprobe: Was hätte die beste Stunde gegenüber einer beliebigen gebracht? Jeder Tag nur mit dem Muster der anderen."""
    gain = []
    for day, row in days.items():
        rest = {d: r for d, r in days.items() if d != day}
        dev = pattern(rest, max(days) + timedelta(days=1))
        if dev:
            best = min(OPEN, key=lambda h: dev[h])
            gain.append(sum(row[h] for h in OPEN) / len(OPEN) - row[best])
    return sum(gain) / len(gain) if gain else 0.0


def _span(dev: dict[int, float], best: int) -> tuple[int, int]:
    """Stunden um die beste herum, die fast genauso günstig sind."""
    a = b = best
    while b + 1 in OPEN and dev[b + 1] <= dev[best] + 0.015:       # bis zum nächsten Sprung zählt alles
        b += 1
    while a - 1 in OPEN and dev[a - 1] <= dev[best] + 0.015 and b - a < 4:
        a -= 1
    return a, b + 1


def _de(x: float) -> str:
    return f"{x:.3f}".replace(".", ",")


def advise(label: str, station: str, price: float, days: dict[date, dict[int, float]], now: datetime) -> dict[str, Any]:
    out: dict[str, Any] = {"label": label, "station": station, "price": price, "days": len(days), "sure": len(days) >= SURE_DAYS, "hours": [], "level": "learning"}
    if len(days) < MIN_DAYS:
        out["text"] = f"{label} kostet gerade {_de(price)} Euro. Für einen Tipp sammle ich noch Preise, bisher {len(days)} von {MIN_DAYS} Tagen."
        return out
    dev = pattern(days, now.date())
    out["hours"] = [{"h": h, "cent": round(dev[h] * 100, 1)} for h in OPEN]
    level = price - dev[now.hour]               # so läge der Tag im Mittel
    later = [h for h in OPEN if h > now.hour]
    options = [(level + dev[h], 0, h) for h in later] + [(level + dev[h], 1, h) for h in OPEN]
    cost, day, hour = min(options, key=lambda o: (round(o[0], 3), o[1], o[2]))
    today_best = min(((level + dev[h], h) for h in later), default=None)
    if today_best and today_best[0] <= cost + 0.02:             # wegen zwei Cent nicht bis morgen warten
        cost, day, hour = today_best[0], 0, today_best[1]
    hint = "" if out["sure"] else f" Das ist noch vorläufig, ich kenne erst {len(days)} Tage."
    gain = price - cost
    a, b = _span(dev, hour)
    if day == 0:
        a = max(a, now.hour + 1)
    if gain >= WORTH and benefit(days) > 0.01:
        # Springt der Preis direkt danach hoch, zählt vor allem das Ende: „vor 12 Uhr“
        clock = f"vor {b} Uhr" if b in OPEN and dev[b] - dev[b - 1] >= JUMP else f"zwischen {a} und {b} Uhr"
        when = f"{'heute' if day == 0 else 'morgen'} {clock}"
        out.update(level="wait", when=when, cent=round(gain * 100))
        out["text"] = f"{label} kostet gerade {_de(price)} Euro. Warte lieber: {when} ist es meist etwa {round(gain * 100)} Cent günstiger.{hint}"
    else:
        out["level"] = "now"
        rise = next((h for h in later if dev[h] - dev[h - 1] >= JUMP), None)
        soon = f" Um {rise} Uhr springt der Preis meist um etwa {round((dev[rise] - dev[rise - 1]) * 100)} Cent hoch." if rise and rise - now.hour <= 5 else ""
        out["text"] = f"{label} kostet gerade {_de(price)} Euro. Das ist ein guter Moment, viel günstiger wird es bis morgen meist nicht.{soon}{hint}"
    return out


def advice_all(cfg: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    out = []
    for card in _cards(cfg)[:3]:
        e = card.get("primary") or {}
        try:
            price = float(e.get("price"))
        except (TypeError, ValueError):
            continue
        days = full_days(str(e.get("entity_id")), now.date(), now.tzinfo)
        out.append(advise(str(card.get("label") or "Sprit"), str(e.get("_station_name") or e.get("name") or ""), price, days, now))
    return out
