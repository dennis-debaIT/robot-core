"""Rezepte, Kochstand und Wochenplan: alles, was Display, Sprache und Admin gemeinsam nutzen. Speicher und Abgleich: ``store.py``."""
from __future__ import annotations

import hashlib
import secrets
import threading
from datetime import date, timedelta
from typing import Any

from . import core, store

PLAN = "meal_plan"                      # Erika Plus: Wochenplan, Foto und Ideen. Rezepte und Kochen sind frei.
COOK_ID, PREFS_ID = "now", "household"
COOK_HOURS = 6
NO_COOKING = ("Auswärts essen", "Reste")      # Tage ohne Kochen, zum Antippen
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


class KitchenError(ValueError):
    pass


def today() -> date:
    from app.services.situation_service import now_local
    return now_local().date()


def plus() -> bool:
    from app.services import premium
    return premium.has(PLAN)


def need_plus() -> None:
    from app.services import premium
    if not premium.has(PLAN):
        raise KitchenError(premium.refusal(PLAN))


# ── Vorlieben und Bewertung ─────────────────────────────────────────────────

def prefs() -> dict[str, Any]:
    p = store.get("prefs", PREFS_ID) or {}
    n = p.get("servings")
    avoid = [{"who": core._s(a.get("who"), 40), "what": core._s(a.get("what"), 40)} for a in p.get("avoid") or [] if isinstance(a, dict) and core._s(a.get("what"), 40)]
    week = {d: r for d in map(str, range(7)) if any((r := core.day_rule(None, {"0": (p.get("week") or {}).get(d)}, "2027-01-04")).values())} if isinstance(p.get("week"), dict) else {}
    return {"servings": n if isinstance(n, int) and 1 <= n <= core.MAX_SERVINGS else None, "avoid": avoid[:40], "week": week}


def set_prefs(servings: Any = None, avoid: Any = None, week: dict[str, Any] | None = None) -> None:
    p = prefs()
    if servings is not None:
        if not isinstance(servings, (int, float)) or not 1 <= servings <= core.MAX_SERVINGS:
            raise KitchenError("Bitte 1 bis 50 Personen angeben.")
        p["servings"] = int(servings)
    if avoid is not None:
        rows = []
        for a in avoid if isinstance(avoid, list) else []:
            row = {"who": core._s((a or {}).get("who"), 40), "what": core._s((a or {}).get("what"), 40)} if isinstance(a, dict) else None
            if row and row["what"] and row not in rows:
                rows.append(row)
        p["avoid"] = rows[:40]
    if week is not None:
        p["week"] = week
    store.save("prefs", PREFS_ID, {k: v for k, v in p.items() if v is not None})


def rate(rid: str, rating: Any) -> None:
    if rating not in (-1, 0, 1):
        raise KitchenError("Bewertung unbekannt")
    mark(rid, rating=rating)


def mark(rid: str, **change: Any) -> None:
    """Was dieser Haushalt zu einem Rezept festhält: Bewertung, Notiz, eigenes Bild. Das Rezept selbst bleibt, wie es ist."""
    store.save("mark", rid, {**(store.get("mark", rid) or {}), **change})


def note(rid: str, text: Any) -> None:
    recipe(rid)
    mark(rid, note=core._s(text, 300))


def wish_id(who: str) -> str:
    """Jede Person hat ein eigenes Dokument, so kommen sich zwei Handys nie in die Quere (die App bildet die Kennung genauso)."""
    return "w-" + hashlib.sha256(core._s(who, 40).lower().encode()).hexdigest()[:16]


def wish(who: str, rid: str, on: bool = True) -> None:
    recipe(rid)
    if not core._s(who, 40):
        raise KitchenError("Dafür muss ich wissen, wer du bist.")
    old = (store.get("wish", wish_id(who)) or {}).get("likes")
    since = (today() - timedelta(days=14)).isoformat()
    likes = {k: v for k, v in (old if isinstance(old, dict) else {}).items() if k != rid and str(v) >= since}
    store.save("wish", wish_id(who), {"who": core._s(who, 40), "likes": {**likes, **({rid: today().isoformat()} if on else {})}})


