"""Eine Suche über alles, was ein Haushalt bei Erika ablegt: Dokumente, Belege, Notizen, Termine, Erinnerungen, Rezepte, Gefrierschrank,
Auto-Akte, Aufgaben, Einkaufsliste.

Gesucht wird mit festem Code, das Sprachmodell hat damit nichts zu tun. Gefunden wird nur, was die Person auch im jeweiligen Bereich
sehen darf; ohne bekannte Person (Display) nur, was niemandem allein gehört. Jeder Bereich ist abgesichert: Fällt einer aus,
antworten die anderen, und die App sagt, welcher fehlt."""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Callable

_I = re.IGNORECASE
MAX_WORDS, MAX_EACH, AROUND = 8, 20, 70
CALENDAR_DAYS, CALENDAR_KEEP_S = 365, 120
_calendar: dict[str, Any] = {"at": 0.0, "events": None}
_lock = threading.Lock()

# Füllwörter, die niemand sucht („der Beleg für die Waschmaschine“)
_SMALL = {"der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "und", "oder", "für", "fuer", "von", "vom", "zu", "zum", "zur", "mit", "im", "in", "am", "an",
          "mein", "meine", "meinen", "meinem", "meiner", "unser", "unsere", "unseren", "unserem", "unserer", "über", "ueber", "alles", "alle", "nach", "wegen"}
# „Belege Waschmaschine“: Das erste Wort nennt den Bereich, es muss nicht im Eintrag stehen
_AREAS = {"documents": r"dokumente?|unterlagen", "receipts": r"belege?|quittung(?:en)?|kassenbons?|garantien?", "notes": r"notiz(?:en)?", "calendar": r"termine?|kalender", "reminders": r"erinnerung(?:en)?",
          "kitchen": r"rezepte?", "freezer": r"gefrierschrank|gefriertruhe|eingefroren", "shopping": r"einkaufsliste"}
_SAME = (("handy", "mobilfunk"), ("auto", "kfz"), ("internet", "dsl"), ("fernseher", "tv"), ("gebrauchsanweisung", "anleitung"), ("gebrauchsanleitung", "anleitung"), ("bedienungsanleitung", "anleitung"), ("hackfleisch", "hack"))


def _letters(word: str) -> str:
    """„schluessel“, „schlussel“ und „Schlüssel“ finden einander, ebenso „strasse“ und „Straße“."""
    out, i, w = "", 0, word.lower()
    while i < len(w):
        two = w[i:i + 2]
        if two in ("ae", "oe", "ue"):
            out, i = out + f"(?:{two}|{dict(ae='ä', oe='ö', ue='ü')[two]})", i + 2
        elif two == "ss" or w[i] == "ß":
            out, i = out + "(?:ss|ß)", i + (2 if two == "ss" else 1)
        else:
            out += {"a": "[aä]", "o": "[oö]", "u": "[uü]", "ä": "(?:ä|ae)", "ö": "(?:ö|oe)", "ü": "(?:ü|ue)"}.get(w[i], re.escape(w[i]))
            i += 1
    return out


def _pattern(word: str) -> re.Pattern[str]:
    w = word.lower()
    words = {w, *(w.replace(a, b) for a, b in _SAME if w.startswith(a)), *(w.replace(b, a) for a, b in _SAME if w.startswith(b))}
    parts = []
    for x in sorted(words, key=len, reverse=True):
        stem = re.sub(r"(?:en|er|es|n|e|s)$", "", x) if len(x) >= 7 else x          # „Versicherungen“ findet „Versicherung“
        if len(x) >= 5:
            parts.append(_letters(stem))
            continue
        # Kurze Wörter am Wortanfang, sonst steckt „Reis“ in „Preis“; „auto“ nicht in „automatisch“
        parts.append(r"(?<![^\W_])" + _letters(stem) + (r"(?!mat|r[iu])" if x == "auto" else ""))
        if len(x) == 4:                             # oder als Ende eines längeren Wortes: „Zahnarzt“, „Milchreis“
            parts.append(r"(?<=[^\W\d_]{3})" + ("(?<!p)(?<!k)" if x == "reis" else "") + _letters(stem) + r"(?![^\W_])")
    return re.compile("|".join(parts), _I)


