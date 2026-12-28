"""Gemeinsame Prüffälle für Python (core.py) und die App (Kitchen.kt). Neu schreiben: ``python tests/kitchen_cases.py`` im Ordner backend,
danach die Datei in die App kopieren (app/src/test/resources)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _core():
    p = Path(__file__).resolve().parents[1] / "app/modules/kitchen/core.py"
    spec = importlib.util.spec_from_file_location("kitchen_core", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, p.with_name("startrezepte.md").read_text(encoding="utf-8")


LINES = ["600 g Hähnchenbrust, gewürfelt", "1 ½ kg Mehl (Typ 405)", "2-3 Möhren", "½ Bund Petersilie", "1/2 l Milch", "Salz", "- 200g Reis", "2 EL Öl", "1 Glas", "ca. 3 Eier", "0 g Luft", "1 1/2 Tassen Zucker", "1,5 l Wasser",
         "10 bis 12 Kirschtomaten", "2 Pck. Vanillezucker", "4 große Kartoffeln", "", "7 Zwerge", "3 Zehen Knoblauch, fein gehackt"]
SEARCHES = ["hühnchen schnell", "vegan", "vegetarisch ofen", "bohnen mais", "ei", "nudeln", "reis", "lachs", "pilze", "schokolade", "suppe kinder", "kartoffeln"]


LISTS = [(("start-chili", 4), []), (("start-chili", 4), ["200 g Rinderhack", "Salz", "1 Dose Mais", "Zwiebeln", "0,5 kg Mehl"]), (("start-chili", 8), ["1 kg Rinderhack", "2 Zwiebeln", "1 Dose Kidneybohnen"]),
         (("start-reispfanne", 4), ["Reis", "100 g Reis", "50 g Reis, Basmati"]), (("start-lachs", 4), ["Lachsfilet", "1 Zitrone"])]
EARLY = ["Kichererbsen über Nacht einweichen.", "Den Teig 5 Stunden ruhen lassen.", "Fleisch 30 Minuten marinieren.", "Den Teig am Vortag ansetzen.", "5 Stunden schmoren."]
WISHES = [{"who": "Lina", "likes": {"start-chili": "2027-01-12", "start-pizza": "2027-01-10"}}, {"who": "Jonas", "likes": {"start-pizza": "2027-01-13"}}, {"who": "", "likes": {"start-lachs": "2027-01-13"}}, {"who": "Max"}]
RULED = [f"2027-01-{d}" for d in range(11, 16)]


def build():
    c, text = _core()
    book = [{**r, "id": i} for i, r in c.parse_book(text).items()]
    by = {r["id"]: r for r in book}
    plans = []
    for days, planned, marks, avoid, busy, turn in (
            ([f"2027-01-{d:02}" for d in range(11, 25)], {}, {}, [], [], 0),
            ([f"2027-01-{d:02}" for d in range(11, 18)], {"2027-01-13": "start-pizza"}, {"start-chili": {"rating": -1}, "start-lachs": {"rating": 1, "last": "2027-01-05"}}, [{"who": "Lina", "what": "Pilze"}], ["2027-01-12", "2027-01-14"], 0),
            ([f"2027-02-{d:02}" for d in range(1, 8)], {}, {}, [{"who": "", "what": "vegetarisch"}, {"who": "", "what": "Laktose"}], ["2027-02-03"], 2)):
        prefs = {"avoid": avoid}
        plans.append({"days": days, "planned": planned, "marks": marks, "avoid": avoid, "busy": busy, "turn": turn, "want": c.make_plan(book, days, planned, marks, prefs, busy, turn)})
    return {
        "lines": [{"in": x, "want": c.parse_ingredient(x)} for x in LINES],
        "scaled": [{"id": r["id"], "servings": n, "want": [c.line(i, n, r["servings"]) for i in r["ingredients"]]} for r in book for n in (1, 3, 9)],
        "uses": [{"id": r["id"], "want": [c.used_in(r, k, 5) for k in range(len(r["steps"]))]} for r in book],
        "shopping": [{"parts": p, "want": [[r["text"], r["staple"]] for r in c.shopping([(next(b for b in book if b["id"] == i), n) for i, n in p])]}
                     for p in ([["start-bolognese", 2], ["start-chili", 6]], [["start-pfannkuchen", 3]], [[r["id"], 4] for r in book[:12]])],
        "contains": [{"id": r["id"], "want": [g for g in ("fleisch", "schwein", "fisch", "laktose", "ei", "gluten", "nüsse", "Pilze", "Reis", "Paprika") if c.contains(r, g)]} for r in book],
        "search": [{"q": q, "want": [r["id"] for r in c.search(book, q)]} for q in SEARCHES],
        "minutes": [{"in": s, "want": c.minutes_in(s)} for s in ("20 Minuten köcheln", "10 bis 12 Minuten", "zwei Minuten", "1 Stunde", "2-3 Stunden", "5 min rühren", "200 Grad", "0 Minuten", "1 Stunde und 30 Minuten gehen lassen", "1,5 Stunden", "1 ½ Stunden", "2 Std 15 min", "1 Stunde ruhen, 20 Minuten backen", "2,5 Minuten")],
        "times": [{"in": s, "first": f, "want": c.times_in(s, f)} for s, f in (("5 Minuten anbraten, dann 3 Minuten mitbraten", 5), ("10 bis 12 Minuten backen", 10), ("1 Stunde ruhen, 20 Minuten backen", 20),
                                                                              ("Umrühren", None), ("Umrühren", 7), ("5 Minuten braten, wenden, 5 Minuten braten", 5), ("1 Stunde und 30 Minuten gehen lassen, 20 Minuten backen", 30))],
        "plans": plans,
        "against": [{"rows": p, "listed": have, "want": [[r["text"], r["there"], r["ask"], r["hint"]] for r in c.against(c.shopping([(by[p[0]], p[1])]), have)]} for p, have in LISTS],
        "prepare": [{"id": r["id"], "want": c.prepare_text(r)} for r in book] + [{"steps": s, "want": c.prepare_text({"ingredients": [], "steps": [{"text": s}]})} for s in EARLY],
        "use_up": [{"q": q, "want": c.use_up(book, q)} for q in ("Paprika und Hähnchen müssen weg", "zucchini, tomaten, reis", "schnell Hähnchen Paprika", "vegetarisch mit Paprika", "der Müll muss weg", "Eier")],
        "rules": [{"doc": d, "week": w, "day": day, "want": c.day_rule(d, w, day)} for d, w, day in (
            (None, None, "2027-01-13"), (None, {"2": {"max": 20, "servings": 3}}, "2027-01-13"), ({"rule": {"max": 0}}, {"2": {"max": 20, "servings": 3}}, "2027-01-13"),
            ({"title": "x", "rule": {"servings": 6}}, {"2": {"title": "Reste"}, "3": {"max": 9}}, "2027-01-13"))],
        "wishes": [{"docs": WISHES, "marks": m, "today": t, "want": c.wishes(WISHES, m, t)} for m, t in (({}, "2027-01-14"), ({"start-chili": {"last": "2027-01-12"}, "start-pizza": {"last": "2027-01-01"}}, "2027-01-14"), ({}, "2027-01-26"))],
        "ruled": [{"days": RULED, "rules": rules, "wished": wished, "want": c.make_plan(book, RULED, {}, {}, {"avoid": []}, [], 0, rules, wished)} for rules, wished in (
            ({"2027-01-11": {"max": 20}, "2027-01-12": {"title": "Reste"}}, {"start-lachs": ["Lina", "Jonas"]}), ({"2027-01-13": {"max": 1}}, {}))],
    }


if __name__ == "__main__":
    Path(__file__).with_name("kitchen_cases.json").write_text(json.dumps(build(), ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