def wishes(marks: dict[str, Any] | None = None) -> dict[str, list[str]]:
    return core.wishes(store.docs("wish").values(), store.docs("mark") if marks is None else marks, today().isoformat())


def photo(r: dict[str, Any], m: dict[str, Any] | None) -> str:
    """Das Bild des Haushalts, sonst das mitgelieferte."""
    return next((str(p) for p in ((m or {}).get("photo"), r.get("photo")) if core.PHOTO.match(str(p or ""))), "")


# ── Rezepte ─────────────────────────────────────────────────────────────────

def recipe(rid: str) -> dict[str, Any]:
    r = next((r for r in store.recipes() if r["id"] == rid), None)
    if not r:
        raise KitchenError("Dieses Rezept gibt es nicht mehr.")
    return r


def servings_for(r: dict[str, Any], wanted: Any = None) -> int:
    n = int(wanted) if isinstance(wanted, (int, float)) and not isinstance(wanted, bool) else 0
    return n if 1 <= n <= core.MAX_SERVINGS else prefs()["servings"] or r["servings"]


def overview() -> dict[str, Any]:
    marks, p = store.docs("mark"), prefs()
    wished = wishes(marks)
    return {"plus": plus(), "tags": list(core.TAGS), "prefs": p, "recipes": [
        {"id": r["id"], "title": r["title"], "minutes": r["minutes"], "tags": r["tags"], "own": r["own"], "rating": (marks.get(r["id"]) or {}).get("rating") or 0,
         "last": (marks.get(r["id"]) or {}).get("last") or "", "photo": photo(r, marks.get(r["id"])), "wished": wished.get(r["id"], []), "warn": core.avoided(r, p)} for r in store.recipes()],
        "drafts": [{"id": i, **{k: d.get(k) for k in ("state", "wish", "text")}, "title": (d.get("recipe") or {}).get("title") or ""} for i, d in store.docs("draft").items()] if plus() else []}


def detail(rid: str, servings: Any = None) -> dict[str, Any]:
    return shown(recipe(rid), servings)


def shown(r: dict[str, Any], servings: Any = None) -> dict[str, Any]:
    n, m = servings_for(r, servings), store.get("mark", r.get("id") or "-") or {}
    return {"id": r.get("id") or "", "title": r["title"], "photo": photo(r, m), "note": core._s(m.get("note"), 300), "about": r["about"], "minutes": r["minutes"], "tags": r["tags"], "own": r.get("own", True), "servings": n,
            "base": r["servings"], "ingredients": [core.line(i, n, r["servings"]) for i in r["ingredients"]],
            "steps": [{"text": s["text"], "minutes": s["minutes"], "times": core.times_in(s["text"], s["minutes"]), "uses": core.used_in(r, k, n)} for k, s in enumerate(r["steps"])],
            "rating": m.get("rating") or 0, "warn": core.avoided(r, prefs()),
            "edit": {"ingredients": "\n".join(core.line(i, r["servings"], r["servings"]) for i in r["ingredients"]), "steps": "\n".join(s["text"] for s in r["steps"]), "servings": r["servings"]}}


