"""Rechnen mit Rezepten: Zutaten verstehen, Portionen, Einkaufszeilen, Suche, Wochenplan.

Reiner Code ohne Datenbank, Netz und Sprachmodell. Die App rechnet mit denselben Regeln (``Kitchen.kt``), damit jedes Gerät auch
allein weiterarbeitet; ``tests/kitchen_cases.json`` hält beide Seiten zusammen. Der Sync-Server nutzt ``clean_recipe``."""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

WORDS: dict[str, Any] = json.loads((Path(__file__).with_name("words.json")).read_text(encoding="utf-8"))
MAX_INGREDIENTS, MAX_STEPS, MAX_SERVINGS = 60, 40, 50
TAGS = ("schnell", "vegetarisch", "vegan", "kinder", "suppe", "auflauf", "salat", "pasta", "ofen", "eiweißreich", "gäste", "süß")
PHOTO = re.compile(r"^[0-9a-f]{32}$")          # Kennung eines Bildes: Anfang der SHA-256 seiner Datei
_FRACTIONS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3}
_AMOUNT = re.compile(r"^(?:(?:ca\.?|etwa)\s*)?(\d+(?:[.,]\d+)?\s*[½¼¾⅓⅔]|\d+\s+\d/\d|\d+/\d+|\d+(?:[.,]\d+)?(?:\s*(?:-|–|bis)\s*\d+(?:[.,]\d+)?)?|[½¼¾⅓⅔])\s*(.*)$", re.IGNORECASE)


