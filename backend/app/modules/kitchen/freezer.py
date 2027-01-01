"""Was liegt im Gefrierschrank, in welchem, und seit wann?

Eingetragen wird per Sprache, am Display oder in der App. Alles bleibt auf dieser Erika (``freezer_items``), nichts geht zum Sync-Server.
Die Haltbarkeit sind übliche Richtwerte für die Qualität; gut durchgefroren wird nichts davon plötzlich schlecht. Darum heißt es
„sollte bald weg“ und nie „verdorben“.

Eintragen, entnehmen und nachsehen ist kostenlos. Die Erinnerung von selbst, mit passendem Rezept, gehört zu Erika Plus."""
from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

from . import core, service

SOON_DAYS, TELL_HOURS = 14, (10, 20)
DEFAULT_PLACE = "Gefrierschrank"
_I = re.IGNORECASE
DEVICE = r"(?:tief\s?kühl|gefrier|kühl)(?:schrank|truhe|fach|kombi)|tiefkühler|gefrierer|eistruhe|eisfach|froster|tk(?:[\s-]?(?:schrank|truhe|fach))?"
# Monate; das Erste, was passt, gilt
_KEEPS = (
    (r"fertig|pizza|pommes|fischstäbchen|kroketten|nuggets|lasagne", 6),
    (r"suppe|eintopf|soße|sauce|gulasch|bolognese|chili|curry|rest|gekocht|auflauf|brühe|fond|rouladen", 3),
    (r"hack|mett|burger|patt(?:y|ies)|bratwurst|würst|wurst|speck|schinken|bacon|leber", 3),
    (r"lachs|makrele|forelle|hering|thunfisch|garnele|shrimp|scampi|krabbe|muschel", 3),
    (r"fisch|kabeljau|seelachs|scholle|zander|dorsch", 5),
    (r"hähnchen|huhn|hühner|hühnchen|pute|ente|gans|geflügel", 9),
    (r"rind|steak|wild|reh|hirsch|lamm|suppenfleisch", 10),
    (r"schwein|schnitzel|kotelett|kassler|fleisch|braten|filet", 6),
    (r"brot|brötchen|toast|baguette|kuchen|torte|teig|muffin|waffel|croissant|brezel", 3),
    (r"butter|käse|milch|sahne", 4),
    (r"eis\b|eiscreme|speiseeis|sorbet", 4),
    (r"beere|erbse|möhre|karotte|gemüse|obst|bohne|spinat|brokkoli|blumenkohl|kohl|mais|spargel|kirsche|apfel|pflaume|zwetschge|rhabarber|mango|paprika|kürbis|zucchini|lauch|kräuter|petersilie|schnittlauch|dill|bärlauch", 10),
)
_KEEPS_RX = tuple((re.compile(rx, _I), m) for rx, m in _KEEPS)


def months(name: str) -> int | None:
    """Richtwert in Monaten, None = unbekannt."""
    low = name.lower()
    return next((m for rx, m in _KEEPS_RX if rx.search(low)), None)


# ── Speicher ────────────────────────────────────────────────────────────────

@contextmanager
def _conn() -> Iterator[Any]:
    from app.database.db import get_connection
    with get_connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS freezer_items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, amount REAL, unit TEXT NOT NULL DEFAULT '', place TEXT NOT NULL, "
                     "frozen TEXT NOT NULL, until TEXT NOT NULL, person TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, told INTEGER NOT NULL DEFAULT 0)")
        yield conn


def rows() -> list[dict[str, Any]]:
    """Was zuerst weg sollte, steht oben."""
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM freezer_items ORDER BY until, name COLLATE NOCASE, id")]


def _plugs() -> list[str]:
    """Eingerichtete Messsteckdosen an Gefriergeräten: Ihr Name ist auch hier der Name."""
    from app.services import equipment
    try:
        named = ((equipment.config().get("plugs") or {}).get("devices") or {}).values()
        return [n for d in named if isinstance(d, dict) and re.search(rf"\b(?:{DEVICE})\b", n := str(d.get("name") or ""), _I) and not re.search(r"\bkühlschrank\b", n, _I)]
    except Exception:  # noqa: BLE001
        return []


def places(items: list[dict[str, Any]] | None = None) -> list[str]:
    items = rows() if items is None else items
    out: dict[str, str] = {}
    for n in [*_plugs(), *(i["place"] for i in items)]:
        out.setdefault(_key(n), n)
    return list(out.values()) or [DEFAULT_PLACE]


