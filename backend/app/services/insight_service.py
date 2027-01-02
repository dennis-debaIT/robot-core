from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state
from app.search.providers.homeassistant import HomeAssistantProvider
from app.search.providers.weather import WeatherProvider
from app.services.homeassistant_service import HomeAssistantService
from app.services.integration_config_service import IntegrationConfigService
from app.services.notification_service import NotificationService
from app.services.pv_service import PvService

_FUEL_LABELS = {
    "diesel": "Diesel", "e10": "E10", "e5": "E5", "super": "Super",
    "benzin": "Benzin", "lpg": "LPG", "autogas": "LPG",
    "adblue": "AdBlue", "ad_blue": "AdBlue",
}
_FUEL_TREND_DELTA_EUR = 0.05
_FUEL_NEAR_LOW_MARGIN_EUR = 0.01
# Tiefpreis-Hinweis tagsüber (sofort statt erst abends): aktueller Preis am
# Wochentief UND mindestens so weit unter dem Wochenschnitt. Höchstens 1x/Tag.
_FUEL_LOW_BELOW_AVG_EUR = 0.03
_FUEL_LOW_HOURS = (7, 21)          # nur in diesem Zeitfenster sofort melden
_FUEL_HISTORY_TTL_S = 3600         # 7-Tage-Historie höchstens stündlich aus HA holen
_fuel_history_cache: dict[str, tuple[float, list[float]]] = {}
_PV_SURPLUS_COOLDOWN_SECONDS = 2 * 60 * 60
_WEATHER_COLD_C = 5.0
_WEATHER_HOT_C = 28.0
_WEATHER_RAIN_MM = 1.0


def _euro_de(value: float) -> str:
    """1.889 → "1,889" (deutsches Dezimalkomma, drei Stellen wie an der Zapfsäule)."""
    return f"{value:.3f}".replace(".", ",")


class _Fixed:
    """Fester Text, erst beim Gebrauch gewählt: So zählt nur eine wirklich gezeigte Fassung als „zuletzt dran“."""

    def __init__(self, kind: str, key: str = "", **values: Any) -> None:
        self.args = (kind, key, values)
        self.text = ""

    def __str__(self) -> str:
        if not self.text:
            from app.services import fixed_lines
            kind, key, values = self.args
            self.text = fixed_lines.say(kind, key, **values)
        return self.text


