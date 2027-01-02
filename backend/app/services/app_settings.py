"""Alltags-Einstellungen für die Companion-App, zu Hause und von unterwegs.

Erika schickt der App eine fertige Liste (Art, Text, Grenzen, Wert), die App zeichnet sie nur. Eine neue Einstellung braucht
deshalb nur einen Eintrag hier und keine neue App-Version.

Grenzen:
* Nur Personen, die im Admin freigegeben sind (``sync.settings_persons``, anfangs niemand). Die Person kommt immer aus
  Konto oder Geräteschlüssel, nie aus der Anfrage.
* Nur was in ``_catalog`` steht. Passwörter, Schlüssel, Lizenz, Home Assistant, Netzwerk, Personen und die Freigabe selbst
  gehören nicht dazu und bleiben im Admin.
* Jede Änderung steht mit altem und neuem Wert im Protokoll.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

NOT_ALLOWED = "Einstellungen sind für dich noch nicht freigegeben. Das geht im Admin unter „Companion-App“."
NO_PERSON = "Erika weiß noch nicht, wem dieses Handy gehört. Verknüpfe dein Konto im Admin unter „Mitglieder“ mit deiner Person und öffne die App einmal mit Internet."
_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class SettingsError(ValueError):
    pass


@dataclass
class Item:
    id: str
    label: str
    type: str = "bool"                          # bool | time | choice | number
    hint: str = ""
    options: list[tuple[str, str]] = field(default_factory=list)
    lo: int = 0
    hi: int = 0
    step: int = 1
    unit: str = ""
    feature: str = ""                           # Erika-Plus-Funktion, ohne die der Punkt gesperrt ist
    needs: str = ""                             # nur zeigen, wenn dieser Schalter an ist
    read: Callable[[dict[str, Any]], Any] | None = None
    write: Callable[[Any], None] | None = None  # sonst Abschnitt.Schlüssel in der Konfiguration


def _departure(cfg: dict[str, Any]) -> bool:
    from app.modules.calendar import departure
    return departure.enabled(cfg.get("attention") or {})


def _from_config(cfg: dict[str, Any], path: str) -> Any:
    section, key = path.split(".", 1)
    return (cfg.get(section) or {}).get(key)


# ── eigene Speicherorte ─────────────────────────────────────────────────────

_RATES = [("-20%", "Sehr ruhig"), ("-10%", "Ruhig"), ("+0%", "Normal"), ("+10%", "Zügig"), ("+20%", "Schnell"), ("+30%", "Sehr schnell")]


def _tts() -> dict[str, Any]:
    from app.database.db import get_connection, read_state
    with get_connection() as conn:
        return dict(read_state(conn, "tts_runtime_config", {}) or {})


def _set_tts(key: str) -> Callable[[Any], None]:
    def write(value: Any) -> None:
        from app.database.db import get_connection, write_state
        cfg = _tts()
        cfg[key] = value
        with get_connection() as conn:
            write_state(conn, "tts_runtime_config", cfg)
    return write


def _with_current(options: list[tuple[str, str]], current: str) -> list[tuple[str, str]]:
    return options if any(o[0] == current for o in options) else [(current, current), *options]


def _set_schedule(key: str) -> Callable[[Any], None]:
    def write(value: Any) -> None:
        from app.services.theme_service import ThemeService
        svc = ThemeService()
        svc.save_schedule({**svc.get_schedule(), key: value})
    return write


def _set_style(value: Any) -> None:
    from app.services.theme_service import ThemeService
    ThemeService().save_style(value)


def _set_rule(rule_id: int) -> Callable[[Any], None]:
    def write(value: Any) -> None:
        from app.services.notification_service import NotificationService
        NotificationService().set_rule_enabled(rule_id, bool(value))
    return write


def _holiday() -> Any:
    from app.modules.plus import holiday
    return holiday


def _holiday_lamps(cfg: dict[str, Any]) -> list[Item]:
    """Ein Schalter je Lampe, erst wenn jemand selbst wählen will."""
    plus = cfg.get("plus") or {}
    if not plus.get("holiday_own") or not plus.get("holiday_light", True):
        return []
    try:
        lamps = _holiday().lamp_choice(cfg)["lamps"]
    except Exception:  # noqa: BLE001 — Home Assistant antwortet nicht: die übrigen Einstellungen gehen trotzdem
        return []
    return [Item(f"holiday.lamp.{x['id']}", f"Im Urlaub: {x['name']}", hint=x["hint"][:1].upper() + x["hint"][1:], feature="holiday",
                 read=lambda _c, on=x["on"]: on, write=lambda v, e=x["id"]: _holiday().choose(e, bool(v))) for x in lamps]


def _own_pc() -> bool:
    from app.brain import home_llm
    return bool(home_llm.load().get("enabled"))


# ── Katalog ─────────────────────────────────────────────────────────────────

def _catalog(cfg: dict[str, Any]) -> list[tuple[str, list[Item]]]:
    """Nur was es in diesem Haushalt gibt: ohne Solaranlage kein PV-Hinweis, ohne Auto kein Akku."""
    from app.modules.plus.character import CHARACTERS
    from app.services import equipment
    from app.services.theme_service import ThemeService

    plus = [
        Item("plus.character", "Charakter", "choice", "So spricht Erika mit euch.", feature="character",
             options=[(k, c["label"]) for k, c in CHARACTERS.items()]),
        Item("plus.moderation", "Morgensendung", hint="Wetter, Termine und Hausdaten als kleine Sendung am Morgen.", feature="moderation"),
        Item("plus.week_review", "Wochenrückblick", hint="Sonntags ein Rückblick auf die Woche.", feature="week_review"),
        Item("plus.week_review_time", "Uhrzeit am Sonntag", "time", feature="week_review", needs="plus.week_review"),
        Item("plus.forecast_morning", "Prognose am Morgen", hint="Ein Satz in der Morgensendung, wenn sich heute Waschen oder Laden mit Sonne lohnt.", feature="forecast"),
        Item("plus.habits", "Gewohnheiten erkennen", hint="Erika merkt sich, welche Lichter ihr regelmäßig schaltet, und bietet an, das zu übernehmen.", feature="habits"),
        Item("holiday.on", "Urlaubsmodus", hint="Erika schaltet abends Licht wie sonst und meldet sich, wenn zu Hause etwas passiert. Mit Enddatum: „Urlaubsmodus bis Sonntag“ schreiben oder sagen.",
             feature="holiday", read=lambda _c: _holiday().view()["on"], write=lambda v: _holiday().switch(bool(v))),
        Item("plus.holiday_light", "Im Urlaub: Licht wie sonst", feature="holiday"),
        Item("plus.holiday_own", "Im Urlaub: Lampen selbst wählen", hint="Aus: Erika nimmt die Lampen, die ihr abends meist anhabt.", feature="holiday", needs="plus.holiday_light"),
        *_holiday_lamps(cfg),
        Item("plus.holiday_watch", "Im Urlaub: aufpassen und melden", hint="Türen, Fenster, Rauch, Wasser, Klingel und Kameras, soweit vorhanden.", feature="holiday"),
        Item("plus.holiday_motion", "Im Urlaub: auch Bewegung im Haus", hint="Nicht einschalten, wenn Haustiere zu Hause bleiben.", feature="holiday", needs="plus.holiday_watch"),
        Item("plus.warranty_months", "Garantie ohne Angabe", "number", "So viele Monate trägt Erika ein, wenn auf dem Beleg nichts steht. 24 ist die gesetzliche Gewährleistung, 0 heißt keine.",
             lo=0, hi=120, step=6, unit="Monate", feature="receipts"),
        Item("plus.month_report", "Monatsbericht", hint="Am Monatsersten eine kurze Meldung. Der Bericht steht unter „Zuhause“.", feature="month_report"),
        Item("plus.month_report_time", "Uhrzeit am Monatsersten", "time", feature="month_report", needs="plus.month_report"),
    ]
    talk = [
        Item("attention.proactive_enabled", "Erika spricht von sich aus", hint="Aus: Meldungen kommen nur aufs Handy und in die Glocke."),
        Item("attention.proactive_weekday_start", "Woche: ab", "time", "Außerhalb dieser Zeiten bleibt Erika still.", needs="attention.proactive_enabled"),
        Item("attention.proactive_weekday_end", "Woche: bis", "time", needs="attention.proactive_enabled"),
        Item("attention.proactive_weekend_start", "Wochenende: ab", "time", needs="attention.proactive_enabled"),
        Item("attention.proactive_weekend_end", "Wochenende: bis", "time", needs="attention.proactive_enabled"),
        Item("attention.morning_briefing_enabled", "Morgenbriefing", hint="Beim ersten Erkennen am Morgen: Termine, Wetter und Erinnerungen."),
        Item("attention.evening_review_enabled", "Abendrückblick", hint="Beim ersten Erkennen am Abend: was war, was morgen ansteht."),
        Item("attention.evening_recap_enabled", "Abends nach dem Tag fragen"),
        Item("attention.evening_recap_time", "Uhrzeit für die Frage", "time", needs="attention.evening_recap_enabled"),
        Item("threads.enabled", "Später nachfragen", hint="Erika fragt nach, zum Beispiel wie ein Termin war."),
    ]
    news = [
        Item("attention.appointment_reminder_enabled", "Termin-Erinnerung"),
        Item("attention.appointment_reminder_minutes_before", "Vorlauf", "number", lo=5, hi=120, step=5, unit="Min.",
             needs="attention.appointment_reminder_enabled"),
        Item("attention.departure_enabled", "Rechtzeitig los", hint="Steht im Termin ein Ort, meldet sich Erika mit geschätzter Fahrzeit. Den Ort sucht sie dafür bei OpenStreetMap.",
             read=lambda c: _departure(c)),
        Item("insights.weather_tomorrow_enabled", "Wetter für morgen", hint="Nur wenn es auffällig wird."),
        Item("insights.anomalies_enabled", "Auffälligkeiten", hint="Zum Beispiel ein Tor, das lange offen steht."),
        Item("outage_alerts.enabled", "Ausfälle", hint="Wenn ein Dienst länger nicht erreichbar ist."),
    ]
    news[3:3] = [Item("storm.enabled", "Wetterwarnung", hint="Amtliche Warnungen für euren Ort, mit dem, was bei euch zu tun ist."),
                 Item("storm.ice", "Auch vor Glätte warnen", needs="storm.enabled")]
    if equipment.fuel(cfg):
        news.append(Item("insights.fuel_price_enabled", "Spritpreise", hint="Wenn der Preis auffällig hoch oder niedrig ist."))
    if (cfg.get("pv") or {}).get("enabled"):
        news += [Item("insights.pv_surplus_enabled", "Überschuss der Solaranlage"),
                 Item("insights.pv_surplus_threshold_watts", "Ab Überschuss", "number", lo=500, hi=10000, step=250, unit="Watt",
                      needs="insights.pv_surplus_enabled")]
    if equipment.vehicles(cfg):
        news.append(Item("insights.vehicle_status_enabled", "Fahrzeuge", hint="Fertig geladen oder Akku niedrig."))
        news += [Item("vehicles.door_alert", "Autotür offen", hint="Nur wenn das Auto Türen meldet und nicht abgeschlossen ist."),
                 Item("vehicles.door_alert_minutes", "Autotür melden nach", "number", lo=1, hi=120, step=1, unit="Minuten", needs="vehicles.door_alert")]
        if equipment.electric_cars(cfg):
            news.append(Item("insights.vehicle_battery_low_threshold_pct", "Akku niedrig unter", "number", lo=5, hi=80, step=5, unit="%",
                             needs="insights.vehicle_status_enabled"))
    if equipment.robots(cfg) or equipment.robots(cfg, "lawn_mower") or equipment.camera_entities(cfg):
        news += [Item("outage_alerts.devices", "Ausfälle von Geräten", hint="Wenn ein Roboter oder eine Kamera länger nicht erreichbar ist."),
                 Item("outage_alerts.device_minutes", "Geräte melden nach", "number", lo=15, hi=1440, step=15, unit="Minuten", needs="outage_alerts.devices")]
    news.append(Item("insights.robot_status_enabled", "Probleme bei Robotern"))
    if equipment.camera_entities(cfg) and _own_pc():
        news.append(Item("cameras.vision", "Fahrzeuge auf Kamerabildern erkennen", feature="camera_events",
                         hint="Bei Bewegung vergleicht das Modell auf dem eigenen PC zwei Bilder. Die Bilder bleiben im Haus."))
    if equipment.camera_entities(cfg):
        news.append(Item("cameras.pictures", "Bilder zum Kameraprotokoll", feature="camera_events",
                         hint="Zu jeder Bewegung ein paar Bilder, 14 Tage lang, nur auf dieser Erika. Bitte vorher prüfen, ob die Kamera nur euer Grundstück zeigt. "
                              "Ausschalten löscht die Bilder."))
    if equipment.waste(cfg):
        news += [Item("house_events.waste_evening", "Tonne am Vorabend"),
                 Item("house_events.waste_time", "Uhrzeit für die Tonne", "time", needs="house_events.waste_evening")]
    if (cfg.get("kitchen") or {}).get("enabled", True):
        news += [Item("house_events.kitchen_evening", "Essen vorbereiten", feature="meal_plan",
                      hint="Am Vorabend, wenn für das geplante Essen etwas aufzutauen oder anzusetzen ist."),
                 Item("house_events.kitchen_time", "Uhrzeit fürs Vorbereiten", "time", feature="meal_plan", needs="house_events.kitchen_evening")]
    if equipment.chores(cfg):
        news += [Item("chores.due_reminder_enabled", "Offene Hausaufgaben"),
                 Item("chores.due_reminder_time", "Uhrzeit für Hausaufgaben", "time", needs="chores.due_reminder_enabled")]
    if (cfg.get("liga") or {}).get("enabled"):
        news.append(Item("house_events.football_goals", "Tore eurer Mannschaft"))

    news.append(Item("house_events.progress", "Fortschritt auf dem Sperrbildschirm",
                     hint="Roboter, Timer und ladendes Auto als stiller Balken mit Restzeit. Gilt für alle Handys. Nur für deins: in den Android-Einstellungen "
                          "der App die Benachrichtigung „Fortschritt“ ausschalten."))

    from app.services.notification_service import NotificationService
    rules = [Item(f"rule.{r['id']}", str(r["label"]), read=lambda _c, on=bool(r["enabled"]): on, write=_set_rule(int(r["id"])))
             for r in NotificationService().list_rules()]

    tts = _tts()
    look = [Item("display.style", "Darstellung", "choice", options=[("standard", "Standard"), ("clean", "Ruhig")],
                 read=lambda _c: ThemeService().get_style(), write=_set_style)]
    sched = ThemeService().get_schedule()
    look += [Item("night.enabled", "Nachts abdunkeln", feature="theme_schedule", read=lambda _c: sched["enabled"], write=_set_schedule("enabled")),
             Item("night.night_start", "Dunkel ab", "time", feature="theme_schedule", needs="night.enabled",
                  read=lambda _c: sched["night_start"], write=_set_schedule("night_start")),
             Item("night.day_start", "Hell ab", "time", feature="theme_schedule", needs="night.enabled",
                  read=lambda _c: sched["day_start"], write=_set_schedule("day_start"))]
    if tts.get("provider") == "edge_tts":
        from app.api.routers.personality_audio import _edge_voices_fallback
        voice, rate = str(tts.get("edge_voice") or "de-DE-KatjaNeural"), str(tts.get("edge_rate") or "+0%")
        voices = [(v["value"], v["label"]) for v in _edge_voices_fallback()]
        if not any(v[0] == voice for v in voices):
            voices.insert(0, (voice, voice.split("-")[-1].replace("Neural", "")))
        look += [Item("voice.name", "Stimme", "choice", options=voices, read=lambda _c: voice, write=_set_tts("edge_voice")),
                 Item("voice.rate", "Sprechtempo", "choice", options=_with_current(_RATES, rate), read=lambda _c: rate, write=_set_tts("edge_rate"))]

    out = [("Erika Plus", plus), ("Ansprache und Ruhezeiten", talk), ("Meldungen", news)]
    if rules:
        out.append(("Eigene Regeln", rules))
    out.append(("Display und Stimme", look))
    return out


def _value(item: Item, cfg: dict[str, Any]) -> Any:
    raw = item.read(cfg) if item.read else _from_config(cfg, item.id)
    if item.type == "bool":
        return bool(raw)
    if item.type == "number":
        try:
            return int(raw)
        except (TypeError, ValueError):
            return item.lo
    return str(raw if raw is not None else "")


def _checked(item: Item, value: Any) -> Any:
    """Der Wert in der richtigen Art und in den Grenzen, sonst ``SettingsError``."""
    if item.type == "bool":
        if isinstance(value, bool):
            return value
        raise SettingsError("Bitte an oder aus wählen.")
    if item.type == "time":
        if isinstance(value, str) and _TIME.match(value):
            return value
        raise SettingsError("Bitte eine Uhrzeit wie 18:30 angeben.")
    if item.type == "choice":
        if isinstance(value, str) and any(o[0] == value for o in item.options):
            return value
        raise SettingsError("Diese Auswahl gibt es nicht.")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or not item.lo <= value <= item.hi:
        raise SettingsError(f"Bitte einen Wert zwischen {item.lo} und {item.hi} {item.unit} angeben.".replace("  ", " "))
    return int(value)


# ── Rechte ──────────────────────────────────────────────────────────────────

def _config() -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService
    return IntegrationConfigService().get_config()


def allowed(person: str | None, cfg: dict[str, Any] | None = None) -> bool:
    if not person:
        return False
    ids = ((cfg or _config()).get("sync") or {}).get("settings_persons") or []
    if not ids:
        return False
    from app.database.db import get_connection
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM persons WHERE lower(name)=lower(?)", (person,)).fetchone()
    return bool(row) and int(row["id"]) in ids


# ── Ansicht und Änderung ────────────────────────────────────────────────────

def _own(person: str) -> tuple[str, list[Item]]:
    """Was jede Person nur für sich selbst entscheidet, auch ohne Freigabe für die übrigen Einstellungen."""
    from app.modules.presence import service as presence
    return "Für dich", [Item("me.presence", "Erika merkt, ob ich zu Hause bin", feature="presence",
                             hint="Erkannt am Handy im WLAN, ohne Standort. Damit gehen Regeln wie „Wenn ich nicht zu Hause bin, mach das Licht aus“. "
                                  "Andere im Haus können fragen, ob du da bist. Ausschalten löscht den Verlauf.",
                             read=lambda _c: presence.consented(person), write=lambda v: presence.set_consent(person, bool(v)))]


def view(person: str | None) -> dict[str, Any]:
    cfg = _config()
    if not person:
        return {"allowed": False, "message": NO_PERSON, "sections": []}
    from app.services import premium
    may = allowed(person, cfg)
    licence: dict[str, bool] = {}
    sections = []
    for title, items in [_own(person), *(_catalog(cfg) if may else [])]:
        on = {i.id: _value(i, cfg) for i in items}
        rows = []
        for i in items:
            if i.feature and i.feature not in licence:
                licence[i.feature] = premium.has(i.feature)
            locked = bool(i.feature) and not licence[i.feature]
            if i.needs and (locked or not on.get(i.needs)):
                continue
            row: dict[str, Any] = {"id": i.id, "label": i.label, "type": i.type, "hint": "Gehört zu Erika Plus." if locked else i.hint,
                                   "value": on[i.id], "locked": locked}
            if i.type == "choice":
                row["options"] = [{"value": v, "label": t} for v, t in i.options]
            if i.type == "number":
                row.update(min=i.lo, max=i.hi, step=i.step, unit=i.unit)
            rows.append(row)
        sections.append({"title": title, "items": rows})
    return {"allowed": True, "sections": sections} if may else {"allowed": False, "message": NOT_ALLOWED.replace("Einstellungen sind", "Die übrigen Einstellungen sind"), "sections": sections}


def change(person: str | None, item_id: str, value: Any) -> dict[str, Any]:
    """Eine Einstellung ändern; Antwort ist die neue Ansicht, damit abhängige Punkte gleich stimmen."""
    cfg = _config()
    if not person:
        raise SettingsError(NO_PERSON)
    mine = item_id.startswith("me.")
    if not mine and not allowed(person, cfg):
        raise SettingsError(NOT_ALLOWED)
    item = next((i for _t, items in ([_own(person)] if mine else _catalog(cfg)) for i in items if i.id == item_id), None)
    if item is None:
        raise SettingsError("Diese Einstellung gibt es hier nicht.")
    from app.services import premium
    if item.feature and not premium.has(item.feature):
        raise SettingsError("Diese Einstellung gehört zu Erika Plus.")
    new, old = _checked(item, value), _value(item, cfg)
    if new != old:
        if item.write:
            item.write(new)
        else:
            from app.services.integration_config_service import IntegrationConfigService
            section, key = item.id.split(".", 1)
            IntegrationConfigService().update_config({section: {key: new}})
        from app.audit.service import AuditService
        AuditService().log_info(source="app", message=f"Einstellung aus der App ({person}): {item.label}: {_say(old)} → {_say(new)}")
    return view(person)


def _say(value: Any) -> str:
    return ("an" if value else "aus") if isinstance(value, bool) else str(value)
