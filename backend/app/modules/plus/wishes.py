"""Freie Wünsche: „Mach es gemütlich“, „Wir schauen einen Film“, „Stimmung wie am Strand“.

Erika schlägt vor, was sie mit den Geräten dieses Haushalts tun würde, und wartet auf ein Ja. Bekannte Stimmungen kommen ohne
Sprachmodell aus; für alles andere nennt es nur Helligkeit und Farbe, geprüft und begrenzt. Was zuletzt gefiel, merkt sich Erika:
Nach dem dritten Ja zur selben Stimmung macht sie es gleich. „Wie vorher“ stellt den alten Zustand wieder her."""
from __future__ import annotations

import json
import random
import re
import threading
import time
from typing import Any

_I = re.IGNORECASE
TTL_S = 180
UNDO_S = 12 * 3600
SURE_AFTER = 3
KEY = "plus_wishes"

MOODS: dict[str, dict[str, Any]] = {
    "film": {"name": "Filmabend", "bri": 15, "color": "warm", "radio": "stop", "cover": True,
             "rx": r"\b(?:film|kino|fernseh|serien)abend\b|\b(?:wir|ich)\s+(?:schauen?|gucken?|kucken?|sehen?|wollen|will|möchten?|machen)\b.*\b(?:film|serie|fernsehen|fernseher|kino)\b|\bkinostimmung\b"},
    "gemuetlich": {"name": "Gemütlich", "bri": 30, "color": "warm", "rx": r"\b(?:(?:un)?gemütlich\w*|kuschel\w*|heimelig\w*)\b"},
    "romantisch": {"name": "Romantisch", "bri": 20, "color": "warm", "rx": r"\bromanti\w*\b|\bcandle-?\s?light\b"},
    "lesen": {"name": "Leselicht", "bri": 80, "color": "neutral", "radio": "stop", "rx": r"\bleselicht\b|\b(?:ich|wir)\s+(?:möchten?|will|wollen)\s+(?:jetzt\s+|gern\w*\s+|etwas\s+|was\s+|mein\s+buch\s+)*lesen\b"},
    "arbeiten": {"name": "Arbeitslicht", "bri": 100, "color": "cool", "radio": "stop", "rx": r"\barbeitslicht\b|\b(?:ich|wir)\s+(?:muss|müssen|möchten?|will|wollen)\s+(?:mich|uns)\s+(?:jetzt\s+)?konzentrieren\b"},
    "party": {"name": "Party", "bri": 80, "color": "bunt", "radio": "play", "rx": r"\bparty(?:stimmung|licht|modus)?\b|\bfeierstimmung\b"},
    "schlafen": {"name": "Bettzeit", "off": True, "radio": "stop", "cover": True, "rx": r"\bmach\w*\b.*\b(?:bettfertig|fertig\s+fürs?\s+bett|bereit\s+für\s+die\s+nacht)\b|\bnachtmodus\b|\bschlafenszeit\b"},
}
# „Party“ und „gemütlich“ allein sind noch kein Auftrag
_ASKS = re.compile(r"^\W*(?:erika\W+)?(?:bitte\s+)?(?:mach\w*|sorg\w*|zauber\w*|schaff\w*|stell\w*|bring\w*|gib|ich\s+(?:hätte|will|möchte|brauche)|wir\s+(?:wollen|möchten|hätten|brauchen)|(?:kannst|könntest)\s+du)\b"
                   r"|^\W*(?:erika\W+)?\w+(?:abend|stimmung|licht|modus|zeit)\W*(?:bitte\W*)?$|^\W*(?:erika\W+)?(?:zeit\s+für\s+)"
                   r"|^\W*(?:erika\W+)?(?:es|hier)\s+ist\s+(?:es\s+)?(?:mir\s+|uns\s+|hier\s+|heute\s+|gerade\s+|im\s+\w+\s+)*(?:so\s+|zu\s+|etwas\s+|ziemlich\s+)?ungemütlich\W*$", _I)
