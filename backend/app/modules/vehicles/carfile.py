"""Auto-Akte (Erika Plus): TÜV, Inspektion, Reifen und Versicherung für jedes Auto, auch für alte ohne Verbindung zu Home Assistant.

Die Angaben liegen in ``system_state`` und nicht in der Konfiguration: Sprache, App und Display ändern sie auch, und eine offene
Admin-Seite würde sie beim Speichern sonst zurücksetzen. Fällig wird nur, was jemand eingetragen hat. Ein Hinweis steht auf der
Startseite, bis er beantwortet ist, und geht einmal als Meldung raus, an alle oder nur an die Person, die sich kümmert.
Spritkosten gibt es bewusst nicht: Das trägt auf Dauer niemand ein."""
from __future__ import annotations

import re
import threading
from datetime import date, datetime, timedelta
from typing import Any

FEATURE = "car_file"
KEY = "vehicle_file"
ENTITY = "vehicle_file"
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
TYRES = {"summer": "Sommerreifen", "winter": "Winterreifen", "all": "Ganzjahresreifen"}
# Die ersten drei Zeichen der FIN nennen den Hersteller. Das Modell steht nur beim VW-Konzern lesbar darin (Stelle 7 und 8).
# Andere Hersteller brauchen gekaufte Tabellen, und das Modelljahr an Stelle 10 benutzen viele nicht: Das wird nicht geraten.
_MAKERS = {
    "Alfa Romeo": "ZAR", "Audi": "WAU WA1 WUA TRU", "BMW": "WBA WBS WBY WBX 5UX 4US", "BYD": "LGX LC0", "Chevrolet": "KL1 1G1",
    "Citroën": "VF7 VR7", "Dacia": "UU1", "Daihatsu": "JDA", "DS": "VR1", "Ferrari": "ZFF", "Fiat": "ZFA", "Ford": "WF0 NM0 1FA 1FM 1FT",
    "Honda": "JHM JHL SHH SHS NLA", "Hyundai": "KMH TMA NLH MAL", "Iveco": "ZCF", "Jaguar": "SAJ", "Jeep": "1C4 1J4 1J8", "Kia": "KNA KNE U5Y U6Y",
    "Lamborghini": "ZHW", "Lancia": "ZLA", "Land Rover": "SAL", "Lexus": "JTH JTJ", "MAN": "WMA", "Maserati": "ZAM", "Mazda": "JMZ JM1",
    "Mercedes-Benz": "WDB WDD WDC WDF W1K W1N W1V 4JG", "MG": "LSJ", "MINI": "WMW", "Mitsubishi": "JMB JMY XMC", "Nissan": "JN1 SJN VSK",
    "Opel": "W0L W0V", "Peugeot": "VF3 VR3", "Polestar": "LPS", "Porsche": "WP0 WP1", "Renault": "VF1", "Saab": "YS3", "Seat": "VSS",
    "Škoda": "TMB", "Smart": "WME", "Subaru": "JF1 JF2", "Suzuki": "TSM JSA", "Tesla": "5YJ 7SA LRW XP7", "Toyota": "JTD JTE JTM JTN SB1 NMT VNK",
    "Volkswagen": "WVW WVG WV1 WV2 3VW 1VW", "Volvo": "YV1 YV4 LYV",
}
_WMI = {code: name for name, codes in _MAKERS.items() for code in codes.split()}
_MODELS = {          # nur Codes, die zu einem einzigen Modell gehören
    "Volkswagen": {"1K": "Golf", "AU": "Golf 7", "CD": "Golf 8", "3C": "Passat", "3B": "Passat", "5N": "Tiguan", "6R": "Polo", "9N": "Polo", "AW": "Polo",
                   "AA": "up!", "1T": "Touran", "5T": "Touran", "A1": "T-Roc", "E1": "ID.3", "2K": "Caddy"},
    "Škoda": {"1Z": "Octavia", "5E": "Octavia", "NX": "Octavia", "3T": "Superb", "3V": "Superb", "NJ": "Fabia", "PJ": "Fabia", "NS": "Kodiaq",
              "NU": "Karoq", "5L": "Yeti", "NF": "Citigo"},
    "Audi": {"8P": "A3", "8V": "A3", "8E": "A4", "8K": "A4", "4F": "A6", "8X": "A1", "GB": "A1", "8U": "Q3", "F3": "Q3", "8R": "Q5", "FY": "Q5", "4L": "Q7"},
    "Seat": {"1P": "Leon", "6J": "Ibiza", "6L": "Ibiza"},
}
KINDS = ("tuv", "service", "tyres", "insurance")
TUV_MONTHS = 24
TUV_FIRST_MONTHS = 36
SERVICE_WARN_KM = 1000
INSURANCE_WARN_DAYS = 30
LATER_DAYS = 7
TELL_HOURS = range(9, 20)