def words(text: str) -> tuple[list[re.Pattern[str]], set[str]]:
    """→ Muster je Suchwort, gewünschte Bereiche (leer = alle)"""
    said = [w for w in re.findall(r"[^\W_]+(?:-[^\W_]+)*", text or "") if len(w) > 1 or w.isdigit()]
    real = [w for w in said if w.lower() not in _SMALL]
    wanted = {a for a, p in _AREAS.items() for w in real if re.fullmatch(p, w, _I)}
    rest = [w for w in real if not any(re.fullmatch(p, w, _I) for p in _AREAS.values())]
    if not rest:                                    # nur „Garantie“ oder „Termin“ getippt: dann ist es doch das Suchwort
        rest, wanted = real, set()
    return [_pattern(w) for w in rest[:MAX_WORDS]], wanted


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def _around(text: str, hits: list[re.Pattern[str]]) -> str:
    """Die Stelle, an der die meisten Suchwörter beieinander stehen"""
    best, where = -1, 0
    for p in hits:
        for n, m in enumerate(p.finditer(text)):
            if n == 40:
                break
            near = text[max(0, m.start() - AROUND):m.end() + AROUND]
            if (score := sum(bool(q.search(near)) for q in hits)) > best:
                best, where = score, m.start()
    if best < 0:
        return _flat(text[:2 * AROUND])
    a, b = max(0, where - AROUND), min(len(text), where + AROUND + 30)
    while 0 < a and not text[a - 1].isspace() and where - a < AROUND + 25:
        a -= 1
    while b < len(text) and not text[b].isspace() and b - where < AROUND + 55:
        b += 1
    return ("… " if a else "") + _flat(text[a:b]) + (" …" if b < len(text) else "")


def _hit(pats: list[re.Pattern[str]], title: str, rest: str = "") -> int:
    """0 = passt nicht, sonst Punkte: Alle Wörter müssen vorkommen, im Titel zählt mehr"""
    points = 0
    for p in pats:
        if p.search(title):
            points += 3
        elif p.search(rest):
            points += 1
        else:
            return 0
    return points


def _day(value: Any) -> str:
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        return ""
    return f"{d.day}.{d.month}.{d.year}"


def _entry(points: int, title: Any, text: Any = "", when: str = "", id_: Any = None, say: str = "") -> dict[str, Any]:
    return {"points": points, "title": _flat(title)[:160], "text": _flat(text)[:260], "when": when, "id": str(id_) if id_ is not None else "", "say": say}


# ── Bereiche ────────────────────────────────────────────────────────────────

