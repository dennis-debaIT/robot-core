"""Messende Steckdosen in Home Assistant finden. Eingerichtet werden muss nichts: Ein Gerät mit Schalter und Leistungssensor ist eine.

Zähler, Wechselrichter, Speicher, Wallbox und das Balkonkraftwerk messen auch Watt, sind aber keine Verbraucher und fallen heraus."""
from __future__ import annotations

import os
import re
import time
from typing import Any

_I = re.IGNORECASE
KINDS = ("cool", "program", "always", "heat", "other")
_KIND = (
    ("cool", re.compile(r"kühl(?!er\b)|kuehl(?!er\b)|gefrier|tiefkühl|eisschrank|\btk\b|eistruhe|fridge|freezer", _I)),
    ("program", re.compile(r"wasch|trockner|spülmaschine|spuelmaschine|geschirrsp|washer|dryer|dishwasher", _I)),
    ("heat", re.compile(r"backofen|\bofen\b|\bherd\b|bügel|glätteisen|lockenstab|heizlüfter|heizstrahler|heizkissen|heizdecke|waffeleisen|raclette|fritt?eu?se|airfryer|lötkolben|lötstation|toaster|\bgrill|kontaktgrill|elektrogrill", _I)),
    ("always", re.compile(r"router|fritz|repeater|\bserver|\bnas\b|modem|netzwerk|aquarium|terrarium|umwälz|zirkulation|\bhub\b|raspberry", _I)),
)
_NOT = re.compile(r"solar|photovolt|\bpv\b|wechselrichter|inverter|balkonkraft|stromz[äa]e?hler|smart.?meter|hausanschluss|wallbox|speicher|batterie|battery|akku|dongle|netzbezug|einspeis|ladeleistung|charg", _I)
_TAIL = re.compile(r"[\s_\-:]*\b(?:aktuelle[rs]?|momentane?|current|active|total)?[\s_\-]*(?:wirkleistung|leistungsaufnahme|leistung|power(?:\s+consumption)?|stromverbrauch|verbrauch|watt)(?:\s+\d)?\s*$", _I)
_SIDE = re.compile(r"(?:^|_)(?:led|child_lock|kindersicherung|lock|overload\w*|auto_(?:on|off)\w*|power_on\w*|startup\w*|indicator|anzeige|update|firmware|inching|cloud)(?:_|$)", _I)
_GENERIC = re.compile(r"steckdose\w*|zwischenstecker|\bsmart\b|\bplugs?\b|socket|shelly|tasmota|nous|\btapo\b|\bkasa\b|tp.?link|sonoff|outlet|energy|meter|strommess\w*|mess\w*|\bneue?r?\b|\b(?:küche|wohnzimmer|schlafzimmer|bad|badezimmer|flur|keller|büro|garage|garten|kinderzimmer|esszimmer|terrasse|balkon|dachboden|hauswirtschaftsraum)\b"
                      r"|\b(?=\w*\d)\w+\b", _I)
_QUICK = re.compile(r"bügel|eisen|lockenstab|löt|toaster", _I)
CACHE_S = 10 * 60
_cache: dict[str, Any] = {"at": -1e9, "key": None, "data": {}}


def kind_of(name: str) -> str:
    return next((k for k, rx in _KIND if rx.search(name or "")), "other")


def limit_of(name: str) -> int:
    """Nach so vielen Stunden fragt Erika nach, wenn nichts anderes eingestellt ist."""
    return 1 if _QUICK.search(name or "") else 3