_lock = threading.RLock()
_checked = {"hour": ""}


class CarFileError(ValueError):
    pass


# ── Autos ───────────────────────────────────────────────────────────────────

def connected(item: dict[str, Any]) -> bool:
    """Liefert Home Assistant irgendeinen Wert zu diesem Auto?"""
    return any(str(v or "").strip() for k, v in item.items() if k.endswith("_entity"))


def plain(item: dict[str, Any]) -> bool:
    """Ein Auto ohne Verbindung. „Fahrzeug 1“ ohne alles ist nur ein leeres Formular."""
    label = str(item.get("label") or "").strip()
    return bool(label) and not connected(item) and not re.fullmatch(r"Fahrzeug \d+", label)


def items(config: dict[str, Any]) -> list[dict[str, Any]]:
    from app.services import equipment
    return [v for v in equipment.cars(config) if v.get("id") and (connected(v) or plain(v))]


def persons() -> list[dict[str, Any]]:
    from app.database.db import get_connection
    with get_connection() as conn:
        return [{"id": int(r["id"]), "name": str(r["name"])} for r in conn.execute("SELECT id, name FROM persons ORDER BY name").fetchall()]


# ── Speichern ───────────────────────────────────────────────────────────────

def files() -> dict[str, dict[str, Any]]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        data = read_state(conn, KEY, {}) or {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _write(vehicle_id: str, change: dict[str, Any]) -> dict[str, Any]:
    from app.database.db import get_connection, read_state, write_state
    with _lock, get_connection() as conn:
        data = read_state(conn, KEY, {}) or {}
        data[vehicle_id] = {k: v for k, v in {**(data.get(vehicle_id) or {}), **change}.items() if v not in (None, "", {})}
        write_state(conn, KEY, data)
        return data[vehicle_id]


def _today() -> date:
    from app.services.situation_service import now_local
    return now_local().date()


def _month(value: Any) -> str:
    text = str(value or "").strip()
    m = re.fullmatch(r"(20\d\d)-(\d{1,2})", text)
    y, mon = (int(m[1]), int(m[2])) if m else (0, 0)
    if not m and (m := re.fullmatch(r"(\d{1,2})[./](20\d\d)", text)):
        y, mon = int(m[2]), int(m[1])
    if not 1 <= mon <= 12:
        raise CarFileError("Bitte Monat und Jahr angeben, zum Beispiel 03/2027.")
    return f"{y}-{mon:02d}"


def _whole(value: Any, lo: int, hi: int, what: str) -> int:
    try:
        n = int(str(value).replace(".", "").strip())
    except ValueError:
        n = lo - 1
    if not lo <= n <= hi:
        raise CarFileError(f"{what}: Bitte eine Zahl zwischen {lo} und {hi} angeben.")
    return n


def _deadline(value: Any) -> str:
    m = re.fullmatch(r"(\d{1,2})\.\s*(\d{1,2})\.?", str(value).strip())
    try:
        day = date(2027, int(m[2]), int(m[1])) if m else None
    except ValueError:
        day = None
    if day is None:
        raise CarFileError("Bitte Tag und Monat angeben, zum Beispiel 30.11.")
    return f"{day.day}.{day.month}."


def maker(vin: str) -> str | None:
    return _WMI.get(vin[:3]) if len(vin) == 17 else None


def model(vin: str) -> str | None:
    if vin.startswith("UU1DBG"):
        return "Spring"
    if maker(vin) == "Opel" and vin[3] == "P":    # gemeinsame Bauart: Stelle 6 nennt die Karosserie
        return {"6": "Astra J", "8": "Astra J Kombi", "9": "Zafira Tourer"}.get(vin[5])
    return _MODELS.get(maker(vin) or "", {}).get(vin[6:8])


def _known(f: dict[str, Any]) -> dict[str, str | None]:
    """Marke und Modell aus HSN/TSN und FIN. Die FIN kennt manchmal die Baureihe („Astra J“), HSN/TSN fast jedes Auto."""
    from app.modules.vehicles import car_types
    vin, kind = str(f.get("vin") or ""), car_types.lookup(f.get("hsn") or "", f.get("tsn") or "") or {}
    return {"make": kind.get("make") or maker(vin), "model": model(vin) or kind.get("model")}


def _vin(value: Any, old_car: bool) -> str:
    text = re.sub(r"[\s\-*]", "", str(value)).upper()
    if len(text) == 17:                           # I, O und Q kommen nie vor, abgetippt werden sie trotzdem
        text = text.replace("O", "0").replace("Q", "0").replace("I", "1")
    if not re.fullmatch(r"[A-Z0-9]{17}" if not old_car else r"[A-Z0-9]{4,17}", text):
        raise CarFileError("Die FIN hat 17 Zeichen, nur Buchstaben und Ziffern. Sie steht im Fahrzeugschein im Feld E.")
    return text


def _year(value: Any) -> int:
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}", text) or not 1900 <= int(text) <= _today().year + 1:
        raise CarFileError("Baujahr: Bitte ein Jahr mit vier Ziffern angeben, zum Beispiel 2014.")
    return int(text)


