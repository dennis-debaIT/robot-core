"""Werkzeuge: Erinnerung mit Bedingung anlegen bzw. löschen."""
from __future__ import annotations

import re
from typing import Any

from app.brain.tools import Tool, ToolContext

from . import service as ws


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", ".").replace("€", "").strip())
    except (TypeError, ValueError):
        return None


def _vehicle_battery(args: dict[str, Any], config: dict[str, Any]) -> list[dict[str, Any]]:
    """„Dacia Akku“, „das Auto“ → Akku-Sensor des eingerichteten Fahrzeugs. In Home Assistant heißt
    der oft nur „Batterie“, die Namenssuche fände ihn nicht."""
    name = f"{args.get('geraet') or ''} {args.get('text') or ''}".lower()
    if not re.search(r"akku|batterie|lade|geladen|voll", name):
        return []
    items = [v for v in (config.get("vehicles") or {}).get("items") or [] if isinstance(v, dict) and v.get("battery_entity")]
    hits = [v for v in items if str(v.get("label") or "").strip().lower() and str(v["label"]).strip().lower() in name]
    if not hits and len(items) == 1 and re.search(r"\b(?:auto|wagen|fahrzeug)\b", name):
        hits = items
    if len(hits) != 1:
        return []
    from app.services.homeassistant_service import HomeAssistantService
    eid = str(hits[0]["battery_entity"])
    state = HomeAssistantService().get_state(eid)
    if not state:
        return []
    if str(args.get("wert") or "").strip() in ("100", "voll", "geladen", ""):
        args.update(vergleich="über", wert="99")          # „über 100“ träte nie ein
    return [{"entity_id": eid, "name": f"{hits[0]['label']} Akku", "state": state}]


def _online(args: dict[str, Any]) -> bool | None:
    """Geht es um die Verbindung? True = wieder erreichbar, False = fällt aus."""
    from . import online
    value = str(args.get("wert") or "")
    return False if online.wants_offline(value) else True if online.wants_online(value) == "hard" else None


def _watch_online(args: dict[str, Any], text: str, person: str | None, repeat: bool, config: dict[str, Any]) -> str:
    """Solche Zustände kennt Home Assistant nicht: Ein Auftrag „ist online“ löste nie aus."""
    from app.integrations.robot_core import RobotCore
    from app.services import equipment

    from . import online
    name = str(args.get("geraet") or "")
    try:
        named = RobotCore._robots_named(name, equipment.robots(config) + equipment.robots(config, "lawn_mower"))
    except Exception:  # noqa: BLE001
        named = []
    dev = named[0] if len(named) == 1 else online.find_device(name)
    if not dev:
        return "FEHLER: Kein Gerät in Home Assistant passt zu diesem Namen."
    try:
        if not _online(args):
            minutes = online.minutes_in(str(args.get("wert") or ""))
            if online.add_gone(dev["entity_id"], dev["name"], person, minutes, repeat=repeat, text=text) == "gone":
                return f"HINWEIS: {dev['name']} ist gerade schon nicht erreichbar. Sag das der Person, ein Auftrag wurde nicht angelegt."
            return f"OK: Erika meldet sich, sobald {dev['name']} länger als {online.span(minutes)} nicht erreichbar ist. Der Auftrag steht in der App unter Aufträge."
        done = online.add(dev["entity_id"], dev["name"], person, repeat=repeat, text=text)
    except ValueError as exc:
        return f"FEHLER: {exc}"
    if done == "up":
        return f"HINWEIS: {dev['name']} ist gerade erreichbar. Sag das der Person, ein Auftrag wurde nicht angelegt."
    return f"OK: Erika meldet sich, sobald {dev['name']} wieder erreichbar ist. Der Auftrag steht in der App unter Aufträge."


