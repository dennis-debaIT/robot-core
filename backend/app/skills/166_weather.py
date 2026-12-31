"""„Regnet es heute Abend?“, „Wie warm wird es morgen?“, „Gibt es Sturm?“ — genau das Gefragte, aus den Stundenwerten.

Steht hinter den Skills für Innenräume, Kalender und Erinnerungen, damit die ihre Fragen behalten."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE


def _rx(p: str) -> re.Pattern[str]:
    return re.compile(p, _I)


_NOT = _rx(r"\b(?:drinnen|im\s+haus|zimmer\w*|\w+zimmer|küche|keller|im\s+bad|pool\w*|wasser\w*|heizung\w*|kühlschrank|\w*ofen|fieber|\w*roboter|sauger|mäher|rasen\w*|gieß\w*|licht\w*|lampe\w*"
           r"|spiel\w*|fußball|bundesliga|warum|wieso|weshalb|erklär\w*|unterschied|klima\w*|bedeutet|entsteh\w*|solar\w*|pv\w*|photovoltaik|ertrag|strom|sonnenstrom|untergang|aufgang|geht\s+die\s+sonne"
           r"|erinner\w*|bescheid|wenn|falls|sobald|glaubst|findest|magst|film|lied|witz|geschichte|gedicht|auto|wagen|speichern?|schlafen|baby|kind|rollladen|fenster|urlaub|trink\w*|zieh\w*|anziehen)\b")
_ASKS = _rx(r"\?\s*$|^\W*(?:erika\W+)?(?:und\s+|ok\w*\s+|sag\s+mal\W+)?(?:wie|was|wann|wo|woher|welche\w*|ab\s+wann|ist|sind|wird|werden|gibt|kommt|bleibt|regnet|schneit|stürmt|friert|scheint|weht|brauch\w*|muss|müssen|soll\w*|kann|können|könnte|lohnt|sag|zeig|erzähl)\b"
            r"|^\W*(?:erika\W+)?(?:das\s+|der\s+|die\s+)?wetter\w*\b")
_PAST = _rx(r"\b(?:gestern|vorgestern|letzte\w*|vorige\w*|damals|war\s+(?:das|es)|warst)\b")
_KNOW = _rx(r"^\W*was\s+(?:ist|sind)\s+(?:ein|eine|der|die|das)\s+(?!wetter|vorhersage|temperatur|wärmste|kälteste|schönste|beste)")

_UV = _rx(r"\buv\b|\buv-?index\b|\bsonnenbrand\b|\bsonnencreme\b")
_WARNING = _rx(r"\bunwetter\w*|\bwetterwarnung\w*|\bsturmwarnung\w*")
_BEST = _rx(r"\b(?:welcher|welchem|was\s+ist|wann\s+ist)\b.*\b(?:wärmste|kälteste|schönste|beste)\w*\b.*\btag\b|\b(?:welcher|an\s+welchem)\s+tag\b.*\b(?:am\s+)?(?:wärmsten|kältesten|schönsten|besten|wetter)\b|\bwann\b.*\b(?:beste|schönste)\w*\s+wetter\b")
_COMPARE = _rx(r"\b(?:wärmer|kälter|kühler)\b|\bwann\b.*\b(?:wieder|endlich|mal)\b.*\b(?:warm|kalt|milder)\b")
_PEAK = _rx(r"\bwann\b.*\b(?:wärmsten|kältesten|heißesten)\b")
_UMBRELLA = _rx(r"\b(?:regen)?schirm\b|\bregen(?:jacke|sachen|zeug)\b")
_JACKET = _rx(r"^(?!.*\bgröße\b).*\b(?:brauch\w*|muss|müssen|soll\w*|reicht)\b.*\b(?:\w*jacke|mantel|mütze|handschuhe|pullover)\b")
_OUT = _rx(r"\b(?:kann|können|könnte\w*|soll\w*|lohnt|geht|passt|wann|wetter|gut\w*)\b.*(?:\bgrill\w*|\bfahrrad\w*|\brad\s*fahr\w*|\bradel\w*|\bradtour|\bspazier\w*|\bhund\s+raus|\bgassi|\bwander\w*|\bjogg\w*|\blaufen\s+gehen|\bspielplatz|\bstrand|\bdraußen\s+(?:sitzen|essen|feiern)|\bzoo\b)")
_IDEAS = _rx(r"^\W*(?:erika\W+)?(?:und\s+)?was\s+(?:soll\w*|kann|können|könnte\w*)\s+(?:ich|wir|man)\b.*\b(?:machen|unternehmen|tun)\b")
_SNOW = _rx(r"\bschnei\w*|\bgeschneit\b|\bschnee\w*")
_RAIN = _rx(r"\bregn\w*|\bgeregnet\b|\bregen\b|\bschauer\b|\bniederschl[aä]g\w*|\bregen(?:menge|wahrscheinlichkeit|risiko)\b|\bnass\b|\b(?:bleibt|ist|wird)\s+es\b.*\btrocken\b")
_FROST = _rx(r"\bfrost\w*|\bfriert\b|\bfrieren\b|\bminusgrade\b|\bunter\s+(?:null|0)\b")
_WIND = _rx(r"\bwind\w*|\bsturm\w*|\bstürm\w*|\bböen\b|\borkan\b")
_FOG = _rx(r"\bnebel\b|\bneblig\w*")
_SUN = _rx(r"\bsonne\b.*\b(?:schein\w*|raus|zeigt|sehen|da)\b|\b(?:scheint|kommt|gibt\s+es|wie\s+viel)\b.*\bsonne\b|\bsonnig\w*|\bsonnenschein\b|\bsonnenstunden\b|\bmeisten?\s+sonne\b")
_HUMID = _rx(r"\bluftfeucht\w*\b.*\bdraußen\b|\bdraußen\b.*\bluftfeucht\w*")
_WARM = _rx(r"\bwie\s+(?:warm|kalt|heiß|frisch|kühl|viel\s+grad|hoch\s+ist\s+die\s+(?:außen)?temperatur)\b|\btemperatur\w*\b|\b(?:ist|wird)\s+es\s+(?:\w+\s+)?(?:\w+\s+)?(?:warm|kalt|heiß|kühl|frisch)\b|\bwie\s*viel\w*\s+grad\b")
_GENERAL = _rx(r"\bwetter\w*|\bvorhersage\b|\bwie\s+(?:ist|sieht)\s+es\s+(?:gerade\s+)?draußen\b|\bwie\s+sieht\s+(?:es|der\s+himmel)\s+draußen\b")
_TWO = _rx(r"\b(?:in\s+)?(?P<a>[A-ZÄÖÜ][\wäöüß-]+)\s+(?:oder|und|als(?:\s+in)?)\s+(?:in\s+)?(?P<b>[A-ZÄÖÜ][\wäöüß-]+)")

_KINDS = (("uv", _UV), ("warning", _WARNING), ("best", _BEST), ("peak", _PEAK), ("compare", _COMPARE), ("umbrella", _UMBRELLA), ("jacket", _JACKET), ("out", _OUT), ("snow", _SNOW), ("rain", _RAIN),
          ("frost", _FROST), ("wind", _WIND), ("fog", _FOG), ("sun", _SUN), ("humid", _HUMID), ("warm", _WARM), ("general", _GENERAL))


def kind_of(text: str) -> str | None:
    t = " ".join((text or "").split())
    if len(t) > 140 or _NOT.search(t) or _KNOW.search(t) or not _ASKS.search(t):
        return None
    from app.brain import no_llm
    if _IDEAS.search(t) and not no_llm.active():
        return None                 # gefragt ist ein Vorschlag, nicht der Wetterbericht
    return next((k for k, rx in _KINDS if rx.search(t)), None)


def _question(ctx: SkillContext) -> str:
    """Nachfragen ergänzen: „und morgen?“, „und in Hamburg?“, „und wann?“"""
    text = " ".join((ctx.message or "").split())
    if not re.match(r"\W*(?:ach\s+)?(?:und|ab)\b", text, _I):
        return text
    if not re.match(r"\W*(?:und\s+)?(?:ab\s+|um\s+)?(?:wann|wie\s*viel\s+uhr)(?:\s+(?:denn|genau|ungefähr))?\W*$", text, _I):
        return ctx.core._expand_followup(text, ctx.person_name)
    from app.database.db import get_connection
    since = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT message FROM conversation_messages WHERE role='user' AND lower(coalesce(person_name,''))=lower(?) AND created_at>=? "
                           "ORDER BY id DESC LIMIT 1", (ctx.person_name or "", since)).fetchone()
    prev = str(row["message"]).rstrip(" ?!.") if row else ""
    return f"{prev}, wann?" if kind_of(f"{prev}?") in ("rain", "snow", "frost", "wind") else text


def say(kind: str, a: Any) -> str | None:
    if kind == "rain" and re.search(r"\b\w+wahrscheinlich\w*|\bregenrisiko\b|\bwahrscheinlich\w*\b.*\bregen\b", a.q) and (chance := a.rain_chance()):
        return chance
    if kind == "rain":
        from app.services.weather_answers import RAIN
        return a.fall(RAIN, "Regen", "regnet")
    if kind == "snow":
        from app.services.weather_answers import SNOW
        return a.fall(SNOW, "Schnee", "schneit")
    if kind == "fog":
        rows = a.span() if a.w.asked else []
        foggy = a.spells(rows, lambda h: h.code in (45, 48))
        if a.w.asked:
            return f"Ja, {a.w.label} ist{a.at} Nebel angesagt, {a.times(foggy, rows)}." if foggy else f"Nein, {a.w.label} ist{a.at} kein Nebel angesagt."
        now = int(a.current.get("weathercode") or 0) in (45, 48)
        return f"{'Ja, laut Wetterdienst ist es' if now else 'Nein, laut Wetterdienst ist es'}{a.at} gerade {'neblig' if now else 'nicht neblig. Gemeldet ist: ' + str(a.current.get('description'))}."
    if kind == "humid":
        x = a.current.get("humidity")
        return f"Draußen liegt die Luftfeuchtigkeit gerade bei {round(x)} Prozent." if x is not None else None
    return {"best": a.best_day, "peak": a.warmest_hour, "compare": a.compare, "umbrella": a.umbrella, "jacket": a.jacket, "out": a.outside, "frost": a.frost,
            "wind": a.wind, "sun": a.sun, "warm": a.warm, "general": a.general}[kind]()


def _warning(a: Any) -> str:
    """Amtliche Warnungen gibt es nur mit eingerichtetem Sensor; sonst zählt die Vorhersage."""
    from app.services.weather_answers import STORM_KMH, day_word
    until = a.now + timedelta(days=3)
    rows = [h for h in a.all if a.now - timedelta(hours=1) < h.at < until]
    storm, thunder = next((h for h in rows if h.wind >= STORM_KMH), None), next((h for h in rows if h.code in (95, 96, 99)), None)
    hits = [f"{name} {day_word(h.at.date(), a.today)} gegen {h.at.hour} Uhr" for name, h in (("Sturm", storm), ("Gewitter", thunder)) if h]
    found = f"In der Vorhersage steht {' und '.join(hits)}." if hits else "In der Vorhersage für die nächsten Tage steht weder Sturm noch Gewitter."
    return f"{found} Amtliche Warnungen siehst du beim Deutschen Wetterdienst."


def answer(ctx: SkillContext) -> str | None:
    text = _question(ctx)
    kind = kind_of(text)
    if not kind or ctx.core._two_topics(text) or ctx.core._PERSONAL.search(text) and not _IDEAS.search(text) or ctx.core._answers_followup(ctx.message, ctx.person_name):
        return None
    from app.search.providers import weather as W
    from app.services.situation_service import now_local
    from app.services.weather_answers import Ask, grad
    settings = W._get_weather_settings()
    if not settings.get("enabled", True):
        return None
    if kind == "uv":
        return "Den UV-Index bekomme ich nicht gemeldet."
    if _PAST.search(text) and not re.search(r"\bals\s+gestern\b", text, _I):
        return "Vergangenes Wetter zeichne ich nicht auf, das kann ich dir nicht sagen."
    if re.search(r"\bals\s+gestern\b", text, _I):
        return "Mit gestern kann ich nicht vergleichen, vergangenes Wetter zeichne ich nicht auf."
    provider, now = W.WeatherProvider(), now_local()
    if kind == "compare" and (m := _TWO.search(text)) and all(x.lower() not in provider._LOCATION_STOPWORDS for x in (m["a"], m["b"])):
        got = [(x, (W.get_weather_fast(settings, x)[0] or {}).get("current") or {}) for x in (m["a"], m["b"])]
        if any(c.get("temperature") is None for _, c in got):
            return None
        (x, cx), (y, cy) = sorted(got, key=lambda g: -g[1]["temperature"])
        if cx["temperature"] == cy["temperature"]:
            return f"In {x} und {y} sind es gerade gleich viel, {grad(cx['temperature'])} Grad."
        return f"Wärmer ist es gerade in {x} mit {grad(cx['temperature'])} Grad, in {y} sind es {grad(cy['temperature'])}."
    place = provider.place_in(text) if kind != "out" or re.search(r"\bin\s+[A-ZÄÖÜ]", text) else None
    home = W._get_device_location()
    if not place and not home and not W._get_device_coords():
        return W.NO_PLACE
    if place and home and place.lower() == home.lower():
        place = None
    data, down = W.get_weather_fast(settings, place or home)
    if not data or not data.get("current"):
        return ("Der Wetterdienst antwortet gerade nicht. Frag mich gern in ein paar Minuten noch einmal." if down
                else f"Einen Ort namens {place} finde ich nicht." if place else None)
    a = Ask(text, data, now, str(data.get("location") or place) if place else "")
    reply = a.missing() or (_warning(a) if kind == "warning" else say(kind, a))
    if not reply:
        return None
    reply = reply.replace("..", ".").replace(".:", ":")
    ctx.core._set_reply_card(W._weather_card(data, str(data.get("location") or ""), a.w.first.isoformat() if a.w.first != a.today else None))
    if data.get("stale"):
        reply += f" Das ist der Stand von {W._clock(data.get('as_of'))}, der Wetterdienst antwortet gerade nicht."
    return reply


def _handle(ctx: SkillContext):
    try:
        return answer(ctx), None
    except Exception as exc:  # noqa: BLE001 — dann der bisherige Weg
        ctx.core.audit.log_warn(source="weather", message=f"Wetterantwort fehlgeschlagen: {type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="weather", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