def _first_reg(value: Any) -> str:
    """„14.03.2014“ oder „03/2014“ → 2014-03-14 oder 2014-03."""
    text = str(value).strip()
    m = re.fullmatch(r"(?:(\d{1,2})\.\s*)?(\d{1,2})[./]\s*(\d{4})", text)
    iso = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", text)
    y, mon, d = (m[3], m[2], m[1]) if m else (iso[1], iso[2], iso[3]) if iso else ("0", "0", None)
    try:
        day = date(int(y), int(mon), int(d or 1))
    except ValueError:
        day = None
    if day is None or day.year < 1900 or day > _today():
        raise CarFileError("Erstzulassung: Bitte ein vergangenes Datum angeben, zum Beispiel 14.03.2014 oder 03/2014.")
    return day.isoformat() if d else f"{day:%Y-%m}"


def reg_text(value: str) -> str:
    return ".".join(reversed(value.split("-"))) if len(value) > 7 else f"{value[5:]}/{value[:4]}"


def add(label: str, who: str) -> str:
    """Ein Auto ohne Verbindung anlegen."""
    import time
    from app.audit.service import AuditService
    from app.services import equipment
    from app.services.integration_config_service import IntegrationConfigService
    label = " ".join(label.split())[:40]
    if not label or re.fullmatch(r"Fahrzeug \d+", label):
        raise CarFileError("Gib dem Auto bitte einen Namen, zum Beispiel Golf.")
    with _lock:
        there = list((equipment.config().get("vehicles") or {}).get("items") or [])
        if any(str(v.get("label") or "").lower() == label.lower() for v in there):
            raise CarFileError(f"Ein Auto namens {label} gibt es schon.")
        vid = f"auto_{int(time.time() * 1000):x}"
        IntegrationConfigService().update_config({"vehicles": {"enabled": True, "items": [*there, {"id": vid, "label": label, "enabled": True, "ev_profile_enabled": False}]}})
    AuditService().log_info(source="car_file", message=f"Auto angelegt ({who}): {label}")
    return vid


