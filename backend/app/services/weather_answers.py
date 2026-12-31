"""Genaue Antworten auf Wetterfragen aus den Stundenwerten.

Bisher kam auf „Regnet es heute Abend?“, „Wie warm wird es heute?“ oder „Gibt es Sturm?“ entweder der Satz zum
Wetter von jetzt oder das Sprachmodell musste raten. Hier zählt, wonach gefragt wurde; ohne Netz, nur aus ``data``."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable

_I = re.IGNORECASE
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
_NUM = {"einem": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8}
RAIN = {51, 53, 55, 61, 63, 65, 80, 81, 82, 95, 96, 99}
SNOW = {71, 73, 75, 77, 85, 86}
STORM_KMH = 62                    # Beaufort 8

# (Muster, Name, von, bis); bis > 24 reicht in den nächsten Tag
_PARTS = ((r"silvesternacht|neujahrsnacht|heute\s+nacht|in\s+der\s+nacht|über\s+nacht|nachts|\bnacht\b", "Nacht", 22, 30),
          (r"heute\s+morgen|morgen\s+früh|\bfrüh\b|morgens|am\s+morgen", "früh", 6, 10),
          (r"vormittag\w*", "Vormittag", 8, 12), (r"nachmittag\w*", "Nachmittag", 12, 18),
          (r"\bmittag\w*", "Mittag", 11, 14), (r"\babend\w*", "Abend", 18, 23))


# „um 22, 23 und 24 Uhr“, von der Spracheingabe auch „um 22 23 und 24 Uhr“; „zwischen 22 und 2 Uhr“, „von 20 bis 24 Uhr“
_CLOCK = r"\d{1,2}(?:[:.]\d\d)?(?:\s*uhr)?"
_CLOCKS = re.compile(rf"(?<![\d.:])(?:(?P<lead>zwischen|von|ab|um|gegen)\s+)?(?P<all>{_CLOCK}(?:(?:\s*,\s*(?:und\s+|oder\s+)?|\s+(?:und|oder|bis)\s+|\s*[-–]\s*|\s+)(?:um\s+)?{_CLOCK})+)(?![\d.:])")
_AMOUNT = re.compile(r"\bwie\s*viel\w*\b(?!\s+uhr)|\w+menge\b|\bwie\s+(?:hoch|stark)\b", _I)


@dataclass(frozen=True)
class Hour:
    at: datetime
    temp: float
    code: int
    chance: float
    mm: float
    wind: float


@dataclass(frozen=True)
class When:
    first: date
    last: date
    label: str                    # „heute“, „morgen früh“, „am Mittwoch“, „in den nächsten Tagen“
    start: datetime | None = None  # nur bei Tageszeit oder Uhrzeit
    end: datetime | None = None
    asked: bool = True            # ohne Zeitangabe False
    each: tuple[datetime, ...] = ()  # einzeln genannte Stunden

    @property
    def single(self) -> bool:
        return self.first == self.last


def hours(data: dict[str, Any], tz: Any) -> list[Hour]:
    out = []
    for day, rows in sorted((data.get("hourly_by_day") or {}).items()):
        for h in rows or []:
            try:
                at = datetime.fromisoformat(f"{day}T{h['time']}").replace(tzinfo=tz)
                out.append(Hour(at, float(h["temp"]), int(h.get("code") or 0), float(h.get("precip_prob") or 0),
                                float(h.get("precipitation") or 0), float(h.get("windspeed") or 0)))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def _days(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {d["iso_date"]: d for d in [data.get("today"), data.get("tomorrow"), *(data.get("forecast_days") or [])] if d and d.get("iso_date")}


def grad(x: float) -> str:
    n = round(x)
    return f"{'minus ' if n < 0 else ''}{abs(n)}"


def _mm(x: float) -> str:
    return f"{x:.1f}".replace(".", ",") if x < 10 else str(round(x))


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} und {parts[-1]}"


def _up(text: str) -> str:
    return text[:1].upper() + text[1:]


def day_word(d: date, today: date) -> str:
    n = (d - today).days
    return {0: "heute", 1: "morgen", 2: "übermorgen"}.get(n) or (f"am {DAYS[d.weekday()]}" if 0 < n < 7 else f"am {DAYS[d.weekday()]}, dem {d.day}.{d.month}." if 0 < n < 14 else f"am {d.day}.{d.month}.")


def _clocks(q: str) -> tuple[list[int], bool] | None:
    """Mehrere Uhrzeiten: Stunden ab Mitternacht (nach 24 weitergezählt) und ob ein Zeitraum gemeint ist."""
    m = next((m for m in _CLOCKS.finditer(q) if "uhr" in m["all"] or m["lead"]), None)
    if not m:
        return None
    found = [int(x) for x in re.findall(r"(\d{1,2})(?:[:.]\d\d)?", m["all"])]
    if max(found) > 24:
        return None
    for i in range(1, len(found)):
        while found[i] <= found[i - 1]:
            found[i] += 24
    span = len(found) == 2 and (m["lead"] == "zwischen" or bool(re.search(r"\bbis\b|[-–]", m["all"])))
    return (found, span) if found[-1] - found[0] <= 24 else None


def when(text: str, now: datetime) -> When:
    from app.search.providers.weather import WeatherProvider
    q, today = " ".join((text or "").lower().split()), now.date()
    this_morning = bool(re.search(r"\bheute\s+morgen\b", q))
    day, asked = None, True
    if m := re.search(rf"\bin\s+(\d|{'|'.join(_NUM)})\s+tag(?:en)?\b", q):
        day = today + timedelta(days=int(m[1]) if m[1].isdigit() else _NUM[m[1]])
    elif re.search(r"\bin\s+einer\s+woche\b|\bheute\s+in\s+(?:8|acht)\s+tagen\b", q):
        day = today + timedelta(days=7)
    elif "übermorgen" in q:
        day = today + timedelta(days=2)
    elif re.search(r"\bmorgen\b", q) and not this_morning and not re.search(r"\bam\s+morgen\b", q):
        day = today + timedelta(days=1)
    elif re.search(r"\bheute\b|\bheut\b", q):
        day = today
    elif "wochenende" in q and today.weekday() == 6 and (now.hour >= 15 or re.search(r"\b(?:nächste|kommende)", q)):
        return When(today + timedelta(days=6), today + timedelta(days=7), "am nächsten Wochenende")
    elif m := re.search(rf"\b(\d{{1,2}})\.\s?({'|'.join(x.lower() for x in MONTHS)})\b", q):
        try:
            day = date(today.year, [x.lower() for x in MONTHS].index(m[2]) + 1, int(m[1]))
            day = day if day >= today - timedelta(days=30) else day.replace(year=day.year + 1)
        except ValueError:
            day = None
    else:
        span = WeatherProvider._requested_days(q, today)
        if span:
            if len(span) == 1:
                day = span[0]
            else:
                label = ("am Wochenende" if "wochenende" in q else "nächste Woche" if re.search(r"\b(?:nächste|kommende)\s+woche\b", q)
                         else "diese Woche" if re.search(r"\bwoche\b", q) else "in den nächsten Tagen")
                return When(span[0], span[-1], label)
        elif (i := next((n for n, d in enumerate(DAYS) if re.search(rf"\b{d.lower()}", q)), -1)) >= 0:
            day = today + timedelta(days=(i - today.weekday()) % 7 or 7)
    part = next(((name, a, b) for rx, name, a, b in _PARTS if re.search(rx, q)), None)
    several = _clocks(q)
    midnight_said = "mitternacht" in q
    if day is None and not part and not several and not midnight_said and not re.search(r"\bum\s+\d", q):
        asked = False
    day = day or today
    word = day_word(day, today)
    midnight = datetime(day.year, day.month, day.day, tzinfo=now.tzinfo)
    if several:
        said, span = several
        if day == today and "heute" not in q and midnight + timedelta(hours=said[-1]) < now - timedelta(hours=1):
            day, midnight, word = day + timedelta(days=1), midnight + timedelta(days=1), "morgen"
        clock = [h if h <= 24 else h - 24 for h in said]
        marks = [midnight + timedelta(hours=h) for h in said]
        if span:
            return When(day, day, f"{word} zwischen {clock[0]} und {clock[1]} Uhr", marks[0], marks[1])
        return When(day, day, f"{word} um {_join([str(h) for h in clock])} Uhr", marks[0], marks[-1] + timedelta(hours=1), each=tuple(marks))
    m = re.search(r"\b(um|gegen|ab)\s+(\d{1,2})(?:[:.]\d\d)?\s*(?:uhr)?\b", q)
    if m and int(m[2]) <= 24 or midnight_said:
        h = int(m[2]) if m else 24
        if part and part[0] == "Nacht" and h < 12 and not (day == today and now.hour < 6):
            h += 24                                      # „heute Nacht um 2 Uhr“ ist schon morgen
        elif part and part[0] in ("Nachmittag", "Abend") and h < 12:
            h += 12
        elif h == 0 and day == today and now.hour:
            h = 24                                       # „heute um 0 Uhr“ meint die kommende Mitternacht
        elif h == 24 and day == today and not now.hour:
            h = 0
        at = midnight + timedelta(hours=h)
        name = "Mitternacht" if h in (0, 24) else f"{h % 24} Uhr"
        if m and m[1] == "ab" and h < 24:
            return When(day, day, f"{word} ab {name}", at, midnight + timedelta(hours=24))
        if at < now - timedelta(hours=1) and day == today and "heute" not in q:
            at += timedelta(days=1)
            word = "morgen"
        if h > 24:
            word = {"heute": "heute Nacht", "morgen": "morgen Nacht"}.get(word, f"in der Nacht {word}")
        return When(day if h == 24 else at.date(), day if h == 24 else at.date(), f"{word} um {name}", at, at + timedelta(hours=1))
    if part:
        name, a, b = part
        if name == "Nacht":
            if day == today and now.hour < 6:            # die laufende Nacht
                midnight -= timedelta(days=1)
            label = {"heute": "heute Nacht", "morgen": "morgen Nacht"}.get(word, f"in der Nacht {word}")
        else:
            label = "heute früh" if name == "früh" and day == today else f"{word} früh" if name == "früh" else f"{word}{'' if word.startswith('am') else ' '}{name if not word.startswith('am') else name.lower()}"
        return When(day, day, label, midnight + timedelta(hours=a), midnight + timedelta(hours=b))
    return When(day, day, word, asked=asked)


class Ask:
    """Eine Frage zu einem Ort, mit den Werten, die dafür gelten."""

    def __init__(self, text: str, data: dict[str, Any], now: datetime, place: str = "") -> None:
        self.q = " ".join((text or "").lower().split())
        self.data, self.now, self.today = data, now, now.date()
        self.at = f" {'auf' if place and re.search(rf'\bauf\s+{re.escape(place)}', text or '', _I) else 'in'} {place}" if place else ""
        self.w = when(text, now)
        self.all = hours(data, now.tzinfo)
        self.current = data.get("current") or {}
        self.days = _days(data)

    # ── Ausschnitte ──
    def span(self, w: When | None = None, ahead_only: bool = True) -> list[Hour]:
        w = w or self.w
        if w.each:
            rows = [h for h in self.all if h.at in w.each]
        elif w.start and w.end:
            rows = [h for h in self.all if w.start <= h.at < w.end]
        else:
            rows = [h for h in self.all if w.first <= h.at.date() <= w.last]
        return [h for h in rows if h.at > self.now - timedelta(hours=1)] if ahead_only else rows

    def spells(self, rows: list[Hour], test: Callable[[Hour], bool]) -> list[tuple[datetime, datetime]]:
        """Zusammenhängende Abschnitte; eine einzelne Stunde Pause trennt nicht."""
        out: list[list[datetime]] = []
        for h in rows:
            if not test(h):
                continue
            end = h.at + timedelta(hours=1)
            if out and h.at - out[-1][1] <= timedelta(hours=1):
                out[-1][1] = end
            else:
                out.append([h.at, end])
        return [(a, b) for a, b in out]

    def times(self, spells: list[tuple[datetime, datetime]], rows: list[Hour]) -> str:
        if rows and len(spells) == 1 and spells[0][0] <= rows[0].at and spells[0][1] > rows[-1].at:
            return "die ganze Zeit"
        said = []
        for a, b in spells[:3]:
            if a <= self.now:
                said.append(f"bis etwa {b.hour or 24} Uhr")
            elif rows and b > rows[-1].at:
                said.append(f"ab etwa {a.hour} Uhr")
            elif b - a <= timedelta(hours=1):
                said.append(f"gegen {a.hour} Uhr")
            else:
                said.append(f"zwischen {a.hour} und {b.hour or 24} Uhr")
        return _join(said) + (" und später noch einmal" if len(spells) > 3 else "")

    def missing(self) -> str | None:
        """Für diesen Tag gibt es keine Werte."""
        if self.w.first.isoformat() in self.days or any(h.at.date() == self.w.first for h in self.all):
            return None
        if self.w.first < self.today:
            return "Vergangenes Wetter zeichne ich nicht auf, das kann ich dir nicht sagen."
        last = date.fromisoformat(max(self.days)) if self.days else None
        return f"So weit reicht die Vorhersage nicht, sie geht nur bis {DAYS[last.weekday()]}, {last.day}.{last.month}." if last else None

    def low_high(self, w: When | None = None, ahead_only: bool = False) -> tuple[float, float] | None:
        w = w or self.w
        rows = self.span(w, ahead_only)
        if rows:
            return min(h.temp for h in rows), max(h.temp for h in rows)
        d = self.days.get(w.first.isoformat()) or {}
        return (d["temp_min"], d["temp_max"]) if d.get("temp_max") is not None and d.get("temp_min") is not None else None

    def temps(self, lh: tuple[float, float]) -> str:
        return f"{grad(lh[0])} bis {grad(lh[1])} Grad" if round(lh[0]) != round(lh[1]) else f"etwa {grad(lh[1])} Grad"

    # ── Antworten ──
    def _clock(self, h: Hour) -> str:
        """Uhrzeit, wie gefragt: 24 Uhr bleibt 24 Uhr."""
        return f"{24 if h.at.hour == 0 and h.at.date() > self.w.first else h.at.hour} Uhr"

    def _fall_each(self, rows: list[Hour], snow: bool) -> str:
        """„Wie viel regnet es um 22, 23 und 24 Uhr?“: Stunde für Stunde."""
        if not any(h.mm >= 0.1 or h.code in SNOW for h in rows):
            return f"{_up(self.w.label)} bleibt es{self.at} trocken."
        def one(h: Hour) -> str:
            if h.code in SNOW:
                return f"um {self._clock(h)} Schnee"
            return f"um {self._clock(h)} etwa {_mm(h.mm)} Liter{' Regen' if snow else ''}" if h.mm >= 0.1 else f"um {self._clock(h)} trocken"
        day = day_word(self.w.first, self.today)
        return f"{_up(day)}{self.at}: {_join([one(h) for h in rows])}{', jeweils auf den Quadratmeter' if any(h.mm >= 0.1 and h.code not in SNOW for h in rows) else ''}."

    def rain_chance(self) -> str | None:
        """„Wie hoch ist die Regenwahrscheinlichkeit heute Abend?“"""
        rows = self.span() if self.w.single else []
        if not rows:
            return None
        if self.w.each:
            return f"{_up(day_word(self.w.first, self.today))}{self.at}: {_join([f'um {self._clock(h)} {round(h.chance)} Prozent' for h in rows])}."
        top = max(rows, key=lambda h: h.chance)
        peak = f", am höchsten gegen {top.at.hour} Uhr" if len(rows) > 1 and top.chance - min(h.chance for h in rows) >= 10 else ""
        return f"{_up(self.w.label)} liegt die Regenwahrscheinlichkeit{self.at} bei {'bis zu ' if len(rows) > 1 else ''}{round(top.chance)} Prozent{peak}."

    def fall(self, codes: set[int], noun: str, verb: str) -> str | None:
        """Regen oder Schnee: ja/nein, wann, wie viel. „Wie viel Regen?“ ist keine Ja-Nein-Frage."""
        said = self._fall(codes, noun, verb)
        return _up(re.sub(r"^(?:Ja|Nein), ", "", said)) if said and _AMOUNT.search(self.q) else said

    def _fall(self, codes: set[int], noun: str, verb: str) -> str | None:
        snow = codes is SNOW
        hit = (lambda h: h.code in SNOW) if snow else (lambda h: h.mm >= 0.1 and h.code not in SNOW)
        wants_time = bool(re.search(r"\bwann\b|\bab\s+wann\b", self.q))
        wet_now = float(self.current.get("precipitation") or 0) > 0 or int(self.current.get("weathercode") or 0) in codes
        wet_now = wet_now and (int(self.current.get("weathercode") or 0) in SNOW) == snow
        dry_ask = bool(re.search(r"\btrocken\b", self.q))          # „Bleibt es trocken?“: ja und nein vertauscht
        yes, no = ("Nein", "Ja") if dry_ask else ("Ja", "Nein")
        amount_ask = bool(_AMOUNT.search(self.q))
        if self.w.each and (rows := self.span()):
            return self._fall_each(rows, snow)
        if amount_ask and self.w.first == self.today and self.w.single and not self.w.start and not re.search(r"\b(?:noch|wird|werden|soll\w*|kommt)\b", self.q):
            past = [h for h in self.all if h.at.date() == self.today and h.at < self.now]
            if past and not snow:
                total = sum(h.mm for h in past)
                rest = sum(h.mm for h in self.all if h.at.date() == self.today and h.at >= self.now and hit(h))
                more = f" Bis Mitternacht {'kommen noch' if total >= 0.1 else 'sind'} etwa {_mm(rest)} Liter{'' if total >= 0.1 else ' auf den Quadratmeter'} {'dazu' if total >= 0.1 else 'angesagt'}." if rest >= 0.1 else ""
                return (f"Laut Wetterdienst waren es heute{self.at} bisher etwa {_mm(total)} Liter auf den Quadratmeter." if total >= 0.1 else f"Heute hat es{self.at} laut Wetterdienst noch nicht geregnet.") + more
        if not self.w.asked or re.search(r"\b(?:gerade|jetzt|im\s+moment|aktuell)\b", self.q):
            ahead = [h for h in self.all if h.at > self.now - timedelta(hours=1)]
            if wet_now:
                end = next((h for i, h in enumerate(ahead) if i and not any(hit(x) for x in ahead[i:i + 2])), None)
                more = "" if not end else f" Voraussichtlich hört es {'' if end.at.date() == self.today else day_word(end.at.date(), self.today) + ' '}gegen {end.at.hour} Uhr auf."
                head = f"Gerade {verb} es{self.at} schon" if wants_time else f"{yes}, gerade {verb} es{self.at}"
                return f"{head}, bei {grad(self.current.get('temperature') or 0)} Grad.{more}"
            first = next((h for h in ahead if h.at > self.now and hit(h)), None)
            reach = f"bis {day_word(ahead[-1].at.date(), self.today)}" if ahead else ""
            head = "" if wants_time else f"{no}, gerade {verb} es{self.at} nicht. "
            if not first:
                return f"{head}In der Vorhersage {reach} ist kein {noun} angesagt." if ahead else None
            if snow or wants_time or first.at - self.now < timedelta(hours=36):
                return f"{head}{_up(day_word(first.at.date(), self.today))} gegen {first.at.hour} Uhr soll es {'anfangen zu schneien' if snow else 'anfangen zu regnen'}."
            return head.strip()
        if not self.w.single:
            good = []
            for i in range((self.w.last - self.w.first).days + 1):
                d = self.w.first + timedelta(days=i)
                rows = self.span(When(d, d, ""))
                if any(hit(h) for h in rows) and (snow or sum(h.mm for h in rows if hit(h)) >= 0.5):
                    good.append(day_word(d, self.today))
            if not good:
                return f"{no}, {self.w.label} ist{self.at} kein{' nennenswerter' if not snow else ''} {noun} angesagt."
            return f"{yes}, {self.w.label} {'schneit' if snow else 'regnet'} es{self.at} {_join(good) if len(good) <= 5 else 'an fast allen Tagen'}."
        rows = self.span()
        if not rows:
            d = self.days.get(self.w.first.isoformat()) or {}
            if self.w.start and self.w.end and self.w.end <= self.now or not d:
                return f"{_up(self.w.label)} ist schon vorbei." if self.w.start else None
            wet = int(d.get("weathercode") or 0) in codes
            return f"{yes if wet else no}, {self.w.label} ist{self.at} {d.get('description')} angesagt, bei {self.temps((d['temp_min'], d['temp_max']))}." if d.get("temp_max") is not None else None
        spells, total = self.spells(rows, lambda h: hit(h) or wet_now and h.at <= self.now), sum(h.mm for h in rows if hit(h))
        if not spells:
            maybe = max((h.chance for h in rows), default=0)
            low, high = min(h.temp for h in rows), max(h.temp for h in rows)
            if not snow and (white := self.spells(rows, lambda h: h.code in SNOW)):
                return f"Kein Regen, aber Schnee: {self.w.label} schneit es{self.at} {self.times(white, rows)}."
            if not snow and maybe >= 50:
                return f"{'Wahrscheinlich ja' if dry_ask else 'Wahrscheinlich nicht'}, {self.w.label} ist{self.at} ein Schauer aber möglich."
            return f"{no}, {self.w.label} {'ist' if snow else 'bleibt es'}{self.at} {'kein Schnee angesagt' if snow else 'trocken'}, bei {self.temps((low, high))}."
        if len(rows) == 1:
            much = f", etwa {_mm(rows[0].mm)} Liter auf den Quadratmeter in der Stunde" if amount_ask and not snow else ""
            return f"{yes}, {self.w.label} soll es{self.at} {'schneien' if snow else 'regnen'}{much}."
        amount = "" if snow else " Es sind aber nur ein paar Tropfen." if total < 0.3 else f" Zusammen etwa {_mm(total)} Liter auf den Quadratmeter."
        if wet_now and self.w.first == self.today and not self.w.start and self.times(spells, rows) == "die ganze Zeit" and not dry_ask:
            return f"Ja, es {'schneit' if snow else 'regnet'}{self.at} heute weiter.{amount}"
        still = "noch " if wet_now and self.w.first == self.today and spells[0][0] <= self.now else ""
        lead = f"{_up(self.w.label)}" if wants_time or re.match(r"\W*wie\b", self.q) else f"{yes}, {self.w.label}"
        return f"{lead} {'schneit' if snow else 'regnet'} es{self.at} {still}{self.times(spells, rows)}.{amount}"

    def frost(self) -> str | None:
        w = self.w if self.w.asked else When(self.today, self.today + timedelta(days=3), "in den nächsten Tagen")
        rows = self.span(w)
        if not rows:
            return None
        cold = [h for h in rows if h.temp <= 0]
        low = min(rows, key=lambda h: h.temp)
        if not cold:
            return f"Nein, {w.label} ist{self.at} kein Frost angesagt, kälter als {grad(low.temp)} Grad wird es nicht."
        first = cold[0]
        day = "" if w.single else f"{day_word(first.at.date(), self.today)} "
        return f"Ja, {w.label} gibt es{self.at} Frost, zuerst {day}gegen {first.at.hour} Uhr. Am kältesten sind {grad(low.temp)} Grad."

    _SIDES = ("Norden", "Nordosten", "Osten", "Südosten", "Süden", "Südwesten", "Westen", "Nordwesten")

    @staticmethod
    def _force(kmh: float) -> str:
        return "kaum Wind" if kmh < 6 else "schwach" if kmh < 20 else "mäßig" if kmh < 39 else "kräftig" if kmh < STORM_KMH else "stürmisch"

    def wind(self) -> str | None:
        storm = bool(re.search(r"\b(?:sturm\w*|stürm\w*|orkan)\b", self.q))
        if storm or not self.w.single:
            w = self.w if self.w.asked else When(self.today, self.today + timedelta(days=4), "in den nächsten Tagen")
            rows = self.span(w)
            if not rows:
                return None
            top = max(rows, key=lambda h: h.wind)
            on = "" if w.single else f"{day_word(top.at.date(), self.today)} "
            if top.wind >= STORM_KMH:
                return f"Ja, {on or w.label + ' '}wird es{self.at} stürmisch, gegen {top.at.hour} Uhr mit bis zu {round(top.wind)} km/h."
            head = f"Nein, {w.label} ist{self.at} kein Sturm angesagt." if storm else ""
            return f"{head} Am stärksten weht der Wind {on}gegen {top.at.hour} Uhr mit {round(top.wind)} km/h{', in Böen auch mehr' if top.wind >= 30 else ''}.".strip()
        if self.w.asked and (self.w.start or self.w.first > self.today or re.search(r"\bwird\b", self.q)):
            rows = self.span()
            if not rows:
                return None
            top = max(rows, key=lambda h: h.wind)
            return f"{_up(self.w.label)} weht der Wind{self.at} mit bis zu {round(top.wind)} km/h, das ist {self._force(top.wind).replace('kaum Wind', 'kaum spürbar')}."
        speed = self.current.get("windspeed")
        if speed is None:
            return None
        deg = self.current.get("winddirection")
        side = f" aus {self._SIDES[round(float(deg) / 45) % 8]}" if deg is not None and speed >= 3 else ""
        head = "" if not re.match(r"\W*(?:erika\W+)?(?:ist|weht|gibt)\b", self.q) else "Ja. " if speed >= 25 else "Ein wenig. " if speed >= 12 else "Nein, kaum. "
        return f"{head}Gerade kommt der Wind{self.at}{side} mit {round(speed)} km/h, das ist {self._force(speed).replace('kaum Wind', 'kaum spürbar')}." if side else f"{head}Gerade ist es{self.at} fast windstill."

    def sun(self) -> str | None:
        if not self.w.single:
            good = [day_word(d, self.today) for i in range((self.w.last - self.w.first).days + 1)
                    if (d := self.w.first + timedelta(days=i)) and len(self._bright(When(d, d, ""))) >= 3]
            return f"{_up(self.w.label)} zeigt sich die Sonne{self.at} am ehesten {_join(good)}." if good else f"{_up(self.w.label)} ist{self.at} kaum Sonne angesagt."
        if self.w.first == self.today and not self.w.start and self.now.hour >= self._light(self.today)[1] - 1:
            return "Heute nicht mehr, es ist schon Abend."
        a, b = self._light(self.w.first)
        rows = [h for h in self.span() if a <= h.at.hour < b]
        if not rows:
            return None
        bright = self._bright(self.w)
        if not bright:
            return f"Nein, {self.w.label} bleibt es{self.at} bewölkt." if not re.match(r"\W*wie\b", self.q) else f"{_up(self.w.label)} zeigt sich die Sonne{self.at} wohl gar nicht."
        spells = self.spells(rows, lambda h: h.code <= 2 and h.mm < 0.1)
        full = sum(1 if h.code <= 1 else 0.5 for h in bright) >= len(rows) * 0.7
        return f"{'Ja, ' + self.w.label if not re.match(r'\W*(?:wie|wann)\b', self.q) else _up(self.w.label)} scheint{self.at} {'viel Sonne' if full else 'zeitweise die Sonne'}, {self.times(spells, rows)}.".replace(", die ganze Zeit", "")

    @staticmethod
    def _light(d: date) -> tuple[int, int]:
        """Helle Stunden, grob nach Jahreszeit."""
        return (9, 16) if d.month in (11, 12, 1) else (8, 18) if d.month in (2, 3, 10) else (7, 20)

    def _bright(self, w: When) -> list[Hour]:
        a, b = self._light(w.first)
        return [h for h in self.span(w) if a <= h.at.hour < b and h.code <= 2 and h.mm < 0.1]

    def warm(self) -> str | None:
        """„Wie warm ist/wird es …?“"""
        cold = bool(re.search(r"\b(?:kalt|kälte\w*|frisch|kühl)\b", self.q))
        future = bool(re.search(r"\bwird\b|\bwerden\b", self.q))
        t, feel = self.current.get("temperature"), self.current.get("feels_like")
        if self.w.start:
            rows = self.span()
            if not rows:
                return None
            if self.w.each:
                return f"{_up(day_word(self.w.first, self.today))} sind es{self.at} {_join([f'um {self._clock(h)} etwa {grad(h.temp)} Grad' for h in rows])}."
            if len(rows) == 1:
                return f"{_up(self.w.label)} sind es{self.at} etwa {grad(rows[0].temp)} Grad."
            low = min(rows, key=lambda h: h.temp)
            if cold or "Nacht" in self.w.label:
                return f"{_up(self.w.label)} geht es{self.at} bis auf {grad(low.temp)} Grad herunter, am kältesten gegen {low.at.hour} Uhr."
            return f"{_up(self.w.label)} sind es{self.at} {self.temps((low.temp, max(h.temp for h in rows)))}."
        if (not self.w.asked or self.w.first == self.today and not future) and self.w.single:
            if t is None:
                return None
            felt = f", gefühlt {grad(feel)}" if feel is not None and abs(feel - t) >= 2 else ""
            return f"{'Draußen sind' if not self.at else 'Gerade sind'} es{self.at} {'gerade ' if not self.at else ''}{grad(t)} Grad{felt}."
        if not self.w.single:
            return self.outlook()
        rows = self.span(ahead_only=False)
        lh = self.low_high()
        if not lh:
            return None
        if self.w.first == self.today and rows:
            ahead = self.span()
            top = max(rows, key=lambda h: h.temp)
            if ahead and t is not None and max(h.temp for h in ahead) <= t + 0.5 and top.at < self.now:
                return f"Wärmer als jetzt wird es heute{self.at} nicht mehr, gerade sind es {grad(t)} Grad."
        if not rows:
            return f"{_up(self.w.label)} werden es{self.at} {self.temps(lh)}."
        pick = (min if cold else max)(rows, key=lambda h: h.temp)
        if cold:
            return f"{_up(self.w.label)} sind es{self.at} mindestens {grad(lh[0])} Grad, am kältesten gegen {pick.at.hour} Uhr, und höchstens {grad(lh[1])} Grad."
        peak = f", am wärmsten gegen {pick.at.hour} Uhr" if pick.at.hour >= 8 else ""
        return f"{_up(self.w.label)} werden es{self.at} bis zu {grad(lh[1])} Grad{peak}. Kälter als {grad(lh[0])} Grad wird es nicht."

    def warmest_hour(self) -> str | None:
        rows = self.span(ahead_only=False)
        if not rows or not self.w.single:
            return None
        cold = "kält" in self.q
        pick = (min if cold else max)(rows, key=lambda h: h.temp)
        return f"{_up(self.w.label)} ist es{self.at} gegen {pick.at.hour} Uhr am {'kältesten' if cold else 'wärmsten'}, mit etwa {grad(pick.temp)} Grad."

    def compare(self) -> str | None:
        """„Ist es morgen wärmer als heute?“, „Wird es wieder wärmer?“"""
        a, b = self.days.get(self.today.isoformat()), self.days.get((self.today + timedelta(days=1)).isoformat())
        if re.search(r"\bmorgen\b", self.q) and a and b and a.get("temp_max") is not None and b.get("temp_max") is not None:
            diff = round(b["temp_max"]) - round(a["temp_max"])
            text = f"heute sind es bis zu {grad(a['temp_max'])} Grad, morgen {grad(b['temp_max'])}"
            if not diff:
                return f"Etwa gleich: {text}."
            warmer = diff > 0
            asked_warm = bool(re.search(r"\bwärmer\b", self.q))
            return f"{'Ja' if warmer == asked_warm else 'Nein'}, morgen wird es{self.at} {'wärmer' if warmer else 'kälter'}: {text}."
        rest = [(date.fromisoformat(k), d) for k, d in sorted(self.days.items()) if date.fromisoformat(k) > self.today and d.get("temp_max") is not None]
        if not a or a.get("temp_max") is None or not rest:
            return None
        cold = bool(re.search(r"\b(?:kälter|kalt|kühler)\b", self.q))
        d, x = (min if cold else max)(rest, key=lambda r: r[1]["temp_max"])
        diff = round(x["temp_max"]) - round(a["temp_max"])
        if (diff < 2 and not cold) or (diff > -2 and cold):
            end = rest[-1][0]
            return f"Bis zum {end.day}.{end.month}. wird es{self.at} nicht nennenswert {'kälter' if cold else 'wärmer'}, {'tagsüber bleiben es mindestens' if cold else 'mehr als'} {grad(x['temp_max'])} Grad{'' if cold else ' sind nicht angesagt'}."
        return f"{'Am kältesten' if cold else 'Am wärmsten'} wird es{self.at} {day_word(d, self.today)} mit bis zu {grad(x['temp_max'])} Grad, heute sind es {grad(a['temp_max'])}."

    def best_day(self) -> str | None:
        rest = [(date.fromisoformat(k), d) for k, d in sorted(self.days.items()) if self.today <= date.fromisoformat(k) <= self.today + timedelta(days=6) and d.get("temp_max") is not None]
        if self.w.asked and not self.w.single:
            rest = [r for r in rest if self.w.first <= r[0] <= self.w.last] or rest
        if len(rest) < 2:
            return None
        if re.search(r"\bwärmste\w*|kälteste\w*", self.q):
            cold = "kälteste" in self.q
            d, x = (min if cold else max)(rest, key=lambda r: r[1]["temp_min" if cold else "temp_max"])
            return f"Der {'kälteste' if cold else 'wärmste'} Tag {'ist' if d == self.today else 'wird'}{self.at} {day_word(d, self.today).replace('am ', 'der ')}, mit {self.temps((x['temp_min'], x['temp_max']))}."
        d, x = max(rest, key=lambda r: (-float(r[1].get("precipitation") or 0) * 2 + len(self._bright(When(r[0], r[0], ""))) + r[1]["temp_max"] * 0.5))
        return f"Am schönsten wird es{self.at} wohl {day_word(d, self.today)}: {x.get('description')}, {self.temps((x['temp_min'], x['temp_max']))}{self._rainy(x)}."

    @staticmethod
    def _rainy(d: dict[str, Any]) -> str:
        mm = float(d.get("precipitation") or 0)
        return f", etwa {_mm(mm)} Liter Regen" if mm >= 0.5 and int(d.get("weathercode") or 0) not in SNOW else ""

    def umbrella(self) -> str | None:
        rows = [h for h in self.span() if self.w.start or 6 <= h.at.hour < 22]
        if not rows:
            return None
        spells = self.spells(rows, lambda h: h.mm >= 0.1)
        if not spells:
            return f"Nein, {self.w.label} bleibt es{self.at} trocken." if max(h.chance for h in rows) < 50 else f"Eher nicht, {self.w.label} ist{self.at} aber ein Schauer möglich."
        few = sum(h.mm for h in rows) < 0.3
        return f"{'Kaum' if few else 'Ja'}, {self.w.label} {'gibt es höchstens ein paar Tropfen' if few else 'regnet es' + self.at} {self.times(spells, rows)}."

    def jacket(self) -> str | None:
        rows = [h for h in self.span() if self.w.start or 7 <= h.at.hour < 22] or self.span()
        if not rows:
            return None
        low, high = min(h.temp for h in rows), max(h.temp for h in rows)
        head = "Nein, eine Jacke brauchst du nicht" if low >= 19 else "Eine leichte Jacke reicht" if high >= 16 else "Ja, nimm eine warme Jacke" if high >= 4 else "Ja, eine dicke Winterjacke"
        wet = " Es soll auch regnen, also besser etwas Wasserdichtes." if sum(h.mm for h in rows) >= 0.3 else ""
        return f"{head}, {self.w.label} sind es{self.at} {self.temps((low, high))}.{wet}"

    def outside(self) -> str | None:
        """Grillen, Rad fahren, spazieren gehen: Regen, Temperatur und Wind in einem Urteil."""
        w = self.w
        rows = [h for h in self.span() if w.start or 8 <= h.at.hour < 21]
        if not rows and w.first == self.today:
            w = When(self.today + timedelta(days=1), self.today + timedelta(days=1), "morgen")
            rows = [h for h in self.span(w) if 8 <= h.at.hour < 21]
        if not rows or not w.single:
            return None
        wet_now = w.first == self.today and (float(self.current.get("precipitation") or 0) > 0 or int(self.current.get("weathercode") or 0) in RAIN)
        spells = self.spells(rows, lambda h: h.mm >= 0.1 or wet_now and h.at <= self.now)
        low, high, wind = min(h.temp for h in rows), max(h.temp for h in rows), max(h.wind for h in rows)
        warm_needed = bool(re.search(r"grill|sitzen|baden|strand|essen|feiern", self.q))
        dry = [h for h in rows if h.mm < 0.1 and h.chance <= 50]
        bits = [f"{self.temps((low, high))}"] + ([f"Wind bis {round(wind)} km/h"] if wind >= 25 else [])
        icy = low <= 0 and "rad" in self.q
        if wet_now:
            after = next((h.at for h in rows if h.at > self.now and h.mm < 0.1), None)
            return f"Gerade regnet es{self.at}. " + (f"Ab etwa {after.hour} Uhr soll es trocken sein, bei {_join(bits)}." if after else f"Heute wird das nicht mehr besser, bei {_join(bits)}.")
        if not spells:
            head = "trocken bleibt es, aber es ist kalt" if warm_needed and high < 12 else "trocken bleibt es, es kann aber glatt sein" if icy else "trocken bleibt es, es wird aber stürmisch" if wind >= 50 else "das passt, es bleibt trocken"
            return f"{_up(w.label)}{self.at}: {_up(head)}, bei {_join(bits)}."
        if len(dry) >= 3 and len(rows) > 3 and not (warm_needed and high < 12):
            gaps = max(self.spells(rows, lambda h: h.mm < 0.1), key=lambda s: s[1] - s[0])
            if gaps[1] - gaps[0] >= timedelta(hours=2):
                return f"{_up(w.label)} regnet es{self.at} zeitweise. Am ehesten passt es zwischen {max(gaps[0], rows[0].at).hour} und {gaps[1].hour or 24} Uhr, bei {_join(bits)}."
        return f"{_up(w.label)} sieht es{self.at} nicht gut aus: Regen {self.times(spells, rows)}, {_join(bits)}."

    def outlook(self) -> str | None:
        """Mehrere Tage, zum Zuhören: höchstens vier einzeln, sonst zusammengefasst."""
        rows = [(date.fromisoformat(k), d) for k, d in sorted(self.days.items()) if self.w.first <= date.fromisoformat(k) <= self.w.last and d.get("temp_max") is not None]
        if not rows:
            return self.missing()
        say = lambda d, x: f"{_up(day_word(d, self.today))} {x.get('description')}, {self.temps((x['temp_min'], x['temp_max']))}{self._rainy(x)}"  # noqa: E731
        lead = f"{self.at.strip()[:1].upper()}{self.at.strip()[1:]}: " if self.at else ""
        if len(rows) <= 3:
            text = lead + ". ".join(say(d, x) for d, x in rows) + "."
        else:
            low, high = min(x["temp_min"] for _, x in rows), max(x["temp_max"] for _, x in rows)
            wet = [DAYS[d.weekday()] for d, x in rows if float(x.get("precipitation") or 0) >= 1 and int(x.get("weathercode") or 0) not in SNOW]
            snow = [DAYS[d.weekday()] for d, x in rows if int(x.get("weathercode") or 0) in SNOW]
            rain = "Es bleibt überwiegend trocken." if not wet else "Regen gibt es fast jeden Tag." if len(wet) >= len(rows) - 1 else f"Regen gibt es am {_join(wet)}."
            d, x = max(rows, key=lambda r: r[1]["temp_max"])
            text = f"{_up(self.w.label)} liegen die Temperaturen{self.at} zwischen {grad(low)} und {grad(high)} Grad. {rain}" + (f" Schnee ist am {_join(snow)} angesagt." if snow else "")
        last = max(d for d, _ in rows)
        if last < self.w.last:
            text += f" Weiter als bis {DAYS[last.weekday()]} reicht die Vorhersage nicht."
        return text

    def general(self) -> str | None:
        """„Wie ist das Wetter?“, „Wie wird das Wetter morgen Nachmittag?“"""
        where = self.at
        if not self.w.single:
            return self.outlook()
        over = ""
        if self.w.start and not self.span() and self.w.first == self.today:
            over, self.w = f"{_up(self.w.label)} ist schon vorbei. ", When(self.today, self.today, "heute")
        if self.w.start:
            rows = self.span()
            if not rows:
                return None
            codes = [h.code for h in rows]
            from app.search.providers.weather import _WEATHER_CODES
            sky = _WEATHER_CODES.get(max(set(codes), key=lambda c: (codes.count(c), c)), "wechselhaft")
            wet = self.spells(rows, lambda h: h.mm >= 0.1)
            if self.w.each:
                return f"{_up(day_word(self.w.first, self.today))}{where}: " + _join([f"um {self._clock(h)} {_WEATHER_CODES.get(h.code, 'wechselhaft')} bei {grad(h.temp)} Grad" for h in rows]) + "."
            rain = "" if not wet or max(codes) in SNOW else f" Regen {self.times(wet, rows)}." if len(rows) > 1 else ""
            wind = f" Der Wind weht mit bis zu {round(max(h.wind for h in rows))} km/h." if max(h.wind for h in rows) >= 30 else ""
            temp = self.temps((min(h.temp for h in rows), max(h.temp for h in rows)))
            return f"{_up(self.w.label)}{where}: {sky}, {temp}.{rain}{wind}"
        t, sky = self.current.get("temperature"), self.current.get("description")
        now = ""
        if self.w.first == self.today and t is not None:
            feel = self.current.get("feels_like")
            now = f"Gerade{where or ' draußen'} {sky} bei {grad(t)} Grad" + (f", gefühlt {grad(feel)}" if feel is not None and abs(feel - t) >= 3 else "") + "."
            if self.now.hour >= 20 or not self.w.asked and re.search(r"\b(?:gerade|jetzt|aktuell)\b", self.q):
                w = When(self.today, self.today, "heute Nacht", self.now, self.now.replace(hour=0, minute=0) + timedelta(hours=30))
                rows = self.span(w)
                if self.now.hour >= 20 and rows:
                    wet = sum(h.mm for h in rows) >= 0.3
                    low, wet_now = min(h.temp for h in rows), float(self.current.get("precipitation") or 0) > 0
                    down = f" und kühlt auf {grad(low)} Grad ab" if low <= t - 1 else ""
                    now += f" In der Nacht {('regnet es weiter' if wet_now else 'regnet es') if wet else 'bleibt es trocken'}{down}."
                return over + now
        d = self.days.get(self.w.first.isoformat())
        if not d or d.get("temp_max") is None:
            return now or self.missing()
        rows = [h for h in self.span() if 6 <= h.at.hour < 23]
        wet = self.spells(rows, lambda h: h.mm >= 0.1 and h.code not in SNOW)
        rain = ""
        if rows and float(d.get("precipitation") or 0) >= 0.3 and wet:
            rain = f" Regen {self.times(wet, rows)}."
        elif rows and not wet and int(d.get("weathercode") or 0) not in SNOW:
            rain = " Es bleibt tagsüber trocken." if not now else " Es bleibt trocken."
        wind = f" Der Wind weht mit bis zu {round(d['windspeed_max'])} km/h." if float(d.get("windspeed_max") or 0) >= 40 else ""
        temp = self.temps((d["temp_min"], d["temp_max"]))
        if now:
            return f"{over}{now} Heute insgesamt {temp}.{rain}{wind}"
        return f"{_up(self.w.label)}{where}: {d.get('description')}, {temp}.{rain}{wind}"
