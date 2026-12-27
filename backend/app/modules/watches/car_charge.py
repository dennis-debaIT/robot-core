"""Vorgemerktes Laden: „Lade das Auto bis 80 Prozent, sobald das Kabel steckt.“

Ein Auftrag für den ganzen Vorgang: auf Kabel (und Uhrzeit) warten, starten, bei der Grenze stoppen. Gemeldet wird erst das Ende
oder wenn etwas nicht klappt. ``params``: vehicle_id, name, start, stop, pct (None = voll), at (None = sofort)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

KIND = "car_charge"
DAYS_VALID = 3
PATIENCE = timedelta(minutes=15)        # Hersteller-Clouds melden oft erst nach Minuten


def _num(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def goal(p: dict[str, Any]) -> str:
    return f"bis {p['pct']} Prozent" if p.get("pct") else "voll"


def describe(p: dict[str, Any]) -> str:
    text = f"das Kabel vom {p.get('name')} steckt"
    if p.get("at"):
        from .service import _local_now
        at = datetime.fromisoformat(p["at"]).astimezone(_local_now().tzinfo)
        text += f" (ab {at:%d.%m.} {at:%H:%M} Uhr)"
    return text


def pending(vehicle_id: str) -> dict[str, Any] | None:
    from .service import active
    return next((w for w in active() if w["kind"] == KIND and w["params"].get("vehicle_id") == vehicle_id), None)


def drop(vehicle_id: str) -> bool:
    from .service import active, cancel_id
    return any([cancel_id(w["id"]) for w in active() if w["kind"] == KIND and w["params"].get("vehicle_id") == vehicle_id])


def plan(vehicle: dict[str, Any], label: str, pct: int | None, at: datetime | None, person: str | None) -> datetime:
    """Vormerken; ein älterer Auftrag für dasselbe Auto wird ersetzt. → gültig bis"""
    from .service import create
    pct = pct if pct and pct < 100 else None
    params = {"vehicle_id": vehicle.get("id"), "name": label, "start": str(vehicle.get("start_charging_button_entity") or "").strip(),
              "stop": str(vehicle.get("stop_charging_button_entity") or "").strip(), "pct": pct, "at": at.astimezone(timezone.utc).isoformat() if at else None}
    ahead = max(0.0, (at - datetime.now(at.tzinfo)).total_seconds() / 86400) if at else 0.0
    old = pending(vehicle.get("id"))
    made = create(KIND, params, f"{label} {goal(params)} laden", person, days=DAYS_VALID + ahead)
    if old:
        from .service import cancel_id
        cancel_id(old["id"])
    return made["expires"]


def _press(entity: str, label: str) -> bool:
    from .service import _run_action
    return _run_action({"type": "button", "entity_id": entity, "label": label}).endswith("erledigt")


def check(w: dict[str, Any], config: dict[str, Any]) -> int:
    from app.modules.vehicles.service import VehicleService, is_unplugged
    from .service import _fire, _note
    p, st, now = w["params"], dict(w.get("state") or {}), _utc()
    car = next((v for v in VehicleService().list_vehicles(config).get("vehicles") or [] if v.get("id") == p["vehicle_id"]), None)
    if car is None:
        return 0
    level, plug = _num((car.get("battery") or {}).get("state")), (car.get("plug") or {}).get("state")
    loading = VehicleService._is_charging_state((car.get("charging") or {}).get("state") or "")
    said = f"aktuell {round(level)} %" if level is not None else None
    pct = p.get("pct")
    at_level = f" bei {round(level)} Prozent" if level is not None else ""

    if st.get("phase") != "charge":
        if p.get("at") and now < datetime.fromisoformat(p["at"]):
            return 0
        # Ohne Stecker-Sensor zählt die Uhrzeit allein; „unbekannt“ heißt warten
        if not loading and plug is not None and not VehicleService._is_plug_connected_state(plug):
            _note(w, "Kabel steckt nicht" if is_unplugged(plug) else said)
            return 0
        if pct and level is not None and level >= pct:
            return _end(w, loading, p, f"der Akku steht schon{at_level}")
        # Erst merken, dann drücken: So wird nach einem Neustart nie doppelt gestartet
        _note(w, said, state={"phase": "charge", "since": now.isoformat(), "seen": loading, "tries": 1})
        from .service import keep_until
        keep_until(w["id"], now + timedelta(days=2))
        if not loading and not _press(p["start"], "Laden starten"):
            return _fire(w, "das Kabel steckt, aber Home Assistant hat den Startbefehl nicht angenommen. Bitte starte selbst")
        return 0

    if pct and level is not None and level >= pct:
        return _end(w, loading, p, f"der Akku steht{at_level}")
    if loading:
        if not pct:
            return _fire(w, "das Kabel steckt und das Laden läuft")
        if not st.get("seen") or st.get("quiet"):
            st = {**st, "seen": True, "quiet": None}
        _note(w, said, state=st)
        return 0
    if not st.get("quiet"):
        _note(w, said, state={**st, "quiet": now.isoformat()})
        return 0
    if now - datetime.fromisoformat(st["quiet"]) < PATIENCE:
        return 0
    if st.get("seen"):
        why = "das Kabel wurde gezogen" if is_unplugged(plug) else "das Laden hat aufgehört"
        return _fire(w, f"{why}{', der Akku steht' + at_level if at_level else ''}")
    if is_unplugged(plug):                       # nie geladen und wieder abgezogen: weiter auf das Kabel warten
        _note(w, "Kabel steckt nicht", state={})
        return 0
    if st.get("tries", 1) < 2:
        _note(w, said, state={**st, "tries": 2, "quiet": now.isoformat()})
        _press(p["start"], "Laden starten")
        return 0
    return _fire(w, "das Kabel steckt, aber das Auto lädt auch nach zwei Versuchen nicht. Bitte schau nach Kabel und Wallbox")


def _end(w: dict[str, Any], loading: bool, p: dict[str, Any], text: str) -> int:
    from .service import _fire
    if not loading:
        return _fire(w, text)
    return _fire(w, f"{text}, ich habe das Laden gestoppt" if _press(p["stop"], "Laden stoppen") else f"{text}, aber das Stoppen hat nicht geklappt. Bitte stoppe selbst")