def check(fields: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any]:
    """Prüfen und in die Form bringen, in der es gespeichert wird."""
    from app.modules.vehicles import car_types
    old, ids = old or {}, {p["id"] for p in persons()}
    change: dict[str, Any] = {}
    for k, v in fields.items():
        empty = v is None or str(v).strip() == ""
        if k == "plate":
            change[k] = None if empty else " ".join(str(v).split()).upper()[:14]
        elif k in ("make", "model"):
            change[k] = None if empty else " ".join(str(v).split())[:40]
        elif k == "hsn":
            v = str(v or "").strip().upper().replace("O", "0")
            if not empty and not re.fullmatch(r"\d{4}", v):
                raise CarFileError("Die HSN hat vier Ziffern. Sie steht im Fahrzeugschein im Feld 2.1.")
            change[k] = v or None
        elif k == "tsn":                          # dahinter stehen im Schein noch Variante und Prüfziffer
            if not empty and not re.fullmatch(r"[A-Za-z0-9]{3,9}", str(v).strip()):
                raise CarFileError("Die TSN sind die ersten drei Zeichen im Feld 2.2 des Fahrzeugscheins.")
            change[k] = None if empty else car_types.tsn_key(v)
        elif k == "built":
            change[k] = None if empty else _year(v)
        elif k == "first_reg":
            change[k] = None if empty else _first_reg(v)
        elif k == "vin":                          # vor 1981 war die Fahrgestellnummer noch kürzer
            years = [str(fields.get(x) or old.get(x) or "") for x in ("built", "first_reg")]
            change[k] = None if empty else _vin(v, any(int(y) < 1982 for t in years for y in re.findall(r"\d{4}", t)))
        elif k in ("owner", "carer"):
            if not empty and (not str(v).isdigit() or int(v) not in ids):
                raise CarFileError("Diese Person kenne ich nicht.")
            change[k] = None if empty else int(v)
        elif k == "tell":
            change[k] = "carer" if v == "carer" else None
        elif k in ("tuv", "service_last"):
            change[k] = None if empty else _month(v)
        elif k == "tyres":
            if not empty and v not in TYRES:
                raise CarFileError("Diese Reifen kenne ich nicht.")
            change[k] = None if empty else v
        elif k == "insurance":
            change[k] = None if empty else _deadline(v)
        elif k == "service_months":
            change[k] = None if empty else _whole(v, 1, 60, "Inspektion alle Monate")
        elif k == "service_km":
            change[k] = None if empty else _whole(v, 1000, 100000, "Inspektion alle Kilometer")
        elif k in ("km", "service_last_km"):
            change[k] = None if empty else _whole(v, 0, 2000000, "Kilometer")
            if k == "km":
                change["km_at"] = None if empty else _today().isoformat()
        else:
            raise CarFileError("Diese Angabe gibt es nicht.")
    if any(change.get(k) for k in ("vin", "hsn", "tsn")):
        before, now = _known(old), _known({**old, **change})
        for k in ("make", "model"):               # von Hand Eingetragenes bleibt, selbst Erkanntes darf sich ändern
            if now[k] and (not (change[k] if k in change else old.get(k)) or k not in change and old.get(k) == before[k]):
                change[k] = now[k]
    if change.get("first_reg") and not (change["tuv"] if "tuv" in change else old.get("tuv")):
        first = _add(change["first_reg"][:7], TUV_FIRST_MONTHS)          # ein neues Auto muss erst nach drei Jahren hin
        if first >= f"{_today():%Y-%m}":
            change["tuv"] = first
    return change


def save(vehicle_id: str, fields: dict[str, Any], who: str = "Admin") -> dict[str, Any]:
    """Nur die mitgeschickten Angaben ändern; leer heißt löschen."""
    from app.services import equipment
    item = next((v for v in items(equipment.config()) if str(v["id"]) == vehicle_id), None)
    if item is None:
        raise CarFileError("Dieses Auto gibt es nicht. Gib ihm im Admin zuerst einen Namen und speichere.")
    old = files().get(vehicle_id) or {}
    change = check(fields, old)
    # Ein neues Datum beginnt von vorn: weder „schon gemeldet“ noch „später“ vom alten bleibt stehen
    fresh = {kind for kind, keys in (("tuv", ("tuv",)), ("tyres", ("tyres",)), ("insurance", ("insurance",)),
                                     ("service", ("service_last", "service_last_km", "service_months", "service_km")))
             if any(k in change and change[k] != old.get(k) for k in keys)}
    for box in ("told", "later", "done"):
        change[box] = {k: v for k, v in (old.get(box) or {}).items() if k not in fresh}
    out = _write(vehicle_id, change)
    from app.audit.service import AuditService
    AuditService().log_info(source="car_file", message=f"Auto-Akte geändert ({who}): {item.get('label')}")
    _changed()
    return out


