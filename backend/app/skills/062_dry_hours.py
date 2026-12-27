"""„Kann man morgen spazieren gehen?“ — „und wann am besten?“, „Wann hört der Regen auf?“

Der Tageswert sagt darüber nichts; das Modell nannte einmal 9 Uhr und einmal 14 Uhr. Hier zählen die Stundenwerte."""
from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timedelta, timezone

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_BEST = re.compile(r"^\W*(?:und\s+|ok\w*\s+)?(?:wann|um\s+wie\s+viel\s+uhr|zu\s+welcher\s+uhrzeit)\s+(?:(?:denn|wäre\s+es|ist\s+es|geht\s+(?:es|das)|da|dann)\s+)*am\s+besten\W*$", _I)
_DRY = re.compile(r"\bwäsche\b.*\b(?:draußen|raus\w*)\b.*\?|^\W*(?:erika\W+)?(?:soll\w*|kann|könnte|lohnt)\b.*\bwäsche\b.*\b(?:draußen|raus\w*|aufhängen)\b|\bwann\b.*\b(?:hört|hoert)\b.*\b(?:regen|regnen|schnei\w*)\b.*\bauf\b|\bwann\b.*\b(?:trocken|regenfrei)\b|\bwann\b.*\bregnet\s+es\b.*\bnicht\b|\bwie\s+lange\s+regnet\s+es\b", _I)
_OUTSIDE = re.compile(r"\b(?:spazier\w*|wander\w*|rad\w*|fahrrad\w*|jogg\w*|draußen|raus\w*|gassi|grill\w*|wetter|regen\w*|regnet|schirm|garten)\b", _I)
DAY = (8, 20)


def windows(hours: list[tuple[datetime, float, float, float]]) -> list[tuple[datetime, datetime, float]]:
    """Trockene Abschnitte: (Beginn, Ende, höchste Temperatur). Eingabe: Stunde, °C, Regenwahrscheinlichkeit, mm."""
    out: list[tuple[datetime, datetime, float]] = []
    for at, temp, chance, mm in hours:
        if mm >= 0.1 or chance > 45:
            continue
        end = at + timedelta(hours=1)
        if out and out[-1][1] == at:
            out[-1] = (out[-1][0], end, max(out[-1][2], temp))
        else:
            out.append((at, end, temp))
    return out


def answer(hours: list[tuple[datetime, float, float, float]], day: str) -> str | None:
    if len(hours) < 2:
        return None
    dry = windows(hours)
    if not dry:
        at = min(hours, key=lambda h: (h[3], h[2]))
        return f"Ganz trocken wird es {day} wohl nicht. Am wenigsten regnet es gegen {at[0].hour} Uhr, bei etwa {round(at[1])} Grad."
    a, b, temp = max(dry, key=lambda w: (w[1] - w[0], w[2]))
    if len(dry) == 1 and (b - a) >= timedelta(hours=len(hours)):
        warm = max(hours, key=lambda h: h[1])
        return f"Es bleibt {day} trocken. Am wärmsten ist es gegen {warm[0].hour} Uhr mit etwa {round(warm[1])} Grad."
    if b - a == timedelta(hours=1):
        return f"Lange trocken bleibt es {day} nicht. Am ehesten passt es gegen {a.hour} Uhr, bei etwa {round(temp)} Grad."
    if day == "heute" and a.date() == hours[0][0].date() and a <= hours[0][0] + timedelta(minutes=1):
        return f"Ja, am besten gleich: Bis {b.hour} Uhr soll es trocken bleiben, bei bis zu {round(temp)} Grad."
    return f"Am besten {day} zwischen {a.hour} und {b.hour} Uhr, da soll es trocken bleiben, bei bis zu {round(temp)} Grad."


_STOP = re.compile(r"\bauf\W*$|\bwie\s+lange\s+regnet\b", _I)
_NIGHT = re.compile(r"\bwie\s+(?:kalt|warm|frostig)\b.*\b(?:heute\s+nacht|in\s+der\s+nacht|nachts|über\s+nacht)\b|\b(?:gibt|wird)\s+es\b.*\b(?:heute\s+nacht|über\s+nacht)\b.*\b(?:frost|frieren|glatt)\b|\bfriert\s+es\b.*\bnacht\b", _I)
_SCRAPE = re.compile(r"\b(?:muss|müssen|musst)\s+(?:ich|wir|man)\b.*\b(?:frei)?kratzen\b|\b(?:scheiben?|auto)\b.*\b(?:zugefroren|vereist|(?:frei)?kratzen)\b.*\?", _I)


def rain_end(hours: list[tuple[datetime, float, float, float]]) -> str | None:
    wet = [mm >= 0.1 for _, _, _, mm in hours]
    if not hours:
        return None
    if not any(wet[:2]):
        return "Laut Vorhersage regnet es gerade nicht oder nur ganz leicht."
    for i, (at, *_rest) in enumerate(hours):
        if i and not any(wet[i:i + 2]):
            day = "" if at.date() == hours[0][0].date() else "morgen "
            return f"Der Regen lässt voraussichtlich {day}gegen {at.hour} Uhr nach."
    return "In den nächsten Stunden hört der Regen wohl nicht auf."