def save_recipe(raw: dict[str, Any], person: str | None = None) -> str:
    """Neu oder geändert. Wer ein gemeinsames Rezept ändert, bekommt eine eigene Fassung, die Vorlage verschwindet nur hier."""
    rows = lambda v: [x for x in v.splitlines() if x.strip()] if isinstance(v, str) else v  # noqa: E731
    try:
        data = core.clean_recipe({**raw, "ingredients": rows(raw.get("ingredients")), "steps": rows(raw.get("steps")), "replaces": None})
    except ValueError as exc:
        raise KitchenError(str(exc)) from exc
    rid = str(raw.get("id") or "")
    old = next((r for r in store.recipes() if r["id"] == rid), None) if rid else None
    if old and old.get("photo") and not data.get("photo"):
        data["photo"] = old["photo"]
    if old and old["own"]:
        if old.get("replaces"):
            data["replaces"] = old["replaces"]
        data["by"] = old.get("by") or data.get("by") or ""
    else:
        if old:
            data["replaces"] = rid
        rid = "r-" + secrets.token_hex(8)
        if person:
            data["by"] = person
        if old and (m := store.get("mark", old["id"])):         # Bewertung, Notiz und Bild ziehen mit um
            store.save("mark", rid, m)
    store.save("recipe", rid, {k: v for k, v in data.items() if v != "" or k in ("about",)})
    return rid


def delete_recipe(rid: str) -> None:
    if not recipe(rid)["own"]:
        raise KitchenError("Dieses Rezept kommt von Erika. Blende es mit „mögen wir nicht“ aus dem Plan aus.")
    store.remove("recipe", rid)


# ── Einkaufen ───────────────────────────────────────────────────────────────