def _key(name: str) -> str:
    """„alten TK“ und „Alte TK“ sind dasselbe; Schrank, Truhe und TK im selben Haushalt meist auch."""
    low = re.sub(rf"\b(?:{DEVICE})\b", "gefrier", name.lower().strip(), flags=_I)
    words = [re.sub(r"(?<=\w{3})e[nrsm]?$", "", w) for w in re.findall(r"[\wäöüß]+", low) if w not in ("im", "in", "der", "die", "das", "dem", "den", "unser", "unsere", "unserer")]
    return " ".join(sorted(words))


def place_for(said: str, known: list[str]) -> str | None:
    """Gemeinter Ort unter den bekannten; None = keiner davon oder nicht eindeutig."""
    want = set(_key(said).split())
    exact = [p for p in known if set(_key(p).split()) == want]
    near = exact or [p for p in known if want <= set(_key(p).split())]
    return near[0] if len(near) == 1 else None


def _day(value: Any, fallback: date | None = None) -> date:
    if not value and fallback:
        return fallback
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise service.KitchenError("Das Datum kann ich nicht lesen.") from None


def _later(start: date, n: int) -> date:
    y, m = divmod(start.month - 1 + n, 12)
    for d in (start.day, 30, 29, 28):
        try:
            return date(start.year + y, m + 1, d)
        except ValueError:
            continue
    return start + timedelta(days=30 * n)


def until_for(name: str, frozen: date) -> date:
    return _later(frozen, months(name) or 6)


_NUM = {"ein": 1, "eine": 1, "einen": 1, "einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12,
        "halbes": .5, "halbe": .5, "halben": .5, "halber": .5, "anderthalb": 1.5, "eineinhalb": 1.5, "zweieinhalb": 2.5}
_UNITS = {"portion": "Portion", "portionen": "Portion", "beutel": "Beutel", "pfund": "Pfund", "paket": "Paket", "pakete": "Paket", "box": "Box", "boxen": "Box", "laib": "Laib", "laibe": "Laib", "schale": "Schale",
          "schalen": "Schale", "packen": "Packung", "pack": "Packung", "kilos": "kg", "scheiben": "Scheibe"}
_MANY = {"Portion": "Portionen", "Paket": "Pakete", "Box": "Boxen", "Laib": "Laibe", "Schale": "Schalen"}
_KG = {"g": 1.0, "kg": 1000.0, "ml": 1.0, "l": 1000.0}


def parse(text: str) -> dict[str, Any] | None:
    """„ein halbes Kilo Hack“, „2 kg Hack“, „drei Pizzen“ → Menge, Einheit, Name."""
    words = core._s(text, 120).strip(" .,!?").split()
    while words and words[0].lower() in ("noch", "ungefähr", "etwa", "ca", "ca.", "nochmal", "weitere", "gerade", "die", "das", "den", "der", "unser", "unsere", "unseren", "etwas", "ein bisschen"):
        words.pop(0)
    amount: float | None = None
    if len(words) > 1 and words[0].lower() in _NUM:
        amount = float(_NUM[words.pop(0).lower()])
        if len(words) > 1 and words[0].lower() in _NUM and _NUM[words[0].lower()] == .5:          # „ein halbes Kilo“
            amount *= _NUM[words.pop(0).lower()]
        if len(words) > 1 and words[0].lower() in ("paar",):
            amount = None
            words.pop(0)
    elif m := re.match(r"^(\d+(?:[.,]\d+)?|\d+/\d+|[½¼¾])\s*([A-Za-zäöüÄÖÜß]*)$", words[0]) if words else None:
        amount = core._number(m[1])
        words = ([m[2]] if m[2] else []) + words[1:]
    unit = ""
    if words and (len(words) > 1) and (amount is not None or words[0].lower() in _UNITS):
        unit = _UNITS.get(words[0].lower()) or core.WORDS["units"].get(words[0].lower(), "")
        if unit:
            words.pop(0)
            amount = amount if amount is not None else 1.0
            if words[0].lower() in ("von", "mit") and len(words) > 1:
                words.pop(0)
    name = " ".join(words).strip(" .,")
    if unit == "Pfund" and amount:
        amount, unit = amount * 500, "g"
    if not re.search(r"[a-zäöü]{2}", name, _I) or amount is not None and not 0 < amount <= 100000:
        return None
    return {"name": name[:1].upper() + name[1:60], "amount": amount, "unit": unit}


def amount_text(amount: float | None, unit: str) -> str:
    if amount is None:
        return ""
    if unit in _MANY or not unit:
        n = core.number(amount, "")
        return f"{n} {_MANY[unit] if amount > 1 else unit}" if unit else n
    return core.amount_text(amount, unit)