def night(hours: list[tuple[datetime, float, float, float]], scrape: bool) -> str | None:
    if not hours:
        return None
    at, low, *_ = min(hours, key=lambda h: h[1])
    frost = "minus " if round(low) < 0 else ""
    text = f"In der Nacht geht es bis auf {frost}{abs(round(low))} Grad herunter, am kältesten gegen {at.hour} Uhr."
    if scrape:
        text = ("Ja, damit musst du rechnen. " if low <= 0 else "Möglich ist es. " if low <= 3 else "Nein, wohl nicht. ") + text
    return text


def fetch(day: datetime, now: datetime, hours: tuple[int, int] = DAY, until: datetime | None = None) -> list[tuple[datetime, float, float, float]]:
    from app.search.providers import weather as W
    provider = W.WeatherProvider()
    coords = W._get_device_coords() or provider._geocode(W._get_device_location())
    if not coords:
        return []
    params = urllib.parse.urlencode({"latitude": coords[0], "longitude": coords[1], "timezone": "Europe/Berlin",
                                     "hourly": "temperature_2m,precipitation_probability,precipitation",
                                     "start_date": f"{day:%Y-%m-%d}", "end_date": f"{until or day:%Y-%m-%d}"})
    from app.services.web_json import get_json
    h = get_json(f"{provider.WEATHER_URL}?{params}", tries=(1.2, 1.5, 3.0))["hourly"]
    out = []
    for t, temp, chance, mm in zip(h["time"], h["temperature_2m"], h["precipitation_probability"], h["precipitation"]):
        at = datetime.fromisoformat(t).replace(tzinfo=now.tzinfo)
        if hours[0] <= at.hour < hours[1] and at >= now - timedelta(minutes=59) and temp is not None:
            out.append((at, float(temp), float(chance or 0), float(mm or 0)))
    return out


def _previous(person: str | None) -> str:
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? "
                           "ORDER BY id DESC LIMIT 1", (person or "", since)).fetchone()
    return str(row["message"]) if row else ""


def _handle(ctx: SkillContext):
    text = ctx.message or ""
    if _BEST.match(text):
        text = _previous(ctx.person_name)
        if not _OUTSIDE.search(text):
            return None, None
    elif not (_DRY.search(text) or _NIGHT.search(text) or _SCRAPE.search(text)) or re.search(r"\bin\s+[A-ZÄÖÜ]", text):
        return None, None
    from app.services.time_parse_de import now_local
    now = now_local()
    ahead = 2 if re.search(r"\bübermorgen\b", text, _I) else 1 if re.search(r"\bmorgen\b", text, _I) else 0
    if not ahead and re.search(r"\b(?:\w+tag|mittwoch|wochenende|woche)\b", text, _I):
        return None, None
    try:
        if _NIGHT.search(text) or _SCRAPE.search(text):
            # vor dem Morgen zählt die laufende Nacht, sonst die nächste
            end = (now if now.hour < 9 else now + timedelta(days=1)).replace(hour=9, minute=0)
            start = max(now, end - timedelta(hours=11))
            rows = [h for h in fetch(start, now, (0, 24), end) if start - timedelta(hours=1) < h[0] < end]
            return (night(rows, bool(_SCRAPE.search(text) or re.search(r"\b(?:friert|frieren|frost|glatt)\b", text, _I))) if ahead < 2 else None), None
        if _STOP.search(text) and not ahead:
            return rain_end(fetch(now, now, (0, 24), now + timedelta(days=1))[:24]), None
        if not ahead and now.hour >= DAY[1] - 2:
            ahead = 1                                     # der Tag ist fast vorbei
        return answer(fetch(now + timedelta(days=ahead), now), ("heute", "morgen", "übermorgen")[ahead]), None
    except Exception:  # noqa: BLE001 — ohne Netz antwortet das Modell
        return None, None


_AWAY = re.compile(r"\bwetter\b.*\bim\s+urlaub\b|\bim\s+urlaub\b.*\bwetter\b", re.IGNORECASE)
_plain = _handle


def _handle(ctx: SkillContext):  # noqa: F811
    if _AWAY.search(ctx.message or ""):
        try:                              # bekanntes Reiseziel, sonst nachfragen: das Modell nannte Moskau und Paris
            from app.services import household_plans as plans
            trip = next((t for t in plans.visible_trips(ctx.person_name) if t.get("dest")), None)
            if trip:
                return ctx.core._try_template_search(f"Wie wird das Wetter in {trip['dest']} in den nächsten Tagen?", ctx.person_name)[0], None
        except Exception:  # noqa: BLE001
            pass
        return "Wohin geht es denn? Sag mir den Ort, dann sehe ich nach.", None
    return _plain(ctx)


SKILL = Skill(name="dry_hours", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
