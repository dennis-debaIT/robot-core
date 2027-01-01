"""„Was verbraucht der Gefrierschrank?“, „Wer ist der größte Stromfresser?“, „An der neuen Steckdose hängt die Waschmaschine“.

Antwortet nur zu Geräten, die an einer messenden Steckdose hängen. Alles andere bleibt bei den bisherigen Wegen."""
from __future__ import annotations

import re
from typing import Any

from app.skills.base import Skill, SkillContext

_I = re.IGNORECASE
_RANK = re.compile(r"\bstrom-?\s?(?:fresser|detektiv)\w*\b|\b(?:welche[sr]?|was\s+für\s+ein)\s+geräte?\b.*\b(?:strom|verbrauch\w*|frisst|fressen|zieh\w*|watt)\b|\b(?:was|wer)\s+(?:verbraucht|frisst|zieht|braucht)\b.*\b(?:am\s+meisten|meisten)\b"
                   r"|\b(?:was|wie\s*viel)\b.*\b(?:verbrauchen|brauchen|ziehen)\b.*\b(?:einzelne\w*|meine|unsere|die|alle)\s+(?:einzelne\w*\s+)?(?:geräte|steckdosen)\b|\bverbrauch\b.*\b(?:der|aller|pro|je)\s+(?:einzelne\w*\s+)?(?:geräte?|steckdosen)\b", _I)
_NOW = re.compile(r"\b(?:gerade|jetzt|aktuell|momentan|im\s+moment)\b", _I)
_ODD = re.compile(r"\b(?:geräte?|steckdosen?)\b.*\b(?:auffällig\w*|ungewöhnlich\w*|mehr\s+(?:strom\s+)?als\s+(?:sonst|üblich|normal))\b|\b(?:auffällig\w*|ungewöhnlich\w*)\b.*\bgeräte?\b", _I)
_USE = re.compile(r"\b(?:verbrauch\w*|strom\w*|watt|kilowatt\w*|kwh|frisst|standby|stand-by)\b|\bzieht\b|\bgebraucht\b|\bbraucht\b(?!.*\b(?:neue\w*|reparatur|wartung|lange|platz)\b)", _I)
_COST = re.compile(r"\b(?:was|wie\s*viel|wie\s+teuer)\b.*\b(?:kostet|kosten|gekostet|teuer)\b", _I)
_FINE = re.compile(r"^\W*(?:erika\W+)?(?:und\s+)?(?:läuft|kühlt|ist|arbeitet|funktioniert|geht)\b.*\b(?:noch|normal|richtig|in\s+ordnung|ok|okay|an|alles\s+(?:gut|klar))\W*$|\bmehr\s+(?:strom\s+)?als\s+(?:sonst|üblich|normal)\b", _I)
_ON = re.compile(r"^\W*(?:(?:erika|und|sag\s+mal)\W+)*(?:ist|läuft|brennt|steht|war)\b.*\b(?:noch\s+)?(?:an|aus|ausgeschaltet|eingeschaltet|angeschaltet|ausgemacht|noch|heiß)\W*$|\bhab(?:e|en)?\s+(?:ich|wir)\b.*\b(?:ausgemacht|ausgeschaltet|angelassen|aus|an)\W*$|\b(?:seit\s+wann|wie\s+lange)\b.*\b(?:läuft|an)\b", _I)
_BUY = re.compile(r"\b(?:neue[nrs]?|kaufen|anschaff\w*|angebot\w*|erinner\w*|notier\w*|liste|termin\w*|schalt\w*|mach\w*|stell\w*|wenn|sobald|bescheid|durchschnittlich\w*|normalerweise|repar\w*|garantie|beleg|gekauft)\b", _I)
_HANGS = re.compile(r"^\W*(?:erika\W+)?(?:an|in|bei)\s+(?:der|die|meiner|unserer)\s+(?:(?P<new>neuen?)\s+)?(?:mess)?steckdose\s*(?P<which>.*?)\s*(?:hängt|hänge|steckt|ist|läuft|habe\s+ich|haben\s+wir)\s+(?:jetzt\s+|nun\s+|ab\s+jetzt\s+)?(?:der|die|das|den|ein|eine|einen|unser\w*|mein\w*)\s+(?P<what>[\wäöüß][\wäöüß \-]{1,40}?)(?:\s+(?:angeschlossen|angesteckt|eingesteckt|dran|drin))?\W*$", _I)
_HANGS2 = re.compile(r"^\W*(?:erika\W+)?(?:der|die|das|unser\w*|mein\w*)\s+(?P<what>[\wäöüß][\wäöüß \-]{1,40}?)\s+(?:hängt|steckt|ist|läuft)\s+(?:jetzt\s+|nun\s+)?(?:an|in)\s+(?:der|einer)\s+(?:(?P<new>neuen?)\s+)?(?:mess)?steckdose\s*(?P<which>.*?)(?:\s+(?:angeschlossen|angesteckt|eingesteckt))?\W*$", _I)


