"""Jede Warnung einmal melden, kurz vorher an Offenes erinnern, und Auskunft geben."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state

from . import advice, alerts
from .alerts import Alert

KEY = "storm_told"
DAY = (6, 22)                            # Warnungen der Stufen 1 und 2 warten bis zum Morgen
SOON = timedelta(minutes=75)
LEAST = {"ice": 1, "other": 2, "fog": 3}      # ab welcher Stufe gemeldet wird; 2 = markantes Wetter, 3 = Unwetter


def _tz() -> Any:
    from app.services.situation_service import local_tz
    return local_tz()


def _conf(cfg: dict[str, Any]) -> dict[str, Any]:
    return cfg.get("storm") or {}


def matters(a: Alert, conf: dict[str, Any]) -> bool:
    if a.kind == "ice" and a.rank == 1:
        return bool(conf.get("ice", True))
    return a.rank >= (1 if conf.get("minor") else LEAST.get(a.kind, 2))


def home() -> tuple[float, float] | None:
    from app.services.integration_config_service import IntegrationConfigService
    c = IntegrationConfigService().get_site_coords()
    return (c[0], c[1]) if c else None


def current(cfg: dict[str, Any], now: datetime | None = None) -> list[Alert] | None:
    """Was für das Zuhause gilt. ``None``: nicht eingeschaltet, kein Standort oder gerade keine Auskunft."""
    if not _conf(cfg).get("enabled", True) or (at := home()) is None:
        return None
    rows = alerts.fetch(*at, now=now)
    return alerts.here(rows, alerts.elevation(*at)) if rows and any(a.above for a in rows) else rows


def _ready(cfg: dict[str, Any], now: datetime) -> list[Alert]:
    if not _conf(cfg).get("enabled", True) or (at := home()) is None:
        return []
    rows = alerts.peek(*at, now)
    if any(a.above for a in rows):
        rows = alerts.here(rows, alerts.elevation(*at))
    return [a for a in rows if matters(a, _conf(cfg))]


def _clock(d: datetime) -> str:
    return f"{d.hour} Uhr" if not d.minute else f"{d.hour}:{d.minute:02d} Uhr"


def when(a: Alert, now: datetime, tz: Any) -> str:
    """„jetzt bis morgen 8 Uhr“, „heute von 18 bis 23 Uhr“"""
    from app.services.situation_service import relative_day
    here, start = now.astimezone(tz), a.start.astimezone(tz)
    end = a.end.astimezone(tz) if a.end else None
    day = lambda d: relative_day(d.date(), here.date())  # noqa: E731
    if start <= here:
        return "jetzt" if end is None else f"jetzt bis {_clock(end)}" if end.date() == here.date() else f"jetzt bis {day(end)}, {_clock(end)}"
    if end is None:
        return f"{day(start)} ab {_clock(start)}"
    if end.date() == start.date():
        first = f"{start.hour}" if not start.minute and not end.minute else _clock(start)
        return f"{day(start)} von {first} bis {_clock(end)}"
    return f"{day(start)} ab {_clock(start)} bis {day(end)}, {_clock(end)}"


def sentence(a: Alert, now: datetime, tz: Any, place: str = "") -> str:
    more = f": {a.detail}" if a.detail else ""
    return f"Der Deutsche Wetterdienst warnt{place} vor {a.what}, {when(a, now, tz)}{more}."


def _title(rows: list[Alert]) -> str:
    top = max(rows, key=lambda a: a.rank)
    word = "Unwetterwarnung" if top.rank >= 3 else "Wetterwarnung"
    return f"{alerts.ICON[top.kind]} {word}: {top.what[:1].upper() + top.what[1:]}"


def _send(title: str, body: str, quiet: bool) -> None:
    from app.services.notification_service import NotificationService
    NotificationService().create_manual_notification(body, entity_id="severe_weather", title=title, quiet=quiet)


def _new(a: Alert, told: dict[str, Any]) -> bool:
    """Der Wetterdienst erneuert Warnungen laufend. Neu ist nur, was stärker ist oder nach einer Pause wiederkommt."""
    old = told.get(a.kind)
    if not old or a.rank > old["rank"]:
        return True
    gap = timedelta(hours=20 if a.rank == 1 else 6)        # Glätte jede Nacht einer Frostwoche ist eine Meldung, nicht sieben
    return a.start > datetime.fromisoformat(old["until"]) + gap


def check(cfg: dict[str, Any], now: datetime | None = None, send: Any = None, states: Any = None) -> list[str]:
    """Ein Durchlauf aus der Hintergrundschleife → gesendete Titel."""
    now, send, tz = now or datetime.now(timezone.utc), send or _send, _tz()
    rows = current(cfg, now)
    if rows is None:
        return []
    rows = [a for a in rows if matters(a, _conf(cfg)) and a.start - now <= timedelta(hours=36)]
    with get_connection() as conn:
        saved = read_state(conn, KEY, {}) or {}
    told: dict[str, Any] = {k: dict(v) for k, v in saved.items()}
    awake, out = DAY[0] <= now.astimezone(tz).hour < DAY[1], []
    fresh = [a for a in rows if _new(a, told) and (awake or a.rank >= 3)]

    def there() -> list[dict[str, Any]]:
        nonlocal states
        if states is None:
            try:
                from app.search.providers.homeassistant import HomeAssistantProvider
                states = HomeAssistantProvider()._get("/states") or []
            except Exception:  # noqa: BLE001
                states = []
        return states
    if fresh:
        said, hints = [], []
        for a in sorted(fresh, key=lambda a: -a.rank)[:3]:
            said.append(sentence(a, now, tz) if not said else f"Dazu {a.what}, {when(a, now, tz)}{': ' + a.detail if a.detail else ''}.")
            hints += [t for t in advice.tips(a, cfg, there(), now, tz) if t not in hints]
        title = _title(fresh)
        send(title, " ".join([*said, *hints[:4]]), not awake)
        out.append(title)
    for a in rows:
        old = told.get(a.kind)
        if a in fresh or old and not _new(a, told):
            until = max(a.end or a.start + timedelta(hours=12), datetime.fromisoformat(old["until"]) if old and a not in fresh else a.start)
            # Der Hinweis auf Offenes kommt je Warnung einmal; stand es schon in einer eben gesendeten Meldung, ist er erledigt
            told[a.kind] = {"rank": max(a.rank, 0 if a in fresh else old["rank"]), "until": until.isoformat(), "called": a.start - now <= SOON if a in fresh else old.get("called", False)}
    due = [a for a in rows if a not in fresh and told.get(a.kind) and not told[a.kind]["called"] and a.start - now <= SOON and (awake or a.rank >= 3)]
    if due:
        for a in due:
            told[a.kind]["called"] = True
        if text := advice.last_call({a.kind for a in due}, cfg, there()):
            top = max(due, key=lambda a: a.rank)
            title = f"{alerts.ICON[top.kind]} Gleich geht es los: {top.what[:1].upper() + top.what[1:]}"
            send(title, f"{text} Gewarnt wird {when(top, now, tz)}.", not awake)
            out.append(title)
    told = {k: v for k, v in told.items() if datetime.fromisoformat(v["until"]) > now - timedelta(days=2)}
    if told != saved:
        with get_connection() as conn:
            write_state(conn, KEY, told)
    if out:
        from app.audit.service import AuditService
        AuditService().log_info(source="storm", message="Gemeldet: " + "; ".join(out))
    return out


def display(cfg: dict[str, Any], now: datetime | None = None) -> list[dict[str, Any]]:
    """Für die Wetterkarte auf Display und App."""
    now, tz = now or datetime.now(timezone.utc), _tz()
    return [{"kind": a.kind, "icon": alerts.ICON[a.kind], "level": a.rank, "title": a.what[:1].upper() + a.what[1:], "when": when(a, now, tz), "detail": a.detail, "advice": a.advice}
            for a in _ready(cfg, now) if a.start - now <= timedelta(hours=48)]


def spoken(rows: list[Alert], now: datetime, place: str = "") -> str:
    """Antwort auf „Gibt es Unwetterwarnungen?“: alles, was gilt, auch die leichten."""
    tz = _tz()
    if not rows:
        return f"Nein, der Deutsche Wetterdienst warnt{place or ' bei euch'} gerade vor nichts."
    top = sorted(rows, key=lambda a: (-a.rank, a.start))[:3]
    level = " Das ist eine Unwetterwarnung." if top[0].rank >= 3 else ""
    rest = "".join(f" Dazu {a.what}, {when(a, now, tz)}{': ' + a.detail if a.detail else ''}." for a in top[1:])
    return f"Ja. {sentence(top[0], now, tz, place)}{level}{rest}"


def situation_line(cfg: dict[str, Any]) -> str | None:
    now = datetime.now(timezone.utc)
    rows = [a for a in _ready(cfg, now) if a.start - now <= timedelta(hours=36)]
    return "Amtliche Wetterwarnung: " + "; ".join(f"{a.what}, {when(a, now, _tz())}" + (f" ({a.detail})" if a.detail else "") for a in rows[:3]) + "." if rows else None


highlight = situation_line


def brief(cfg: dict[str, Any], first: Any, last: Any) -> str:
    """Ein Satz fürs Morgen- und Abendbriefing: was zwischen zwei Tagen gilt."""
    now, tz = datetime.now(timezone.utc), _tz()
    rows = [a for a in _ready(cfg, now) if a.start.astimezone(tz).date() <= last and (a.end is None or a.end.astimezone(tz).date() >= first)]
    return " ".join(sentence(a, now, tz) for a in sorted(rows, key=lambda a: (-a.rank, a.start))[:2])