def _changed() -> None:
    """Die App liest von unterwegs den Stand auf dem Sync-Server: bald neu hochladen, ohne die Antwort aufzuhalten."""
    def push() -> None:
        try:
            from app.modules.sync import erika_relay
            if "vehicles" in erika_relay.active_areas():
                erika_relay.push_snapshot("vehicles")
        except Exception:  # noqa: BLE001 — dann kommt es mit dem nächsten Abgleich
            pass
    threading.Thread(target=push, daemon=True).start()


# ── Was fällig ist ──────────────────────────────────────────────────────────

def _add(month: str, n: int) -> str:
    y, m = divmod(int(month[:4]) * 12 + int(month[5:]) - 1 + n, 12)
    return f"{y}-{m + 1:02d}"


def _name(month: str, today: date | None = None) -> str:
    y, m = int(month[:4]), int(month[5:])
    return MONTHS[m - 1] + ("" if today and y == today.year else f" {y}")


def _stage(month: str, today: date) -> str | None:
    now = f"{today:%Y-%m}"
    return "late" if now > month else "now" if now == month else "soon" if now == _add(month, -1) else None


def _de(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def kilometres(item: dict[str, Any], f: dict[str, Any]) -> tuple[int, date | None] | None:
    """Vom Auto selbst, sonst was zuletzt jemand gesagt hat."""
    if str(item.get("odometer_entity") or "").strip():
        from app.database.db import get_connection
        with get_connection() as conn:
            row = conn.execute("SELECT day, last_km FROM vehicle_odometer_daily WHERE vehicle_id=? ORDER BY day DESC LIMIT 1", (item["id"],)).fetchone()
        if row and row["last_km"]:
            return int(row["last_km"]), None
    if f.get("km") is None:
        return None
    return int(f["km"]), date.fromisoformat(f["km_at"]) if f.get("km_at") else None


def service_due(f: dict[str, Any]) -> tuple[str | None, int | None]:
    """→ (fällig im Monat, fällig bei Kilometer)"""
    month = _add(f["service_last"], int(f["service_months"])) if f.get("service_last") and f.get("service_months") else None
    km = int(f["service_last_km"]) + int(f["service_km"]) if f.get("service_last_km") is not None and f.get("service_km") else None
    return month, km


def _tyre_season(today: date) -> tuple[str, str, bool]:
    """→ (Reifen, die drauf sollten, Saison, unabhängig vom Wetter fällig). Von Oktober bis Ostern, dazwischen entscheidet die Vorhersage."""
    d = (today.month, today.day)
    if d >= (10, 1) or d <= (3, 15):
        year = today.year if today.month >= 7 else today.year - 1
        return "winter", f"winter:{year}", not (10, 1) <= d < (11, 1)
    return "summer" if d >= (4, 1) else "", f"summer:{today.year}", d >= (4, 20)


def due(item: dict[str, Any], f: dict[str, Any], today: date, forecast: list[tuple[float, float]] | None = None) -> list[dict[str, Any]]:
    """Offene Hinweise zu einem Auto. ``key`` sagt, ob dieser Stand schon gemeldet ist."""
    label, out = str(item.get("label") or "Auto"), []
    told, later, done = f.get("told") or {}, f.get("later") or {}, f.get("done") or {}

    def add(kind: str, key: str, text: str, late: bool, yes: str = "Erledigt", no: str = "Später") -> None:
        if str(later.get(kind) or "") > today.isoformat():
            return
        out.append({"vehicle_id": str(item["id"]), "label": label, "kind": kind, "key": key, "text": text, "late": late,
                    "actions": [{"answer": "done", "label": yes}, {"answer": "later", "label": no}]})

    if f.get("tuv") and (stage := _stage(f["tuv"], today)):
        text = {"soon": f"Der TÜV läuft Ende {_name(f['tuv'], today)} ab.", "now": "Der TÜV läuft diesen Monat ab.",
                "late": f"Der TÜV ist seit Ende {_name(f['tuv'], today)} abgelaufen."}[stage]
        add("tuv", f"{f['tuv']}:{stage}" + (f":{today:%Y-%m}" if stage == "late" else ""), text, stage == "late")
    month, limit = service_due(f)
    stage = _stage(month, today) if month else None
    left = limit - km[0] if limit is not None and (km := kilometres(item, f)) else None
    if stage or left is not None and left <= SERVICE_WARN_KM:
        if left is not None and left <= 0:
            text, late = f"Die Inspektion ist seit {_de(-left)} Kilometern fällig." if left else "Die Inspektion ist jetzt fällig.", True
        elif left is not None and left <= SERVICE_WARN_KM:
            text, late = f"In {_de(left)} Kilometern ist die Inspektion fällig.", False
        else:
            text, late = {"soon": f"Im {_name(month, today)} ist die Inspektion fällig.", "now": "Diesen Monat ist die Inspektion fällig.",
                          "late": f"Die Inspektion ist seit {_name(month, today)} fällig."}[stage], stage == "late"
        add("service", f"{month}:{limit}:{'late' if late else 'soon'}", text, late)
    if f.get("tyres") in ("summer", "winter"):
        want, season, sure = _tyre_season(today)
        if want and want != f["tyres"]:
            days = forecast or []
            weather = sum((lo + hi) / 2 < 7 for lo, hi in days) >= 3 or any(lo <= 1 for lo, _hi in days) if want == "winter" else \
                bool(days) and all(lo > 2 for lo, _hi in days)
            if sure or weather or str(told.get("tyres") or "") == season:      # einmal gefragt bleibt die Frage stehen
                add("tyres", season, f"Sind die {TYRES[want]} schon drauf?", False, "Ja", "Noch nicht")
    if f.get("insurance"):
        day, mon = (int(x) for x in f["insurance"].strip(".").split("."))
        end = date(today.year, mon, min(day, 28) if mon == 2 else day)
        if end < today:
            end = date(today.year + 1, mon, min(day, 28) if mon == 2 else day)
        if end - today <= timedelta(days=INSURANCE_WARN_DAYS) and done.get("insurance") != str(end.year):
            add("insurance", str(end.year), f"Bis zum {end.day}. {MONTHS[mon - 1]} könnt ihr die Autoversicherung kündigen oder wechseln.", False)
    return out


def _forecast() -> list[tuple[float, float]]:
    from app.search.providers.weather import get_weather_display_data
    from app.services.integration_config_service import IntegrationConfigService
    wcfg = IntegrationConfigService().get_weather_config()
    if not wcfg.get("enabled", True):
        return []
    data = get_weather_display_data(wcfg, None) or {}
    out = []
    for d in [data.get("today"), data.get("tomorrow"), *(data.get("forecast_days") or [])]:
        try:
            out.append((float(d["temp_min"]), float(d["temp_max"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def all_due(config: dict[str, Any], today: date | None = None, forecast: list[tuple[float, float]] | None = None) -> list[dict[str, Any]]:
    from app.services import premium
    if not premium.has(FEATURE):
        return []
    data = files()
    return [h for v in items(config) if data.get(str(v["id"])) for h in due(v, data[str(v["id"])], today or _today(), forecast)]


# ── Ansicht für Display und App ─────────────────────────────────────────────

def rows(item: dict[str, Any], f: dict[str, Any], today: date, names: dict[int, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(label: str, value: str, late: bool = False) -> None:
        out.append({"label": label, "value": value, "late": late})
    if f.get("plate"):
        add("Kennzeichen", f["plate"])
    if f.get("make") or f.get("model"):
        add("Modell", " ".join(x for x in (f.get("make"), f.get("model")) if x))
    if f.get("built"):
        add("Baujahr", str(f["built"]))
    if f.get("first_reg"):
        add("Erstzulassung", reg_text(f["first_reg"]))
    if names.get(f.get("owner")):
        add("Gehört", names[f["owner"]])
    if names.get(f.get("carer")):
        add("Kümmert sich", names[f["carer"]])
    if f.get("tuv"):
        add("TÜV", f"bis {_name(f['tuv'])}", _stage(f["tuv"], today) == "late")
    month, limit = service_due(f)
    if month or limit:
        km = kilometres(item, f)
        add("Inspektion", " oder ".join(x for x in (_name(month) if month else "", f"bei {_de(limit)} km" if limit else "") if x),
            bool(month and _stage(month, today) == "late" or limit and km and km[0] >= limit))
    if f.get("tyres"):
        add("Reifen", TYRES[f["tyres"]])
    if f.get("insurance"):
        add("Versicherung", f"wechseln bis {f['insurance']}")
    if f.get("hsn") or f.get("tsn"):
        add("HSN/TSN", f"{f.get('hsn') or '?'}/{f.get('tsn') or '?'}")
    if f.get("vin"):
        add("FIN", f["vin"])
    return out


def view(config: dict[str, Any]) -> dict[str, Any]:
    """{"plain": Autos ohne Verbindung, "files": {Auto: Zeilen}, "due": Hinweise} — ohne Plus nur die Autos."""
    from app.services import premium
    plus, today, data = premium.has(FEATURE), _today(), files()
    names = {p["id"]: p["name"] for p in persons()} if plus else {}
    cars, sheets = [], {}
    for v in items(config):
        f = data.get(str(v["id"])) or {} if plus else {}
        sheets[str(v["id"])] = rows(v, f, today, names)
        if plain(v):
            km = kilometres(v, f)
            cars.append({"id": str(v["id"]), "label": str(v["label"]), "ev_profile_enabled": False, "plain": True,
                         **({"odometer": {"state": str(km[0]), "unit": "km", "name": "Kilometerstand"}} if km else {})})
    return {"plain": cars, "files": sheets, "due": all_due(config, today)}


def extend(result: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Hängt an die Liste der verbundenen Autos die alten, die Akten und die Hinweise an. Verbundene zuerst: Das Widget der App nimmt das erste."""
    try:
        mine = view(config)
    except Exception as exc:  # noqa: BLE001 — die Akte darf die Autoseite nie aufhalten
        from app.audit.service import AuditService
        AuditService().log_warn(source="car_file", message=f"Auto-Akte nicht lesbar: {type(exc).__name__}: {exc}")
        return result
    cars = [*(result.get("vehicles") or []), *mine["plain"]]
    return {**result, "vehicles": [{**v, "file": mine["files"].get(str(v.get("id"))) or []} for v in cars], "due": mine["due"]}


def for_admin() -> dict[str, Any]:
    from app.services import premium
    return {"licensed": premium.has(FEATURE), "persons": persons(),
            "files": {k: {x: y for x, y in v.items() if x not in ("told", "later", "done")} for k, v in files().items()}}


# ── Antworten ───────────────────────────────────────────────────────────────

def answer(vehicle_id: str, kind: str, what: str, who: str = "Display") -> str:
    """„Erledigt“ oder „Später“ → was jetzt gilt, als Satz."""
    from app.services import equipment
    config = equipment.config()
    item = next((v for v in items(config) if str(v["id"]) == vehicle_id), None)
    if item is None or kind not in KINDS or what not in ("done", "later"):
        raise CarFileError("Das konnte ich nicht zuordnen.")
    f, today = files().get(vehicle_id) or {}, _today()
    if what == "later":
        told = {k: v for k, v in (f.get("told") or {}).items() if k != kind}
        _write(vehicle_id, {"told": told, "later": {**(f.get("later") or {}), kind: (today + timedelta(days=LATER_DAYS)).isoformat()}})
        _changed()
        return "Gut, ich frage in einer Woche noch einmal." if kind == "tyres" else "Gut, ich erinnere in einer Woche noch einmal."
    now = f"{today:%Y-%m}"
    if kind == "tuv":
        if str(f.get("tuv") or "") > _add(now, TUV_MONTHS - 6):       # zwei Personen drücken nacheinander „Erledigt“
            return f"Das ist schon notiert. Der nächste TÜV ist im {_name(f['tuv'])} fällig."
        save(vehicle_id, {"tuv": _add(now, TUV_MONTHS)}, who)
        return f"Notiert. Der nächste TÜV ist im {_name(_add(now, TUV_MONTHS))} fällig."
    if kind == "service":
        km = kilometres(item, f)
        if str(f.get("service_last") or "") >= _add(now, -1) and not any(h["kind"] == "service" for h in due(item, {**f, "later": {}}, today)):
            return "Das ist schon notiert."
        save(vehicle_id, {"service_last": now, **({"service_last_km": km[0]} if km and f.get("service_km") else {})}, who)
        month, limit = service_due(files().get(vehicle_id) or {})
        nxt = " oder ".join(x for x in (f"im {_name(month)}" if month else "", f"bei {_de(limit)} Kilometern" if limit else "") if x)
        return f"Notiert. Die nächste Inspektion ist {nxt} fällig." if nxt else "Notiert."
    if kind == "tyres":
        want = _tyre_season(today)[0] or ("winter" if f.get("tyres") == "summer" else "summer")
        save(vehicle_id, {"tyres": want}, who)
        return f"Notiert, die {TYRES[want]} sind drauf."
    hint = next((h for h in due(item, {**f, "later": {}}, today) if h["kind"] == "insurance"), None)
    _write(vehicle_id, {"done": {**(f.get("done") or {}), "insurance": hint["key"] if hint else str(today.year)}})
    _changed()
    return "Gut, dieses Jahr erinnere ich nicht mehr an die Versicherung."


# ── Melden ──────────────────────────────────────────────────────────────────

def _says(h: dict[str, Any]) -> list[dict[str, str]]:
    """Knöpfe an der Meldung in der App: Der Satz geht so an Erika (app/skills/014_car_file.py)."""
    label = h["label"][:50]
    thing = {"tuv": "Der TÜV", "service": "Die Inspektion", "insurance": "Die Autoversicherung"}.get(h["kind"])
    if h["kind"] == "tyres":
        tyres = "Winterreifen" if h["key"].startswith("winter") else "Sommerreifen"
        said = (f"Die {tyres} sind beim {label} drauf", f"Die {tyres} sind beim {label} noch nicht drauf")
    else:
        said = (f"{thing} ist beim {label} erledigt", f"{thing} beim {label}: später erinnern")
    return [{"type": "say", "label": a["label"], "say": s} for a, s in zip(h["actions"], said)]


def tick(config: dict[str, Any], now: datetime | None = None) -> list[str]:
    """Einmal je Stunde am Tag. → verschickte Meldungen"""
    from app.services import premium
    from app.services.situation_service import now_local
    now = now or now_local()
    hour = f"{now:%Y-%m-%d %H}"
    if now.hour not in TELL_HOURS or _checked["hour"] == hour:
        return []
    _checked["hour"] = hour
    data = files()
    mine = [v for v in items(config) if data.get(str(v["id"]))]
    if not mine or not premium.has(FEATURE):
        return []
    forecast = None
    if any((data[str(v["id"])].get("tyres") or "all") != "all" for v in mine):
        try:
            forecast = _forecast()
        except Exception:  # noqa: BLE001 — dann zählt nur das Datum
            forecast = None
    from app.services.notification_service import NotificationService
    names, sent = {p["id"]: p["name"] for p in persons()}, []
    for v in mine:
        f = data[str(v["id"])]
        for h in due(v, f, now.date(), forecast):
            told = (files().get(str(v["id"])) or {}).get("told") or {}
            if told.get(h["kind"]) == h["key"]:
                continue
            _write(str(v["id"]), {"told": {**told, h["kind"]: h["key"]}})
            text = f"{h['label']}: {h['text']}"
            NotificationService().create_manual_notification(text, entity_id=ENTITY, title="🚗 " + h["label"], actions=_says(h),
                                                             person=names.get(f.get("carer")) if f.get("tell") == "carer" else None)
            sent.append(text)
    if sent:
        _changed()
    return sent


def context_line(config: dict[str, Any]) -> str | None:
    """Fürs Lagebild, wenn nach Autos gefragt wird."""
    from app.services import premium
    if not premium.has(FEATURE):
        return None
    data, names, today = files(), {p["id"]: p["name"] for p in persons()}, _today()
    out = []
    for v in items(config)[:6]:
        f = data.get(str(v["id"])) or {}
        bits = [f"{r['label']} {r['value']}" for r in rows(v, f, today, names) if r["label"] not in ("Kennzeichen", "FIN", "HSN/TSN")]      # geht das Modell nichts an
        if bits:
            out.append(f"{v['label']}: " + ", ".join(bits))
    return "Auto-Akte – " + "; ".join(out) + "." if out else None