_FREE = re.compile(r"\b\w*(?:stimmung|atmosphäre|ambiente|flair)\b|^\W*(?:erika\W+)?(?:bitte\s+)?mach\w*\s+es\s+(?:mir\s+|uns\s+|hier\s+|(?:im|in\s+der)\s+\w+\s+)*(?:so\s+)?wie\s+(?:am|an|auf|in|im|bei|beim|unter)\b", _I)
_NOT = re.compile(r"\b(?:wenn|sobald|falls|bevor|gestern|morgen|später|nachher|heute\s+(?:abend|nacht|nachmittag)|wochenende|war|waren|hatten|nicht|kein\w*|welche\w*|erinner\w*|termin\w*|schlechte\w*|gute\s+stimmung|"
                  r"um\s+(?:halb\s+)?\d+|in\s+(?:\w+\s+)?(?:minuten?|stunden?)|liste|kaufen|erzähl\w*|was\s+(?:ist|macht)|wie\s+(?:ist|war|wird|viel|macht)|geburtstag\w*|einlad\w*|szene)\b", _I)
_NO = re.compile(r"^\W*(?:nein|nee|nö|ne|lass\w*|doch\s+nicht|nicht|vergiss|egal|stopp)\b", _I)
_UNDO = re.compile(r"\b(?:mach|stell|schalt)\w*\b.*\b(?:wieder\s+(?:normal|wie\s+(?:vorher|früher))|wie\s+vorher)\b|\b(?:film|serie)\s+ist\s+(?:vorbei|zu\s+ende|aus)\b|\bparty\s+ist\s+(?:vorbei|zu\s+ende)\b", _I)

_COLORS: dict[str, tuple[str, dict[str, Any]]] = {
    "warm": ("warmweiß", {"color_temp_kelvin": 2700}), "neutral": ("neutralweiß", {"color_temp_kelvin": 4000}), "cool": ("kaltweiß", {"color_temp_kelvin": 6000}),
    "rot": ("rot", {"rgb_color": [255, 30, 0]}), "orange": ("orange", {"rgb_color": [255, 120, 0]}), "gelb": ("gelb", {"rgb_color": [255, 200, 40]}), "grün": ("grün", {"rgb_color": [0, 200, 60]}),
    "türkis": ("türkis", {"rgb_color": [0, 200, 180]}), "blau": ("blau", {"rgb_color": [0, 60, 255]}), "lila": ("lila", {"rgb_color": [150, 0, 220]}), "rosa": ("rosa", {"rgb_color": [255, 80, 150]}),
}
# Häufige Bilder kennt Erika selbst: schneller, und es geht auch ohne Sprachmodell
_IMAGES = (
    (r"lagerfeuer|kamin", "Lagerfeuer", 30, "orange"), (r"strand|sommer|sonnenuntergang|karibik", "Sommerabend", 60, "gelb"), (r"unterwasser\w*|meer\w*|ozean\w*|aquarium", "Unterwasser", 40, "blau"),
    (r"wald|dschungel", "Waldlicht", 45, "grün"), (r"halloween\w*|grusel\w*|geister\w*", "Gruselstunde", 15, "orange"), (r"weihnacht\w*|advent\w*|winter\w*", "Weihnachten", 30, "warm"),
    (r"(?:abend)?essen|dinner|festmahl|tafel", "Festliches Essen", 60, "warm"), (r"disco\w*|disko\w*|club", "Disco", 70, "bunt"), (r"entspann\w*|ruhig\w*|wellness\w*", "Entspannung", 25, "warm"),
)
_BUNT = ("lila", "blau", "rosa", "türkis")

_pending: dict[str, tuple[float, dict[str, Any]]] = {}
_done: dict[str, tuple[float, dict[str, Any], str]] = {}        # zuletzt Ausgeführtes und was Erika dazu sagte, für „noch etwas heller“
ADJUST_S = 1200
_ADJUST = re.compile(r"^\W*(?:(?:bitte|mach\w*|stell\w*|es|das|jetzt|nun|noch|doch|mal|ein|bisschen|wenig|büschen|bissl|etwas|viel|lieber|ist|mir|zu|kannst|du|machen)\W+)*(?P<w>heller|dunkler|hell|dunkel)(?:\W+(?:bitte|machen|stellen|so))*\W*$", _I)
_lock = threading.Lock()