def _low(x: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", " ", (x or "").lower()).strip()


_SAME = (("spülmaschine", "geschirrspüler", "geschirrspülmaschine"), ("gefrierschrank", "tiefkühlschrank", "tiefkühler", "gefriertruhe", "tiefkühltruhe", "kühltruhe", "gefrierer", "tk", "tk schrank", "tk truhe"), ("trockner", "wäschetrockner"), ("fernseher", "tv"), ("computer", "pc", "rechner"))


def pick(text: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gemeinte Geräte. Der ganze Name zählt am meisten, sonst das Gerätewort („Gefrierschrank“ statt „Gefrierschrank Keller“)."""
    from app.modules.plugs.find import head
    t = f" {_low(text)} "
    if whole := [r for r in rows if len(_low(r["name"])) >= 2 and f" {_low(r['name'])} " in t]:
        return [r for r in whole if not any(r is not o and _low(r["name"]) in _low(o["name"]) for o in whole)]
    out = []
    for r in rows:
        first = _low(head(r["name"]))
        words = next((g for g in _SAME if first in g), (first,))
        if len(first) >= 2 and r["named"] and any(f" {w} " in t for w in words):
            out.append(r)
    rooms = [r for r in out if any(f" {w} " in t for w in _low(r["name"]).split() if len(w) > 3 and w != _low(head(r["name"])))]
    return rooms or out


def _w(x: float) -> str:
    return f"{x / 1000:.1f} Kilowatt".replace(".", ",") if x >= 1000 else f"{round(x)} Watt" if x >= 3 else "praktisch nichts"


def _year(r: dict[str, Any], solar: bool) -> str:
    from app.modules.plugs.service import _n
    if r["kwh"] is None:
        return ""
    cost = f", das sind {'bis zu' if solar else 'etwa'} {_n(r['year_cost'])} Euro" if r["year_cost"] is not None else ""
    return f"Im Schnitt sind es {_n(r['kwh'], 1 if r['kwh'] >= 0.1 else 2)} Kilowattstunden am Tag, aufs Jahr {_n(r['year_kwh'])}{cost}."


def one(text: str, r: dict[str, Any], cfg: dict[str, Any], plus: bool) -> str:
    from app.modules.plugs import learn
    from app.modules.plugs.find import the
    from app.modules.plugs.service import FEATURE, _n, price
    from app.services import equipment, premium
    from app.services.period import parse
    from app.services.situation_service import now_local
    who, solar = the(r["name"]), equipment.solar(cfg)
    now = f"{who} meldet mir gerade keinen Verbrauch." if r["watt"] is None else f"{who} braucht gerade {_w(r['watt'])}."
    if r["on"] is False:
        now = f"Die Steckdose von {r['name']} ist gerade aus."
    today = now_local().date()
    wants_cost, heute = bool(_COST.search(text)), bool(re.search(r"\bheute\b", text, _I))
    asked = None if re.search(r"\b(?:im|pro|aufs|am)\s+(?:jahr|monat|tag)\b", text, _I) else parse(text, today)
    if (asked or heute or wants_cost or _FINE.search(text)) and not plus:
        if _FINE.search(text) and r["hit"]:
            return r["hit"]["text"]
        return f"{now} {premium.refusal(FEATURE) if wants_cost else 'Zurückschauen und vergleichen kann ich mit Erika Plus.'}"
    if r["hit"] and (_FINE.search(text) or not (asked or heute)):
        return f"{now} {r['hit']['text']}" if not _FINE.search(text) and r["hit"]["code"] not in ("off", "lost") else r["hit"]["text"]
    if asked or heute:
        first, last, label = (today, today, "Heute") if heute else (asked.first, asked.last, asked.label)
        hours = {at: h for at, h in (r.get("hours") or {}).items() if first <= at.date() <= last}
        if not hours:
            return f"Für den Zeitraum habe ich von {r['name']} noch keine Werte."
        kwh, have, want = sum(h[0] for h in hours.values()) / 1000, len({at.date() for at in hours}), (min(last, today) - first).days + 1
        cost = f", das kostet {'bis zu' if solar else 'etwa'} {_n(kwh * price(cfg) / 100, 2)} Euro" if price(cfg) else ""
        gap = f" Werte habe ich nur für {have} von {want} Tagen." if have < want else ""
        return f"{label} hat {the(r['name'], False)} {_n(kwh, 1 if kwh >= 0.1 else 2)} Kilowattstunden gebraucht{cost}.{gap}"
    if _FINE.search(text):
        enough = r["kind"] in ("cool", "always") and (r["days"] or 0) >= learn.MIN_DAYS + learn.RECENT
        return f"{now} Das passt zum Üblichen, auffällig ist nichts." if enough else f"{now} Was üblich ist, lerne ich noch." if r["kind"] in ("cool", "always") else f"{now} Auffällig ist mir nichts."
    year = _year(r, solar)
    idle = f" Im Standby zieht {'es' if the(r['name']) == r['name'] else {'Der': 'er', 'Die': 'sie', 'Das': 'es'}[who.split()[0]]} dauernd etwa {_w(r['standby'])}." if r["standby"] and r["standby"] >= 3 else ""
    if not year and plus:
        return f"{now} Was {the(r['name'], False)} im Schnitt braucht, weiß ich nach ein paar Tagen Messung."
    if wants_cost and r["year_cost"] is not None:
        month = bool(re.search(r"\bmonat\w*\b", text, _I))
        value = r["year_cost"] / (12 if month else 1)
        return f"{who} kostet {'bis zu' if solar else 'etwa'} {_n(value)} Euro Strom im {'Monat' if month else 'Jahr'}, gerechnet mit {_n(r['kwh'], 1)} Kilowattstunden am Tag.{idle}"
    return f"{now} {year}{idle}".strip()


def is_on(r: dict[str, Any]) -> str:
    """„Ist der Backofen aus?“ Zwischen zwei Heizphasen zieht er kaum Strom und ist trotzdem an."""
    from datetime import datetime, timezone
    from app.modules.plugs.find import the
    from app.modules.plugs.service import span
    if r["on"] is False:
        return f"{the(r['name'])} ist aus, die Steckdose ist abgeschaltet."
    if r["watt"] is None:
        return f"Das kann ich gerade nicht sagen, die Steckdose von {r['name']} meldet sich nicht."
    if r["run"] is None:
        return f"{the(r['name'])} ist aus, die Steckdose misst praktisch keinen Verbrauch."
    return f"{the(r['name'])} ist an, seit {span(r['run'], datetime.now(timezone.utc))}."


def rank(text: str, rows: list[dict[str, Any]], plus: bool, solar: bool) -> str:
    from app.modules.plugs.service import _n
    hits = [r["hit"]["text"] for r in rows if r["hit"]]
    if _ODD.search(text):
        if hits:
            return " ".join(hits[:2])
        return "Von den einzeln gemessenen Geräten ist keins auffällig." if plus else "Veränderungen beim Verbrauch erkenne ich mit Erika Plus. Was ein Gerät gerade braucht, sage ich dir gern."
    if not _NOW.search(text) and plus and (known := sorted((r for r in rows if r["year_kwh"] is not None), key=lambda r: -r["year_kwh"])):
        def line(r: dict[str, Any]) -> str:
            return f"{r['name']} mit etwa {_n(r['year_kwh'])} Kilowattstunden" + (f" oder {_n(r['year_cost'])} Euro" if r["year_cost"] is not None else "") + " im Jahr"
        more = f" Danach {'kommt' if len(known) == 2 else 'kommen'} {' und '.join(line(r) for r in known[1:3])}." if len(known) > 1 else ""
        return f"Von den einzeln gemessenen Geräten braucht am meisten: {line(known[0])}.{more}" + (f" Außerdem: {hits[0]}" if hits else "") + " Den Rest vom Haus messe ich nicht einzeln."
    busy = sorted((r for r in rows if (r["watt"] or 0) >= 3), key=lambda r: -r["watt"])[:4]
    if not busy:
        return "Von den einzeln gemessenen Geräten zieht gerade keins nennenswert Strom."
    tail = " Den üblichen Verbrauch kenne ich nach ein paar Tagen Messung." if plus and not _NOW.search(text) else ""
    return f"Gerade {'zieht' if len(busy) == 1 else 'ziehen'} von den einzeln gemessenen Geräten: {', '.join(f'''{r['name']} {_w(r['watt'])}''' for r in busy)}.{tail}"


def _assign(m: re.Match[str]) -> str | None:
    from app.modules.plugs import service
    from app.modules.plugs.find import it, kind_of, limit_of, the
    rows = service.found()
    what = " ".join(m["what"].split())
    what = what[:1].upper() + what[1:]
    which = re.sub(r"^(?:mit\s+(?:dem\s+)?namen|namens|im|in\s+der|in|am|an\s+der|vom|von)\s+", "", m["which"] or "", flags=_I).strip(" „“\"'")
    if not rows:
        return "Eine Steckdose mit Strommessung sehe ich noch nicht. Richte sie zuerst in Home Assistant ein, danach finde ich sie von selbst."
    if which:
        want = _low(which).split()
        hits = [r for r in rows if all(w in f"{_low(r['name'])} {_low(r['id'])}".split() for w in want)]
    else:
        fresh = [r for r in rows if not r["named"]]
        hits = fresh if fresh else rows if len(rows) == 1 else []
    if len(hits) != 1:
        some = hits or rows
        return f"Welche Steckdose meinst du? Ich sehe {', '.join(r['name'] for r in some[:5])}. Sag zum Beispiel: An der {service.socket(some[0]['name'])} hängt {the(what, False)}."
    row, kind = hits[0], kind_of(what)
    service.assign(row["id"], what)
    if kind == "program":
        service.tell_when_done(row["id"], what)
        return f"Gemerkt, an der {service.socket(row['name'])} hängt {the(what, False)}. Ich sage auch Bescheid, wenn {it(what)} fertig ist."
    plus = service.premium.has(service.FEATURE)
    more = {"cool": f" In etwa zehn Tagen weiß ich, was für {it(what).replace('er', 'ihn')} üblich ist, und melde mich, wenn etwas nicht stimmt." if plus else " Ich melde mich, falls die Steckdose einmal ausgeht.",
            "heat": f" Läuft {it(what)} länger als {'eine Stunde' if limit_of(what) == 1 else 'drei Stunden'}, frage ich nach."}.get(kind, " Frag mich jederzeit, was " + it(what) + " verbraucht.")
    return f"Gemerkt, an der {service.socket(row['name'])} hängt {the(what, False)}.{more}"


def _handle(ctx: SkillContext):
    text = " ".join((ctx.message or "").split())
    if not text or len(text) > 140:
        return None, None
    hangs = None if text.endswith("?") else _HANGS.match(text) or _HANGS2.match(text)
    ranks = bool(_RANK.search(text) or _ODD.search(text))
    asks = bool(_USE.search(text) or _COST.search(text) or _FINE.search(text) or _ON.search(text))
    if not (hangs or ranks or asks) or not hangs and _BUY.search(text):
        return None, None
    try:
        from app.modules.plugs import service
        from app.services import equipment, premium
        if hangs:
            return _assign(hangs), None
        cfg = equipment.config()
        there = service.found(cfg)
        if not there:
            if re.search(r"\bstrom-?\s?(?:fresser|detektiv)", text, _I):
                return "Das sehe ich noch nicht, einzeln gemessen wird bei euch kein Gerät. Mit Steckdosen, die den Strom messen und in Home Assistant eingerichtet sind, finde ich die Stromfresser.", None
            return None, None
        picked = pick(text, there)
        if not ranks and not picked:
            return None, None
        if not ranks and _ON.search(text) and not _USE.search(text) and not _COST.search(text):
            hot = {r["id"] for r in picked if r["kind"] == "heat"}
            if hot:
                return " ".join(is_on(r) for r in service.rows(cfg) if r["id"] in hot), None
            if not _FINE.search(text):
                return None, None
        if not ranks and _FINE.search(text) and not _USE.search(text) and all(r["kind"] not in ("cool", "always") for r in picked):
            return None, None                         # „Läuft die Waschmaschine noch?“ beantwortet 054_everyday.py
        rows, plus = service.rows(cfg), premium.has(service.FEATURE)
        if plus:
            from app.modules.plus import discover
            discover.note("device_power")
        if ranks:
            return rank(text, rows, plus, equipment.solar(cfg)), None
        ids = [r["id"] for r in picked][:3]
        return " ".join(one(text, r, cfg, plus) for r in rows if r["id"] in ids) or None, None
    except Exception as exc:  # noqa: BLE001 — dann antwortet der normale Weg
        ctx.core.audit.log_warn(source="plugs", message=f"{type(exc).__name__}: {exc}")
        return None, None


SKILL = Skill(name="device_power", reason="core_direct_answer", can_handle=lambda ctx: True, handle=_handle)
