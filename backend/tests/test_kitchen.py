"""Küche: Mengen, Suche, Plan, Kochen, Sprache, Abgleich ohne Netz und Trennung von frei und Plus."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.kitchen import core, ideas, service as K, store, talk

R = {"title": "Omas Eintopf", "servings": 4, "minutes": 50, "ingredients": ["500 g Kartoffeln", "2 Zwiebeln", "Salz"], "steps": ["Zwiebeln würfeln.", "Kartoffeln 20 Minuten kochen.", "Salzen."]}


@pytest.fixture()
def house(temp_db, monkeypatch):
    from app.services import household_plans, premium, situation_service
    box = {"plus": True, "events": [], "ms": 1_800_000_000_000}
    monkeypatch.setattr(situation_service, "now_local", lambda: datetime(2027, 1, 14, 17, 0, tzinfo=timezone(timedelta(hours=1))))      # Donnerstag
    monkeypatch.setattr(premium, "has", lambda f: box["plus"])
    monkeypatch.setattr(household_plans, "calendar_events", lambda a, b, t: (box["events"], True))

    def tick():
        box["ms"] += 1
        return box["ms"]
    monkeypatch.setattr(store, "now_ms", tick)
    talk._ctx.clear()
    return box


def shop():
    from app.services.sync_service import list_items
    return [i["text"] for i in list_items()]


# ── Rechnen ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line, want", [
    ("600 g Hähnchenbrust, gewürfelt", ("Hähnchenbrust", 600, "g", "gewürfelt")), ("1 ½ kg Mehl (Typ 405)", ("Mehl", 1.5, "kg", "Typ 405")), ("2-3 Möhren", ("Möhren", 3, "", "")),
    ("½ Bund Petersilie", ("Petersilie", 0.5, "Bund", "")), ("1/2 l Milch", ("Milch", 0.5, "l", "")), ("Salz", ("Salz", None, "", "")), ("- 200g Reis", ("Reis", 200, "g", "")),
    ("1 Glas", ("Glas", 1, "", "")), ("2 EL Öl", ("Öl", 2, "EL", ""))])
def test_ingredient_lines(line, want):
    got = core.parse_ingredient(line)
    assert (got["name"], got["amount"], got["unit"], got["note"]) == want


def test_portions_read_like_a_person_wrote_them():
    say = lambda t, n, base=4: core.line(core.parse_ingredient(t), n, base)  # noqa: E731
    assert say("300 g Reis", 2) == "150 g Reis" and say("600 g Hack", 8) == "1,2 kg Hack" and say("1 Zwiebel", 8) == "2 Zwiebeln" and say("2 Eier", 2) == "1 Ei"
    assert say("1 Dose Mais", 2) == "½ Dose Mais" and say("2 Zehen Knoblauch", 2) == "1 Zehe Knoblauch" and say("Salz", 9) == "Salz" and say("1 EL Öl", 1) == "¼ EL Öl"


def test_shopping_adds_up_and_buys_whole_cans():
    book = store.bundled()
    rows = {r["text"]: r["staple"] for r in core.shopping([(book["start-bolognese"], 2), (book["start-chili"], 6)])}
    assert "1 kg Rinderhack" in rows and "2 Dosen Mais" in rows and rows["Salz"] is True and rows["1 kg Rinderhack"] is False


def test_bundled_recipes_hold_together():
    book = store.bundled()
    assert len(book) >= 30
    for rid, r in book.items():
        assert store.CATALOG_ID.match(rid) and r["minutes"] and r["about"] and len(r["steps"]) >= 3, rid
        assert ("vegetarisch" in r["tags"]) == core.is_diet(r, "vegetarisch") and ("vegan" in r["tags"]) == core.is_diet(r, "vegan"), rid
        assert ("schnell" in r["tags"]) == (r["minutes"] <= 30), rid


@pytest.mark.parametrize("name, what, yes", [("Eier", "ei", True), ("Reis", "ei", False), ("Kokosmilch", "Laktose", False), ("Gemüsebrühe", "fleisch", False), ("gehackte Tomaten", "fleisch", False),
                                             ("Champignons", "Pilze", True), ("Limette", "schwein", False), ("Walnüsse", "Nüsse", True), ("Hähnchenbrust", "Hühnchen", True), ("Muskatnuss", "nüsse", False)])
def test_intolerances(name, what, yes):
    assert core.contains({"ingredients": [{"name": name}]}, what) is yes


@pytest.mark.parametrize("bad", [None, {}, {"title": "x"}, {"title": "", "steps": ["a"]}, {"title": "x", "steps": 5, "ingredients": "y"}])
def test_bad_recipe(bad):
    with pytest.raises(ValueError):
        core.clean_recipe(bad)


def test_same_results_as_the_app():
    """Die App rechnet selbst (Kitchen.kt). Diese Fälle prüft dort ein eigener Test gegen dieselbe Datei."""
    import pathlib
    from tests import kitchen_cases
    assert json.loads(pathlib.Path(__file__).with_name("kitchen_cases.json").read_text(encoding="utf-8")) == json.loads(json.dumps(kitchen_cases.build()))


# ── Plan ────────────────────────────────────────────────────────────────────

def test_week_is_varied_and_quick_on_busy_days(house):
    house["events"] = [(date(2027, 1, 15), date(2027, 1, 15), "18:00", "Training")]
    K.set_prefs(avoid=[{"who": "Lina", "what": "Pilze"}])
    K.rate("start-lasagne", -1)
    assert K.fill() == 7 and K.fill() == 0
    days = K.week()["days"]
    assert len({d["recipe"] for d in days}) == 7 and days[1]["busy"] == "Training" and days[1]["minutes"] <= 30
    assert not {"start-pizza", "start-lasagne"} & {d["recipe"] for d in days}


def test_own_entries_stay_and_swap_never_repeats(house):
    K.set_day("2027-01-16", title="Pizza bestellen")
    K.fill()
    assert K.week()["days"][2]["title"] == "Pizza bestellen"
    seen = [K.planned()["2027-01-15"]["recipe"]] + [K.swap("2027-01-15")["id"] for _ in range(6)]
    assert len(set(seen)) == 7


def test_plan_survives_no_match(house):
    K.set_prefs(avoid=[{"who": "", "what": w} for w in ("vegan", "Reis", "Linsen", "Couscous", "Bohnen", "Brokkoli")])
    assert K.fill() == 0 and K.suggest() == []


# ── Eigene Rezepte ──────────────────────────────────────────────────────────

def test_own_version_replaces_the_shared_one(house):
    n = len(store.recipes())
    rid = K.save_recipe({**R, "id": "start-chili", "title": "Unser Chili"}, "Tobias")
    ids = {r["id"] for r in store.recipes()}
    assert len(ids) == n and "start-chili" not in ids and K.recipe(rid)["by"] == "Tobias"
    assert K.save_recipe({**R, "id": rid, "title": "Unser Chili 2"}) == rid and K.recipe(rid)["replaces"] == "start-chili"
    K.delete_recipe(rid)
    assert "start-chili" in {r["id"] for r in store.recipes()}
    with pytest.raises(K.KitchenError):
        K.delete_recipe("start-chili")


# ── Kochen ──────────────────────────────────────────────────────────────────

def test_cooking_with_timer(house):
    from app.api.routers.timer import get_timer_status
    rid = K.save_recipe(R)
    c = K.start(rid, 2)
    assert c["servings"] == 2 and c["steps"][0]["uses"] == ["1 Zwiebel"] and c["ingredients"][0] == "250 g Kartoffeln"
    with pytest.raises(K.KitchenError):
        K.timer()
    assert K.step(1)["step"] == 1 and K.timer() == 20 and K.timer() == 20
    assert len(K.cooking()["timers"]) == 1 and len(get_timer_status()["timers"]) == 1
    assert K.step(99)["step"] == 2
    K.finish(True)
    assert K.cooking() is None and get_timer_status()["timers"] == [] and store.get("mark", rid)["last"] == "2027-01-14"


def test_timer_from_the_phone_rings_here_once(house):
    from app.api.routers.timer import get_timer_status
    rid = K.save_recipe(R)
    now = store.now_ms()
    store.lan_push([{"kind": "cook", "id": "now", "at": now, "data": {"recipe": rid, "state": "on", "touched": now, "step": 1, "timers": [{"id": "h1", "label": "Handy", "end": now + 600_000}]}}])
    K.ring(), K.ring()
    assert [t["label"] for t in get_timer_status()["timers"]] == ["Handy"]


# ── Sprache ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def say(house):
    return lambda t, who="Tobias": talk.talk(t, who)


def test_voice_from_idea_to_table(house, say):
    a = say("Hast du was Schnelles mit Hühnchen?")
    assert "Hähnchen-Wraps" in a and "Hähnchen-Gemüse-Pfanne" in a
    b = say("die Wraps")
    assert b.startswith("Hähnchen-Wraps, 25 Minuten")
    assert "Hähnchen-Wraps" in say("Setz die Zutaten auf die Einkaufsliste") and "500 g Hähnchenbrust" in shop() and "Salz" not in shop()
    assert "schon alles" in say("Zutaten auf die Einkaufsliste")
    assert say("Los geht's").startswith("Los geht’s mit Hähnchen-Wraps")
    assert say("weiter").startswith("Joghurt") and say("nächster Schritt").startswith("Hähnchenbrust in Streifen") and say("stell den Timer").startswith("Timer für 8 Minuten")
    assert say("Wie viel Joghurt brauche ich?") == "200 g Joghurt." and say("noch mal").startswith("Schritt 3 von 4") and say("zurück").startswith("Joghurt")
    say("weiter"), say("weiter")
    say("weiter")
    assert K.cooking() is None
    assert say("Das war lecker") and store.get("mark", "start-wraps")["rating"] == 1
    assert say("weiter") is None


def test_voice_other_ideas_and_one_hit(house, say):
    say("Was können wir heute kochen?")
    first = list(talk._context("Tobias")["offered"])
    say("Was anderes")
    assert first and not set(first) & set(talk._context("Tobias")["offered"])
    assert "Linsensuppe" in say("Hast du ein Rezept mit Linsen?")
    assert say("ja").startswith("Los geht’s mit Rote Linsensuppe")


def test_voice_follow_ups(house, say):
    say("Rezept für Lasagne")
    assert "für 3 Personen" in say("für drei Personen")
    say("Zutaten auf die Einkaufsliste")
    assert shop() and "wieder" in say("Nein, doch nicht") and shop() == []
    say("Was können wir heute kochen?")
    assert say("ja").startswith("Welches davon?") and K.cooking() is None


def test_voice_direct_start(house, say):
    assert "Lasagne für 6 Personen" in say("Wir kochen Lasagne für sechs Personen") and K.cooking()["servings"] == 6
    assert "beendet" in say("Kochen beenden") and store.get("mark", "start-lasagne") is None


def test_voice_plan(house, say):
    assert "Vorschlag" in say("Plane das Essen für die Woche")
    assert say("Am Freitag gibt es Lasagne") == "Eingeplant: morgen Lasagne."
    assert say("Was gibt es morgen zu essen?") == "Morgen gibt es laut Plan: Lasagne."
    assert "Lasagne" not in say("Freitag etwas anderes") and "Heute: " in say("Was essen wir diese Woche?")
    assert "Einkaufsliste" in say("Setz die Zutaten für die Woche auf die Einkaufsliste") and len(shop()) > 20


def test_voice_remembers_dislikes(house, say):
    assert say("Lina isst keine Pilze").startswith("Gemerkt, Pilze für Lina nicht")
    say("Jonas ist Vegetarier")
    assert K.prefs()["avoid"] == [{"who": "Lina", "what": "Pilze"}, {"who": "Jonas", "what": "vegetarisch"}]
    assert all(core.is_diet(r, "vegetarisch") for r in K.suggest())


@pytest.mark.parametrize("text", ["Was koche ich an Weihnachten?", "Morgen gibt es Regen", "Was gibt es Neues?", "Weiter", "zurück", "Was kommt heute im Fernsehen?", "Was gibt es heute für Termine?", "Mach das Licht an",
                                  "Wie viel Strom verbrauchen wir?", "Was soll ich an Silvester kochen?", "Wer kocht heute?", "Morgen essen wir bei Oma, was soll ich anziehen?", "Fertig", "Ja", "das zweite", "Stell einen Timer",
                                  "Mach weiter mit der Musik", "Der Roboter soll die Küche machen", "Hast du ein Rezept für Rotkohl?", "Wie wird das Wetter diese Woche?", "Plan für morgen den Arzttermin ein", "Mach mir einen Kaffee",
                                  "Lass uns Musik machen", "Was machen wir am Samstag?", "Streich die Zutaten von der Einkaufsliste", "Am Samstag gibt es Besuch", "Was können wir heute machen?"])
def test_voice_leaves_the_rest_alone(house, say, text):
    before = shop()
    assert say(text) is None and K.cooking() is None and K.planned() == {} and shop() == before


def test_without_plus(house, say):
    house["plus"] = False
    store.save("plan", "2027-01-14", {"recipe": "start-chili", "title": "Chili con Carne"})
    assert "Erika Plus" in say("Plane das Essen für die Woche") and "Erika Plus" in say("Was essen wir diese Woche?")
    assert "Chili con Carne." not in (say("Was gibt es heute zu essen?") or "")
    assert K.next_meal() is None and K.state()["meal"] is None
    assert say("Wir kochen Chili").startswith("Los geht’s") and say("weiter")
    for name in ("plan_fill", "plan_swap", "plan_set", "idea", "draft_keep"):
        with pytest.raises(K.KitchenError):
            K.action(name, {"day": "2027-01-14", "id": "start-chili"})


def test_routes(house):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.modules.kitchen.router import router
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert len(c.get("/kitchen/recipes").json()["recipes"]) >= 30 and c.get("/kitchen/recipe/gibtsnicht").status_code == 400
    assert c.get("/kitchen/recipe/start-chili?servings=2").json()["ingredients"][0] == "250 g Rinderhack"
    assert "start-chili" in c.get("/kitchen/search?q=bohnen mais").json()["ids"]
    rows = c.post("/kitchen/shopping", json={"parts": [{"id": "start-chili"}]}).json()["rows"]
    assert c.post("/kitchen/action", json={"name": "buy", "texts": [r["text"] for r in rows]}).json()["count"] == len(rows)
    assert all(r["there"] for r in c.post("/kitchen/shopping", json={"parts": [{"id": "start-chili"}]}).json()["rows"])
    assert c.post("/kitchen/action", json={"name": "quatsch"}).status_code == 400 and c.get("/kitchen/state").json()["cook"] is None
    house["plus"] = False
    assert c.get("/kitchen/plan").status_code == 400


# ── Abgleich ────────────────────────────────────────────────────────────────

class Server:
    """Der Sync-Server im Kleinen: neuerer Stand gewinnt."""

    def __init__(self, monkeypatch):
        from app.services import sync_service
        self.docs, self.up, self.seq, self.account, self.meanwhile = {}, True, 0, "t1", None
        monkeypatch.setattr(sync_service, "_sync_call", self.call)
        monkeypatch.setattr(sync_service, "get_credentials", lambda: ("https://sync", self.account))

    def put(self, d):
        self.seq += 1
        self.docs[d["kind"], d["id"]] = {**{k: d[k] for k in ("kind", "id", "data", "at", "deleted")}, "catalog": d.get("catalog", False), "seq": self.seq}

    def call(self, method, path, body=None):
        if not self.up:
            return None, None
        if method == "GET":
            since = int(path.split("=")[1])
            return 200, {"docs": sorted((d for d in self.docs.values() if d["seq"] > since), key=lambda d: d["seq"]), "cursor": max(since, self.seq), "more": False}
        out = []
        for d in body["docs"]:
            old = self.docs.get((d["kind"], d["id"]))
            if d["id"] == "kaputt":
                out.append({"kind": d["kind"], "id": d["id"], "error": "nein"})
                continue
            if not old or d["at"] > old["at"]:
                self.put(d)
            out.append(self.docs[d["kind"], d["id"]])
        if self.meanwhile:
            self.meanwhile()
        return 200, {"docs": out}


def test_offline_then_back(house, monkeypatch):
    s = Server(monkeypatch)
    s.up = False
    rid = K.save_recipe(R)
    K.fill()
    assert store.sync() is False and K.recipe(rid)["title"] == "Omas Eintopf"
    s.up = True
    assert store.sync() is True and ("recipe", rid) in s.docs and len([1 for k, _ in s.docs if k == "plan"]) == 7
    seq = s.seq
    store.sync()
    assert s.seq == seq                                                                   # nichts wird zweimal geschickt


def test_newer_change_from_the_phone_arrives(house, monkeypatch):
    s = Server(monkeypatch)
    rid = K.save_recipe(R)
    store.sync()
    s.put({"kind": "recipe", "id": rid, "data": core.clean_recipe({**R, "title": "Vom Handy"}), "at": store.now_ms(), "deleted": False})
    store.sync()
    assert K.recipe(rid)["title"] == "Vom Handy"
    s.put({"kind": "recipe", "id": "start-chili", "data": core.clean_recipe({**R, "title": "Redaktion"}), "at": 5, "deleted": False, "catalog": True})
    store.sync()
    assert [r["title"] for r in store.recipes()] == ["Redaktion", "Vom Handy"]              # ab jetzt gilt der Bestand der Redaktion
    s.put({"kind": "recipe", "id": "start-chili", "data": {}, "at": 6, "deleted": True, "catalog": True})
    store.sync()
    assert [r["title"] for r in store.recipes()] == ["Vom Handy"]


def test_older_local_change_gives_way(house, monkeypatch):
    s = Server(monkeypatch)
    K.set_day("2027-01-15", title="alt")
    s.put({"kind": "plan", "id": "2027-01-15", "data": {"title": "neu"}, "at": store.now_ms() + 50, "deleted": False})
    store.sync()
    assert K.planned()["2027-01-15"]["title"] == "neu"


def test_change_during_sending_is_not_lost(house, monkeypatch):
    s = Server(monkeypatch)
    K.set_day("2027-01-15", title="eins")

    def once():
        s.meanwhile = None
        K.set_day("2027-01-15", title="zwei")
    s.meanwhile = once
    store.sync()
    assert s.docs["plan", "2027-01-15"]["data"]["title"] == "zwei" and K.planned()["2027-01-15"]["title"] == "zwei"


def test_refused_document_does_not_block(house, monkeypatch):
    s = Server(monkeypatch)
    store.save("recipe", "kaputt", core.clean_recipe(R))
    K.set_day("2027-01-15", title="x")
    assert store.sync() is True and ("plan", "2027-01-15") in s.docs and ("recipe", "kaputt") not in s.docs
    assert K.recipe("kaputt")


def test_new_account_takes_the_recipes_along(house, monkeypatch):
    s = Server(monkeypatch)
    rid = K.save_recipe(R)
    store.sync()
    s.docs.clear()
    s.account = "t2"
    store.sync()
    assert ("recipe", rid) in s.docs


def test_server_from_an_old_backup_gets_everything_again(house, monkeypatch):
    s = Server(monkeypatch)
    rid = K.save_recipe(R)
    store.sync()
    s.docs.clear()
    s.seq = 0
    s.call = None
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "_sync_call", lambda m, p, b=None: (200, {"docs": [], "cursor": s.seq, "more": False}) if m == "GET" else Server.call(s, m, p, b))
    store.sync()
    assert ("recipe", rid) in s.docs


def test_phone_in_the_home_network(house):
    got = store.lan_pull(0)
    assert len(got["docs"]) >= 30 and got["docs"][0]["catalog"]
    now = store.now_ms()
    assert store.lan_push([{"kind": "recipe", "id": "h1", "at": now, "data": R}, {"kind": "recipe", "id": "start-chili", "at": now, "data": R}, 5])[0]["data"]["title"] == "Omas Eintopf"
    assert K.recipe("h1") and [d["id"] for d in store.lan_pull(got["cursor"])["docs"] if not d["catalog"]] == ["h1"]
    K.save_recipe({**R, "id": "h1", "title": "Hier geändert"})
    store.lan_push([{"kind": "recipe", "id": "h1", "at": store.now_ms() + 5, "base": now, "data": {**R, "title": "Handy"}}])
    assert {"Handy", "Hier geändert (andere Fassung)"} <= {r["title"] for r in store.recipes()}


# ── Ideen und Foto ──────────────────────────────────────────────────────────

def test_idea_is_only_a_proposal(house, monkeypatch):
    said = []
    monkeypatch.setattr(ideas, "_model", lambda u: said.append(u) or "Gern! " + json.dumps({**R, "title": "Kürbisrisotto"}))
    monkeypatch.setattr(ideas.threading.Thread, "start", lambda self: None)
    K.set_prefs(avoid=[{"who": "Lina", "what": "Pilze"}])
    rid = K.action("idea", {"wish": "etwas mit Kürbis"})["id"]
    assert ideas.work() == 1 and "Kürbis" in said[0] and "Pilze" in said[0] and "Lina" not in said[0]      # Namen gehen nicht ans Modell
    assert "Kürbisrisotto" not in {r["title"] for r in store.recipes()} and K.overview()["drafts"][0]["state"] == "ready"
    new = K.action("draft_keep", {"id": rid})["id"]
    assert K.recipe(new)["title"] == "Kürbisrisotto" and K.overview()["drafts"] == []


def test_idea_respects_intolerances_and_missing_model(house, monkeypatch):
    monkeypatch.setattr(ideas.threading.Thread, "start", lambda self: None)
    K.set_prefs(avoid=[{"who": "", "what": "Kartoffeln"}])
    monkeypatch.setattr(ideas, "_model", lambda u: json.dumps(R))
    rid = ideas.ask("")
    ideas.work()
    assert store.get("draft", rid)["state"] == "failed"


def test_photo(house, monkeypatch):
    from app.brain import home_llm
    from app.modules.plus import photo_note
    import base64
    jpg = base64.b64encode(b"\xff\xd8\xff" + b"0" * 50).decode()
    monkeypatch.setattr(home_llm, "load", lambda: {"enabled": True})
    monkeypatch.setattr(home_llm, "status", lambda *a: (True, ""))
    monkeypatch.setattr(photo_note, "ask_model", lambda *a: json.dumps({**R, "servings": 0, "minutes": 0}))
    got = ideas.read_photo(jpg)
    assert got["recipe"]["servings"] == 4 and store.get("draft", got["draft"])["state"] == "ready"
    monkeypatch.setattr(photo_note, "ask_model", lambda *a: "{}")
    with pytest.raises(photo_note.PhotoError):
        ideas.read_photo(jpg)
    house["plus"] = False
    with pytest.raises(photo_note.PhotoError):
        ideas.read_photo(jpg)


def test_old_plans_are_dropped(house):
    store.save("plan", "2026-10-01", {"title": "alt"})
    store.save("plan", "2027-01-10", {"title": "neu"})
    K.clean_up()
    assert list(K.planned()) == ["2027-01-10"]


@pytest.mark.parametrize("q,want", [("Hast du ein Rezept für Rotkohl?", "Rezept für Rotkohl habe ich nicht"), ("Was koche ich an Weihnachten?", "kein passendes Rezept"),
                                    ("Ich muss noch das Rezept vom Arzt abholen", ""), ("Wie hoch ist der Eiffelturm?", "")])
def test_recipe_question_in_a_house_without_a_model(house, q, want):
    said = talk.without_model(q)
    assert (want in said) if want else said is None


def test_tomorrow_without_plus_still_gets_ideas(house, monkeypatch):
    monkeypatch.setattr(K, "plus", lambda: False)
    assert "Geplant ist noch nichts" in talk.talk("Was gibt es morgen zu essen?")


def test_cooking_keeps_the_version_it_began_with(house):
    rid = K.save_recipe(R)
    c = K.start(rid, 2)
    before = [s["text"] for s in c["steps"]]
    K.save_recipe({**R, "id": rid, "title": "Ganz anders", "steps": ["Nur ein Schritt."]})
    assert [s["text"] for s in K.cooking()["steps"]] == before and K.cooking()["title"] == c["title"]
    K.delete_recipe(rid)
    assert [s["text"] for s in K.cooking()["steps"]] == before
    assert talk.talk("weiter") and K.cooking()["step"] == 1
    K.finish(True)
    assert K.cooking() is None and not store.get("cook", K.COOK_ID).get("fixed")


def test_leftover_version_of_another_recipe_is_ignored(house):
    a, b = K.save_recipe(R), K.save_recipe({**R, "title": "Anderes"})
    K.start(a, 2)
    store.save("cook", K.COOK_ID, {**store.get("cook", K.COOK_ID), "recipe": b})          # so schreibt es eine ältere Erika
    assert K.cooking()["title"] == "Anderes"


def test_two_times_in_one_step(house):
    rid = K.save_recipe({**R, "steps": ["5 Minuten anbraten, dann 3 Minuten mitbraten.", "Servieren."]})
    K.start(rid, 2)
    assert "Für die 3 Minuten danach" in talk.talk("Timer starten")
    assert talk.talk("Timer starten") == "Timer für 3 Minuten läuft."
    assert sorted(t["minutes"] for t in K.cooking()["timers"]) == [3, 5]
    K.timer(3)
    assert len(K.cooking()["timers"]) == 2


def test_new_account_keeps_what_the_other_household_has(house, monkeypatch):
    s = Server(monkeypatch)
    rid = K.save_recipe(R)
    K.set_day("2027-01-15", title="von hier"), K.set_day("2027-01-16", title="nur hier")
    K.start(rid, 2)
    store.save("draft", "d-1", {"state": "ready"})
    store.sync()
    s.docs.clear()
    s.account = "t2"
    s.put({"kind": "plan", "id": "2027-01-15", "data": {"title": "aus dem Konto"}, "at": 5, "deleted": False})
    store.sync()
    assert K.planned()["2027-01-15"]["title"] == "aus dem Konto" == s.docs["plan", "2027-01-15"]["data"]["title"]
    assert {k for k, _ in s.docs} == {"plan", "recipe"} and ("plan", "2027-01-16") in s.docs


def test_same_account_paired_again_keeps_the_offline_edit(house, monkeypatch):
    s = Server(monkeypatch)
    rid = K.save_recipe(R)
    store.sync()
    K.save_recipe({**R, "id": rid, "title": "Offline geändert"})
    s.account = "t1-neu"
    store.sync()
    assert K.recipe(rid)["title"] == "Offline geändert" == s.docs["recipe", rid]["data"]["title"]


def test_timer_sent_over_the_home_network_rings(house, monkeypatch):
    from app.api.routers.timer import get_timer_status
    from app.modules.kitchen import loop
    monkeypatch.setattr(loop, "wanted", lambda: False)
    rid = K.save_recipe(R)
    loop.tick()
    now = store.now_ms()
    store.lan_push([{"kind": "cook", "id": "now", "at": now, "data": {"recipe": rid, "state": "on", "touched": now, "step": 1, "timers": [{"id": "h1", "label": "Handy", "end": now + 600_000}]}}])
    loop.tick(), loop.tick()
    assert [t["label"] for t in get_timer_status()["timers"]] == ["Handy"]


@pytest.mark.parametrize("phone_first", [True, False])
def test_timers_from_two_devices_at_once_both_stay(house, phone_first):
    rid = K.save_recipe({**R, "steps": ["5 Minuten anbraten, dann 3 Minuten mitbraten."]})
    K.start(rid, 2)
    K.timer(5)
    base = store.get("cook", "now")
    dropped = base["timers"][0]["id"]
    K.drop_timer(dropped)
    K.timer(5)
    now = store.now_ms()
    phone = {**base, "timers": [*base["timers"], {"id": "h1", "step": 0, "minutes": 3, "label": "Handy", "end": now + 180_000}]}      # kennt das Löschen noch nicht
    store.lan_push([{"kind": "cook", "id": "now", "at": now - 5000 if phone_first else now + 5000, "data": phone}])
    ids = {t["id"] for t in K.cooking()["timers"]}
    assert "h1" in ids and dropped not in ids and len(ids) == 2


def test_timer_can_run_again_after_ringing(house, monkeypatch):
    rid = K.save_recipe({**R, "steps": ["5 Minuten links und 5 Minuten rechts braten."]})
    K.start(rid, 2)
    assert talk.talk("Timer starten") == "Timer für 5 Minuten läuft." and "läuft schon, noch 5 Minuten" in talk.talk("Timer starten")
    later = store.now_ms() + 301_000
    monkeypatch.setattr(store, "now_ms", lambda: later)
    assert talk.talk("Timer starten") == "Timer für 5 Minuten läuft." and len(K.cooking()["timers"]) == 1


# ── Bilder, Notizen, Wünsche, Vorgaben ──────────────────────────────────────

JPEG = b"\xff\xd8\xff\xe0" + b"Bild" * 50


def pid_of(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()[:32]


def test_note_and_picture_leave_the_shared_recipe_alone(house):
    K.note("start-chili", " doppelt  Soße machen ")
    K.mark("start-chili", photo="a" * 32)
    d = K.detail("start-chili")
    assert (d["note"], d["photo"], d["own"]) == ("doppelt Soße machen", "a" * 32, False)
    K.rate("start-chili", 1)
    assert K.detail("start-chili")["note"] == "doppelt Soße machen"
    rid = K.save_recipe({"id": "start-chili", "title": "Unser Chili", "ingredients": "500 g Hack", "steps": "Kochen."})
    d = K.detail(rid)
    assert (d["note"], d["photo"], d["rating"], d["own"]) == ("doppelt Soße machen", "a" * 32, 1, True)
    assert next(r for r in K.overview()["recipes"] if r["id"] == rid)["photo"] == "a" * 32
    K.save_recipe({**R, "id": rid, "photo": "b" * 32})
    K.save_recipe({**R, "id": rid})                                                       # Formular am Display kennt das Bild nicht
    assert K.recipe(rid)["photo"] == "b" * 32 and "photo" not in core.clean_recipe({**R, "photo": "../../etc"})


def test_pictures_are_checked_kept_and_swept(house):
    import os
    from app.modules.kitchen import pictures
    pid = pid_of(JPEG)
    for bad in (b"GIF89a", JPEG + b"x", b"\xff\xd8\xff" + b"0" * 700_000):
        with pytest.raises(ValueError):
            pictures.write(pid, "full", bad)
    with pytest.raises(ValueError):
        pictures.write("../x", "full", JPEG)
    pictures.write(pid, "full", JPEG)
    pictures.write(pid, "thumb", JPEG)
    assert pictures.read(pid, "full") == JPEG and pictures.read(pid, "riesig") is None
    os.utime(pictures.path(pid, "full"), (1, 1))
    K.mark("start-chili", photo=pid)
    assert pictures.sweep() == 0
    K.mark("start-chili", photo="")
    assert pictures.sweep() == 1 and pictures.read(pid, "thumb") == JPEG                   # frisch: das Dokument kommt vielleicht noch


def test_pictures_travel_both_ways(house, monkeypatch):
    from app.modules.kitchen import pictures
    a, b = JPEG + b"a", JPEG + b"b"
    there = {f"{pid_of(a)}/{s}": a for s in pictures.LIMIT}

    def http(method, rest, body=None, kind=""):
        if method == "GET":
            return there.get(rest.removeprefix("picture/"))
        if method == "PUT":
            there[rest.removeprefix("picture/")] = body
            return b"{}"
        return json.dumps({"missing": [i for i in json.loads(body)["ids"] if f"{i}/full" not in there]}).encode()
    monkeypatch.setattr(pictures, "_http", http)
    K.mark("start-chili", photo=pid_of(a))
    K.mark("start-pizza", photo=pid_of(b))
    assert pictures.sync() is False and pictures.read(pid_of(a), "thumb") == a             # b hat noch keiner, a ist trotzdem da
    for s in pictures.LIMIT:
        pictures.write(pid_of(b), s, b)
    assert pictures.sync() is True and there[f"{pid_of(b)}/full"] == b


def test_picture_routes(house, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.modules.kitchen import loop
    from app.modules.kitchen.router import router
    app = FastAPI()
    app.include_router(router)
    c, pid, on = TestClient(app), pid_of(JPEG), {"x": True}
    monkeypatch.setattr(loop, "wanted", lambda: on["x"])
    assert c.get(f"/kitchen/picture/{pid}/full").status_code == 404 and c.get("/kitchen/picture/quatsch/full").status_code == 404
    assert c.put(f"/app/kitchen/picture/{pid}/full", content=JPEG).json() == {"ok": True}
    assert c.put(f"/app/kitchen/picture/{'0' * 32}/full", content=JPEG).status_code == 400
    r = c.get(f"/kitchen/picture/{pid}/full")
    assert r.content == JPEG and r.headers["content-type"] == "image/jpeg" and "immutable" in r.headers["cache-control"]
    on["x"] = False
    assert c.put(f"/app/kitchen/picture/{pid}/thumb", content=JPEG).status_code == 403 and c.get(f"/app/kitchen/picture/{pid}/full").status_code == 403


def test_only_the_missing_amount_goes_on_the_list(house, say):
    from app.services.sync_service import create_item
    create_item("200 g Rinderhack")
    create_item("Zwiebeln")
    rows = {r["text"]: r for r in K.shopping([{"id": "start-chili"}])}
    assert rows["300 g Rinderhack"]["hint"] == "200 g schon auf der Liste" and rows["1 Zwiebel"]["ask"]
    out = say("Zutaten für Chili auf die Einkaufsliste")
    assert "300 g Rinderhack" in shop() and "1 Zwiebel" not in shop() and "Wir brauchen 1 Zwiebel" in out


def test_rules_of_a_day(house):
    K.set_rule("2027-01-18", 20, 2, every=True)                                            # montags schnell und zu zweit
    K.set_rule("2027-01-15", title="Auswärts essen")
    K.set_rule("2027-01-16", 25)
    assert "2027-01-16" not in K.planned() and K.next_meal() is None
    assert K.fill(14) == 13
    days = {d["day"]: d for d in K.week(14)["days"]}
    assert days["2027-01-15"]["title"] == "Auswärts essen" and 0 < days["2027-01-16"]["minutes"] <= 25
    for monday in ("2027-01-18", "2027-01-25"):
        assert days[monday]["minutes"] <= 20 and days[monday]["servings"] == 2 and days[monday]["every"]
    K.set_day("2027-01-16", days["2027-01-16"]["recipe"], servings=6)
    r = K.swap("2027-01-16")
    d = K.week(14)["days"][2]
    assert r["minutes"] <= 25 and d["servings"] == 6 and d["rule"]["max"] == 25
    K.set_day("2027-01-16")
    assert not K.week(14)["days"][2]["title"] and K.rule("2027-01-16")["max"] == 25        # leeren, die Vorgabe bleibt
    K.set_rule("2027-01-16")
    assert store.get("plan", "2027-01-16") is None
    K.set_rule("2027-01-18", 0, 0)                                                         # diesen einen Montag ohne Vorgabe
    assert K.rule("2027-01-18")["max"] == 0 and K.rule("2027-01-25")["max"] == 20
    K.set_rule("2027-01-15")
    assert "2027-01-15" not in K.planned()
    K.set_prefs(servings=3)
    assert K.prefs()["week"]["0"]["max"] == 20


def test_wishes(house, say):
    assert "Lust auf Lasagne" in say("Ich habe Lust auf Lasagne", "Lina") and K.wishes() == {"start-lasagne": ["Lina"]}
    K.wish("Jonas", "start-lasagne")
    assert "Jonas und Lina auf Lasagne" in say("Worauf haben alle Lust?")
    assert next(r for r in K.overview()["recipes"] if r["id"] == "start-lasagne")["wished"] == ["Jonas", "Lina"]
    K.fill()
    assert "start-lasagne" in [p["recipe"] for p in K.planned().values()]
    K.wish("lina", "start-lasagne", False)
    assert K.wishes() == {"start-lasagne": ["Jonas"]}
    K.mark("start-lasagne", last=K.today().isoformat())
    assert K.wishes() == {}
    assert say("Ich habe Lust auf Urlaub", "Lina") is None and K.wish_id(" LINA ") == K.wish_id("Lina")


@pytest.mark.parametrize("text, want", [
    ("Paprika und Hähnchen müssen weg", "Paprika und Hähnchen"), ("Die Zucchini muss bald weg", "Zucchini"), ("Wir haben noch Zucchini übrig, was können wir kochen?", "Zucchini"),
    ("Was kann ich mit Lachs und Zucchini kochen?", "Alles zusammen habe ich nicht"), ("Der Müll muss weg", None), ("Der Fleck muss weg", None), ("Ich muss gleich weg", None), ("Wir haben noch Zeit", None)])
def test_leftovers(house, say, text, want):
    out = say(text)
    assert (want in out) if want else out is None


def test_voice_note_and_preparing(house, say):
    say("Zeig mir das Rezept für Chili")
    assert "Chili" in say("Mach eine Notiz zum Rezept: doppelt Bohnen nehmen.") and K.detail("start-chili")["note"] == "Doppelt Bohnen nehmen"
    assert "Eure Notiz: Doppelt Bohnen nehmen." in say("los geht's")
    K.set_day("2027-01-15", "start-lasagne")
    assert "Rinderhack" in say("Muss ich etwas für morgen auftauen?") and "Falls eingefroren" in K.prepare_for(date(2027, 1, 15))[1]
    house["plus"] = False
    assert K.prepare_for(date(2027, 1, 15)) == ("", "")


def test_new_kinds_are_fetched_once_after_an_update(house, monkeypatch):
    s = Server(monkeypatch)
    store.sync()
    s.put({"kind": "wish", "id": "w-1", "data": {"who": "Lina", "likes": {}}, "at": 5, "deleted": False})
    store._set_state({**store._state(), "cursor": s.seq, "kinds": 6})                       # die alte Fassung hat ihn übersprungen
    store.sync()
    assert store.get("wish", "w-1")["who"] == "Lina" and store._state()["kinds"] == len(store.KINDS)