def _state() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        value = read_state(conn, KEY, {})
    return dict(value) if isinstance(value, dict) else {}


def _store(value: dict[str, Any]) -> None:
    from app.database.db import get_connection, write_state
    with get_connection() as conn:
        write_state(conn, KEY, value)


def mood_of(text: str) -> str | None:
    """Schlüssel der Stimmung, „frei“ für Unbekanntes, None, wenn es kein Wunsch ist."""
    t = " ".join((text or "").split())
    if not t or len(t) > 140 or _NOT.search(t) or t.endswith("?") and not re.search(r"\b(?:kannst|könntest)\s+du\b", t, _I):
        return None
    if re.search(r"\b(?:licht|lichter|lampen?)\b", t, _I) and not re.search(r"\b\w*(?:stimmung|atmosphäre)\b", t, _I):
        return None                         # „Licht im Wohnzimmer auf gemütlich“ kann die Lichtsteuerung selbst
    for key, m in MOODS.items():
        if re.search(m["rx"], t, _I) and (_ASKS.search(t) or key in ("film", "lesen", "arbeiten", "schlafen")):
            return key
    return "frei" if _FREE.search(t) and _ASKS.search(t) else None


# ── Geräte ────────────────────────────────────────────────────────────

def _lights() -> list[dict[str, Any]]:
    from app.modules.lights.service import LightService
    from app.services import equipment
    return [x for x in LightService().list_lights(equipment.config())
            if x.get("state") not in ("unavailable", "unknown") and str(x.get("entity_id", "")).startswith("light.")
            and not re.search(r"printer|drucker", str(x.get("entity_id")), _I)]


def _covers() -> list[dict[str, Any]]:
    """Rollläden, Jalousien, Vorhänge. Tore, Türen und Markisen bewegt Erika nie nebenbei."""
    from app.services.homeassistant_service import HomeAssistantService
    out = []
    for s in HomeAssistantService().get_states() or []:
        a = s.get("attributes") or {}
        if str(s.get("entity_id")).startswith("cover.") and a.get("device_class") in ("shutter", "blind", "curtain", "shade") and s.get("state") not in ("unavailable", "unknown"):
            out.append({"entity_id": s["entity_id"], "name": str(a.get("friendly_name") or s["entity_id"]), "state": s.get("state")})
    return out