def label(i: dict[str, Any]) -> str:
    """„2 kg Hack“, „3 Pizzen“, „Brot“"""
    return " ".join(x for x in (amount_text(i["amount"], i["unit"]), core.name_for(i["name"], i["amount"], i["unit"])) if x)


def add(name: str, amount: float | None = None, unit: str = "", place: str = "", frozen: Any = None, until: Any = None, person: str | None = None) -> dict[str, Any]:
    name, place = core._s(name, 60), core._s(place, 40) or places()[0]
    if not name:
        raise service.KitchenError("Was soll in den Gefrierschrank?")
    today = service.today()
    day = _day(frozen, today)
    if day > today:
        raise service.KitchenError("Das Einfrierdatum liegt in der Zukunft.")
    end = _day(until, until_for(name, day))
    with _conn() as conn:
        if conn.execute("SELECT COUNT(*) FROM freezer_items").fetchone()[0] >= 1000:
            raise service.KitchenError("Die Liste ist voll. Nimm bitte erst etwas heraus.")
        cur = conn.execute("INSERT INTO freezer_items(name,amount,unit,place,frozen,until,person,created_at) VALUES (?,?,?,?,?,?,?,?)",
                           (name, amount, unit, place, day.isoformat(), end.isoformat(), person or "", datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return dict(conn.execute("SELECT * FROM freezer_items WHERE id=?", (cur.lastrowid,)).fetchone())


def save(a: dict[str, Any], person: str | None = None) -> dict[str, Any]:
    """Formular in App und Display; ohne ``id`` ein neuer Eintrag."""
    one = parse(" ".join(x for x in (core._s(a.get("amount"), 30), core._s(a.get("name"), 80)) if x))
    if not one:
        raise service.KitchenError("Was ist es? Zum Beispiel: 500 g Hack.")
    rid = _id(a.get("id"))
    if not rid:
        return add(one["name"], one["amount"], one["unit"], str(a.get("place") or ""), a.get("frozen"), a.get("until"), person)
    old = next((r for r in rows() if r["id"] == rid), None)
    if not old:
        raise service.KitchenError("Das liegt nicht mehr auf der Liste.")
    day = _day(a.get("frozen"), date.fromisoformat(old["frozen"]))
    if day > service.today():
        raise service.KitchenError("Das Einfrierdatum liegt in der Zukunft.")
    # Anderer Inhalt oder anderes Datum: der Richtwert gilt neu, außer jemand hat selbst ein Ende gewählt
    moved = (one["name"], day.isoformat()) != (old["name"], old["frozen"])
    wanted = str(a.get("until") or "")
    end = until_for(one["name"], day) if not wanted or moved and wanted == old["until"] and old["until"] == until_for(old["name"], date.fromisoformat(old["frozen"])).isoformat() else _day(wanted)
    with _conn() as conn:
        conn.execute("UPDATE freezer_items SET name=?, amount=?, unit=?, place=?, frozen=?, until=?, told=CASE WHEN until=? THEN told ELSE 0 END WHERE id=?",
                     (one["name"], one["amount"], one["unit"], core._s(a.get("place"), 40) or old["place"], day.isoformat(), end.isoformat(), end.isoformat(), rid))
    return {**old, **one}


def _id(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def take(rid: Any, amount: float | None = None, unit: str | None = None) -> dict[str, Any] | None:
    """Entnehmen; ohne Menge alles, ohne Einheit in der des Eintrags. → der Rest oder None, wenn nichts mehr da ist"""
    rid = _id(rid)
    with _conn() as conn:
        r = conn.execute("SELECT * FROM freezer_items WHERE id=?", (rid,)).fetchone()
        if r is None:
            raise service.KitchenError("Das liegt nicht mehr auf der Liste.")
        rest = None
        if amount and r["amount"]:
            have, want = r["unit"], r["unit"] if unit is None else unit
            if have in _KG and want in _KG and (have in ("g", "kg")) == (want in ("g", "kg")):
                rest = (r["amount"] * _KG[have] - amount * _KG[want]) / _KG[have]
            elif have == want:
                rest = r["amount"] - amount
            else:
                raise service.KitchenError(f"Ich habe {label(dict(r))} notiert. Sag mir bitte, wie viel davon übrig ist.")
        if rest is not None and rest > 0.001 * max(1.0, r["amount"]):
            conn.execute("UPDATE freezer_items SET amount=? WHERE id=?", (round(rest, 3), rid))
            return {**dict(r), "amount": round(rest, 3)}
        conn.execute("DELETE FROM freezer_items WHERE id=?", (rid,))
    return None


def find(what: str, items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """„Hack“ trifft „Rinderhack“, „Hähnchen“ auch „Hähnchenbrust“. Genau gleiche Namen gehen vor."""
    items, want = rows() if items is None else items, core.singular(what.strip()).lower()
    if not want:
        return []
    if exact := [i for i in items if core.singular(i["name"]).lower() == want or i["name"].lower() == what.strip().lower()]:
        return exact
    stem = re.sub(r"(?<=\w{4})(?:en|n|e|s)$", "", core.WORDS["aliases"].get(want, want))
    return [i for i in items if len(stem) >= 3 and (stem in i["name"].lower() or core._hit(i["name"].lower(), stem))]


# ── Anzeigen ────────────────────────────────────────────────────────────────

def age(frozen: str) -> str:
    days = (service.today() - date.fromisoformat(frozen)).days
    return "seit heute" if days <= 0 else "seit gestern" if days == 1 else f"seit {days} Tagen" if days < 14 else f"seit {days // 7} Wochen" if days < 61 else f"seit {round(days / 30.4)} Monaten"


def state_of(i: dict[str, Any]) -> str:
    left = (date.fromisoformat(i["until"]) - service.today()).days
    return "over" if left < 0 else "soon" if left <= SOON_DAYS else "ok"


def view() -> dict[str, Any]:
    items = rows()
    some = {}
    if service.plus():
        some = {n: r for n in {i["name"] for i in items if state_of(i) != "ok"} if (r := recipe_for(n))}
    return {"items": [{"id": i["id"], "name": i["name"], "amount": amount_text(i["amount"], i["unit"]), "label": label(i), "place": i["place"], "frozen": i["frozen"], "until": i["until"],
                       "age": age(i["frozen"]), "state": state_of(i), "one": bool(i["amount"] and i["amount"] > 1 and i["unit"] not in _KG),
                       "recipe": some.get(i["name"])} for i in items],
            "places": places(items), "plus": service.plus()}


def recipe_for(name: str) -> dict[str, str] | None:
    from . import store
    marks, p = store.docs("mark"), service.prefs()
    mine = {r["id"]: r for r in store.recipes() if (marks.get(r["id"]) or {}).get("rating") != -1 and not core.avoided(r, p)}
    hit = next(iter(core.use_up(list(mine.values()), name)), None)
    return {"id": hit["id"], "title": mine[hit["id"]]["title"]} if hit else None


def contents(device: str) -> str:
    """Für die Meldung, wenn die Steckdose des Gefriergeräts ausfällt: „Darin: 2 kg Hack, Brot und 3 weitere Sachen.“"""
    items = rows()
    place = place_for(device, places(items)) if items else None
    mine = [label(i) for i in items if i["place"] == place]
    if not mine:
        return ""
    rest = len(mine) - 4
    return f" Darin: {', '.join(mine[:4])} und {rest} weitere." if rest > 1 else f" Darin: {', '.join(mine[:-1]) + ' und ' if len(mine) > 1 else ''}{mine[-1]}."


def stocked(name: str, items: list[dict[str, Any]] | None = None) -> str:
    """Hinweis beim Einkaufen: „liegt im Gefrierschrank: 500 g“"""
    hits = [i for i in find(name, items) if core.singular(i["name"]).lower().endswith(core.singular(name).lower()) or core.singular(name).lower().endswith(core.singular(i["name"]).lower())]
    return f"eingefroren: {', '.join(amount_text(i['amount'], i['unit']) or i['name'] for i in hits[:2])}" if hits else ""


def tick(now: datetime | None = None, send: Any = None) -> bool:
    """Einmal je Eintrag erinnern, alles Fällige zusammen und nicht nachts. Nur mit Erika Plus."""
    from app.services.situation_service import now_local
    now = now or now_local()
    if not TELL_HOURS[0] <= now.hour < TELL_HOURS[1] or not service.plus():
        return False
    due = [i for i in rows() if not i["told"] and state_of(i) != "ok"]
    if not due:
        return False
    names = [f"{label(i)} ({age(i['frozen'])})" for i in due[:4]]
    more = f" und {len(due) - 4} weitere" if len(due) > 4 else ""
    hint = next((f" Dazu passt: {r['title']}." for i in due if (r := recipe_for(i["name"]))), "")
    if send is None:
        from app.services.notification_service import NotificationService

        def send(title: str, body: str) -> None:
            NotificationService().create_manual_notification(body, entity_id="freezer", title=title, quiet=True)
    send("❄️ Bald aus dem Gefrierschrank verbrauchen", f"{', '.join(names)}{more}.{hint}")
    with _conn() as conn:
        conn.executemany("UPDATE freezer_items SET told=1 WHERE id=?", [(i["id"],) for i in due])
    return True