def _create(args: dict[str, Any], ctx: ToolContext) -> str:
    text = " ".join(str(args.get("text") or "").split())[:160]
    if not text:
        return "FEHLER: Text der Erinnerung fehlt."
    cond = str(args.get("bedingung") or "").strip().lower()
    person = " ".join(str(args.get("fuer") or "").split()) or ctx.person_name
    repeat = str(args.get("wiederholen")).strip().lower() in ("true", "1", "ja", "yes")
    days = _num(args.get("tage")) or (30 if repeat else 7)
    from app.services.integration_config_service import IntegrationConfigService
    config = IntegrationConfigService().get_config()

    if cond == "spritpreis_unter":
        limit = _num(args.get("preis"))
        if limit is None or not 0.5 < limit < 5:
            return "FEHLER: preis in Euro pro Liter angeben, z. B. 1.99."
        prices = ws.fuel_prices(config)
        if not prices:
            return "FEHLER: Es sind keine Spritpreise eingerichtet (Admin → Fahrzeuge und Tanken)."
        hit = ws.match_fuel(str(args.get("sorte") or ""), prices)
        if not hit:
            return "FEHLER: Sorte unbekannt. Verfügbar: " + ", ".join(p["label"] for p in prices)
        if hit["price"] <= limit:
            return (f"HINWEIS: {hit['label']} kostet schon jetzt {ws._euro(hit['price'])} Euro — "
                    "das ist bereits unter der Grenze. Sag das der Person statt einen Wächter anzulegen.")
        params = {"fuel": hit["key"], "fuel_label": hit["label"], "max": limit}
        kind = "fuel_below"
    elif cond == "geraet_fertig":
        name = ws._norm(args.get("geraet"))
        devs = [d for d in (config.get("appliances") or {}).get("devices") or [] if d.get("enabled", True)]
        hits = [d for d in devs if name and (name in ws._norm(d.get("name")) or ws._norm(d.get("name")) in name)]
        if not devs:
            return ("FEHLER: Es sind keine Haushaltsgeräte mit Fertig-Erkennung eingerichtet "
                    "(Admin → Benachrichtigungen → Haushaltsgeräte).")
        if len(hits) != 1:
            return "FEHLER: Welches Gerät? Verfügbar: " + ", ".join(d["name"] for d in devs)
        params = {"appliance_id": hits[0]["id"], "name": hits[0]["name"]}
        kind = "appliance_done"
    elif cond == "zustand" and _online(args) is not None:
        return _watch_online(args, text, person, repeat, config)
    elif cond == "zustand":
        found = _vehicle_battery(args, config) or ws.find_entity(str(args.get("geraet") or ""))
        if not found:
            return "FEHLER: Kein Gerät in Home Assistant passt zu diesem Namen."
        if len(found) > 1 and len({f["name"] for f in found}) > 1:
            return "FEHLER: Mehrere Geräte passen, bitte genauer: " + ", ".join(f["name"] for f in found[:8])
        ent = found[0]
        op = {"unter": "lt", "kleiner": "lt", "ueber": "gt", "über": "gt", "größer": "gt"}.get(
            str(args.get("vergleich") or "").strip().lower(), "is")
        value = str(args.get("wert") or "").strip()
        if not value:
            return "FEHLER: wert fehlt (z. B. 'offen', 'aus' oder eine Zahl)."
        if re.search(r"\b(?:zu\s*hause|home|daheim|anwesend|weg|abwesend)\b", value, re.IGNORECASE) and str(ent["entity_id"]).split(".")[0] not in ("person", "device_tracker", "binary_sensor", "group", "input_boolean"):
            return (f"FEHLER: {ent['name']} meldet nicht, wer zu Hause ist. Dafür braucht es einen Personen- oder Standortsensor in Home Assistant. "
                    "Biete stattdessen eine Erinnerung zu einer Uhrzeit an.")
        params = {"entity_id": ent["entity_id"], "name": ent["name"], "op": op}
        if op in ("lt", "gt"):
            n = _num(re.sub(r"[^0-9,.\-]", "", value))
            if n is None:
                return "FEHLER: Für 'unter'/'über' bitte eine Zahl als wert."
            params.update(value=n, value_label=value)
        else:
            states, label = ws.state_words(value)
            params.update(value=value, value_label=label, states=sorted(states))
        if ws._entity_hit(ent["state"], params):
            return f"HINWEIS: {ent['name']} ist schon jetzt so ({ent['state'].get('state')}). Sag das der Person."
        kind = "entity"
    elif cond == "wetter":
        what = ws._norm(args.get("wetter"))
        what = {"nachtfrost": "frost", "glätte": "frost", "glaette": "frost", "regnet": "regen",
                "gewitter": "regen", "wind": "sturm", "heiss": "hitze", "heiß": "hitze"}.get(what, what)
        if what not in ws._WEATHER_LABELS:
            return "FEHLER: wetter muss frost, regen, schnee, sturm oder hitze sein."
        params = {"cond": what}
        lim = _num(args.get("grenze"))
        if lim is not None and what in ("frost", "hitze", "sturm"):
            params["limit"] = lim
        kind = "weather"
    else:
        return "FEHLER: bedingung muss 'spritpreis_unter', 'geraet_fertig', 'zustand' oder 'wetter' sein."
    try:
        r = ws.create(kind, params, text, person, days, repeat=repeat)
    except ValueError as exc:
        return f"FEHLER: {exc}"
    who = f" für {person}" if person else ""
    how = "Jedes Mal, wenn" if repeat else "Sobald"
    extra = " Wetter prüft Erika jeden Nachmittag für den nächsten Tag." if kind == "weather" else ""
    return (f"OK: Auftrag angelegt{who}: {how} {ws.describe(kind, params)}, meldet Erika sich mit „{text}“ "
            f"(läuft bis {r['expires'].astimezone():%d.%m.}). Er steht in der App unter Aufträge.{extra}")