def _s(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


# ── Zutaten ─────────────────────────────────────────────────────────────────

def _number(text: str) -> float:
    text = text.strip().replace(",", ".")
    if m := re.match(r"^(\d+(?:\.\d+)?)\s*(?:-|–|bis)\s*(\d+(?:\.\d+)?)$", text, re.IGNORECASE):
        return float(m[2])                      # „2-3 Möhren“: lieber eine zu viel
    if m := re.match(r"^(\d+)\s+(\d+)/(\d+)$", text):
        return int(m[1]) + int(m[2]) / max(1, int(m[3]))
    if m := re.match(r"^(\d+)/(\d+)$", text):
        return int(m[1]) / max(1, int(m[2]))
    if text and text[-1] in _FRACTIONS:
        return (float(text[:-1]) if text[:-1].strip() else 0.0) + _FRACTIONS[text[-1]]
    return float(text)


def parse_ingredient(line: str) -> dict[str, Any] | None:
    """„600 g Hähnchenbrust, gewürfelt“ → Menge, Einheit, Name, Hinweis."""
    line = re.sub(r"^\s*[-•*]\s*", "", _s(line, 160))
    if not line:
        return None
    amount: float | None = None
    unit = ""
    if m := _AMOUNT.match(line):
        amount, line = _number(m[1]), m[2].strip()
        word = re.match(r"^([A-Za-zÄÖÜäöüß]+)\.?(?:\s+|$)(.*)$", line)
        if word and word[1].lower() in WORDS["units"] and word[2].strip():
            unit, line = WORDS["units"][word[1].lower()], word[2].strip()
        if amount <= 0 or amount > 100000:
            amount = None
    name, _, note = line.partition(",")
    if not note and (b := re.match(r"^(.*?)\s*\((.+)\)\s*$", name)):
        name, note = b[1], b[2]
    name = name.strip()
    return {"name": name[:80], "amount": amount, "unit": unit if amount else "", "note": note.strip()[:80]} if name else None


def staple(name: str) -> bool:
    """Was fast jeder im Schrank hat, steht beim Einkaufen zuerst auf „vorhanden“."""
    return any(w == s for w in re.findall(r"[a-zäöüß]+", name.lower()) for s in WORDS["staples"])


def number(value: float, unit: str) -> str:
    if unit in ("g", "ml"):
        value = round_half(value / 5) * 5 if value >= 50 else max(1, round_half(value))
        return str(int(value))
    whole = math.floor(value + 1e-6)
    rest = value - whole
    part = "" if rest < 0.13 else "¼" if rest < 0.3 else "⅓" if rest < 0.4 else "½" if rest < 0.6 else "⅔" if rest < 0.7 else "¾" if rest < 0.88 else "+"
    if part == "+":
        whole, part = whole + 1, ""
    if whole == 0 and not part:
        return "¼"
    return (str(whole) if whole else "") + part


def round_half(value: float) -> int:
    return math.floor(value + 0.5)


def scaled(amount: float | None, servings: int, base: int) -> float | None:
    return None if amount is None else amount * servings / max(1, base)


def amount_text(amount: float | None, unit: str) -> str:
    if amount is None:
        return ""
    if unit in ("g", "ml") and amount >= 1000:
        big = round_half(amount / 50) * 50 / 1000
        shown = (f"{big:.2f}".rstrip("0").rstrip(".")).replace(".", ",")
        return f"{shown} {'kg' if unit == 'g' else 'l'}"
    if unit in ("kg", "l"):
        return amount_text(amount * 1000, "g" if unit == "kg" else "ml")
    n = number(amount, unit)
    many = n not in ("1", "½", "¼", "¾", "⅓", "⅔")
    return f"{n} {WORDS['plurals'].get(unit, unit) if many else unit}".strip()


_ONE = {v.lower(): k for k, v in WORDS["names"].items()}
_MANY = {k.lower(): v for k, v in WORDS["names"].items()}


def singular(name: str) -> str:
    """„große Kartoffeln“ → „große Kartoffel“ (nur das letzte Wort, nur bekannte)."""
    head, _, last = name.rpartition(" ")
    return f"{head} {_ONE[last.lower()]}".strip() if last.lower() in _ONE else name


def name_for(name: str, amount: float | None, unit: str) -> str:
    """„1 Zwiebel“, „2 Zwiebeln“: Nach dem Umrechnen muss auch das Wort stimmen."""
    if amount is None or unit:
        return name
    one = singular(name)
    if number(amount, "") in ("1", "½", "¼", "¾", "⅓", "⅔"):
        return one
    head, _, last = one.rpartition(" ")
    return f"{head} {_MANY[last.lower()]}".strip() if last.lower() in _MANY else name


def line(i: dict[str, Any], servings: int, base: int, note: bool = True) -> str:
    amount, unit = scaled(i.get("amount"), servings, base), i.get("unit") or ""
    return " ".join(x for x in (amount_text(amount, unit), name_for(i["name"], amount, unit)) if x) + (f", {i['note']}" if note and i.get("note") else "")


def shopping(parts: Iterable[tuple[dict[str, Any], int]]) -> list[dict[str, Any]]:
    """(Rezept, Portionen) … → Einkaufszeilen; gleiche Zutat mit gleicher Einheit wird zusammengezählt."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for recipe, servings in parts:
        for i in recipe["ingredients"]:
            amount, unit = scaled(i.get("amount"), servings, recipe["servings"]), i.get("unit") or ""
            if unit in ("kg", "l") and amount is not None:
                amount, unit = amount * 1000, "g" if unit == "kg" else "ml"
            if i["name"].lower() == "wasser":
                continue
            r = rows.setdefault((singular(i["name"]).lower(), unit), {"name": i["name"], "unit": unit, "amount": None, "staple": staple(i["name"])})
            if amount is not None:
                r["amount"] = (r["amount"] or 0) + amount
    for r in rows.values():
        if r["amount"] is not None and r["unit"] not in ("g", "ml", "EL", "TL"):
            r["amount"] = float(math.ceil(r["amount"] - 0.1))          # anderthalb Dosen gibt es nicht zu kaufen
        r["text"] = " ".join(x for x in (amount_text(r["amount"], r["unit"]), name_for(r["name"], r["amount"], r["unit"])) if x)
    return sorted(rows.values(), key=lambda r: r["staple"])


def against(rows: list[dict[str, Any]], listed: Iterable[str]) -> list[dict[str, Any]]:
    """Was die Einkaufsliste schon hergibt: ``there`` = reicht, ``hint`` = ein Teil steht drauf, dann nennt ``text`` nur noch den Rest.

    Zusammengerechnet wird nur bei derselben Zutat und derselben Einheit. Steht sie ohne Menge drauf, entscheidet der Mensch (``ask``)."""
    have: dict[tuple[str, str], float] = {}
    names: set[str] = set()
    bare: set[str] = set()
    for i in filter(None, map(parse_ingredient, listed)):
        name, amount, unit = singular(i["name"]).lower(), i["amount"], i["unit"]
        names.add(name)
        if amount is None:
            bare.add(name)
            continue
        if unit in ("kg", "l"):
            amount, unit = amount * 1000, "g" if unit == "kg" else "ml"
        have[name, unit] = have.get((name, unit), 0) + amount
    out = []
    for r in rows:
        name, need = singular(r["name"]).lower(), r["amount"]
        got = have.get((name, r["unit"]))
        r = {**r, "there": need is None and name in names, "hint": "", "ask": False}
        if need is not None and got is not None:
            rest = need - got
            if rest <= need * 0.02:
                r["there"] = True
            else:
                if r["unit"] not in ("g", "ml", "EL", "TL"):
                    rest = float(math.ceil(rest - 0.1))
                r.update(text=" ".join((amount_text(rest, r["unit"]), name_for(r["name"], rest, r["unit"]))), hint=f"{amount_text(got, r['unit'])} schon auf der Liste")
        elif need is not None and name in bare:
            r.update(ask=True, hint="steht ohne Menge schon auf der Liste")
        out.append(r)
    return out


# ── Rezept prüfen ───────────────────────────────────────────────────────────

def clean_recipe(raw: Any) -> dict[str, Any]:
    """Wirft ValueError mit einem Satz für Menschen."""
    raw = raw if isinstance(raw, dict) else {}
    title = _s(raw.get("title"), 100)
    if not title:
        raise ValueError("Das Rezept braucht einen Namen.")
    items = []
    for i in (raw.get("ingredients") if isinstance(raw.get("ingredients"), list) else [])[:MAX_INGREDIENTS]:
        if isinstance(i, str):
            i = parse_ingredient(i)
        if not isinstance(i, dict) or not _s(i.get("name"), 80):
            continue
        amount = i.get("amount")
        good = isinstance(amount, (int, float)) and not isinstance(amount, bool) and math.isfinite(amount) and 0 < amount <= 100000
        items.append({"name": _s(i.get("name"), 80), "amount": float(amount) if good else None,
                      "unit": _s(i.get("unit"), 12) if good else "", "note": _s(i.get("note"), 80)})
    steps = []
    for s in (raw.get("steps") if isinstance(raw.get("steps"), list) else [])[:MAX_STEPS]:
        s = {"text": s} if isinstance(s, str) else s if isinstance(s, dict) else {}
        text = re.sub(r"^\s*(?:\d{1,2}[.)]|[-•*])\s+", "", _s(s.get("text"), 800))
        if text:
            mins = s.get("minutes")
            ok = isinstance(mins, (int, float)) and not isinstance(mins, bool) and 0 < mins <= 1440
            steps.append({"text": text, "minutes": int(mins) if ok and mins >= 1 else (minutes_in(text) if "minutes" not in s else None)})
    if not items and not steps:
        raise ValueError("Das Rezept braucht Zutaten oder Schritte.")
    def whole(key: str, default: int, top: int) -> int:
        v = raw.get(key)
        return min(top, max(1, int(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 1 else default
    tags = [t for t in TAGS if t in {str(x).lower() for x in (raw.get("tags") if isinstance(raw.get("tags"), list) else [])}]
    out = {"title": title, "about": _s(raw.get("about"), 300), "servings": whole("servings", 4, MAX_SERVINGS),
           "minutes": whole("minutes", 0, 1440), "tags": tags, "ingredients": items, "steps": steps}
    if _s(raw.get("replaces"), 60):
        out["replaces"] = _s(raw.get("replaces"), 60)
    if _s(raw.get("by"), 40):
        out["by"] = _s(raw.get("by"), 40)
    if PHOTO.match(str(raw.get("photo") or "")):
        out["photo"] = raw["photo"]
    return out


_TIME = re.compile(r"(?<![\d.,])(\d{1,3})(?:[.,](\d))?(\s*½)?(?:\s*(?:-|–|bis)\s*\d{1,3}(?:[.,]\d)?)?\s*(?:(min\b|minuten?\b)|(?:stunden?|std)\b(?:\s*(?:und\s+)?(\d{1,2})\s*(?:min\b|minuten?\b))?)", re.IGNORECASE)


def _times(text: str) -> list[int]:
    """Alle Zeitangaben in Minuten: „1 Stunde und 30 Minuten“ und „1,5 Stunden“ sind 90, „10 bis 12 Minuten“ ist 10, dann schaut man nach."""
    out: list[int] = []
    for m in _TIME.finditer(text):
        tenths = int(m[1]) * 10 + int(m[2] or 0) + (5 if m[3] else 0)
        n = (tenths + 9) // 10 if m[4] else tenths * 6 + int(m[5] or 0)
        if 0 < n <= 1440 and n not in out:
            out.append(n)
    return out[:4]


def minutes_in(text: str) -> int | None:
    return next(iter(_times(text)), None)


def times_in(text: str, first: int | None) -> list[int]:
    """Die Timer eines Schritts: „5 Minuten anbraten, 3 Minuten mitbraten“ → 5 und 3. Ohne gespeicherte Zeit ``first`` gibt es keinen."""
    return (_times(text) or [first]) if first else []


def cook_change(old: dict[str, Any], change: dict[str, Any]) -> dict[str, Any]:
    """Kochstand ändern und sich gelöschte Timer merken, sonst brächte ``merge_cook`` sie zurück."""
    new = {**old, **change}
    if "timers" in change and "run" not in change:
        keep = {t.get("id") for t in new["timers"]}
        gone = [t.get("id") for t in old.get("timers") or [] if isinstance(t, dict) and t.get("id") not in keep]
        new["dropped"] = [*(old.get("dropped") or []), *gone][-30:]
    return new


def merge_cook(newer: dict[str, Any], older: dict[str, Any]) -> dict[str, Any]:
    """Zwei Geräte haben denselben Kochvorgang (``run``) gleichzeitig bedient: Schritt vom neueren Stand, Timer von beiden."""
    if not newer.get("run") or newer.get("run") != older.get("run") or newer.get("state") != "on" or older.get("state") != "on":
        return newer
    def rows(d: dict[str, Any], key: str) -> list[Any]:
        return d[key] if isinstance(d.get(key), list) else []
    dropped = list(dict.fromkeys(str(x) for x in [*rows(older, "dropped"), *rows(newer, "dropped")]))[-30:]
    timers = {str(t.get("id")): t for t in [*rows(older, "timers"), *rows(newer, "timers")] if isinstance(t, dict) and str(t.get("id")) not in dropped}
    if set(timers) == {str(t.get("id")) for t in rows(newer, "timers") if isinstance(t, dict)} and set(dropped) == {str(x) for x in rows(newer, "dropped")}:
        return newer
    return {**newer, "timers": list(timers.values())[-20:], "dropped": dropped}


def used_in(recipe: dict[str, Any], step: int, servings: int) -> list[str]:
    """Zutaten mit Menge, die in diesem Schritt vorkommen (nur beim ersten Mal)."""
    texts = [s["text"].lower() for s in recipe["steps"]]
    out = []
    for i in recipe["ingredients"]:
        words = [w for w in re.findall(r"[a-zäöüß]+", singular(i["name"]).lower()) if len(w) > 1]
        key = words[-1] if words else ""
        if key and i.get("amount") and next((n for n, t in enumerate(texts) if (_hit(t, key) if len(key) <= 3 else re.search(rf"(?<![a-zäöüß]){re.escape(key)}", t))), -1) == step:
            out.append(line(i, servings, recipe["servings"], note=False))
    return out


# ── Am Vorabend ─────────────────────────────────────────────────────────────

_NIGHT = re.compile(r"über\s+nacht|am\s+(?:vortag|vorabend|abend\s+vorher|tag\s+vorher)", re.IGNORECASE)
_REST = re.compile(r"ziehen|marinier|einweich|ruhen|quellen|kühl|gehen", re.IGNORECASE)


def prepare(recipe: dict[str, Any]) -> dict[str, list[str]]:
    """Was schon am Vorabend zu tun ist: ``thaw`` liegt oft im Gefrierfach, ``early`` sind Schritte, die viele Stunden brauchen."""
    thaw = []
    for i in recipe["ingredients"]:
        name = i["name"].lower()
        if i["unit"] not in ("Dose", "Glas", "Scheibe", "Würfel", "EL", "TL") and any(w in name for w in WORDS["thaw"]) and not any(w in name for w in WORDS["no_thaw"]) and i["name"] not in thaw:
            thaw.append(i["name"])
    early = [s["text"] for s in recipe["steps"] if _NIGHT.search(s["text"]) or _REST.search(s["text"]) and max(_times(s["text"]), default=0) >= 240]
    return {"thaw": thaw, "early": early}


def prepare_text(recipe: dict[str, Any]) -> str:
    p = prepare(recipe)
    return " ".join(x for x in (f"Falls eingefroren, heute herausnehmen: {', '.join(p['thaw'])}." if p["thaw"] else "", f"Schon heute: {' '.join(p['early'])}" if p["early"] else "") if x)


# ── Suche und Unverträglichkeiten ───────────────────────────────────────────

def _word(w: str) -> str:
    w = w.lower().strip()
    return WORDS["aliases"].get(w, w)


def _hit(name: str, key: str) -> bool:
    """Kommt der Begriff in der Zutat vor? „ei“ trifft „Eier“, nicht „Reis“."""
    if len(key) <= 3:
        return re.search(rf"(?<![a-zäöüß]){re.escape(key)}(?:er)?(?![a-zäöüß])", name) is not None
    return key in name


def contains(recipe: dict[str, Any], what: str) -> bool:
    """Steckt eine Zutat oder Gruppe (Fleisch, Laktose, Nüsse …) im Rezept?"""
    key = _word(what)
    names = [i["name"].lower() for i in recipe["ingredients"]]
    if key in WORDS["groups"]:
        free = WORDS["free"].get(key, [])
        return any(any(_hit(n, w) for w in WORDS["groups"][key]) and not any(f in n for f in free) for n in names)
    return any(_hit(n, key) for n in names)


def is_diet(recipe: dict[str, Any], diet: str) -> bool:
    if diet == "vegan":
        return not any(contains(recipe, g) for g in ("fleisch", "fisch", "laktose", "ei")) and not contains(recipe, "honig")
    return not contains(recipe, "fleisch") and not contains(recipe, "fisch")


def avoided(recipe: dict[str, Any], prefs: dict[str, Any]) -> list[str]:
    """Wer was davon nicht isst: ["Lina: Pilze"]."""
    out = []
    for a in prefs.get("avoid") or []:
        what = str(a.get("what") or "")
        bad = not is_diet(recipe, _word(what)) if _word(what) in ("vegetarisch", "vegan") else contains(recipe, what)
        if what and bad:
            out.append(f"{a['who']}: {what}" if a.get("who") else what)
    return out


def matches(recipe: dict[str, Any], words: list[str], without: list[str] | None = None, max_minutes: int | None = None) -> int:
    """0 = passt nicht. Jedes Wort muss im Namen, in einer Zutat, als Merkmal oder als Ernährungsweise vorkommen."""
    if max_minutes and not 0 < recipe["minutes"] <= max_minutes:
        return 0
    if any(contains(recipe, w) for w in without or []):
        return 0
    score, title = 1, recipe["title"].lower()
    for raw in words:
        w = _word(raw)
        if w in ("vegetarisch", "vegan"):
            if not is_diet(recipe, w):
                return 0
            score += 1
        elif w == "schnell":
            if not 0 < recipe["minutes"] <= 30:
                return 0
            score += 1
        elif w in recipe["tags"]:
            score += 2
        elif _hit(title, w) or _hit(title, raw.lower()):
            score += 3
        elif contains(recipe, w):
            score += 2
        else:
            return 0
    return score


def search(recipes: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    words = [w for w in re.findall(r"[a-zäöüß]+", text.lower()) if len(w) > 1 and w not in ("und", "mit", "ohne", "oder")]
    found = [(matches(r, words), r) for r in recipes]
    return [r for s, r in sorted((x for x in found if x[0]), key=lambda x: (-x[0], x[1]["title"].lower()))]


def use_up(recipes: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """„Paprika und Hähnchen müssen weg“ → [{"id", "uses"}], zuerst was am meisten davon verbraucht, dann was schnell geht."""
    words = [w for w in dict.fromkeys(re.findall(r"[a-zäöüß]+", text.lower())) if len(w) > 1 and w not in WORDS["fillers"]]
    fixed = [w for w in words if _word(w) in ("vegetarisch", "vegan", "schnell") or _word(w) in TAGS]
    found = []
    for r in recipes:
        if fixed and not matches(r, fixed):
            continue
        fresh = {"ingredients": [i for i in r["ingredients"] if not staple(i["name"])]}      # „Paprika“ meint nicht das Pulver
        uses = [w[0].upper() + w[1:] for w in words if w not in fixed and contains(r if staple(w) else fresh, w)]
        if uses:
            found.append((-len(uses), r["minutes"] or 999, r["title"].lower(), {"id": r["id"], "uses": uses}))
    return [x[3] for x in sorted(found, key=lambda x: x[:3])]


# ── Wochenplan ──────────────────────────────────────────────────────────────

def _dice(text: str) -> int:
    """FNV-1a: in Python und Kotlin derselbe „Zufall“, 0 bis 99."""
    h = 0x811C9DC5
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return (h >> 8) % 100


def _kind(recipe: dict[str, Any]) -> str:
    """Grobe Sorte, damit nicht dreimal hintereinander Nudeln auf den Tisch kommen."""
    names = " ".join([recipe["title"].lower()] + [i["name"].lower() for i in recipe["ingredients"]])
    for kind, keys in (("nudeln", ("nudel", "spaghetti", "penne", "lasagne", "tortellini", "gnocchi", "spätzle", "makkaroni")), ("reis", ("reis",)),
                       ("kartoffeln", ("kartoffel", "pommes")), ("brot", ("tortilla", "wrap", "pizza", "blätterteig", "brötchen", "toast", "flammkuchen"))):
        if any(k in names for k in keys):
            return kind
    return "anderes"


def day_rule(doc: dict[str, Any] | None, week: dict[str, Any] | None, day: str) -> dict[str, Any]:
    """Vorgaben eines Tages: ``max`` Minuten, ``servings``, ``title`` statt Kochen (Auswärts, Reste). Der einzelne Tag geht vor der Gewohnheit;
    0 hebt sie für diesen Tag auf."""
    usual = (week or {}).get(str(date.fromisoformat(day).weekday()))
    own = (doc or {}).get("rule")
    r = {**(usual if isinstance(usual, dict) else {}), **(own if isinstance(own, dict) else {})}
    def whole(key: str, top: int) -> int:
        v = r.get(key)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= top else 0
    return {"max": whole("max", 1440), "servings": whole("servings", MAX_SERVINGS), "title": _s(r.get("title"), 80)}


def wishes(docs: Iterable[dict[str, Any]], marks: dict[str, Any], today: str) -> dict[str, list[str]]:
    """Wer worauf Lust hat: Rezept → Namen. Gilt zwei Wochen oder bis es das gab."""
    since, out = (date.fromisoformat(today) - timedelta(days=14)).isoformat(), {}
    for d in docs:
        who = _s(d.get("who"), 40)
        for rid, day in (d.get("likes") if isinstance(d.get("likes"), dict) else {}).items():
            if who and isinstance(day, str) and day >= since and ((marks.get(rid) or {}).get("last") or "") < day:
                out.setdefault(rid, []).append(who)
    return {rid: sorted(set(names)) for rid, names in out.items()}


def choose(recipes: list[dict[str, Any]], day: str, planned: dict[str, str], marks: dict[str, Any], prefs: dict[str, Any], busy: bool, turn: int = 0,
           skip: Iterable[str] = (), limit: int = 0, wished: dict[str, list[str]] | None = None) -> dict[str, Any] | None:
    """Das beste Gericht für einen Tag. ``planned``: Tag → Rezept, ``turn``: beim Tauschen hochzählen, ``limit``: höchstens so viele Minuten."""
    here, by_id = date.fromisoformat(day), {r["id"]: r for r in recipes}
    used = {d: by_id[i] for d, i in planned.items() if d != day and i in by_id}
    near = {off: used.get((here + timedelta(days=off)).isoformat()) for off in (-1, 1)}
    week = [r for d, r in used.items() if abs((date.fromisoformat(d) - here).days) <= 6]
    best: tuple[int, str] | None = None
    for r in recipes:
        m = marks.get(r["id"]) or {}
        if r["id"] in skip or m.get("rating") == -1 or avoided(r, prefs) or "süß" in r["tags"] or not r["ingredients"] or limit and not 0 < r["minutes"] <= limit:
            continue
        points = _dice(f"{day}|{turn}|{r['id']}") // 2 + (25 if m.get("rating") == 1 else 0) + 30 * min(3, len((wished or {}).get(r["id"], ())))
        if m.get("last"):
            ago = (here - date.fromisoformat(m["last"])).days
            points -= 90 if ago < 8 else 40 if ago < 15 else 10 if ago < 22 else 0
        for d, i in planned.items():
            if i == r["id"] and d != day:
                gap = abs((date.fromisoformat(d) - here).days)
                points -= 120 if gap < 8 else 45 if gap < 15 else 0
        if busy:
            points += 40 if 0 < r["minutes"] <= 30 else -80 if r["minutes"] > 45 or not r["minutes"] else -20
        elif here.weekday() < 5 and r["minutes"] > 60:
            points -= 45
        points -= sum(35 for n in near.values() if n and _kind(n) == _kind(r) and _kind(r) != "anderes")
        meat = contains(r, "fleisch")
        points -= 15 * max(0, sum(contains(w, "fleisch") for w in week) - 2) if meat else 0
        if best is None or (-points, r["id"]) < best:
            best = (-points, r["id"])
    return by_id[best[1]] if best else None


def make_plan(recipes: list[dict[str, Any]], days: list[str], planned: dict[str, str], marks: dict[str, Any], prefs: dict[str, Any], busy: Iterable[str],
              turn: int = 0, rules: dict[str, dict[str, Any]] | None = None, wished: dict[str, list[str]] | None = None) -> dict[str, str]:
    """Füllt nur freie Tage; was schon geplant ist, bleibt. ``rules``: Tag → ``day_rule``."""
    busy, out, all_days = set(busy), {}, dict(planned)
    for day in days:
        rule = (rules or {}).get(day) or {}
        if day in all_days or rule.get("title"):
            continue
        if r := choose(recipes, day, all_days, marks, prefs, day in busy, turn, limit=rule.get("max") or 0, wished=wished):
            out[day] = all_days[day] = r["id"]
    return out


# ── Textform (Startrezepte, Einfügen aus der Zwischenablage) ────────────────

def parse_book(text: str) -> dict[str, dict[str, Any]]:
    """``# id | Name | Portionen | Minuten | Merkmale``, dann „- Zutat“ und „1. Schritt“."""
    out: dict[str, dict[str, Any]] = {}
    for block in re.split(r"^#\s+", text, flags=re.MULTILINE)[1:]:
        head, *rows = block.strip().splitlines()
        rid, title, servings, minutes, tags = (x.strip() for x in head.split("|"))
        out[rid] = clean_recipe({"title": title, "servings": int(servings), "minutes": int(minutes), "tags": [t.strip() for t in tags.split(",") if t.strip()],
                                 "ingredients": [r[1:].strip() for r in rows if r.startswith("-")],
                                 "steps": [r for r in rows if re.match(r"^\d+\.", r)],
                                 "about": " ".join(r for r in rows if r.strip() and not re.match(r"^(?:-|\d+\.)", r))})
    return out