def shopping(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """parts: [{"id": Rezept, "servings": n}] → Zeilen mit ``there`` (steht schon auf der Liste), ``hint``, ``ask`` und ``staple`` (hat man meist)."""
    from app.services.sync_service import list_items
    have = [str(i.get("text") or "") for i in list_items() or [] if not i.get("checked")]
    rows = core.shopping([(r, servings_for(r, p.get("servings"))) for p in parts[:21] if (r := recipe(str(p.get("id") or "")))])
    out = core.against(rows, have)
    from . import freezer
    frozen = freezer.rows()
    for r in out:
        if frozen and not r["there"] and not r["staple"] and not r["hint"] and (hint := freezer.stocked(r["name"], frozen)):
            r.update(ask=True, hint=hint)
    return [{k: r[k] for k in ("text", "staple", "there", "hint", "ask")} for r in out]


def buy(texts: Any) -> int:
    from app.services.sync_service import create_item, list_items
    have = {str(i.get("text") or "").strip().casefold() for i in list_items() or [] if not i.get("checked")}
    n = 0
    for t in texts[:200] if isinstance(texts, list) else []:
        t = core._s(t, 160)
        if t and t.casefold() not in have:          # zweimal getippt schreibt nichts doppelt auf
            create_item(t)
            have.add(t.casefold())
            n += 1
    return n


# ── Kochen ──────────────────────────────────────────────────────────────────

def cooking_recipe(c: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Die Fassung, mit der das Kochen begann. Wer das Rezept nebenbei ändert oder löscht, stört niemanden am Herd."""
    c = c or store.get("cook", COOK_ID) or {}
    live = next((r for r in store.recipes() if r["id"] == c.get("recipe")), None)
    kept = c.get("fixed")
    if isinstance(kept, dict) and kept.get("id") == c.get("recipe"):
        try:
            return {**core.clean_recipe(kept), "id": kept["id"], "own": live.get("own", True) if live else True}
        except ValueError:
            pass
    return live                                 # von einer älteren App oder Erika begonnen


def cooking() -> dict[str, Any] | None:
    c = store.get("cook", COOK_ID)
    if not c or c.get("state") != "on" or store.now_ms() - int(c.get("touched") or 0) > COOK_HOURS * 3600_000:
        return None
    r = cooking_recipe(c)
    if not r or not r["steps"]:
        return None
    n = servings_for(r, c.get("servings"))
    step = min(max(0, int(c.get("step") or 0)), len(r["steps"]) - 1)
    return {**shown(r, n), "step": step, "run": c.get("run") or "", "touched": c.get("touched"), "timers": [t for t in c.get("timers") or [] if isinstance(t, dict) and int(t.get("end") or 0) > store.now_ms() - 600_000]}


def _cook(**change: Any) -> None:
    store.save("cook", COOK_ID, core.cook_change(store.get("cook", COOK_ID) or {}, {"touched": store.now_ms(), **change}))


def start(rid: str, servings: Any = None) -> dict[str, Any]:
    r = recipe(rid)
    if not r["steps"]:
        raise KitchenError("In diesem Rezept stehen noch keine Schritte.")
    _cook(recipe=rid, title=r["title"], servings=servings_for(r, servings), step=0, state="on", timers=[], run=secrets.token_hex(6), dropped=[], fixed={**core.clean_recipe(r), "id": rid})
    ring()
    return cooking() or {}


def step(to: Any) -> dict[str, Any]:
    if not (c := cooking()):
        raise KitchenError("Gerade wird nichts gekocht.")
    _cook(step=min(max(0, int(to)), len(c["steps"]) - 1))
    return cooking() or {}


def finish(done: bool) -> None:
    c = cooking()
    if not c:
        return
    _cook(state="done" if done else "off", timers=[], fixed=None)
    if done:
        m = store.get("mark", c["id"]) or {}
        store.save("mark", c["id"], {**m, "last": today().isoformat(), "times": int(m.get("times") or 0) + 1})
    ring()


def open_times(c: dict[str, Any]) -> list[int]:
    """Zeiten des Schritts, für die gerade kein Timer läuft. Nach dem Klingeln ist die Zeit wieder frei: „5 Minuten je Seite“."""
    times = c["steps"][c["step"]]["times"]
    runs = [t.get("minutes") or times[0] for t in c["timers"] if times and t.get("step") == c["step"] and int(t.get("end") or 0) > store.now_ms()]
    return [m for m in times if m not in runs]


def timer(minutes: Any = None) -> int:
    c = cooking()
    if not c:
        raise KitchenError("Gerade wird nichts gekocht.")
    times = c["steps"][c["step"]]["times"]
    mins = int(minutes) if isinstance(minutes, (int, float)) and 0 < minutes <= 1440 else next(iter(open_times(c)), times[0] if times else None)
    if not mins:
        raise KitchenError("In diesem Schritt steht keine Zeit.")
    rows = [t for t in c["timers"] if t.get("step") != c["step"] or t.get("minutes", times[0] if times else mins) != mins]
    label = f"{c['title'][:36]}, Schritt {c['step'] + 1}" + (f", {mins} Min." if len(times) > 1 else "")
    _cook(timers=[*rows, {"id": secrets.token_hex(4), "step": c["step"], "minutes": mins, "label": label, "end": store.now_ms() + mins * 60_000}])
    ring()
    return mins


def drop_timer(tid: str) -> None:
    if c := cooking():
        _cook(timers=[t for t in c["timers"] if t.get("id") != tid])
        ring()


_ringing = threading.Lock()             # Display und Abgleich gleichzeitig stellten denselben Timer sonst doppelt


def ring() -> None:
    """Timer aus dem Kochstand auf dieser Erika klingeln lassen, auch wenn sie am Handy gestellt wurden."""
    with _ringing:
        _ring()


def _ring() -> None:
    from app.api.routers.timer import cancel_timer_by_id, set_timer
    from app.database.db import read_state, write_state
    with store._conn() as conn:
        known = read_state(conn, "kitchen_timers", {}) or {}
    want = {t["id"]: t for t in (cooking() or {}).get("timers", []) if t.get("id")}
    keep = {}
    for tid, local in known.items():
        if tid in want:
            keep[tid] = local
        elif local:
            cancel_timer_by_id(local)
    for tid, t in want.items():
        left = (int(t["end"]) - store.now_ms()) // 1000
        if tid not in keep:
            res = set_timer({"duration_seconds": left, "label": t.get("label") or "Kochen"}) if left > 0 else {}
            keep[tid] = res.get("id") or 0
    if keep != known:
        with store._conn() as conn:
            write_state(conn, "kitchen_timers", keep)


# ── Wochenplan ──────────────────────────────────────────────────────────────

def day_name(d: date) -> str:
    n = (d - today()).days
    return {0: "heute", 1: "morgen"}.get(n, DAYS[d.weekday()])


def planned() -> dict[str, dict[str, Any]]:
    """Tage, an denen feststeht, was es gibt. Nur Vorgaben ohne Gericht zählen nicht."""
    return {d: p for d, p in store.docs("plan").items() if p.get("recipe") or p.get("title")}


def rule(day: str) -> dict[str, Any]:
    return core.day_rule(store.get("plan", day), prefs()["week"], day)


def set_rule(day: str, max_minutes: Any = 0, servings: Any = 0, title: str = "", every: bool = False) -> None:
    """Vorgaben für einen Tag oder, mit ``every``, für jeden solchen Wochentag."""
    new = core.day_rule({"rule": {"max": max_minutes, "servings": servings, "title": title}}, None, day)
    doc = {k: v for k, v in (store.get("plan", day) or {}).items() if k != "rule"}
    if not new["title"] and not doc.get("recipe") and doc.get("title") in NO_COOKING:
        doc.pop("title")
    usual = prefs()["week"]
    own = {k: v for k, v in new.items() if k != "title" or not v}
    if every:
        week = {k: v for k, v in usual.items() if k != str(date.fromisoformat(day).weekday())}
        set_prefs(week={**week, **({str(date.fromisoformat(day).weekday()): new} if any(new.values()) else {})})
    elif core.day_rule({"rule": own}, usual, day) != core.day_rule(None, usual, day):
        doc["rule"] = own
    if new["title"]:
        doc = {**{k: v for k, v in doc.items() if k == "rule"}, "title": new["title"]}
    if doc:
        store.save("plan", day, doc)
    else:
        store.remove("plan", day)


def busy(first: date, days: int) -> dict[str, str]:
    """Tage mit Terminen zwischen 16 und 21 Uhr: Dann soll es schnell gehen. Ohne Kalender leer."""
    from app.services.household_plans import calendar_events
    try:
        events, _ok = calendar_events(first, first + timedelta(days=days - 1), today())
    except Exception:  # noqa: BLE001 — der Plan geht auch ohne Kalender
        return {}
    return {b.isoformat(): title for b, _e, clock, title in reversed(events) if clock and "16:00" <= clock <= "21:00"}


def week(days: int = 7, first: date | None = None) -> dict[str, Any]:
    first = first or today()
    plan, late, by_id = store.docs("plan"), busy(first, days), {r["id"]: r for r in store.recipes()}
    marks, usual = store.docs("mark"), prefs()["week"]
    wished = wishes(marks)
    out = []
    for i in range(days):
        d = first + timedelta(days=i)
        p = plan.get(d.isoformat())
        r = by_id.get((p or {}).get("recipe") or "")
        limits = core.day_rule(p, usual, d.isoformat())
        out.append({"day": d.isoformat(), "name": day_name(d), "date": f"{d.day}.{d.month}.", "recipe": r["id"] if r else "", "title": r["title"] if r else (p or {}).get("title") or "",
                    "minutes": r["minutes"] if r else 0, "servings": servings_for(r, (p or {}).get("servings") or limits["servings"]) if r else 0, "rule": limits, "every": str(d.weekday()) in usual,
                    "photo": photo(r, marks.get(r["id"])) if r else "", "wished": wished.get(r["id"], []) if r else [], "busy": late.get(d.isoformat(), "")})
    return {"days": out}


def set_day(day: str, rid: str = "", title: str = "", servings: Any = None) -> None:
    try:
        d = date.fromisoformat(day)
    except (TypeError, ValueError):
        raise KitchenError("Dieser Tag geht nicht.") from None
    if not -7 <= (d - today()).days <= 60:
        raise KitchenError("Planen kann ich bis zu zwei Monate voraus.")
    kept = {"rule": r} if isinstance(r := (store.get("plan", day) or {}).get("rule"), dict) else {}
    if rid:
        r = recipe(rid)
        store.save("plan", day, {"recipe": rid, "title": r["title"], **({"servings": servings_for(r, servings)} if servings else {}), **kept})
    elif core._s(title, 80):
        store.save("plan", day, {"title": core._s(title, 80), **kept})
    elif kept:
        store.save("plan", day, kept)
    else:
        store.remove("plan", day)


def _basis() -> tuple[list[dict[str, Any]], dict[str, str], dict[str, Any], dict[str, Any]]:
    return store.recipes(), {d: p.get("recipe") or "frei" for d, p in planned().items()}, store.docs("mark"), prefs()


def fill(days: int = 7) -> int:
    """Plant nur freie Tage; was ihr eingetragen habt, bleibt."""
    rows, plan, marks, p = _basis()
    want = [(today() + timedelta(days=i)).isoformat() for i in range(days)]
    rules = {d: core.day_rule(store.get("plan", d), p["week"], d) for d in want}
    found = core.make_plan(rows, want, plan, marks, p, busy(today(), days), rules=rules, wished=wishes(marks))
    for day, rid in found.items():
        set_day(day, rid)
    fixed = [d for d in want if d not in plan and rules[d]["title"]]
    for day in fixed:
        set_day(day, title=rules[day]["title"])
    return len(found) + len(fixed)


def swap(day: str) -> dict[str, Any]:
    """Etwas anderes für diesen Tag, bei jedem Mal etwas Neues."""
    rows, plan, marks, p = _basis()
    now = store.get("plan", day) or {}
    seen = [x for x in now.get("seen") or [] if isinstance(x, str)] + ([now["recipe"]] if now.get("recipe") else [])
    late = day in busy(date.fromisoformat(day), 1)
    limit = core.day_rule(now, p["week"], day)["max"]
    r = next(filter(None, (core.choose(rows, day, plan, marks, p, late, len(seen), skip, limit, wishes(marks)) for skip in (seen, seen[-1:]))), None)
    if not r:
        raise KitchenError(f"In höchstens {limit} Minuten finde ich nichts anderes." if limit else "Dafür finde ich gerade nichts anderes.")
    set_day(day, r["id"], servings=now.get("servings"))
    store.save("plan", day, {**(store.get("plan", day) or {}), "seen": seen[-20:]})
    return r


def suggest(words: list[str] | None = None, without: list[str] | None = None, minutes: int | None = None, skip: list[str] | None = None, count: int = 3) -> list[dict[str, Any]]:
    """Bis zu drei Vorschläge für heute, passend zu Vorlieben und dem, was zuletzt gekocht wurde."""
    rows, plan, marks, p = _basis()
    fit = [r for r in rows if core.matches(r, words or [], without, minutes)]
    out: list[dict[str, Any]] = []
    day = today().isoformat()
    while fit and len(out) < count:
        r = core.choose(fit, day, {**{d: i for d, i in plan.items() if d != day}, **({(today() + timedelta(days=1)).isoformat(): out[-1]["id"]} if out else {})}, marks, p, False,
                        len(out), [*(skip or []), *(x["id"] for x in out)], wished=wishes(marks))
        if not r:
            break
        out.append(r)
    if not out and words:                       # ausdrücklich gefragt: dann auch Süßes oder etwas, das jemand nicht mag
        out = [r for r in sorted(fit, key=lambda r: -core.matches(r, words, without, minutes)) if r["id"] not in (skip or [])][:count]
    return out


def next_meal() -> dict[str, Any] | None:
    """Heute, ab 21 Uhr morgen."""
    from app.services.situation_service import now_local
    d = today() + timedelta(days=1 if now_local().hour >= 21 else 0)
    p = planned().get(d.isoformat()) if plus() else None
    if not p:
        return None
    r = next((x for x in store.recipes() if x["id"] == p.get("recipe")), None)
    return {"day": d.isoformat(), "name": day_name(d), "recipe": r["id"] if r else "", "title": r["title"] if r else p.get("title") or "", "photo": photo(r, store.get("mark", r["id"])) if r else "",
            "servings": servings_for(r, p.get("servings") or rule(d.isoformat())["servings"]) if r else 0}


def prepare_for(d: date) -> tuple[str, str]:
    """(Gericht, was dafür schon am Abend vorher zu tun ist) oder leer."""
    p = planned().get(d.isoformat()) if plus() else None
    r = next((x for x in store.recipes() if p and x["id"] == p.get("recipe")), None)
    return (r["title"], core.prepare_text(r)) if r else ("", "")


def state() -> dict[str, Any]:
    return {"cook": cooking(), "meal": next_meal(), "plus": plus(), "now": store.now_ms(), "version": store.version}


def action(name: str, a: dict[str, Any], person: str | None = None) -> dict[str, Any]:
    """Alle Knöpfe von Display und Admin."""
    rid = str(a.get("id") or "")
    if name in ("plan_fill", "plan_swap", "plan_set", "plan_rule", "idea", "draft_keep", "draft_drop"):
        need_plus()
    if name == "start":
        return {"cook": start(rid, a.get("servings"))}
    if name == "step":
        return {"cook": step(a.get("to") if isinstance(a.get("to"), (int, float)) else 0)}
    if name == "finish":
        finish(bool(a.get("done")))
    elif name == "timer":
        timer(a.get("minutes"))
        return {"cook": cooking()}
    elif name == "timer_drop":
        drop_timer(str(a.get("timer") or ""))
        return {"cook": cooking()}
    elif name == "rate":
        recipe(rid)
        rate(rid, a.get("rating"))
    elif name == "note":
        note(rid, a.get("text"))
    elif name == "save":
        return {"id": save_recipe(a, person)}
    elif name == "delete":
        delete_recipe(rid)
    elif name == "freezer_save":
        from . import freezer
        freezer.save(a, person)
        return freezer.view()
    elif name == "freezer_take":
        from . import freezer
        freezer.take(a.get("id"), 1.0 if a.get("one") is True else None)
        return freezer.view()
    elif name == "buy":
        return {"count": buy(a.get("texts"))}
    elif name == "prefs":
        set_prefs(a.get("servings"), a.get("avoid"))
    elif name == "plan_fill":
        return {"count": fill(), **week()}
    elif name == "plan_swap":
        swap(_checked_day(a.get("day")))
        return week()
    elif name == "plan_set":
        set_day(_checked_day(a.get("day")), rid, str(a.get("title") or ""), a.get("servings"))
        return week()
    elif name == "plan_rule":
        set_rule(_checked_day(a.get("day")), a.get("max"), a.get("servings"), str(a.get("title") or ""), a.get("every") is True)
        return week()
    elif name == "idea":
        from . import ideas
        return {"id": ideas.ask(str(a.get("wish") or ""))}
    elif name == "draft_keep":
        from . import ideas
        return {"id": ideas.keep(rid)}
    elif name == "draft_drop":
        store.remove("draft", rid)
    else:
        raise KitchenError("Das kenne ich nicht.")
    return {"ok": True}


def _checked_day(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise KitchenError("Dieser Tag geht nicht.") from None


def clean_up() -> None:
    """Pläne älter als zwei Monate und liegen gebliebene Vorschläge entfernen."""
    old = (today() - timedelta(days=60)).isoformat()
    for d in store.docs("plan"):
        if d < old:
            store.remove("plan", d)
    from . import pictures
    pictures.sweep()
    for i, d in store.docs("draft").items():
        if store.now_ms() - int(d.get("asked") or 0) > 14 * 86400_000:
            store.remove("draft", i)