def _find(text: str, lights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from app.search.providers.homeassistant import HomeAssistantProvider
    return HomeAssistantProvider()._find_lights(text, lights)


def _targets(text: str, mood: str, lights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Genannter Raum, sonst der gemerkte, sonst das Wohnzimmer, sonst der einzige. Leer = nachfragen."""
    groups = [x for x in lights if x["is_group"]] or lights
    if MOODS.get(mood, {}).get("off"):
        return groups
    words = re.sub(MOODS[mood]["rx"], " ", text, flags=_I) if mood in MOODS else text
    # Der Raum steht nach „im“ oder „in der“; andere Wörter sind keine Lampennamen
    if room := re.search(r"\b(?:im|in\s+(?:der|dem|meinem|unserem|unserer))\s+(?P<r>[\wäöüß-]+)", text if mood in MOODS else words, _I):
        if named := _find(room["r"], lights):
            return named
    if re.search(r"\büberall\b|\bganze\w*\s+haus\b", text, _I):
        return groups
    known = ((_state().get("moods") or {}).get(mood) or {}).get("lights") or []
    if kept := [x for x in lights if x["entity_id"] in known]:
        return kept
    if living := [x for x in groups if re.search(r"wohnzimmer|wohnraum|stube", str(x["name"]), _I)]:
        return living[:1]
    return groups if len(groups) == 1 else []


# ── Vorschlag ─────────────────────────────────────────────────────────

def _ask_model(text: str) -> dict[str, Any] | None:
    """Helligkeit und Farbe für einen Wunsch, den Erika nicht kennt."""
    for rx, name, bri, color in _IMAGES:
        if re.search(rf"(?:\b|(?<=\w))(?:{rx})(?:stimmung|atmosphäre|flair)?\b", text, _I):
            return {"name": name, "bri": bri, "color": color}
    from app.brain import no_llm
    if no_llm.active():
        return None
    from app.brain.llm_client import LLMRouter
    colors = ", ".join(_COLORS)
    try:
        result = LLMRouter().generate({"messages": [
            {"role": "system", "content": "Du wählst eine Lichtstimmung. Antworte nur mit JSON, ohne weiteren Text."},
            {"role": "user", "content": f"Wunsch: „{text[:140]}“\nAntworte genau so: {{\"name\": \"ein bis drei deutsche Wörter für die Stimmung\", \"helligkeit\": Zahl von 5 bis 100, \"farbe\": \"eine von {colors}\"}}"}],
            "llm_max_tokens": 80, "temperature": 0.3, "llm_task": "narration"}, timeout_seconds=12)
        if result.get("used_fallback"):
            return None
        raw = json.loads(re.search(r"\{.*?\}", str(result.get("reply") or ""), re.S)[0])
        color = str(raw.get("farbe") or "warm").strip().lower()
        name = re.sub(r"[^\w äöüÄÖÜß-]", "", str(raw.get("name") or "")).strip()[:30]
        return {"name": name[:1].upper() + name[1:] or "Deine Stimmung", "bri": max(5, min(100, int(float(raw.get("helligkeit"))))), "color": color if color in _COLORS else "warm"}
    except Exception:  # noqa: BLE001 — dann die bekannten Stimmungen anbieten
        return None


def _light_steps(lights: list[dict[str, Any]], recipe: dict[str, Any]) -> list[dict[str, Any]]:
    steps = []
    for i, x in enumerate(lights):
        if recipe.get("off"):
            if x["state"] == "on":
                steps.append({"kind": "light", "entity": x["entity_id"], "name": x["name"], "service": "turn_off", "data": {}, "say": "aus"})
            continue
        data: dict[str, Any] = {}
        say = "an"
        if x.get("supports_brightness"):
            data["brightness_pct"], say = recipe["bri"], f"auf {recipe['bri']} Prozent"
        color = _BUNT[i % len(_BUNT)] if recipe.get("color") == "bunt" else recipe.get("color")
        name, value = _COLORS.get(str(color), _COLORS["warm"])
        if "rgb_color" in value and x.get("supports_color") or "color_temp_kelvin" in value and x.get("supports_color_temp"):
            data.update(value)
            say = f"{name} {say}" if say != "an" else name
        steps.append({"kind": "light", "entity": x["entity_id"], "name": x["name"], "service": "turn_on", "data": data, "say": say})
    return steps


def _plan(text: str, mood: str, recipe: dict[str, Any], targets: list[dict[str, Any]]) -> dict[str, Any]:
    from app.modules.radio import service as radio
    from app.services import equipment
    steps = _light_steps(targets, recipe)
    try:
        if recipe.get("cover"):
            rooms = [str(x["name"]).strip().lower() for x in targets]
            steps += [{"kind": "cover", "entity": c["entity_id"], "name": c["name"]} for c in _covers()
                      if c["state"] != "closed" and (recipe.get("off") or any(r and r in c["name"].lower() for r in rooms))]
    except Exception:  # noqa: BLE001 — ohne Rollläden weiter
        pass
    try:
        playing = bool(radio._read_now())
        if recipe.get("radio") == "stop" and playing:
            steps.append({"kind": "radio", "do": "stop"})
        elif recipe.get("radio") == "play" and not playing and equipment.radio(equipment.config()):
            steps.append({"kind": "radio", "do": "play"})
    except Exception:  # noqa: BLE001
        pass
    color = str(recipe.get("color") or "")
    pale = color not in ("", "warm", "neutral", "cool", "bunt") and bool(targets) and not any(x.get("supports_color") for x in targets)
    return {"pale": _COLORS[color][0] if pale else "", "mood": mood, "text": text, "recipe": recipe, "lights": [x["entity_id"] for x in targets], "steps": steps}


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]


def describe(plan: dict[str, Any]) -> str:
    """„Wohnzimmer auf 15 Prozent, Rollläden zu und Radio aus“"""
    parts: list[str] = []
    by_say: dict[str, list[str]] = {}
    for s in plan["steps"]:
        if s["kind"] == "light":
            by_say.setdefault(s["say"], []).append(str(s["name"]).strip())
    if plan["recipe"].get("off") and sum(map(len, by_say.values())) > 3:
        parts.append("alle Lichter aus")
    else:
        parts += [f"{_join(names)} {say}" for say, names in by_say.items()]
    covers = [s for s in plan["steps"] if s["kind"] == "cover"]
    if covers:
        parts.append(f"{covers[0]['name']} zu" if len(covers) == 1 else f"{len(covers)} Rollläden zu")
    parts += [f"Radio {'aus' if s['do'] == 'stop' else 'an'}" for s in plan["steps"] if s["kind"] == "radio"]
    return ", ".join(parts[:-1]) + " und " + parts[-1] if len(parts) > 1 else parts[0]


# ── Ausführen ─────────────────────────────────────────────────────────

def _snapshot(entities: list[str]) -> list[dict[str, Any]]:
    from app.services.homeassistant_service import HomeAssistantService
    states = {s.get("entity_id"): s for s in HomeAssistantService().get_states() or []}
    out = []
    for e in entities:
        s = states.get(e) or {}
        a = s.get("attributes") or {}
        if s.get("state") not in ("on", "off"):
            continue
        data: dict[str, Any] = {}
        if s["state"] == "on" and a.get("brightness"):
            data["brightness"] = a["brightness"]
            if a.get("color_mode") == "color_temp" and a.get("color_temp_kelvin"):
                data["color_temp_kelvin"] = a["color_temp_kelvin"]
            elif a.get("color_mode") in ("hs", "rgb", "xy", "rgbw", "rgbww") and a.get("rgb_color"):
                data["rgb_color"] = list(a["rgb_color"])
        out.append({"entity": e, "on": s["state"] == "on", "data": data})
    return out


def _short(plan: dict[str, Any]) -> str:
    """Sagt, was nach einer Änderung wirklich passiert: „Blau“ kann nicht jede Lampe."""
    what = describe(plan)
    return f"{plan['pale'].capitalize()} können die Lampen dort nicht, also nur: {what}." if plan.get("pale") else f"Gut, {what}."


def run(plan: dict[str, Any], core: Any = None, person: str | None = None, client_id: str | None = None, lead: str = "", keep_undo: bool = False) -> str:
    """Führt aus und merkt sich, was Erika dazu gesagt hat."""
    said, ok = _run(plan, core, person, client_id, keep_undo)
    if ok:
        said = f"{lead} {said}".strip()
        with _lock:
            _done[(person or "").lower()] = (time.monotonic(), plan, said)
        if not keep_undo:
            from . import discover
            discover.note("wishes")
    return said


def _run(plan: dict[str, Any], core: Any, person: str | None, client_id: str | None, keep_undo: bool) -> tuple[str, bool]:
    from app.services.homeassistant_service import HomeAssistantService
    ha = HomeAssistantService()
    before = _snapshot([s["entity"] for s in plan["steps"] if s["kind"] == "light"])
    failed: list[str] = []
    done = 0
    for s in plan["steps"]:
        ok = True
        if s["kind"] == "light":
            ok = ha.call_service("light", s["service"], {"entity_id": s["entity"], **s["data"]})
        elif s["kind"] == "cover":
            ok = ha.call_service("cover", "close_cover", {"entity_id": s["entity"]})
        elif s["do"] == "stop":
            from app.modules.radio import service as radio
            ok = radio.stop()
        elif core is not None:
            from app.skills.base import SkillContext
            ok = bool(core._dispatch_skills(SkillContext(message="Spiel Radio", captured="Spiel Radio", person_name=person, core=core, client_id=client_id))[0])
        done += bool(ok)
        if not ok:
            failed.append(str(s.get("name") or "Radio"))
    state = _state()
    if not (keep_undo and (state.get("undo") or {}).get("lights")):
        state["undo"] = {"at": time.time(), "lights": before, "covers": [s["entity"] for s in plan["steps"] if s["kind"] == "cover"]}
    if not failed and plan["mood"] in MOODS:
        moods = state.setdefault("moods", {})
        old = moods.get(plan["mood"]) or {}
        same = old.get("recipe") == plan["recipe"] and old.get("lights") == plan["lights"]
        moods[plan["mood"]] = {"recipe": plan["recipe"], "lights": plan["lights"], "yes": int(old.get("yes") or 0) + 1 if same else 1}
    _store(state)
    if not done:
        return "Das hat leider nicht geklappt, die Geräte haben nicht reagiert.", False
    if failed:
        return f"Fast alles ist eingestellt, nur {_join(failed)} hat nicht reagiert.", False
    return ("" if keep_undo else random.choice(DONE[plan["mood"]])), True


DONE = {
    "film": ["Viel Spaß beim Film!", "Film ab!", "So, jetzt fehlt nur noch das Popcorn."],
    "gemuetlich": ["So ist es doch gleich gemütlicher.", "Bitte sehr, macht es euch schön.", "Fertig, jetzt nur noch die Füße hoch."],
    "romantisch": ["Ich halte mich dann mal zurück.", "Fertig. Habt einen schönen Abend."],
    "lesen": ["Viel Freude beim Lesen!", "Bitte sehr, jetzt siehst du auch das Kleingedruckte."],
    "arbeiten": ["Fertig. Dann mal konzentriert ans Werk!", "Bitte sehr, gutes Gelingen."],
    "party": ["Dann mal los, feiert schön!", "Die Party kann starten!"],
    "schlafen": ["Alles bereit. Gute Nacht!", "Fertig, schlaft gut."],
    "frei": ["Bitte sehr, so stelle ich mir das vor.", "Fertig. Gefällt es dir?", "So müsste es passen."],
}


def undo(everything: bool = False) -> str | None:
    """Lichter wie vor dem letzten Wunsch. None, wenn es nichts zurückzustellen gibt. ``everything``: auch die Rollläden, die
    Erika dafür geschlossen hat; „Der Film ist vorbei“ öffnet sie nicht, es ist ja meistens Nacht."""
    state = _state()
    last = state.get("undo") or {}
    covers = (last.get("covers") or []) if everything else []
    if not last.get("lights") and not covers or time.time() - float(last.get("at") or 0) > UNDO_S:
        return None
    from app.services import light_memory
    if light_memory.changed_at() > float(last.get("at") or 0) and not covers:
        return None                             # seitdem wurde einzeln geschaltet, dann zählt das (034_light_followup)
    from app.services.homeassistant_service import HomeAssistantService
    ha = HomeAssistantService()
    ok = [ha.call_service("light", "turn_on" if x["on"] else "turn_off", {"entity_id": x["entity"], **(x["data"] if x["on"] else {})}) for x in last["lights"]]
    opened = [ha.call_service("cover", "open_cover", {"entity_id": c}) for c in covers]
    if not any(ok) and not any(opened):
        return "Das hat leider nicht geklappt, die Lichter haben nicht reagiert."
    state.pop("undo", None)
    _store(state)
    if any(opened):
        return "Licht und Rollläden sind wieder wie vorher."
    return random.choice(("Das Licht ist wieder wie vorher.", "Erledigt, das Licht ist wie vorher."))


# ── Gespräch ──────────────────────────────────────────────────────────

def _change(plan: dict[str, Any], text: str) -> dict[str, Any] | None:
    """„Ja, aber heller“, „ohne Radio“, „lieber blau“, „nur die Stehlampe“."""
    recipe, changed = dict(plan["recipe"]), False
    if re.search(r"\b(?:ohne|kein\w*)\s+(?:das\s+|die\s+)?(?:radio|musik)\b|\bradio\b.*\b(?:lass|an\s*lassen|nicht)\b", text, _I):
        recipe.pop("radio", None)
        changed = True
    if re.search(r"\b(?:ohne|kein\w*)\s+(?:die\s+)?(?:roll\w*|jalousie\w*|vorh\w*)\b", text, _I):
        recipe.pop("cover", None)
        changed = True
    lights = _lights()
    chosen = [x for x in lights if x["entity_id"] in plan["lights"]]
    if not recipe.get("off"):
        now = int(recipe.get("bri") or 50)
        if m := re.search(r"(\d{1,3})\s*(?:%|prozent)", text, _I):
            recipe["bri"], changed = max(1, min(100, int(m[1]))), True
        elif re.search(r"\bheller\b", text, _I):
            recipe["bri"], changed = min(100, now + 20), True
        elif re.search(r"\bdunkler\b", text, _I):
            recipe["bri"], changed = max(5, now - (10 if now <= 30 else 20)), True
        if c := next((k for k in _COLORS if re.search(rf"\b{k}(?:weiß|es|em|en)?\b", text, _I)), None):
            recipe["color"], changed = c, True
        if re.search(r"\b(?:nur|auch|lieber|sondern|statt\w*|im|in\s+der)\b", text, _I) and (named := _find(text, lights)):
            chosen = (chosen + [x for x in named if x not in chosen]) if re.search(r"\bauch\b", text, _I) else named
            changed = True
    return _plan(plan["text"], plan["mood"], recipe, chosen) if changed else None


def _offer(plan: dict[str, Any], who: str) -> str:
    with _lock:
        _pending[who] = (time.monotonic(), plan)
    what, name = describe(plan), str(plan["recipe"].get("name") or "Gern").strip()
    lead = random.choice((f"{name}, gute Idee! Mein Vorschlag: {what}.", f"{name}? Da würde ich sagen: {what}.", f"Gern. Dazu passt: {what}."))
    if plan.get("pale"):
        lead += f" {plan['pale'].capitalize()} wäre schöner, das können die Lampen dort aber nicht."
    return f"{lead} {random.choice(('Soll ich?', 'Passt das so?', 'Einverstanden?'))}"


def _last_said(person: str | None) -> str:
    from importlib import import_module
    return import_module("app.skills.004_never_mind").last_reply(person)


def _adjust(word: str, too: bool, who: str, core: Any, person: str | None, client_id: str | None) -> str | None:
    """„Mach es noch etwas heller“, gleich nachdem Erika die Stimmung eingestellt hat."""
    if word in ("hell", "dunkel") and not too:
        return None
    with _lock:
        at, plan, said = _done.get(who, (0.0, {}, ""))
    if not plan or time.monotonic() - at > ADJUST_S or plan["recipe"].get("off") or _last_said(person).strip()[:60] != said.strip()[:60]:
        return None
    better = _change(plan, "dunkler" if word in ("hell", "dunkler") else "heller")
    if not better:
        return None
    better["steps"] = [s for s in better["steps"] if s["kind"] == "light"]
    return run(better, core, person, client_id, lead=f"{'Dunkler' if better['recipe']['bri'] < plan['recipe']['bri'] else 'Heller'}: {describe(better)}.", keep_undo=True) if better["steps"] else None


_OTHER_ORDER = re.compile(r"\b(?:heizung\w*|thermostat\w*|grad|\w*roboter|\w*sauger|saug\w*|wisch\w*|timer|wecker|weck\w*|erinner\w*|termin\w*|einkaufsliste|auto|lautstärke|uhr|minuten?|stunden?)\b", _I)


def handle(text: str, person: str | None, core: Any = None, client_id: str | None = None) -> str | None:
    from app.services import premium, robot_speech
    who, t = (person or "").lower(), " ".join((text or "").split())
    with _lock:
        at, plan = _pending.pop(who, (0.0, {}))
    paused = bool(plan.pop("paused", False)) if plan else False
    if plan and time.monotonic() - at <= TTL_S and premium.has("wishes"):
        if plan.get("ask_room"):
            lights = _lights()
            named = [x for x in lights if x["is_group"]] or lights if re.search(r"\b(?:überall|alle)\b", t, _I) else _find(t, lights)
            if named and len(t.split()) <= 6:
                return _offer(_plan(plan["text"], plan["mood"], plan["recipe"], named), who)
            if _NO.match(t):
                return "Alles klar, ich lasse es so."
            if robot_speech.is_yes(t) and len(t.split()) <= 4:          # „gerne“ sagt noch nicht, wo
                with _lock:
                    _pending[who] = (time.monotonic(), plan)
                return f"Und wo? {_join([str(x['name']).strip() for x in ([x for x in lights if x['is_group']] or lights)][:4])}?"
        elif _NO.match(t) and not re.search(r"\b(?:heller|dunkler|lieber|nur|sondern|ohne)\b|\d", t, _I):
            return random.choice(("Gut, dann bleibt alles, wie es ist.", "Alles klar, ich lasse es so."))
        elif _OTHER_ORDER.search(t):                             # „Stell die Heizung auf 22 Grad“ galt als „ja, aber mit 22“
            pass
        elif len(t.split()) <= 12 and not t.endswith("?") and (better := _change(plan, t)) and better["steps"]:
            return run(better, core, person, client_id, lead=_short(better))
        elif robot_speech.is_yes(t) and len(t.split()) <= 6 or re.match(r"^\W*(?:passt|einverstanden|gute\s+idee|perfekt|so\s+machen)\b", t, _I):
            if not paused:
                return run(plan, core, person, client_id)
            if not _last_said(person).rstrip().endswith("?"):       # das Ja kann sonst einer anderen Frage gelten
                return run(plan, core, person, client_id, lead=_short(plan))
        elif t.endswith("?") and not mood_of(t):                    # kurze Zwischenfrage: Der Vorschlag steht noch
            with _lock:
                _pending[who] = (at, {**plan, "paused": True})
            return None
    if _UNDO.search(t) and premium.has("wishes") and (said := undo(bool(re.search(r"\bwieder\b|\bwie\s+vorher\b", t, _I)))):
        return said
    if (m := _ADJUST.match(t)) and premium.has("wishes") and (said := _adjust(m["w"].lower(), bool(re.search(r"\bzu\b", t, _I)), who, core, person, client_id)):
        return said
    mood = mood_of(t)
    if not mood:
        return None
    if not premium.has("wishes"):
        # „Wir schauen einen Film“ ist oft nur erzählt: ohne Lizenz nicht mit Werbung antworten
        return premium.refusal("wishes") if _ASKS.search(t) else None
    lights = _lights()
    if not lights:
        from app.services import equipment
        if not _ASKS.search(t):
            return None
        return "Home Assistant antwortet gerade nicht, deshalb erreiche ich die Lichter im Moment nicht." if equipment.home_assistant() == "weg" \
            else "Dafür bräuchte ich Lichter, die ich steuern kann, und die sind bei mir nicht eingerichtet."
    kept = (_state().get("moods") or {}).get(mood) or {}
    if mood == "frei":
        recipe = _ask_model(t)
        if not recipe:
            return "Dazu fällt mir gerade nichts Passendes ein. Filmabend, gemütlich, romantisch, Leselicht und Party kann ich aber."
    else:
        recipe = dict(kept.get("recipe") or {k: v for k, v in MOODS[mood].items() if k != "rx"})
    targets = _targets(t, mood, lights)
    if not targets:
        rooms = [str(x["name"]).strip() for x in lights if x["is_group"]] or [str(x["name"]).strip() for x in lights]
        with _lock:
            _pending[who] = (time.monotonic(), {"ask_room": True, "mood": mood, "text": t, "recipe": recipe})
        there = re.search(r"\b(?:im|in\s+der)\s+[A-ZÄÖÜ][\wäöüß-]+", t)
        lead = f"{there[0][:1].upper()}{there[0][1:]} habe ich keine Lampe." if there else "Gern."
        return f"{lead} Wo soll ich es machen? Ich kenne {_join(rooms[:3])}."
    plan = _plan(t, mood, recipe, targets)
    if not plan["steps"]:
        return "Das ist schon alles so eingestellt."
    if int(kept.get("yes") or 0) >= SURE_AFTER and kept.get("lights") == plan["lights"]:
        what = describe(plan)
        return f"Wie immer: {what}. {run(plan, core, person, client_id)}"
    return _offer(plan, who)