def _documents(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.modules.plus import documents
    from app.services import premium
    inside = premium.has(documents.FEATURE)         # ohne Plus bleiben Name und Kurztext, wie in der Mappe
    out = []
    for r in documents.rows(person):
        body = ""
        if inside and not _hit(pats, r["title"], r["note"]):
            raw, _, notes = documents._body(r["id"])
            body = "\n".join([*(str(t) for t in (raw if isinstance(raw, list) else [raw]) if t), *(str(n) for n in notes)])
        if n := _hit(pats, r["title"], f"{r['note']}\n{body}"):
            out.append(_entry(n, r["title"], _around(body, pats) if body else r["note"], _day(r["created_at"]), r["id"], f"das Dokument „{r['title']}“"))
    return out


def _receipts(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.modules.plus import receipts
    out = []
    for r in receipts.view()["items"]:
        if n := _hit(pats, r["title"], f"{r['shop']} {r['note']}"):
            left = f"Garantie {r['left']}" if r["left"] else ""
            out.append(_entry(n, r["title"], " · ".join(x for x in (r["shop"], r["amount"] and f"{r['amount']} €" if "€" not in str(r["amount"]) else r["amount"], left, r["note"]) if x),
                              r["bought_text"], r["id"], f"den Beleg für {r['title']}" + (f" vom {r['bought_text']}" if r["bought_text"] else "") + (f", {left}" if left else "")))
    return out


def _notes(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.services.app_info import _person_row
    from app.services.note_service import NoteService
    p = _person_row(person)
    out = []
    for r in NoteService().list_notes(person_id=p["id"]) if p else NoteService().list_global():
        title, text = _flat(r["title"]), str(r["content"] or "")
        if n := _hit(pats, title, text):
            out.append(_entry(n, title, "" if _flat(text) == title else _around(text, pats), _day(r["updated_at"]), r["id"], f"eine Notiz: {_flat(text)[:120].rstrip(' .')}"))
    return out


def _events() -> list[dict[str, Any]]:
    """Ein Jahr zurück und eins voraus, kurz gemerkt: Beim Tippen in der App käme die Frage an Home Assistant sonst mehrmals."""
    from app.modules.calendar import overlap
    from app.services.time_parse_de import now_local
    with _lock:
        if _calendar["events"] is None or time.monotonic() - _calendar["at"] > CALENDAR_KEEP_S:
            today = now_local().date()
            found = overlap.between(today - timedelta(days=CALENDAR_DAYS), today + timedelta(days=CALENDAR_DAYS))
            if found is None:
                raise RuntimeError("Kalender antwortet nicht")
            _calendar.update(at=time.monotonic(), events=found)
        return _calendar["events"]


def _appointments(pats: list, person: str | None) -> list[dict[str, Any]]:
    """Von einer Serie zählt der nächste Termin, sonst der letzte vergangene."""
    from app.modules.calendar import change, overlap
    from app.services.time_parse_de import now_local
    now = now_local()
    groups: dict[str, list[dict[str, Any]]] = {}
    for ev in _events():
        title = change._title(ev)
        if n := _hit(pats, title, f"{ev.get('location') or ''} {ev.get('description') or ''}"):
            groups.setdefault(title.lower(), []).append({"n": n, "title": title, "day": change._day_of(ev), "at": overlap.local(ev), "ev": ev})
    out = []
    for g in groups.values():
        ahead = [e for e in g if (e["at"] >= now if e["at"] else e["day"] >= now.date())]
        e = min(ahead, key=lambda x: x["day"]) if ahead else max(g, key=lambda x: x["day"])
        when = f"{e['day'].day}.{e['day'].month}.{e['day'].year}" + (f", {e['at']:%H:%M} Uhr" if e["at"] else "")
        more = f"{len(g)} Termine, {'der nächste' if ahead else 'der letzte'} steht hier" if len(g) > 1 else ""
        out.append({**_entry(e["n"] + (1 if ahead else 0), e["title"], " · ".join(x for x in (_flat(e["ev"].get("location")), more) if x), when, e["day"].isoformat(),
                             f"{'den Termin' if ahead else 'den vergangenen Termin'} „{e['title']}“ am {when.replace(',', ' um')}"), "past": not ahead})
    return out


def _reminders(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.services.reminder_words import open_rows
    from app.services.time_parse_de import now_local
    out = []
    for r in open_rows(person):
        if not person and (r["person_name"] or "").strip():
            continue
        if n := _hit(pats, str(r["text"] or "")):
            at = datetime.fromisoformat(str(r["fire_at"]).replace("Z", "+00:00")).astimezone(now_local().tzinfo)
            when = f"{at.day}.{at.month}.{at.year}, {at:%H:%M} Uhr"
            out.append(_entry(n, r["text"], "", when, r["id"], f"eine Erinnerung am {when.replace(',', ' um')}: {_flat(r['text'])}"))
    return out


def _recipes(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.modules.kitchen import store
    out = []
    for r in store.recipes():
        names = [str(i["name"]) for i in r.get("ingredients") or []]
        if n := _hit(pats, r["title"], " · ".join(names)):
            inside = [x for x in names if any(p.search(x) for p in pats)]
            out.append(_entry(n, r["title"], f"mit {', '.join(dict.fromkeys(inside))}" if inside else "", f"{r['minutes']} Min." if r.get("minutes") else "", r["id"], f"das Rezept „{r['title']}“"))
    return out


def _freezer(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.modules.kitchen import freezer
    return [_entry(n, freezer.label(i), i["place"], freezer.age(i["frozen"]), i["id"], f"{freezer.label(i)} im Gefrierschrank, {freezer.age(i['frozen'])}")
            for i in freezer.rows() if (n := _hit(pats, i["name"], i["place"] or ""))]


def _cars(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.modules.vehicles import carfile
    from app.services import premium
    from app.services.integration_config_service import IntegrationConfigService
    if not premium.has(carfile.FEATURE):
        return []
    cfg, out = IntegrationConfigService().get_config(), []
    sheets = carfile.view(cfg)["files"]
    for v in carfile.items(cfg):
        lines = [f"{r['label']}: {r['value']}" for r in sheets.get(str(v["id"])) or []]
        if lines and (n := _hit(pats, str(v["label"]), " · ".join(["Auto", *lines]))):
            inside = [x for x in lines if any(p.search(x) for p in pats)] or lines[:3]
            out.append(_entry(n, v["label"], " · ".join(inside), "", v["id"], f"die Auto-Akte {v['label']}: {', '.join(inside[:3])}"))
    return out


def _chores(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.modules.chores.service import ChoreService
    from app.services import premium
    if not premium.has("chores"):
        return []
    return [_entry(n, t["name"], "", "", t["id"], f"die Aufgabe „{t['name']}“") for t in ChoreService().list_tasks() if (n := _hit(pats, t["name"]))]


def _shopping(pats: list, person: str | None) -> list[dict[str, Any]]:
    from app.services.sync_service import list_items
    return [_entry(n, i["text"], "", "", None, f"{_flat(i['text'])} auf der Einkaufsliste") for i in list_items() or [] if not i.get("checked") and (n := _hit(pats, str(i.get("text") or "")))]


SOURCES: tuple[tuple[str, str, str, Callable[[list, str | None], list[dict[str, Any]]]], ...] = (
    ("documents", "Dokumente", "📁", _documents), ("receipts", "Belege", "🧾", _receipts), ("notes", "Notizen", "📝", _notes), ("calendar", "Termine", "📅", _appointments),
    ("reminders", "Erinnerungen", "⏰", _reminders), ("vehicles", "Auto", "🚗", _cars), ("freezer", "Gefrierschrank", "🧊", _freezer), ("shopping", "Einkaufsliste", "🛒", _shopping),
    ("chores", "Aufgaben", "🧹", _chores), ("kitchen", "Rezepte", "🍳", _recipes))


def search(text: str, person: str | None) -> dict[str, Any]:
    """→ {"groups": [{area, label, icon, items, more}], "count", "failed": [Bereiche, die nicht antworteten]}; der Bereich mit dem besten Treffer zuerst"""
    pats, wanted = words(text)
    if not pats:
        return {"groups": [], "count": 0, "failed": []}

    def one(source: tuple) -> tuple[tuple, list[dict[str, Any]] | None]:
        try:
            return source, source[3](pats, person)
        except Exception as exc:  # noqa: BLE001 — ein Bereich darf die anderen nicht mitreißen
            from app.audit.service import AuditService
            AuditService().log_warn(source="find_all", message=f"{source[1]}: {type(exc).__name__}: {str(exc)[:120]}")
            return source, None
    todo = [s for s in SOURCES if not wanted or s[0] in wanted]
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(one, todo))
    groups = []
    for (area, label, icon, _), items in found:
        if items:
            items.sort(key=lambda e: (-e["points"], bool(e.get("past"))))
            groups.append({"area": area, "label": label, "icon": icon, "items": items[:MAX_EACH], "more": max(0, len(items) - MAX_EACH), "best": items[0]["points"]})
    groups.sort(key=lambda g: -g["best"])           # gleich gut: Reihenfolge von SOURCES
    return {"groups": groups, "count": sum(len(g["items"]) + g["more"] for g in groups), "failed": [s[1] for s, items in found if items is None]}


def view(text: str, person: str | None) -> dict[str, Any]:
    """Für die App. Was vorgelesen wird, bleibt hier."""
    got = search(text, person)
    groups = [{**{k: v for k, v in g.items() if k != "best"}, "items": [{k: e[k] for k in ("id", "title", "text", "when")} for e in g["items"]]} for g in got["groups"]]
    hint = "" if person else "Erika weiß noch nicht, wem dieses Handy gehört. Deshalb siehst du nur, was für alle da ist."
    return {**got, "groups": groups, "hint": hint}


# ── Sprache ─────────────────────────────────────────────────────────────────

_ABOUT = r"(?:zu[mr]?|über|von|vom|für|nach|mit|wegen)\s+(?:(?:der|die|das|dem|den|einer|einem|eine[nr]?|meine[rmn]?|unsere[rmn]?|unserm)\s+)?(?P<x>[^?.!]{2,60}?)"
_HOUSE = r"(?:bei\s+dir|hier|bei\s+uns|gespeichert|abgelegt|notiert|aufgeschrieben|gemerkt|abgespeichert)"
_START = r"^\W*(?:(?:hey|hallo|ok(?:ay)?)\s+)?(?:erika\W+)?(?:bitte\s+)?(?:(?:kannst|könntest)\s+du\s+(?:mir\s+|mal\s+|bitte\s+)*)?"
# Unmissverständlich: Hier antwortet Erika auch, wenn sie nichts findet
_SURE = [re.compile(_START + p + r"\W*$", _I) for p in (
    r"(?:durch)?such\w*\s+(?:(?:mir|mal|bitte)\s+)*(?:überall|in\s+allem|in\s+allen\s+(?:bereichen|sachen|unterlagen)|alles)\s+(?:mal\s+)?(?:nach|zu[mr]?|über)\s+(?:(?:der|die|das|dem|den|meine[rmn]?|unsere[rmn]?)\s+)?(?P<x>[^?.!]{2,60}?)(?:\s+(?:raus|heraus|durch|ab))?",
    r"was\s+(?:hast|findest|hast\s+du\s+denn)\s+du\s+(?:denn\s+)?(?:so\s+)?(?:alles|überall)\s+" + _ABOUT + rf"(?:\s+{_HOUSE})?",
    r"was\s+(?:haben|hab|habe)\s+(?:wir|ich)\s+(?:so\s+)?(?:alles|überall)\s+" + _ABOUT + rf"\s+{_HOUSE}",
    r"wo\s+(?:hab|habe|haben)\s+(?:ich|wir)\s+(?:überall\s+)?(?:etwas|was|irgendwas)\s+" + _ABOUT + rf"\s+{_HOUSE}",
    r"wo\s+steht\s+(?:überall\s+)?(?:etwas|was|irgendwas)\s+" + _ABOUT,
    r"(?:zeig|nenn|gib|sag|find)\w*\s+(?:mir\s+)?(?:bitte\s+)?alles\s+" + _ABOUT + rf",?\s+(?:was\s+(?:du|wir|ich)\s+(?:hast|haben|habe|findest|weißt)|{_HOUSE})")]
# Kann auch eine Wissensfrage sein („Was hast du über den Eiffelturm?“): nur, wenn es im Haus etwas gibt
_MAYBE = [re.compile(_START + p + r"\W*$", _I) for p in (
    r"was\s+(?:hast|findest)\s+du\s+(?:denn\s+|so\s+)*" + _ABOUT,
    r"(?:find|such|zeig)\w*\s+(?:mir\s+)?(?:bitte\s+|mal\s+)*alles\s+" + _ABOUT,
    r"(?:hast|findest)\s+du\s+(?:irgend)?(?:etwas|was)\s+" + _ABOUT)]
_NOT = re.compile(r"^(?:mir|mich|dir|dich|uns|euch|ihm|ihr|ihn|sie|heute|morgen|gestern|essen|trinken|abendessen|frühstück|mittag(?:essen)?|lust|zeit|laune)\b", _I)
SPOKEN = 5


def _person_named(what: str) -> bool:
    from app.services.household_people import named
    return what.strip().lower() in {n.lower() for n in named(what)}


def talk(text: str, person: str | None) -> str | None:
    text = " ".join((text or "").split())
    m = next((m for p in _SURE if (m := p.match(text))), None)
    sure = m is not None
    m = m or next((m for p in _MAYBE if (m := p.match(text))), None)
    if not m or _NOT.match(what := m["x"].strip()) or _person_named(what) or not words(what)[0]:
        return None
    got = search(what, person)
    missing = f" {' und '.join(got['failed'])} konnte ich gerade nicht durchsuchen." if got["failed"] else ""
    if not got["count"]:
        return f"Zu „{what}“ habe ich nichts gefunden.{missing}" if sure else None
    # Reihum aus jedem Bereich, damit zwanzig Rezepte nicht den einen Beleg verdecken
    line = [g["items"][i]["say"] for i in range(SPOKEN) for g in got["groups"] if i < len(g["items"])][:SPOKEN]
    rest = got["count"] - len(line)
    head = f"Zu „{what}“ habe ich " + ("einen Treffer" if got["count"] == 1 else f"{got['count']} Treffer")
    return f"{head}: {'; '.join(line)}." + (f" Dazu {'einen weiteren' if rest == 1 else f'{rest} weitere'}, die stehen in der App unter Suchen." if rest else "") + missing