def _hours(value: Any) -> int:
    try:
        return max(0, min(12, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def normalize_config(section: dict[str, Any]) -> dict[str, Any]:
    section["enabled"] = bool(section.get("enabled", True))
    section["alerts"] = bool(section.get("alerts", True))
    devices = {}
    for entity, d in (section.get("devices") or {}).items() if isinstance(section.get("devices"), dict) else []:
        if not isinstance(d, dict) or not re.fullmatch(r"sensor\.[a-z0-9_]{1,200}", str(entity)):
            continue
        devices[entity] = {"name": " ".join(str(d.get("name") or "").split())[:60],
                           "kind": d.get("kind") if d.get("kind") in KINDS else "",
                           "watch": bool(d.get("watch", True)),
                           "hours": _hours(d.get("hours")),          # 0 = üblich für das Gerät
                           "since": str(d.get("since") or "")[:32]}
    section["devices"] = dict(list(devices.items())[:60])
    return section


def watt(state: dict[str, Any] | None) -> float | None:
    from app.services import power_history as ph
    x = ph.num((state or {}).get("state"))
    return None if x is None else x * ph.scale(((state or {}).get("attributes") or {}).get("unit_of_measurement"))


def _taken(cfg: dict[str, Any]) -> set[str]:
    """Sensoren, die schon für das ganze Haus, die Anlage oder ein Auto stehen."""
    out = {str(v) for v in ((cfg.get("pv") or {}).get("sensors") or {}).values() if isinstance(v, str)}
    out |= {str(s.get("entity_id")) for s in (cfg.get("energy") or {}).get("sensors") or [] if isinstance(s, dict) and s.get("role") in ("grid", "pv", "solar", "battery")}
    for v in (cfg.get("vehicles") or {}).get("items") or []:
        out |= {str(x) for x in v.values() if isinstance(x, str) and x.startswith("sensor.")} if isinstance(v, dict) else set()
    return {x for x in out if "." in x}


def _devices(ha: Any, entities: list[str]) -> dict[str, dict[str, Any]]:
    """Sensor → Gerät, dessen Schalter und Name. Die Zuordnung kennt nur das Template von Home Assistant."""
    safe = [e for e in entities if re.fullmatch(r"sensor\.[a-z0-9_]+", e)]
    key = tuple(safe)
    if _cache["key"] == key and time.monotonic() - _cache["at"] < CACHE_S:
        return _cache["data"]
    if not safe:
        return {}
    rows = ha._post("/template", {"template": "[{% for e in " + repr(safe) + " %}{% set d = device_id(e) %}{% if d %}"
                                  "{{ [e, d, device_entities(d) | select('match', '^switch[.]') | list, device_attr(d, 'name_by_user') or device_attr(d, 'name')] | tojson }},"
                                  "{% endif %}{% endfor %}null]"})
    if not isinstance(rows, list):
        return _cache["data"] if _cache["key"] == key else {}
    data = {str(r[0]): {"device": str(r[1]), "switches": [str(x) for x in r[2] or []], "label": str(r[3] or "")} for r in rows if isinstance(r, list) and len(r) == 4}
    _cache.update(at=time.monotonic(), key=key, data=data)
    return data


def _switch(entity: str, switches: list[str]) -> str:
    """Der Schalter zu diesem Sensor. Steckdosenleisten haben mehrere, dazu kommen LED und Kindersicherung."""
    main = [s for s in switches if not _SIDE.search(s.split(".", 1)[1])]
    own = entity.split(".", 1)[1]
    return max(main, key=lambda s: (len(os.path.commonprefix([own, s.split(".", 1)[1]])), -len(s)), default="")


def plugs(cfg: dict[str, Any], states: list[dict[str, Any]], ha: Any) -> list[dict[str, Any]]:
    section = cfg.get("plugs") or {}
    if not section.get("enabled", True):
        return []
    own, taken = section.get("devices") or {}, _taken(cfg)
    machines = {str(d.get("power_entity")): str(d.get("name")) for d in (cfg.get("appliances") or {}).get("devices") or [] if isinstance(d, dict) and d.get("power_entity")}
    by_id = {str(s.get("entity_id")): s for s in states or []}
    cand = []
    for entity, s in by_id.items():
        a = s.get("attributes") or {}
        if entity.startswith("sensor.") and str(a.get("unit_of_measurement") or "").lower() in ("w", "kw") and a.get("device_class", "power") == "power":
            cand.append(entity)
    info = _devices(ha, sorted(cand))
    blocked = {info[e]["device"] for e in taken if e in info}
    found: dict[str, list[dict[str, Any]]] = {}
    for entity in cand:
        i, chosen = info.get(entity) or {}, entity in own or entity in machines
        friendly = str((by_id[entity].get("attributes") or {}).get("friendly_name") or entity.split(".", 1)[1].replace("_", " "))
        if not chosen and (entity in taken or not i or i["device"] in blocked or _NOT.search(f"{entity.replace('_', ' ')} {friendly} {i['label']}")):
            continue
        switch = _switch(entity, i.get("switches") or [])
        if not chosen and not switch:
            continue
        d = own.get(entity) or {}
        raw = machines.get(entity) or _TAIL.sub("", friendly).strip() or i.get("label") or friendly
        name = d.get("name") or raw
        found.setdefault(i.get("device") or entity, []).append({
            "id": entity, "name": name, "kind": d.get("kind") or kind_of(name), "switch": switch, "watch": d.get("watch", True), "since": d.get("since") or "",
            "limit": d.get("hours") or limit_of(name), "changed": by_id[entity].get("last_changed"),
            "named": bool(d.get("name") or machines.get(entity)) or kind_of(raw) != "other" or len(re.sub(r"[\W_]+", "", _GENERIC.sub("", raw))) >= 3,
            "watt": watt(by_id[entity]), "on": {"on": True, "off": False}.get(str((by_id.get(switch) or {}).get("state"))), "off_since": (by_id.get(switch) or {}).get("last_changed"),
            # Sensor und Schalter weg: die Steckdose selbst antwortet nicht mehr
            "lost": str(by_id[entity].get("state")) == "unavailable" and str((by_id.get(switch) or {"state": "unavailable"}).get("state")) == "unavailable",
            "chosen": chosen})
    out = []
    for rows in found.values():
        switches = {r["switch"] for r in rows}
        if len(rows) > len(switches):              # mehrere Watt-Werte an einem Schalter: der kürzeste Name ist der Hauptwert
            rows = [r for sw in switches for r in sorted((x for x in rows if x["switch"] == sw), key=lambda x: (not x["chosen"], len(x["id"])))[:1]]
        out += rows
    return sorted(out, key=lambda r: r["name"].lower())


_DER = r"(?:schrank|trockner|fernseher|router|server|computer|pc|spüler|drucker|kocher|herd|ofen|boiler|lüfter|automat|entfeuchter|receiver|verstärker|repeater|beamer|tv|nas|whirlpool|toaster|grill|kolben|strahler|stab)"
_DIE = r"(?:truhe|\btk|maschine|kombi|kombination|lampe|pumpe|box|anlage|konsole|station|sauna|matte|decke|heizung|fritte\w*|playstation|xbox|mikrowelle|leuchte|heizplatte|fritt?eu?se|decke)"
_DAS = r"(?:aquarium|terrarium|gerät|radio|notebook|laptop|ladegerät|licht|eisen|raclette|kissen)"


def article(name: str) -> str:
    """„der“, „die“, „das“ oder leer, wenn es sich nicht sagen lässt („Ecke“)."""
    first = head(name)
    return next((a for a, rx in (("der", _DER), ("die", _DIE), ("das", _DAS)) if re.search(rx + r"$", first, _I)), "")


def head(name: str) -> str:
    """Das Gerätewort: „Alte TK Keller“ → „TK“, „3D Drucker“ → „Drucker“"""
    words = [w for w in re.split(r"[\s_]+", name or "") if w]
    known = re.compile(rf"(?:{_DER}|{_DIE}|{_DAS})$", _I)
    return next((w for w in words[:3] if known.search(w)), words[0] if words else "")


def the(name: str, start: bool = True) -> str:
    a = article(name)
    if a:                                       # „die alte TK“, nicht „die Alte TK“
        name = re.sub(r"^(?:Alte|Neue|Große|Kleine|Zweite|Erste)[rs]?(?=\s)", lambda m: m[0].lower(), name)
    return f"{a.capitalize() if start else a} {name}" if a else name


def it(name: str) -> str:
    return {"der": "er", "die": "sie", "das": "es"}.get(article(name), "es")