class InsightService:
    """Wertet bereits bekannte Sensordaten (Kraftstoff, PV, Wetter+Kalender)
    selbständig aus und meldet Auffälligkeiten proaktiv — analog zum
    Benachrichtigungs-/Kalender-Erinnerungs-System, aber ohne feste Regel:
    Erika entscheidet selbst, wann etwas erwähnenswert ist."""

    def __init__(
        self,
        ha: HomeAssistantService | None = None,
        pv: PvService | None = None,
        weather_cls: type | None = None,
        notifications: NotificationService | None = None,
    ) -> None:
        self.ha = ha or HomeAssistantService()
        self.pv = pv or PvService(ha=self.ha)
        self._weather_cls = weather_cls or WeatherProvider
        self.notifications = notifications or NotificationService(ha=self.ha)

    def run_checks(self) -> list[dict[str, Any]]:
        config = IntegrationConfigService().get_config()
        insights_cfg = config.get("insights") or {}
        fired: list[dict[str, Any]] = []

        if insights_cfg.get("pv_surplus_enabled"):
            try:
                self._pv_actions = []
                msg = self._check_pv_surplus(config, insights_cfg)
                if msg:
                    self.notifications.create_manual_notification(msg, entity_id="pv", title="☀️ PV-Überschuss",
                                                                  actions=self._pv_actions or None)
                    fired.append({"kind": "pv_surplus", "message": msg})
            except Exception as exc:
                self._log_error("pv_surplus", exc)

        if insights_cfg.get("fuel_price_enabled"):
            try:
                msg = self._check_fuel_price(config)
                if msg:
                    self.notifications.create_manual_notification(msg, entity_id="fuel", title="⛽ Kraftstoffpreis")
                    fired.append({"kind": "fuel_price", "message": msg})
            except Exception as exc:
                self._log_error("fuel_price", exc)

        if insights_cfg.get("weather_tomorrow_enabled"):
            try:
                msg = self._check_weather_tomorrow(config)
                if msg:
                    self.notifications.create_manual_notification(msg, entity_id="weather", title="🌤️ Wetter morgen")
                    fired.append({"kind": "weather_tomorrow", "message": msg})
            except Exception as exc:
                self._log_error("weather_tomorrow", exc)

        if insights_cfg.get("robot_status_enabled"):
            try:
                entries = self._check_robot_status(config)
                for entry in entries:
                    send = self.notifications.create_quiet_note if entry.get("note") else self.notifications.create_manual_notification
                    send(entry["message"], entity_id=entry["entity_id"], title=entry["title"])
                    fired.append({"kind": "robot_status", "message": entry["message"], "entity_id": entry["entity_id"]})
            except Exception as exc:
                self._log_error("robot_status", exc)

        if insights_cfg.get("vehicle_status_enabled"):
            try:
                entries = self._check_vehicles(config, insights_cfg)
                for entry in entries:
                    self.notifications.create_manual_notification(
                        entry["message"], entity_id=entry["entity_id"], title=entry["title"]
                    )
                    fired.append({"kind": entry["kind"], "message": entry["message"], "entity_id": entry["entity_id"]})
            except Exception as exc:
                self._log_error("vehicle_status", exc)

        if insights_cfg.get("severe_weather_enabled"):
            try:
                msg = self._check_severe_weather(insights_cfg)
                if msg:
                    self.notifications.create_manual_notification(msg, entity_id="severe_weather", title="⛈️ Unwetterwarnung")
                    fired.append({"kind": "severe_weather", "message": msg})
            except Exception as exc:
                self._log_error("severe_weather", exc)

        if insights_cfg.get("anomalies_enabled", True):
            try:
                for entry in self._check_anomalies(config):
                    self.notifications.create_manual_notification(
                        entry["message"], entity_id=entry["entity_id"], title=entry["title"])
                    fired.append(entry)
            except Exception as exc:
                self._log_error("anomalies", exc)

        return fired

    # ── Auffälligkeiten ──────────────────────────────────────────────
    _OPEN_LIMITS = {"door": 30, "garage_door": 30, "gate": 30, "garage": 30, "window": 120, "opening": 120}
    _UNREACHABLE_MIN = 180
    # „Tor“ nur als Wort oder typische Zusammensetzung (nicht Monitor/Motor/Generator)
    _OPENING_RE = re.compile(r"tür|tuer|door|gate|fenster|window|klappe|luke"
                             r"|(?:garagen|hof|garten|einfahrts?|roll|scheunen|haus)_?tor|(?<![a-zäöü])tor(?![a-zäöü])")

    @staticmethod
    def _dauer(minutes: float) -> str:
        if minutes < 90:
            return f"{int(minutes)} Minuten"
        h = minutes / 60
        return f"{int(round(h))} Stunden" if h < 48 else f"{int(h // 24)} Tagen"

    def _check_anomalies(self, config: dict[str, Any], states: list[dict[str, Any]] | None = None,
                         now: datetime | None = None) -> list[dict[str, Any]]:
        """Offene Türen/Fenster/Tore, nachts offenes Schloss, nicht erreichbare Erika-Geräte — je Vorfall genau einmal.

        Ein Vorfall endet erst, wenn das Gerät wieder in Ordnung ist. Ein Aussetzer oder Neustart von Home Assistant ist kein
        neuer Vorfall: ``last_changed`` steht danach auf der Startzeit, und jedes offene Fenster wurde noch einmal gemeldet."""
        now = now or datetime.now(timezone.utc)
        if states is None:
            states = self.ha.provider._get("/states") or []
        if not states:
            return []                       # Home Assistant antwortet nicht: nichts vergessen
        with get_connection() as conn:
            saved = {k: self._incident(v) for k, v in (read_state(conn, "insight_anomalies_seen", {}) or {}).items()}
        local = now.astimezone()
        mine = set()
        for section in ("lights", "cameras", "robots"):
            mine.update((config.get(section) or {}).get("selected_entities") or [])
        changes = sorted(t for s in states if (t := self._changed(s)))
        from app.services.door_events import without_cars
        house = without_cars(states)
        out: list[dict[str, Any]] = []
        keep = dict(saved)
        for st in house:
            eid = str(st.get("entity_id") or "")
            domain = eid.split(".", 1)[0]
            attrs = st.get("attributes") or {}
            name = attrs.get("friendly_name") or eid
            raw = str(st.get("state") or "")
            changed = self._changed(st)
            if changed is None:
                continue
            dc = str(attrs.get("device_class") or "")
            if dc == "opening" and not self._OPENING_RE.search(f"{eid} {name}".lower()):
                dc = ""   # „opening“ ist allgemein (z. B. Tankstelle geöffnet) — nur echte Türen/Fenster
            if (domain == "binary_sensor" and raw == "on" and dc in self._OPEN_LIMITS) or \
               (domain == "cover" and raw == "open" and dc in ("garage", "door", "gate")):
                kind = "open"
            elif domain == "lock" and raw == "unlocked":
                kind = "lock"
            elif eid in mine and raw == "unavailable":
                kind = "away"
            else:
                if raw not in ("unavailable", "unknown"):
                    keep.pop(eid, None)     # wieder in Ordnung
                continue
            old = saved.get(eid)
            if old and old["kind"] in (kind, "") and (changed <= old["since"] or self._came_back(changes, changed)):
                entry = {**old, "kind": kind}
            else:
                entry = {"kind": kind, "since": changed, "told": False}
            keep[eid] = entry
            since = (now - entry["since"]).total_seconds() / 60
            if entry["told"] or len(out) >= 5:
                continue
            if kind == "open" and since >= self._OPEN_LIMITS.get(dc, 30):
                msg, title = f"{name} ist seit {self._dauer(since)} offen.", "🚪 Offen"
            elif kind == "lock" and (local.hour >= 23 or local.hour < 5) and since >= 15:
                msg, title = f"{name} ist noch nicht abgeschlossen.", "🔓 Schloss offen"
            elif kind == "away" and since >= self._UNREACHABLE_MIN:
                msg, title = f"{name} ist seit {self._dauer(since)} nicht erreichbar.", "📡 Nicht erreichbar"
            else:
                continue
            entry["told"] = True
            out.append({"kind": "anomaly", "message": msg, "entity_id": eid, "title": title})
        known = {str(s.get("entity_id") or "") for s in house}
        with get_connection() as conn:      # Geräte, die Home Assistant beim Start noch nicht kennt, bleiben einen Monat gemerkt
            write_state(conn, "insight_anomalies_seen", {
                k: {**v, "since": v["since"].isoformat()} for k, v in keep.items() if k in known or (now - v["since"]).days < 30})
        return out

    @staticmethod
    def _changed(state: dict[str, Any]) -> datetime | None:
        try:
            at = datetime.fromisoformat(str(state.get("last_changed")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)

    @staticmethod
    def _incident(value: Any) -> dict[str, Any]:
        """Gemerkter Vorfall; früher stand dort nur „entity@Zeitpunkt“ eines schon gemeldeten."""
        kind, since, told = ("", str(value).rpartition("@")[2], True) if not isinstance(value, dict) else (str(value.get("kind") or ""), value.get("since"), bool(value.get("told")))
        at = InsightService._changed({"last_changed": since}) or datetime.fromtimestamp(0, timezone.utc)
        return {"kind": kind, "since": at, "told": told}

    @staticmethod
    def _came_back(changes: list[datetime], at: datetime) -> bool:
        """Sprangen mit diesem Gerät viele andere gleichzeitig um? Dann war es ein Neustart, keine Tür."""
        from bisect import bisect_left, bisect_right
        near = timedelta(seconds=2)
        return bisect_right(changes, at + near) - bisect_left(changes, at - near) >= 10

    @staticmethod
    def _log_error(kind: str, exc: Exception) -> None:
        from app.audit.service import AuditService
        AuditService().log_warn(
            source="insights",
            message=f"Insight-Check '{kind}' fehlgeschlagen: {type(exc).__name__}: {exc}",
        )

    # ── Kraftstoffpreis-Trend ────────────────────────────────────

    def _check_fuel_price(self, config: dict[str, Any]) -> str | None:
        """Zwei Hinweise, beide deterministisch entschieden (das LLM formuliert nur):

        1. Tiefpreis sofort (7–21 Uhr, max. 1x/Tag): Preis liegt am Wochentief
           und deutlich unter dem Wochenschnitt — „jetzt tanken lohnt sich".
        2. Abendlicher Trend (ab 18 Uhr, 1x/Tag): wie bisher; entfällt, wenn
           heute schon der Tiefpreis gemeldet wurde.
        Preis und 7-Tage-Historie kommen direkt aus HA (Historie max. stündlich)."""
        now = datetime.now().astimezone()
        today_str = now.date().isoformat()
        with get_connection() as conn:
            last_run = read_state(conn, "insight_fuel_last_run_date", None)
            low_sent = read_state(conn, "insight_fuel_low_date", None)
        low_window = _FUEL_LOW_HOURS[0] <= now.hour < _FUEL_LOW_HOURS[1]
        want_low = low_window and low_sent != today_str
        want_trend = now.hour >= 18 and last_run != today_str and low_sent != today_str
        if not (want_low or want_trend):
            return None

        fuel_cfg = config.get("fuel_prices") or {}
        fuel_types = fuel_cfg.get("fuel_types") or ["diesel"]
        type_id = str(fuel_types[0]).lower()
        label = _FUEL_LABELS.get(type_id, "Diesel")

        provider = HomeAssistantProvider()
        prices = provider.get_fuel_prices()
        chosen = self._select_fuel_entry(prices, fuel_cfg, type_id, label)
        if not chosen:
            if want_trend:
                self._mark_fuel_run(today_str)
            return None

        entity_id = chosen["entity_id"]
        current_price = float(chosen["price"])
        prices_7d = self._fuel_history(provider, entity_id, now)
        if want_trend:
            self._mark_fuel_run(today_str)
        if not prices_7d:
            return None

        min_7d = min(prices_7d)
        max_7d = max(prices_7d)
        avg_7d = sum(prices_7d) / len(prices_7d)
        cur, lo, hi = (_euro_de(current_price), _euro_de(min_7d), _euro_de(max_7d))

        # 1. Tiefpreis sofort
        if (want_low and current_price <= min_7d + 0.005
                and (avg_7d - current_price) >= _FUEL_LOW_BELOW_AVG_EUR):
            with get_connection() as conn:
                write_state(conn, "insight_fuel_low_date", today_str)
            station = self._fuel_station_name(chosen, label)
            cents = int(round((avg_7d - current_price) * 100))
            prompt = (
                f"{label} ist gerade günstig: aktuell {cur} Euro pro Liter"
                + (f" bei {station}" if station else "")
                + f", das ist der niedrigste Preis der letzten sieben Tage und etwa {cents} Cent "
                "unter dem Wochenschnitt. Formuliere daraus einen kurzen, natürlichen Hinweis für die "
                "Familie, dass sich Tanken jetzt lohnt (max. 1 Satz, kein Markdown, keine "
                "Anführungszeichen, auf Deutsch). Schreibe Preise wie '1,789 Euro pro Liter'. "
                "Erfinde keine zusätzlichen Zahlen."
            )
            fallback = _Fixed("fuel_low", label=label, price=cur, at=f" bei {station}" if station and station.lower() != str(label).lower() else "", cents=cents)
            return self._llm_narrate(prompt, "fuel_price") or str(fallback)

        if not want_trend:
            return None

        # 2. Abendlicher Trend (bisheriges Verhalten)
        near_low = abs(current_price - min_7d) <= _FUEL_NEAR_LOW_MARGIN_EUR
        down_from_high = (max_7d - current_price) >= _FUEL_TREND_DELTA_EUR
        up_from_low = (current_price - min_7d) >= _FUEL_TREND_DELTA_EUR

        if near_low and down_from_high:
            note = "aktuell nahe dem Wochentief"
        elif up_from_low:
            note = "spürbar teurer als der Wochentiefstwert"
        else:
            return None

        # Deutsches Format ("1,889 Euro pro Liter"): Mit "1.889 €/L" übernahmen
        # manche Sprachmodelle den Punkt, und die Sprachausgabe las "L" als Buchstaben.
        prompt = (
            f"{label}-Preis Beobachtung: aktueller Preis {cur} Euro pro Liter "
            f"(Wochenspanne {lo} bis {hi} Euro pro Liter, {note}). "
            "Formuliere daraus einen kurzen, natürlichen Hinweis für die Familie, ob sich Tanken "
            "gerade lohnt oder eher warten (max. 1 Satz, kein Markdown, keine Anführungszeichen, "
            "auf Deutsch). Nenne den aktuellen Preis und höchstens EINE Vergleichszahl — nicht "
            "jedes Mal Wochentief und Höchstwert aufzählen. Schreibe Preise im deutschen Format "
            "wie '1,889 Euro pro Liter' (Komma, Einheit ausgeschrieben). Erfinde keine zusätzlichen Zahlen."
        )
        fallback = _Fixed("fuel_near_low" if near_low and down_from_high else "fuel_high", label=label, price=cur)
        message = self._llm_narrate(prompt, "fuel_price") or str(fallback)
        return message

    @staticmethod
    def _fuel_history(provider: Any, entity_id: str, now: datetime) -> list[float]:
        import time as _time
        hit = _fuel_history_cache.get(entity_id)
        if hit and _time.time() - hit[0] < _FUEL_HISTORY_TTL_S:
            return hit[1]
        history = provider.get_history(entity_id, now - timedelta(days=7), now, chunk_hours=24)
        values: list[float] = []
        for row in history or []:
            try:
                values.append(float(row.get("state")))
            except (TypeError, ValueError):
                continue
        if values:
            _fuel_history_cache[entity_id] = (_time.time(), values)
        return values

    @staticmethod
    def _fuel_station_name(entry: dict[str, Any], label: str) -> str:
        """'bft-willer Muster Str.  2 Diesel' → 'bft-willer'."""
        name = " ".join(str(entry.get("name") or "").split())
        if not name:
            return ""
        return name.split(" ")[0]

    @staticmethod
    def _select_fuel_entry(
        prices: dict[str, Any] | None, fuel_cfg: dict[str, Any], type_id: str, label: str
    ) -> dict[str, Any] | None:
        """Sensor für den Preis-Hinweis — dieselbe Auswahl wie die Display-Karte
        (FuelService.get_display_data): 1. feste Zuordnung Sorte → Sensor
        (``fuel_assignments``), 2. die gewählte Tankstelle
        (``selected_station_id``), 3. ohne gewählte Tankstelle die günstigste
        der Sorte über alle Sensoren (bisheriges Verhalten). Ist eine
        Tankstelle gewählt, aber nicht (mehr) in HA, gibt es keinen Hinweis —
        sonst ginge es um den Preis einer fremden Tankstelle."""
        from app.modules.fuel.service import FuelService

        grouped = (prices or {}).get("grouped") or {}
        entries = [e for items in grouped.values() if isinstance(items, list)
                   for e in items if isinstance(e, dict) and e.get("entity_id")]
        if not entries:
            return None

        fuel = FuelService(ha=object())  # nur Namens-/Sorten-Helfer, kein HA-Zugriff
        assignments = fuel_cfg.get("fuel_assignments")
        assigned = str((assignments or {}).get(type_id) or "").strip().lower() if isinstance(assignments, dict) else ""
        if assigned:
            for e in entries:
                if str(e["entity_id"]).lower() == assigned:
                    return e

        def _price(e: dict[str, Any]) -> float:
            try:
                return float(e.get("price"))
            except (TypeError, ValueError):
                return 99.0

        station_id = str(fuel_cfg.get("selected_station_id") or "").strip()
        if station_id:
            matches = [e for e in entries
                       if fuel._station_id(e) == station_id and fuel._detect_type_id(e) == type_id]
            return min(matches, key=_price) if matches else None

        same_type = grouped.get(label) or [e for e in entries if fuel._detect_type_id(e) == type_id]
        same_type = [e for e in same_type if isinstance(e, dict) and e.get("entity_id")]
        return min(same_type, key=_price) if same_type else None

    @staticmethod
    def _mark_fuel_run(today_str: str) -> None:
        with get_connection() as conn:
            write_state(conn, "insight_fuel_last_run_date", today_str)

    # ── PV-Überschuss ────────────────────────────────────────────

    def _check_pv_surplus(self, config: dict[str, Any], insights_cfg: dict[str, Any]) -> str | None:
        """Läuft bei jedem Loop-Tick. `grid` ist bei PvService bereits
        vorzeichenrichtig (positiv = Einspeisung/Überschuss), Edge-Detection
        + Cooldown verhindern Geflacker bei wechselnder Bewölkung."""
        pv_cfg = config.get("pv") or {}
        if not pv_cfg.get("enabled"):
            return None
        sensors = pv_cfg.get("sensors") or {}
        state = self.pv.get_state(sensors)
        if (state.get("grid") or {}).get("stale"):
            return None   # Wechselrichter weg → alter Wert, kein Überschuss-Hinweis
        grid_raw = (state.get("grid") or {}).get("value")
        try:
            grid_w = float(grid_raw)
        except (TypeError, ValueError):
            return None  # kein Grid-Sensor konfiguriert/verfügbar

        threshold = float(insights_cfg.get("pv_surplus_threshold_watts", 1500))
        now = datetime.now(timezone.utc)

        with get_connection() as conn:
            active = bool(read_state(conn, "insight_pv_surplus_active", False))
            last_fired_iso = read_state(conn, "insight_pv_surplus_last_fired_at", None)

        if grid_w < threshold:
            if active:
                with get_connection() as conn:
                    write_state(conn, "insight_pv_surplus_active", False)
            return None

        if active:
            return None

        if last_fired_iso:
            try:
                last_fired = datetime.fromisoformat(last_fired_iso)
                if (now - last_fired).total_seconds() < _PV_SURPLUS_COOLDOWN_SECONDS:
                    with get_connection() as conn:
                        write_state(conn, "insight_pv_surplus_active", True)
                    return None
            except ValueError:
                pass

        with get_connection() as conn:
            write_state(conn, "insight_pv_surplus_active", True)
            write_state(conn, "insight_pv_surplus_last_fired_at", now.isoformat())

        prompt = (
            f"PV-Beobachtung: aktuell speist die Solaranlage {grid_w:.0f} Watt Überschuss ins Netz ein "
            f"(Schwelle für 'viel': {threshold:.0f} Watt). "
            "Formuliere daraus einen kurzen, natürlichen Hinweis, dass jetzt ein guter Moment für "
            "stromintensive Aufgaben wäre (z.B. Waschmaschine, Geschirrspüler) "
            "(max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch)."
        )
        fallback = _Fixed("pv_surplus", watt=f"{grid_w:.0f}")
        message = self._llm_narrate(prompt, "pv_surplus") or str(fallback)
        # Konkreter Tipp, wenn ein E-Auto nicht lädt und nicht voll ist
        try:
            from app.modules.house_events.service import ev_charge_suggestion
            sug = ev_charge_suggestion(config, self.ha)
            if sug:
                message = f"{message.rstrip()} {sug[0]}"
                self._pv_actions = sug[1]
        except Exception:  # noqa: BLE001 — Tipp ist Beiwerk
            pass
        return message

    # ── Wetter morgen (+ Kalender-Kombi) ─────────────────────────

    def _check_weather_tomorrow(self, config: dict[str, Any]) -> str | None:
        """Läuft 1x/Tag ab 17 Uhr. Prüft zuerst das Zuhause-Wetter für morgen,
        reichert die Meldung automatisch um den Ort eines morgigen Termins an
        (falls einer ein `location`-Feld hat) — ein Toggle deckt beides ab."""
        now = datetime.now().astimezone()
        if now.hour < 17:
            return None
        today_str = now.date().isoformat()
        with get_connection() as conn:
            last_run = read_state(conn, "insight_weather_last_run_date", None)
        if last_run == today_str:
            return None
        with get_connection() as conn:
            write_state(conn, "insight_weather_last_run_date", today_str)

        weather_cls = self._weather_cls
        home_data = weather_cls().get_display_data()
        home_tomorrow = (home_data or {}).get("tomorrow") or {}
        if not home_tomorrow:
            return None

        notable = self._is_notable_weather(home_tomorrow)

        cal_cfg = config.get("calendar") or {}
        selected = cal_cfg.get("selected_calendars") or []
        tomorrow_date = (now + timedelta(days=1)).date()
        dest_location: str | None = None
        dest_summary: str | None = None
        try:
            events = HomeAssistantProvider().get_events_upcoming(days=2, selected_calendars=selected or None)
        except Exception:
            events = []
        for ev in events:
            start = ev.get("start") or {}
            start_raw = start.get("dateTime") or start.get("date")
            if not start_raw:
                continue
            try:
                ev_date = datetime.fromisoformat(str(start_raw).replace("Z", "+00:00")).date()
            except ValueError:
                continue
            if ev_date != tomorrow_date:
                continue
            loc = (ev.get("location") or "").strip()
            if loc:
                dest_location = loc
                dest_summary = ev.get("summary") or "Termin"
                break

        dest_tomorrow = None
        if dest_location:
            try:
                dest_data = weather_cls().get_display_data(location=dest_location)
                dest_tomorrow = (dest_data or {}).get("tomorrow")
            except Exception:
                dest_tomorrow = None
            if dest_tomorrow and self._is_notable_weather(dest_tomorrow):
                notable = True

        if not notable:
            return None

        home_desc = (
            f"Zuhause morgen: {home_tomorrow.get('description', '')}, "
            f"{home_tomorrow.get('temp_min')}–{home_tomorrow.get('temp_max')}°C, "
            f"Niederschlag {home_tomorrow.get('precipitation', 0)}mm."
        )
        dest_block = ""
        if dest_tomorrow:
            dest_block = (
                f" Termin morgen: '{dest_summary}' in {dest_location}, dort: "
                f"{dest_tomorrow.get('description', '')}, "
                f"{dest_tomorrow.get('temp_min')}–{dest_tomorrow.get('temp_max')}°C, "
                f"Niederschlag {dest_tomorrow.get('precipitation', 0)}mm."
            )

        prompt = (
            f"Wetter-Beobachtung für morgen. {home_desc}{dest_block} "
            "Formuliere daraus einen kurzen, natürlichen, hilfreichen Hinweis für morgen. Such dir "
            "selbst aus, was am nützlichsten ist — Kleidung, Schirm, Glätte, Fahrrad oder Auto, "
            "Wäsche draußen trocknen, Kinder warm anziehen o.ä. — und nicht immer die Jacke "
            "(max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch)."
        )
        from app.services.fixed_lines import weather_tip
        low, high = home_tomorrow.get("temp_min"), home_tomorrow.get("temp_max")
        fallback = _Fixed("weather", what=home_tomorrow.get("description") or "wechselhaft", low=low, high=high, tip=weather_tip(low, high, home_tomorrow.get("precipitation")))
        message = self._llm_narrate(prompt, "weather_tomorrow") or str(fallback)
        return message

    @staticmethod
    def _is_notable_weather(day: dict[str, Any]) -> bool:
        try:
            precip = float(day.get("precipitation") or 0)
        except (TypeError, ValueError):
            precip = 0.0
        try:
            tmin = float(day["temp_min"]) if day.get("temp_min") is not None else None
        except (TypeError, ValueError):
            tmin = None
        try:
            tmax = float(day["temp_max"]) if day.get("temp_max") is not None else None
        except (TypeError, ValueError):
            tmax = None
        if precip >= _WEATHER_RAIN_MM:
            return True
        if tmin is not None and tmin < _WEATHER_COLD_C:
            return True
        if tmax is not None and tmax > _WEATHER_HOT_C:
            return True
        return False

    # ── Roboter-Status (Geräte ohne eigene Benachrichtigungsregel) ──

    def _check_robot_status(self, config: dict[str, Any]) -> list[dict[str, Any]]:
        """Prüft ALLE konfigurierten Roboter (Mäher + Sauger) auf neue
        Warn-/Fehlerzustände — aber nur solche, für die noch keine eigene
        Benachrichtigungsregel existiert (die bleibt die primäre Quelle für
        ihren Roboter). Nutzt die bereits vorhandene, deterministische
        Severity-Klassifizierung aus RobotService — keine LLM-Trigger-
        Entscheidung, das LLM formuliert nur."""
        from app.services.notification_service import NotificationService
        from app.services.robot_service import RobotService

        robot_service = RobotService(ha=self.ha)
        robots = robot_service.list_robots_with_config(config)
        if not robots:
            return []

        covered = NotificationService(ha=self.ha)._entities_with_enabled_rules()

        results: list[dict[str, Any]] = []
        for robot in robots:
            entity_id = robot.get("entity_id") or ""
            if not entity_id or entity_id in covered:
                continue

            raw_state = robot.get("state") or ""
            from app.services import robot_status
            why = robot_status.cause(robot_service, robot)
            severity = "note" if why and why["care"] else self._robot_severity(robot_service, entity_id, raw_state, config)
            if severity is None:
                continue  # nicht eindeutig klassifiziert -> nicht proaktiv melden

            state_key = f"insight_robot_status_last_severity:{entity_id}"
            with get_connection() as conn:
                last_severity = read_state(conn, state_key, None)
            if severity == last_severity:
                continue
            with get_connection() as conn:
                write_state(conn, state_key, severity)

            if severity == "note" and last_severity == "error":
                continue  # Fehler erledigt, die Statusmeldung allein ist keine zweite Meldung wert
            if severity not in ("warning", "error", "note"):
                continue  # nur neue Probleme melden, nicht die Rückkehr zu ok

            label = robot.get("name") or entity_id
            translated = why["text"] if why else robot_service._translate_error_state(raw_state)
            prompt = (
                (f"Roboter-Beobachtung: {label} ist mit seiner Runde fertig. Statusmeldung, kein Fehler und keine Störung: '{translated}'. "
                 if why and why["care"] else
                 f"Roboter-Beobachtung: {label} meldet einen neuen Problemzustand: '{translated}'. ")
                + "Nenne genau diesen Grund und erfinde keine Folgen dazu. "
                "Formuliere daraus eine kurze, natürliche Meldung "
                "(max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch)."
            )
            fallback = _Fixed("robot_note" if why and why["care"] else "robot_problem", key=entity_id, label=label, why=str(translated).rstrip("."))
            history_key = f"robot_status:{entity_id}"
            message = self._llm_narrate(prompt, history_key) or str(fallback)
            if why and (not self._names_cause(message, translated)
                        or why["care"] and re.search(r"fehler|störung|defekt|problem", message, re.IGNORECASE)):
                message = str(fallback)      # „braucht eine kleine Pause“ verschwieg den Grund
            results.append({"entity_id": entity_id, "title": f"🤖 {label}", "message": message,
                            **({"note": True} if severity == "note" else {})})

        return results

    @staticmethod
    def _names_cause(message: str, cause: str) -> bool:
        stems = [w[:5].lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß]{5,}", cause) if w.lower() not in ("sollte", "einem", "einer", "werden")]
        return not stems or any(s in message.lower() for s in stems)

    @staticmethod
    def _robot_severity(robot_service: Any, entity_id: str, raw_state: str, config: dict[str, Any]) -> str | None:
        """Konservativere Variante von RobotService._severity_for_state:
        nur explizit als ok/warn/critical eingestufte Zustände zählen.
        RobotService._severity_for_state() wertet unbekannte Zustände
        standardmäßig als "error" — sinnvoll fürs Fehlerprotokoll (ein
        False-Positive dort ist billig), aber hier würde es zu Fehlalarm-
        Push-Benachrichtigungen führen: harmlose, saugerspezifische Zustände
        wie "charging_completed" oder "drying" stehen nicht in den eher
        mäher-lastigen Default-Listen und würden sonst als Fehler gemeldet.
        Unbekannte Zustände geben hier None zurück und werden nicht gemeldet
        (können aber über robots.state_mappings im Admin-Bereich explizit
        eingeordnet werden, dann greifen sie normal)."""
        normalized = robot_service._normalize_error_state(raw_state)
        rules = robot_service._robot_state_rules(config, entity_id)
        if normalized in rules["no_error"] or normalized in rules["ok"]:
            return "ok"
        if normalized in rules["warn"]:
            return "warning"
        # "error" ist der generische Marker, auf den RobotService._resolve_state()
        # jeden nicht explizit zugeordneten Fehler-Sensor-Wert reduziert (z.B.
        # über sensor.<slug>_error/_fehler) — muss hier wie critical behandelt
        # werden, sonst würden echte Fehler wieder als "unbekannt" durchfallen.
        if normalized in rules["critical"] or normalized == "error":
            return "error"
        return None

    # ── Fahrzeuge (Ladung fertig / Batterie niedrig) ────────────────

    def _check_vehicles(self, config: dict[str, Any], insights_cfg: dict[str, Any]) -> list[dict[str, Any]]:
        """Prüft alle konfigurierten E-Fahrzeuge auf zwei Ereignisse:
        Ladung beendet (noch eingesteckt) und niedriger Akkustand (weder
        ladend noch eingesteckt). Nutzt dieselbe Lade-/Steckererkennung wie
        VehicleService.record_charging() — keine eigene Interpretation der
        markenabhängigen Rohzustände."""
        from app.modules.vehicles.service import VehicleService

        vehicle_service = VehicleService(ha=self.ha)
        data = vehicle_service.list_vehicles(config)
        if not data.get("enabled"):
            return []

        threshold = float(insights_cfg.get("vehicle_battery_low_threshold_pct", 20))
        now = datetime.now(timezone.utc)
        results: list[dict[str, Any]] = []

        for vehicle in data.get("vehicles") or []:
            if not vehicle.get("ev_profile_enabled"):
                continue
            battery = vehicle.get("battery")
            if not battery:
                continue
            try:
                battery_pct = float(battery["state"])
            except (TypeError, ValueError):
                continue

            vehicle_id = vehicle.get("id") or vehicle.get("label") or "vehicle"
            label = vehicle.get("label") or vehicle_id

            charging_state = (vehicle.get("charging") or {}).get("state")
            plug_state = (vehicle.get("plug") or {}).get("state")
            is_charging = VehicleService._is_charging_state(charging_state or "")
            plug_connected = (
                VehicleService._is_plug_connected_state(plug_state)
                if plug_state is not None else is_charging
            )

            # ── Ladung fertig ───────────────────────────────────
            if charging_state is not None:
                charge_key = f"insight_vehicle_charging:{vehicle_id}"
                with get_connection() as conn:
                    last_charging = read_state(conn, charge_key, None)
                    write_state(conn, charge_key, is_charging)
                # Ohne Stecker-Sensor (z.B. Renault/Dacia ohne plug_entity) ist
                # „noch eingesteckt" unbekannt — direkt nach dem Laden ist der
                # Stecker aber fast immer noch drin → trotzdem melden.
                if last_charging is True and not is_charging and (plug_connected or plug_state is None):
                    prompt = (
                        f"Fahrzeug-Beobachtung: {label} hat den Ladevorgang beendet und ist noch "
                        f"eingesteckt, Akku bei {battery_pct:.0f}%. Formuliere daraus einen kurzen, "
                        "natürlichen Hinweis (max. 1 Satz, kein Markdown, keine Anführungszeichen, "
                        "auf Deutsch)."
                    )
                    fallback = _Fixed("vehicle_charged", key=str(vehicle_id), label=label, pct=f"{battery_pct:.0f}")
                    history_key = f"vehicle_charged:{vehicle_id}"
                    message = self._llm_narrate(prompt, history_key) or str(fallback)
                    results.append({
                        "entity_id": vehicle_id, "kind": "vehicle_charged",
                        "title": f"🔌 {label}", "message": message,
                    })

            # ── Batterie niedrig ────────────────────────────────
            low_active_key = f"insight_vehicle_battery_low_active:{vehicle_id}"
            low_fired_key = f"insight_vehicle_battery_low_last_fired_at:{vehicle_id}"
            with get_connection() as conn:
                active = bool(read_state(conn, low_active_key, False))
                last_fired_iso = read_state(conn, low_fired_key, None)

            is_low_and_idle = battery_pct < threshold and not is_charging and not plug_connected
            if not is_low_and_idle:
                if active:
                    with get_connection() as conn:
                        write_state(conn, low_active_key, False)
                continue
            if active:
                continue
            if last_fired_iso:
                try:
                    last_fired = datetime.fromisoformat(last_fired_iso)
                    if (now - last_fired).total_seconds() < _PV_SURPLUS_COOLDOWN_SECONDS:
                        with get_connection() as conn:
                            write_state(conn, low_active_key, True)
                        continue
                except ValueError:
                    pass

            with get_connection() as conn:
                write_state(conn, low_active_key, True)
                write_state(conn, low_fired_key, now.isoformat())

            prompt = (
                f"Fahrzeug-Beobachtung: {label} hat einen niedrigen Akkustand ({battery_pct:.0f}%) "
                "und lädt gerade nicht. Formuliere daraus einen kurzen, natürlichen Hinweis, bevor "
                "man losfährt (max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch)."
            )
            fallback = _Fixed("vehicle_low", key=str(vehicle_id), label=label, pct=f"{battery_pct:.0f}")
            history_key = f"vehicle_battery_low:{vehicle_id}"
            message = self._llm_narrate(prompt, history_key) or str(fallback)
            results.append({
                "entity_id": vehicle_id, "kind": "vehicle_battery_low",
                "title": f"🔋 {label}", "message": message,
            })

        return results

    # ── Unwetterwarnung (fester Sensor, z.B. DWD Weather Warnings) ──

    @staticmethod
    def _storm_watches() -> bool:
        """Der Unwetter-Wächter hat Auskunft für diesen Ort: Dann meldet er, der Sensor von früher wäre doppelt."""
        from app.modules.storm import service
        return service.current(IntegrationConfigService().get_config()) is not None

    def _check_severe_weather(self, insights_cfg: dict[str, Any]) -> str | None:
        """Liest einen vom Nutzer konfigurierten HA-Sensor (z.B. aus der
        offiziellen "DWD Weather Warnings"-Integration) aus — kein eigener
        DWD-Datenabruf, robot-core behandelt ihn wie jeden anderen
        HA-Sensor. Meldet nur ab Stufe 3 (Unwetterwarnung/Extreme
        Unwetterwarnung)."""
        entity_id = str(insights_cfg.get("severe_weather_entity_id") or "").strip()
        if not entity_id or self._storm_watches():
            return None
        state = self.ha.get_state(entity_id)
        attrs = (state or {}).get("attributes") or {}
        level: int | None = None
        if state:
            try:
                level = int(state.get("state"))
            except (TypeError, ValueError):
                try:
                    level = int(attrs.get("warning_1_level"))
                except (TypeError, ValueError):
                    level = None

        if level is None:
            # HA kurz weg/Sensor unlesbar: nichts zurücksetzen, sonst käme
            # eine noch laufende Warnung nach jedem Aussetzer erneut
            return None
        if level < 3:
            # Warnung vorbei → Signatur zurücksetzen, damit eine erneute
            # gleiche Warnung (Wochen später) wieder gemeldet wird
            with get_connection() as conn:
                if read_state(conn, "insight_severe_weather_last_signature", None) is not None:
                    write_state(conn, "insight_severe_weather_last_signature", None)
            return None

        headline = str(attrs.get("warning_1_headline") or "Unwetterwarnung").strip()
        region = str(attrs.get("region_name") or "").strip()
        description = str(attrs.get("warning_1_description") or "").strip()

        signature = f"{level}|{headline}"
        with get_connection() as conn:
            last_signature = read_state(conn, "insight_severe_weather_last_signature", None)
            write_state(conn, "insight_severe_weather_last_signature", signature)
        if signature == last_signature:
            return None

        region_part = f" für {region}" if region else ""
        prompt = (
            f"Unwetterwarnung{region_part}: '{headline}' (Stufe {level} von 4). "
            f"{('Details: ' + description) if description else ''} "
            "Formuliere daraus einen kurzen, sachlichen Warnhinweis für die Familie — HIER KEIN "
            "Humor oder Sarkasmus, das ist eine echte Sicherheitswarnung, kein beiläufiger Hinweis "
            "(max. 1-2 Sätze, kein Markdown, keine Anführungszeichen, auf Deutsch)."
        )
        fallback = f"⚠️ {headline}{region_part} (Stufe {level})."
        message = self._llm_narrate(prompt, "severe_weather", temperature=0.6) or fallback
        return message

    # ── Wiederholungs-Vermeidung ─────────────────────────────────

    def _recent_messages(self, key: str, limit: int = 3) -> list[str]:
        """Letzte generierte Meldungen für dieses Ereignis (z.B. 'pv_surplus'
        oder 'robot_status:vacuum.krumel_knecht') — dienen _llm_narrate als
        Negativbeispiele, damit nicht immer dieselbe Formulierung kommt."""
        with get_connection() as conn:
            history = read_state(conn, f"insight_recent_messages:{key}", [])
        return list(history)[-limit:] if isinstance(history, list) else []

    def _record_message(self, key: str, message: str, keep: int = 8) -> None:
        if not message:
            return
        with get_connection() as conn:
            history = read_state(conn, f"insight_recent_messages:{key}", [])
            history = list(history) if isinstance(history, list) else []
            history.append(message)
            write_state(conn, f"insight_recent_messages:{key}", history[-keep:])

    # ── LLM-Formulierung ─────────────────────────────────────────

    def _llm_narrate(self, prompt: str, history_key: str, temperature: float = 0.7) -> str | None:
        """Formuliert über app.services.narration (Zeitkontext, wechselnder
        Blickwinkel, Negativbeispiele, Ähnlichkeitsprüfung) und merkt sich
        das Ergebnis für die nächste Ansage desselben Ereignisses."""
        from app.services import narration
        system = (
            "Du bist Erika, ein aufmerksamer Haushaltsassistent. Du beobachtest "
            "selbständig Sensordaten und gibst hilfreiche, kurze Hinweise — freundlich, "
            "mit einer Prise trockenem Humor, aber nicht übertrieben, da dies keine "
            "Fehler- oder Alarmmeldungen sind, sondern beiläufige Beobachtungen. "
            "Erfinde keine Zahlen oder Fakten, die nicht im Prompt genannt wurden, und "
            "keine Gegenstände, Werkzeuge, Körperteile oder biologischen Handlungen, die "
            "zu einem erwähnten Gerät nicht passen. Du musst nicht jede genannte Zahl "
            "wiederholen — nimm nur, was für die Aussage wirklich zählt. "
            "Antworte ausschließlich auf Deutsch, kurz und natürlich."
        )
        if history_key == "severe_weather":
            system = system.replace(
                "mit einer Prise trockenem Humor, aber nicht übertrieben, da dies keine "
                "Fehler- oder Alarmmeldungen sind, sondern beiläufige Beobachtungen.",
                "bei Unwetterwarnungen sachlich und ohne Humor.",
            )
        text = narration.generate(system, prompt, avoid=self._recent_messages(history_key, limit=5),
                                  temperature=temperature)
        if text:
            self._record_message(history_key, text)
        return text
