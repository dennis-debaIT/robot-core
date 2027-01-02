"""Stundenwerte holen, Auffälliges einmal melden, Zeilen für Display, Admin und Sprache.

Kostenlos: was ein Gerät gerade zieht, die Warnung bei ausgeschalteter oder verschwundener Steckdose eines Kühlgeräts und die bei vergessenem Backofen. Verbrauch über Tage, Kosten und
das Erkennen von Veränderungen gehören zu Erika Plus (``energy_costs``). Die Stundenwerte hebt Home Assistant dauerhaft auf,
Erika speichert nur, was sie schon gemeldet hat."""
from __future__ import annotations

import re
import threading
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state
from app.services import power_history as ph
from app.services import premium

from . import learn
from .find import kind_of, plugs, the, it

STATE_KEY = "plugs_watch"
FEATURE = "energy_costs"
SPAN_DAYS = 45
STATS_S = 30 * 60
OFF_MIN = 15
LOST_MIN = 30                    # ein Neustart von Router oder Home Assistant ist bis dahin vorbei
AGAIN = {"more": timedelta(days=14), "running": timedelta(hours=24), "silent": timedelta(hours=24), "off": timedelta(hours=24), "lost": timedelta(hours=24)}
DAY = (7, 22)                    # nachts wird niemand geweckt, ein geschlossenes Gefriergerät hält das aus
_stats: dict[str, Any] = {"at": -1e9, "key": None, "data": {}}
_lock = threading.Lock()


def _n(x: float, digits: int = 0) -> str:
    return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _ha() -> Any:
    from app.search.providers.homeassistant import HomeAssistantProvider
    return HomeAssistantProvider()


def found(cfg: dict[str, Any] | None = None, states: list[dict[str, Any]] | None = None, ha: Any = None) -> list[dict[str, Any]]:
    from app.services import equipment
    cfg = cfg if cfg is not None else equipment.config()
    if not (cfg.get("plugs") or {}).get("enabled", True):
        return []
    ha = ha or _ha()
    return plugs(cfg, states if states is not None else ha._get("/states") or [], ha)


def hours(rows: list[dict[str, Any]], ha: Any = None, fresh: bool = False) -> dict[str, dict[datetime, learn.Hour]]:
    """Stundenwerte in Watt je Gerät. Was vor dem letzten Umstecken lag, gehört zu einem anderen Gerät und fällt weg."""
    ids = tuple(sorted(r["id"] for r in rows))
    if not ids:
        return {}
    with _lock:
        if fresh or _stats["key"] != ids or time.monotonic() - _stats["at"] >= STATS_S:
            import asyncio
            ha, now, box = ha or _ha(), datetime.now(timezone.utc), {}

            def run() -> None:
                try:
                    box["rows"] = asyncio.run(ha.get_pv_statistics(list(ids), now - timedelta(days=SPAN_DAYS), now, "hour", ["mean", "min", "max"]))
                except Exception as exc:  # noqa: BLE001
                    box["error"] = exc
            t = threading.Thread(target=run, daemon=True)
            t.start()
            t.join(20)
            if not box.get("rows"):
                return {}                            # Home Assistant weg: lieber nichts sagen als aus Lücken schließen
            _stats.update(at=time.monotonic(), key=ids, data=box["rows"])
        raw = _stats["data"]
    out: dict[str, dict[datetime, learn.Hour]] = {}
    for r in rows:
        since = ph.at(r.get("since")) if r.get("since") else None
        mine: dict[datetime, learn.Hour] = {}
        for x in raw.get(r["id"]) or []:
            at, v = ph.at(x.get("start")), [ph.num(x.get(k)) for k in ("mean", "min", "max")]
            if at is None or v[0] is None or since and at < since or not all(ph.plausible((n or 0) * r.get("scale", 1.0)) for n in v):
                continue
            k = r.get("scale", 1.0)
            mine[at.astimezone(ph.TZ)] = (v[0] * k, (v[1] if v[1] is not None else v[0]) * k, (v[2] if v[2] is not None else v[0]) * k)
        out[r["id"]] = mine
    return out


def known() -> bool:
    """Gab es hier schon eine messende Steckdose? Ohne Anfrage an Home Assistant."""
    with get_connection() as conn:
        return bool((read_state(conn, STATE_KEY, {}) or {}).get("known"))


_SHIFT = re.compile(r"ofen\b|\bherd\b|drucker", re.I)      # darüber hinaus: Geräte, deren Zeitpunkt man sich aussuchen kann


