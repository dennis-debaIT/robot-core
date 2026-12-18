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


def _create(args: dict[str, Any], ctx: ToolContext) -> str:
    text = " ".join(str(args.get("text") or "").split())[:160]
    if not text:
        return "FEHLER: Text der Erinnerung fehlt."
    cond = str(args.get("bedingung") or "").strip().lower()
    person = " ".join(str(args.get("fuer") or "").split()) or ctx.person_name
    days = _num(args.get("tage")) or 7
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
    elif cond == "zustand":
        found = ws.find_entity(str(args.get("geraet") or ""))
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
    else:
        return "FEHLER: bedingung muss 'spritpreis_unter', 'geraet_fertig' oder 'zustand' sein."
    try:
        r = ws.create(kind, params, text, person, days)
    except ValueError as exc:
        return f"FEHLER: {exc}"
    who = f" für {person}" if person else ""
    return (f"OK: Wächter angelegt{who}: Sobald {ws.describe(kind, params)}, erinnert Erika an „{text}“ "
            f"(läuft bis {r['expires'].astimezone():%d.%m.}).")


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
            description=("Erinnert, sobald eine Bedingung eintritt statt zu einer Uhrzeit: 'sag Bescheid, wenn Diesel "
                         "unter 1,90 fällt', 'erinnere mich, wenn die Waschmaschine fertig ist', 'wenn das "
                         "Garagentor offen ist', 'wenn die Temperatur im Gewächshaus unter 5 Grad fällt'."),
            parameters={"properties": {
                "text": {"type": "string", "description": "Woran erinnert werden soll, z. B. 'tanken' oder 'Wäsche aufhängen'"},
                "bedingung": {"type": "string", "enum": ["spritpreis_unter", "geraet_fertig", "zustand"]},
                "sorte": {"type": "string", "description": "Bei spritpreis_unter: Diesel, E5 oder E10"},
                "preis": {"type": "number", "description": "Bei spritpreis_unter: Euro pro Liter, z. B. 1.89"},
                "geraet": {"type": "string", "description": "Bei geraet_fertig/zustand: Name wie die Person ihn nennt"},
                "vergleich": {"type": "string", "enum": ["ist", "unter", "über"], "description": "Bei zustand"},
                "wert": {"type": "string", "description": "Bei zustand: z. B. 'offen', 'aus', 'zuhause' oder eine Zahl"},
                "fuer": {"type": "string", "description": "Name der Person, falls nicht die sprechende"},
                "tage": {"type": "number", "description": "Wie lange gewartet wird, Standard 7, höchstens 30"},
            }},
            required=("text", "bedingung"), run=_create,
        ),
        Tool(
            name="waechter_loeschen", label="Erinnerungen mit Bedingung löschen",
            description="Löscht einen aktiven Wächter (Erinnerung mit Bedingung), z. B. 'tanken' oder 'alle'.",
            parameters={"properties": {"was": {"type": "string", "description": "Text oder Bedingung, oder 'alle'"}}},
            required=("was",), run=_delete,
        ),
    ]