def _delete(args: dict[str, Any], ctx: ToolContext) -> str:
    gone = ws.cancel(str(args.get("was") or ""))
    if not gone:
        return "FEHLER: Kein aktiver Wächter passt dazu."
    return "OK: Gelöscht: " + ", ".join(f"„{g}“" for g in gone)


def tools(config: dict[str, Any]) -> list[Tool]:
    if not (config.get("watches") or {}).get("enabled", True):
        return []
    return [
        Tool(
            name="erinnern_wenn", label="Erinnerungen mit Bedingung",
            description=("Auftrag: Erika meldet sich (Handy + Display), sobald eine Bedingung eintritt statt zu einer "
                         "Uhrzeit: 'sag Bescheid, wenn Diesel unter 1,90 fällt', 'melde dich, wenn die Waschmaschine "
                         "fertig ist', 'wenn das Garagentor offen ist', 'wenn der Saugroboter wieder online ist' (zustand, wert 'online'), 'wenn die Kamera offline geht' (zustand, wert 'offline'), 'wenn der Dacia voll geladen ist' (zustand, geraet 'Dacia Akku', vergleich 'über', wert '99'), 'wenn die Temperatur im Gewächshaus unter "
                         "5 Grad fällt', 'warn mich, wenn es nachts Frost gibt' (wetter). Bei 'immer wenn' / "
                         "'jedes Mal' wiederholen=true."),
            parameters={"properties": {
                "text": {"type": "string", "description": "Woran erinnert werden soll, z. B. 'tanken' oder 'Wäsche aufhängen'"},
                "bedingung": {"type": "string", "enum": ["spritpreis_unter", "geraet_fertig", "zustand", "wetter"]},
                "wetter": {"type": "string", "enum": ["frost", "regen", "schnee", "sturm", "hitze"],
                           "description": "Bei wetter: was in der Vorhersage für morgen auftauchen soll"},
                "grenze": {"type": "number", "description": "Bei wetter optional: Grad (frost/hitze) oder km/h (sturm)"},
                "wiederholen": {"type": "boolean", "description": "true = jedes Mal melden statt nur einmal"},
                "sorte": {"type": "string", "description": "Bei spritpreis_unter: Diesel, E5 oder E10"},
                "preis": {"type": "number", "description": "Bei spritpreis_unter: Euro pro Liter, z. B. 1.89"},
                "geraet": {"type": "string", "description": "Bei geraet_fertig/zustand: Name wie die Person ihn nennt"},
                "vergleich": {"type": "string", "enum": ["ist", "unter", "über"], "description": "Bei zustand"},
                "wert": {"type": "string", "description": "Bei zustand: z. B. 'offen', 'aus', 'zuhause' oder eine Zahl"},
                "fuer": {"type": "string", "description": "Name der Person, falls nicht die sprechende"},
                "tage": {"type": "number", "description": "Laufzeit in Tagen: Standard 7 (wiederholend 30), höchstens 30 (wiederholend 365)"},
            }},
            required=("text", "bedingung"), run=_create,
        ),
        Tool(
            name="waechter_loeschen", label="Erinnerungen mit Bedingung löschen",
            description="Beendet einen laufenden Auftrag (Erinnerung mit Bedingung), z. B. 'tanken', 'Frost' oder 'alle'.",
            parameters={"properties": {"was": {"type": "string", "description": "Text oder Bedingung, oder 'alle'"}}},
            required=("was",), run=_delete,
        ),
    ]