def machines(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Eingerichtete Geräte, die man legen kann, wann man will: für die Prognose. Dazu, was ein Lauf bei euch wirklich braucht."""
    out = [{"id": str(d.get("power_entity") or d.get("id")), "name": str(d["name"]), "size": None} for d in (cfg.get("appliances") or {}).get("devices") or []
           if (cfg.get("appliances") or {}).get("enabled") and isinstance(d, dict) and d.get("name") and d.get("enabled", True) and kind_of(str(d["name"])) == "program"]
    states = _ha()._get("/states") or []
    there = found(cfg, states)
    data = [r for r in there if r["kind"] == "program" or _SHIFT.search(r["name"])]
    unit = {str(s.get("entity_id")): ph.scale((s.get("attributes") or {}).get("unit_of_measurement")) for s in states}
    for r in there:
        r["scale"] = unit.get(r["id"], 1.0)
    values = hours(there) if data and premium.has(FEATURE) else {}
    rows = [{"id": r["id"], "name": r["name"], "size": learn.run_size(values.get(r["id"]) or {})} for r in data]
    have = {r["id"] for r in rows}
    return rows + [r for r in out if r["id"] not in have]


def price(cfg: dict[str, Any]) -> float:
    try:
        return float(((cfg.get("energy") or {}).get("tariffs") or {}).get("grid_price_ct") or 0)
    except (TypeError, ValueError):
        return 0.0


def _about(x: float) -> str:
    return _n(x, 1) if x < 20 else _n(x)


LOOK_H = 14                     # so weit zurück wird nachgesehen, seit wann ein Heizgerät läuft


def since_on(row: dict[str, Any], now: datetime, ha: Any) -> datetime | None:
    if row["kind"] != "heat" or row["watt"] is None or row["on"] is False:
        return None
    changed = ph.at(row.get("changed"))
    if row["watt"] < learn.ON_W and changed and now - changed > learn.PAUSE:
        return None                     # schon länger aus, dafür braucht es keine Abfrage
    first = now - timedelta(hours=LOOK_H)
    if row.get("since") and (moved := ph.at(row["since"])):
        first = max(first, moved)
    points = [(at, None if (w := ph.num(x.get("state"))) is None else w * row.get("scale", 1.0)) for x in ha.get_history(row["id"], first, now, chunk_hours=24) or [] if (at := ph.at(x.get("last_changed") or x.get("last_updated")))]
    return learn.running_since(points + [(now, row["watt"])], now)


def span(since: datetime, now: datetime) -> str:
    minutes = (now - since).total_seconds() / 60
    if minutes >= (LOOK_H - 1) * 60:
        return f"mehr als {LOOK_H - 2} Stunden"
    if minutes < 55:
        return f"etwa {max(5, round(minutes / 5) * 5)} Minuten" if minutes >= 5 else "wenigen Minuten"
    halves = round(minutes / 30)
    return "etwa einer Stunde" if halves == 2 else f"etwa {_n(halves / 2, 1 if halves % 2 else 0)} Stunden"


def _acc(name: str) -> str:
    return the(name, False).replace("der ", "den ", 1) if the(name, False).startswith("der ") else the(name, False)


def text(hit: dict[str, Any], name: str, ct: float = 0.0) -> str:
    who, pron = the(name), it(name)
    if hit["code"] == "left":
        return f"{who} läuft seit {hit['span']}. Ist das Absicht?"
    cool = kind_of(name) == "cool"
    if hit["code"] == "more":
        extra = (hit["now"] - hit["before"]) * 365 * ct / 100
        cost = f" Aufs Jahr wären das etwa {_n(extra)} Euro mehr." if extra >= 5 else ""
        tip = (f" Schau bitte, ob die Tür richtig schließt, ob sich Eis gebildet hat und ob es dort wärmer ist als sonst." if hit.get("kind", "cool" if cool else "") == "cool"
               else " Hast du daran etwas geändert oder angeschlossen?")
        return f"{who} braucht seit drei Tagen etwa {round(hit['pct'] / 5) * 5} Prozent mehr Strom als üblich: {_n(hit['now'], 1)} statt {_n(hit['before'], 1)} Kilowattstunden am Tag.{cost}{tip}"
    if hit["code"] == "running":
        return f"{who} kühlt seit etwa {hit['hours']} Stunden ohne Pause, das macht {pron} sonst nicht. Schau bitte, ob die Tür richtig zu ist. Habt ihr gerade viel eingeräumt, ist es normal."
    if hit["code"] == "silent":
        return f"{who} ist seit etwa {hit['hours']} Stunden nicht angesprungen. Schau bitte nach, ob {pron} noch kühlt."
    if hit["code"] == "lost":
        check = f"Schau bitte nach, ob {pron} noch {'kühlt' if hit.get('kind', 'cool' if cool else '') == 'cool' else 'läuft'}."
        return f"Die Steckdose für {_acc(name)} antwortet seit {hit['since']} nicht mehr. Vielleicht ist nur das WLAN weg, vielleicht hat sie keinen Strom. {check}"
    return f"Die Steckdose für {_acc(name)} ist seit {hit['since']} aus, {pron} kühlt also nicht. Ist das Absicht?"


TITLE = {"more": "⚡ {} braucht mehr Strom", "running": "❄️ {} läuft ohne Pause", "silent": "❄️ {} springt nicht an", "off": "❄️ {} hat keinen Strom", "left": "🔥 {} ist noch an", "lost": "🔌 {}: Steckdose antwortet nicht"}


def _inside(name: str) -> str:
    """Was laut Gefrierschrank-Liste auf dem Spiel steht."""
    try:
        from app.modules.kitchen import freezer
        return freezer.contents(name)
    except Exception:  # noqa: BLE001 — die Warnung selbst ist wichtiger
        return ""


def _off(row: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    if row["kind"] != "cool" or row["on"] is not False:
        return None
    since = ph.at(row.get("off_since")) or now
    if now - since < timedelta(minutes=OFF_MIN):
        return None
    return {"code": "off", "since": _when(since, now)}


def _when(since: datetime, now: datetime) -> str:
    here, today = since.astimezone(ph.TZ), now.astimezone(ph.TZ).date()
    days = (today - here.date()).days
    return f"{here:%H:%M} Uhr" if not days else f"gestern {here:%H:%M} Uhr" if days == 1 else f"dem {here.day}.{here.month}."


def _lost(row: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """Nur wo es zählt: Kühlgeräte und was immer laufen soll. Andere Stecker zieht man auch einfach mal heraus."""
    since = ph.at(row.get("changed"))
    if row["kind"] not in ("cool", "always") or not row.get("lost") or since is None or now - since < timedelta(minutes=LOST_MIN):
        return None
    return {"code": "lost", "since": _when(since, now)}


def rows(cfg: dict[str, Any] | None = None, now: datetime | None = None, ha: Any = None, states: list[dict[str, Any]] | None = None, fresh: bool = False) -> list[dict[str, Any]]:
    """Jedes gemessene Gerät mit allem, was sich sagen lässt. Ohne Lizenz nur, was gerade ist."""
    from app.services import equipment
    cfg, now = cfg if cfg is not None else equipment.config(), now or datetime.now(timezone.utc)
    ha = ha or _ha()
    states = states if states is not None else ha._get("/states") or []
    out = plugs(cfg, states, ha)
    unit = {str(s.get("entity_id")): ph.scale((s.get("attributes") or {}).get("unit_of_measurement")) for s in states}
    for r in out:
        r["scale"] = unit.get(r["id"], 1.0)
    plus, ct = premium.has(FEATURE), price(cfg)
    data = hours(out, ha, fresh) if plus and out else {}
    here = now.astimezone(ph.TZ)
    for r in out:
        run = since_on(r, now, ha)
        r.update(hit=_off(r, now) or _lost(r, now), run=run, days=None, kwh=None, year_kwh=None, year_cost=None, standby=None, known=r["id"] in data)
        mine = data.get(r["id"])
        if plus and mine is not None:
            daily = learn.days(mine)
            r["daily"] = {d: v for d, v in daily.items()}
            r["days"] = len([d for d in daily if d < here.date()])
            need = learn.RECENT if r["kind"] in ("cool", "always") else learn.MIN_DAYS
            mean = learn.usual(daily, here.date())
            if mean is not None and r["days"] >= need:
                r["kwh"], r["year_kwh"] = mean, mean * 365
                r["year_cost"] = mean * 365 * ct / 100 if ct else None
            if r["kind"] in ("program", "other", "heat"):
                r["standby"] = learn.standby(mine)
            r["hours"] = mine
            r["hit"] = r["hit"] or learn.judge(r["kind"], mine, here)
        if r["run"] and now - r["run"] >= timedelta(hours=r["limit"]):
            r["hit"] = {"code": "left", "span": span(r["run"], now), "hours": (now - r["run"]).total_seconds() / 3600}
        if r["hit"]:
            r["hit"]["kind"] = r["kind"]
            r["hit"]["text"] = text(r["hit"], r["name"], ct) + (_inside(r["name"]) if r["kind"] == "cool" and r["hit"]["code"] in ("off", "lost", "silent") else "")
    return out


def view(cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Für Display, App und Admin: nur einfache Werte, das Teuerste zuerst."""
    data = rows(cfg)
    data.sort(key=lambda r: (not r["hit"], -(r["year_kwh"] or 0), -(r["watt"] or 0)))
    from . import runs
    done = runs.kept() if data and premium.has(FEATURE) else {}
    keep = ("id", "name", "kind", "named", "watch", "on", "days", "limit", "lost")
    return [{**{k: r[k] for k in keep}, "watt": None if r["watt"] is None else round(r["watt"], 1), "kwh_day": None if r["kwh"] is None else round(r["kwh"], 2),
             "kwh_year": None if r["year_kwh"] is None else round(r["year_kwh"]), "cost_year": None if r["year_cost"] is None else round(r["year_cost"]), "standby": r["standby"],
             "learning": bool(r["known"] and r["kind"] in ("cool", "always") and (r["days"] or 0) < learn.MIN_DAYS + learn.RECENT), "alert": (r["hit"] or {}).get("text"), "last": done.get(r["id"])} for r in data]


def socket(name: str) -> str:
    """„Steckdose Shelly 4F2A“, aber nicht „Steckdose Steckdose 1“"""
    return name if name.lower().startswith("steckdose") else f"Steckdose {name}"


def _names(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " und " + items[-1]


def _welcome(new: list[dict[str, Any]], plus: bool) -> tuple[str, str]:
    names = [r["name"] for r in new]
    head = f"Ich sehe jetzt, was {_names([the(n, False) if r['named'] else f'„{n}“' for n, r in zip(names, new)])} an Strom {'braucht' if len(new) == 1 else 'brauchen'}."
    nameless = [r["name"] for r in new if not r["named"]]
    ask = f" Sag mir noch, was dran hängt, zum Beispiel: An der {socket(nameless[0])} hängt der Gefrierschrank." if nameless else ""
    learns = " Nach etwa zehn Tagen kenne ich den üblichen Verbrauch von Kühlgeräten und melde mich, wenn er deutlich steigt." if plus and any(r["kind"] == "cool" or not r["named"] for r in new) else ""
    return ("🔌 Neue Messsteckdose" if len(new) == 1 else "🔌 Neue Messsteckdosen"), head + ask + learns


def _send(title: str, body: str, entity: str, quiet: bool = False) -> None:
    from app.services.notification_service import NotificationService
    NotificationService().create_manual_notification(body, entity_id=entity, title=title, quiet=quiet)


def check(cfg: dict[str, Any], now: datetime | None = None, ha: Any = None, states: list[dict[str, Any]] | None = None, send: Any = None, fresh: bool = False) -> list[str]:
    """Ein Durchlauf aus der Hintergrundschleife → gesendete Titel."""
    section = cfg.get("plugs") or {}
    if not section.get("enabled", True):
        return []
    now, ha, send = now or datetime.now(timezone.utc), ha or _ha(), send or _send
    states = states if states is not None else ha._get("/states") or []
    if not states:
        return []
    data = rows(cfg, now, ha, states, fresh)
    with get_connection() as conn:
        saved = read_state(conn, STATE_KEY, {}) or {}
    known, told = list(saved.get("known") or []), {k: dict(v) for k, v in (saved.get("told") or {}).items()}
    before = (list(known), deepcopy(told))
    out: list[str] = []
    here = now.astimezone(ph.TZ)
    awake = DAY[0] <= here.hour < DAY[1]

    def push(title: str, body: str, entity: str) -> None:
        send(title, body, entity)
        out.append(title)

    new = [r for r in data if r["id"] not in known]
    if new and awake:
        if section.get("alerts", True):
            push(*_welcome(new, premium.has(FEATURE)), new[0]["id"])
        known += [r["id"] for r in new]
    for r in data:
        mine, hit = told.get(r["id"]) or {}, r["hit"]
        if r["kind"] == "heat":                 # darf auch nachts aufs Handy, nur ohne Ansage
            left = mine.get("left") or {}
            if r["watch"] and section.get("alerts", True):
                n = left.get("n", 0) if left.get("open") else 0
                if hit and n < 2 and hit["hours"] >= r["limit"] * (n + 1):
                    send(TITLE["left"].format(r["name"]), hit["text"], r["id"], quiet=not awake)
                    out.append(TITLE["left"].format(r["name"]))
                    mine["left"] = {"at": now.isoformat(timespec="seconds"), "open": True, "n": n + 1}
                elif left.get("open") and r["run"] is None and (r["watt"] is not None or r["on"] is False):
                    send(f"✅ {r['name']} ist aus", f"{the(r['name'])} ist jetzt aus.", r["id"], quiet=not awake)
                    out.append(f"✅ {r['name']} ist aus")
                    mine["left"] = {**left, "open": False}
            if mine:
                told[r["id"]] = mine
            continue
        code = hit["code"] if hit else None
        if hit and r["watch"] and section.get("alerts", True) and awake:
            last = ph.at((mine.get(code) or {}).get("at"))
            if last is None or not (mine[code].get("open")) and now - last >= AGAIN[code]:
                push(TITLE[code].format(r["name"]), hit["text"], r["id"])
                mine[code] = {"at": now.isoformat(timespec="seconds"), "open": True}
        for k, v in list(mine.items()):
            # „off“ ist ein Live-Wert; alles andere darf nur mit echten Stundenwerten als erledigt gelten
            # Wer nicht antwortet, von dem weiß auch niemand, ob wieder alles gut ist
            if k == code or not v.get("open") or r["lost"] or (k == "off" and r["on"] is not True) or (k not in ("off", "lost") and (not r["known"] or code == "off")):
                continue
            if k == "lost" and awake and r["watch"] and section.get("alerts", True):
                if r["on"] is not False:        # ist sie aus, kommt dafür eine eigene Meldung
                    push(f"✅ {r['name']}: Steckdose antwortet wieder", f"Die Steckdose für {_acc(r['name'])} ist wieder da.", r["id"])
            elif k != "more" and awake and r["watch"] and section.get("alerts", True):
                push(f"✅ {r['name']} läuft wieder normal", f"{the(r['name'])} läuft wieder wie sonst.", r["id"])
            elif k != "more" and not awake:
                continue
            v["open"] = False
        if mine:
            told[r["id"]] = mine
    if (known, told) != before:
        with get_connection() as conn:
            write_state(conn, STATE_KEY, {"known": known[-200:], "told": told})
    if out:
        from app.audit.service import AuditService
        AuditService().log_info(source="plugs", message="Gemeldet: " + "; ".join(out))
    return out


def assign(entity: str, name: str | None = None, kind: str | None = None, watch: bool | None = None, now: datetime | None = None, hours: int | None = None) -> dict[str, Any]:
    """Was hängt daran? Ein anderes Gerät fängt beim Lernen von vorn an."""
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    old = dict(((svc.get_config().get("plugs") or {}).get("devices") or {}).get(entity) or {})
    new = dict(old)
    if name is not None:
        new["name"] = " ".join(name.split())[:60]
        if new["name"] != old.get("name", ""):
            new["since"] = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
            new["kind"] = ""
            with get_connection() as conn:
                saved = read_state(conn, STATE_KEY, {}) or {}
                if (saved.get("told") or {}).pop(entity, None) is not None:
                    write_state(conn, STATE_KEY, saved)
    if kind is not None:
        new["kind"] = kind
    if watch is not None:
        new["watch"] = watch
    if hours is not None:
        new["hours"] = hours
    svc.update_config({"plugs": {"devices": {entity: new}}})
    return new


def tell_when_done(entity: str, name: str, on: bool = True) -> bool:
    """Waschmaschine und Co. in „Geräte fertig“ eintragen oder dort herausnehmen. → ob sich etwas geändert hat"""
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    section = dict(svc.get_config().get("appliances") or {})
    devices = [dict(d) for d in section.get("devices") or []]
    mine = next((d for d in devices if d.get("power_entity") == entity), None)
    if on and mine and mine.get("enabled", True) and mine.get("name") == name and section.get("enabled"):
        return False
    if not on and not (mine and mine.get("enabled", True)):
        return False
    if mine:
        mine.update(enabled=on, name=name)
    else:
        devices.append({"name": name, "power_entity": entity})
    if on and not section.get("enabled"):
        for d in devices:                     # die Ansage war aus: nur dieses Gerät einschalten, nicht alte Einträge wecken
            d["enabled"] = d.get("power_entity") == entity
        section["enabled"] = True
    section["devices"] = devices
    svc.update_config({"appliances": section})
    return True
