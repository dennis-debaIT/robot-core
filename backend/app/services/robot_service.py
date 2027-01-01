from __future__ import annotations

import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database.db import get_connection
from app.services.homeassistant_service import HomeAssistantService


class RobotService:
    _HA_ERROR_LOOKBACK_DAYS = 2
    _NO_ERROR_STATES = {"kein fehler", "no_error", "none", "ok", "", "unknown", "unavailable"}
    _OK_STATUS_STATES = {"mowing", "docked", "charging", "idle", "paused", "returning", "returning_to_charge", "edgecut"}
    _WARN_ERROR_STATES = {"rain_delay", "rain_delayed"}
    # Steht im Fehler-Sensor, ist aber eine Statusmeldung: fertig, bitte Waschbrett reinigen
    _STATUS_NOTES = {"clean_mop_pad", *(f"deebot_{n}" for n in (106, 107, 113, 306, 311, 312, 319, 1021, 1024, 1027, 1052, 1053, 1061, 1062, 1071, 1094))}
    # Ecovacs meldet nur Nummern, die Beschreibung dazu ist englisch. 0 und 100 heißen „alles in Ordnung“.
    _DEEBOT = {
        101: "Akku schwach", 102: "Räder hängen in der Luft", 103: "Antriebsrad gestört", 104: "Absturzsensoren verschmutzt", 105: "Hängt fest", 106: "Seitenbürsten verbraucht",
        107: "Filter verbraucht", 108: "Seitenbürste klemmt", 109: "Hauptbürste klemmt", 110: "Staubbehälter fehlt", 111: "Stoßsensor klemmt", 112: "Lasersensor gestört",
        113: "Hauptbürste verbraucht", 114: "Staubbehälter voll", 115: "Akku gestört", 116: "Frontsensor gestört", 117: "Lagesensor gestört", 118: "Filter verstopft", 119: "Lüfter gestört",
        120: "Wassertank gestört", 125: "Wassertank gestört", 126: "Wassertank fehlt", 128: "Wischteller fehlen", 129: "Wischteller klemmt", 201: "Filter fehlt", 202: "Ultraschallsensor gestört",
        203: "Vorderrad gestört", 204: "Räder hängen in der Luft", 208: "Lichtsensor gestört", 209: "Abstandssensor gestört", 301: "Frischwassertank leer", 302: "Schmutzwassertank voll",
        303: "Frischwassertank fehlt", 304: "Schmutzwassertank fehlt", 305: "Schmutzwassertank voll", 306: "Filter im Waschbecken der Station fehlt", 307: "Station gestört",
        308: "Verbindung zur Station gestört", 310: "Deckel offen", 311: "Staubbeutel wechseln", 312: "Staubbeutel voll", 317: "Frischwassertank füllt sich nicht", 318: "Schmutzwassertank voll",
        319: "Reinigungsmittel fast leer", 322: "Frischwassertank leer oder nicht eingesetzt", 323: "Schmutzwassertank voll oder nicht eingesetzt", 404: "Gerät nicht erreichbar",
        418: "Steht in einer Sperrzone", 420: "Außerhalb der Karte", 1007: "Wischteller klemmt", 1021: "Reinigung fertig", 1024: "Akku schwach, fährt zum Laden",
        1027: "Findet die Ladestation nicht, fährt zum Startpunkt", 1052: "Wischpads wechseln", 1053: "Auftrag unterbrochen, fährt zum Laden", 1061: "Reinigung geht weiter",
        1062: "Erstellt eine neue Karte", 1068: "Findet seine Position nicht, fährt zum Laden", 1071: "Position gefunden", 1088: "Findet seine Position nicht", 1094: "Trocknet die Wischpads",
        2036: "Hindernis erkannt", 4200: "Gerät nicht erreichbar"}
    # Tätigkeiten, die im Zustand stehen, aber keine Störung sind
    _NOT_FAULTS = _OK_STATUS_STATES | {"starting", "cleaning", "searching_zone", "searching_home", "leaving", "completed", "resting"}
    _CRITICAL_ERROR_STATES = {
        "lifted",
        "lifted_during_mowing",
        "outside_wire",
        "wire_missing",
        "trapped",
        "blade_motor_blocked",
        "wheel_motor_blocked",
        "ultrasonic_sensor",
        "tilted",
        "battery_low",
        "battery_temp_low",
        "battery_temp_high",
        "no_home_signal",
        "obstacle",
    }
    _ROBOT_EXTRA_KEYS = [
        "batterie",
        "fehler",
        "error",
        "ladevorgang",
        "taglicher_fortschritt",
        "verbleibende_regenverzogerung",
        "batterietemperatur",
        "batteriespannung",
        "gesamte_laufzeit_des_mahers",
        "signalstarke",
        "batterieladezyklen_gesamt",
        "total_cleaning_time",
        "total_cleaned_area",
        "state",
        "battery_level",
        "charging_status",
        "charging_state",
    ]
    _ERROR_TRANSLATIONS = {
        "lifted": "Angehoben",
        "trapped": "Blockiert",
        "wire_missing": "Begrenzungsdraht fehlt",
        "outside_wire": "Außerhalb Begrenzungsdraht",
        "rain_delay": "Regenverzögerung",
        "rain_delayed": "Regenverzögerung",
        "mowing": "Mähen",
        "docked": "In Basisstation",
        "charging": "Lädt",
        "idle": "Bereit",
        "paused": "Pausiert",
        "returning": "Kehrt zurück",
        "returning_to_charge": "Kehrt zur Basis zurück",
        "edgecut": "Kantenschnitt",
        "error": "Fehler",
        "seeking_charger": "Sucht Ladestation",
        "blade_motor_blocked": "Klingenmotor blockiert",
        "wheel_motor_blocked": "Radmotor blockiert",
        "ultrasonic_sensor": "Ultraschallsensor-Fehler",
        "tilted": "Gekippt",
        "battery_low": "Batterie schwach",
        "battery_temp_low": "Batterie zu kalt",
        "battery_temperature_error": "Akku-Temperatur außerhalb des zulässigen Bereichs",
        "battery_temp_high": "Batterie zu heiß",
        "no_home_signal": "Kein Heimatsignal",
        "obstacle": "Hindernis erkannt",
        "lifted_during_mowing": "Angehoben während Mähens",
        "dust_bag_full": "Staubbeutel voll",
        "clean_mop_pad": "Das Waschbrett für das Wischpad sollte gereinigt werden",
        "drop": "Räder hängen in der Luft",
        "route": "Weg versperrt",
        "brush": "Hauptbürste klemmt",
        "side_brush": "Seitenbürste klemmt",
        "mop_removed": "Wischpad fehlt",
        "water_tank_dry": "Frischwassertank leer",
        "robot_stuck_on_obstacle": "Hängt an einem Hindernis fest",
        "timeout_finding_home": "Findet die Ladestation nicht",
        # Statuswerte von Saugrobotern — ohne Übersetzung landeten Rohwerte
        # wie 'completed' wörtlich in Meldungen ("Carsten meldet 'completed'")
        "completed": "Fertig",
        "cleaning": "Reinigt",
        "room_cleaning": "Reinigt Räume",
        "segment_cleaning": "Reinigt Räume",
        "zone_cleaning": "Reinigt Bereich",
        "spot_cleaning": "Reinigt Stelle",
        "sleeping": "Ruht",
        "auto_emptying": "Absaugen",
        "clean_add_water": "Wasser auffüllen",
        "washing": "Mopps waschen",
        "drying": "Mopps trocknen",
        "charging_completed": "Fertig geladen",
        "returning_home": "Kehrt zurück",
        "return_to_base": "Kehrt zurück",
    }
    _LAWN_COMMANDS = {"start_mowing", "dock", "pause"}
    _VACUUM_COMMANDS = {"start", "pause", "stop", "return_to_base", "clean_spot"}

    def __init__(self, ha: HomeAssistantService | None = None) -> None:
        self.ha = ha or HomeAssistantService()

    def _normalize_error_state(self, state: str) -> str:
        normalized = (state or "").strip().lower()
        return "rain_delay" if normalized == "rain_delayed" else normalized

    def _translate_error_state(self, state: str) -> str:
        normalized = self._normalize_error_state(state)
        explicit = {
            "no_error": "Kein Fehler",
            "rain_delay": "Regenverzögerung",
            "outside_wire": "Außerhalb Begrenzungsdraht",
            "lifted_during_mowing": "Angehoben während Mähens",
            "upside_down": "Mäher liegt auf dem Kopf",
        }
        if normalized in explicit:
            return explicit[normalized]
        if m := re.fullmatch(r"deebot_(-?\d+)", normalized):
            return self._DEEBOT.get(int(m[1])) or f"Gerätefehler (Code {m[1]})"
        found = self._ERROR_TRANSLATIONS.get(state, self._ERROR_TRANSLATIONS.get(normalized))
        if found:
            return found
        if re.fullmatch(r"[a-z0-9_]+", state or "") and "_" in state:
            # unbekannter Roh-Code („battery_temperature_error“) — nicht roh vorlesen
            return f"Gerätefehler (Code {state.replace('_', ' ')})"
        return state

    def _robot_state_rules(self, config: dict[str, Any] | None, entity_id: str) -> dict[str, set[str]]:
        mapping = (((config or {}).get("robots") or {}).get("state_mappings") or {}).get(entity_id) or {}

        def _state_set(key: str, defaults: set[str]) -> set[str]:
            values = mapping.get(key)
            if not isinstance(values, list):
                return set(defaults)
            normalized = {self._normalize_error_state(str(item)) for item in values if str(item).strip()}
            return normalized or set(defaults)

        return {
            "no_error": _state_set("no_error_states", self._NO_ERROR_STATES),
            "ok": _state_set("ok_states", self._OK_STATUS_STATES),
            "warn": _state_set("warn_states", self._WARN_ERROR_STATES),
            "critical": _state_set("critical_states", self._CRITICAL_ERROR_STATES),
        }

    def _severity_for_state(self, entity_id: str, raw_state: str, config: dict[str, Any] | None = None) -> str:
        normalized = self._normalize_error_state(raw_state)
        rules = self._robot_state_rules(config, entity_id)
        if normalized in self._STATUS_NOTES:
            return "ok"
        if normalized in rules["no_error"]:
            return "hidden"
        if normalized in rules["warn"]:
            return "warning"
        if normalized in rules["critical"] or normalized == "error":
            return "error"
        if normalized in rules["ok"]:
            return "ok"
        return "error"

    def _store_error_entry(
        self,
        entity_id: str,
        source_entity_id: str,
        raw_state: str,
        when: str,
        source: str,
    ) -> None:
        normalized = self._normalize_error_state(raw_state)
        if normalized in self._NO_ERROR_STATES or normalized in self._NOT_FAULTS or not when:
            return
        label = self._translate_error_state(raw_state)
        with get_connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO robot_error_history(
                    entity_id, source_entity_id, raw_state, label, occurred_at, source, imported_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    source_entity_id,
                    normalized,
                    label,
                    when,
                    source,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def _record_current_errors(
        self,
        entity_id: str,
        base_state: str,
        base_last_changed: str,
        extras: dict[str, dict[str, Any]],
    ) -> None:
        error_key = "fehler" if "fehler" in extras else "error"
        error_extra = extras.get("fehler") or extras.get("error") or {}
        error_state = (error_extra.get("state") or "").strip()
        error_changed = error_extra.get("last_changed") or base_last_changed
        if error_state:
            self._store_error_entry(
                entity_id,
                f"sensor.{entity_id.split('.', 1)[-1]}_{error_key}",
                error_state,
                error_changed,
                "ha_sensor",
            )
            return

        normalized_base = self._normalize_error_state(base_state)
        if normalized_base in self._WARN_ERROR_STATES or normalized_base in self._CRITICAL_ERROR_STATES:
            self._store_error_entry(entity_id, entity_id, base_state, base_last_changed, "ha_state")

    def _sync_error_history_from_ha(self, entity_id: str) -> None:
        robot_name = entity_id.split(".", 1)[-1]
        sensor_entity_id = f"sensor.{robot_name}_fehler"
        since = urllib.parse.quote(
            (datetime.now(timezone.utc) - timedelta(days=self._HA_ERROR_LOOKBACK_DAYS)).isoformat(),
            safe="",
        )
        params = urllib.parse.urlencode(
            {
                "filter_entity_id": sensor_entity_id,
                "minimal_response": "true",
                "no_attributes": "true",
            }
        )
        raw = self.ha.get_history(f"/history/period/{since}?{params}") or []
        history: list[dict[str, Any]] = raw[0] if raw else []
        for item in history:
            state = (item.get("state") or "").strip()
            when = item.get("last_changed", "")
            if not when:
                continue
            self._store_error_entry(entity_id, sensor_entity_id, state, when, "ha_history")

        # Logbook serverseitig auf den Fehlersensor filtern (sonst lädt HA
        # das komplette Logbuch der letzten Tage)
        entity_q = urllib.parse.quote(sensor_entity_id, safe="")
        logbook_raw = self.ha.get_history(f"/logbook/{since}?entity={entity_q}") or []
        if isinstance(logbook_raw, list):
            for item in logbook_raw:
                if (item.get("entity_id") or "") != sensor_entity_id:
                    continue
                state = (item.get("state") or "").strip()
                when = item.get("when", "")
                if not when:
                    continue
                self._store_error_entry(entity_id, sensor_entity_id, state, when, "ha_logbook")

    def bootstrap_error_history(self) -> None:
        robots = self.list_robots()
        for robot in robots:
            if robot.get("domain") != "lawn_mower":
                continue
            self._sync_error_history_from_ha(robot["entity_id"])

    def _read_local_error_history(
        self,
        entity_id: str,
        limit: int = 20,
        config: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT occurred_at, label, raw_state
                FROM robot_error_history
                WHERE entity_id = ?
                ORDER BY occurred_at DESC
                LIMIT ?
                """,
                (entity_id, limit * 30),
            ).fetchall()
        rows = self._merge_repeats(rows)
        entries = [
            {
                "when": row["occurred_at"],
                "state": self._translate_error_state(row["raw_state"]) + (f" ({row['count']}×)" if row["count"] > 1 else ""),
                "raw_state": row["raw_state"],
                "count": row["count"],
                "severity": self._severity_for_state(entity_id, row["raw_state"], config),
            }
            for row in rows
        ]
        return [entry for entry in entries if entry["severity"] != "hidden"][:limit]

    def _merge_repeats(self, rows: list[Any]) -> list[dict[str, Any]]:
        """Dieselbe Meldung mehrmals am Tag ist ein Eintrag mit Anzahl: Im Winter meldet der Mäher
        die Akku-Temperatur dutzendfach. Aus zwei Quellen gespeicherte Zeitpunkte zählen einmal."""
        out: list[dict[str, Any]] = []
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:                              # neueste zuerst
            code, at = row["raw_state"], str(row["occurred_at"])
            if code in self._NOT_FAULTS or code in self._NO_ERROR_STATES:
                continue
            entry = seen.get((code, at[:10]))
            if entry is None:
                entry = seen[(code, at[:10])] = {"raw_state": code, "occurred_at": at, "count": 0, "times": set()}
                out.append(entry)
            entry["times"].add(at[:19])
            entry["count"] = len(entry["times"])
        return out

    def list_robots(self) -> list[dict[str, Any]]:
        return self.list_robots_with_config(None)

    def list_robots_with_config(self, config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        states = self.ha.get_states()
        robots_config = (config or {}).get("robots") or {}
        all_sensors = {
            state.get("entity_id", ""): state
            for state in states
            if state.get("entity_id", "").startswith(("sensor.", "binary_sensor."))
        }

        all_sensor_ids = set(all_sensors.keys())

        robots: list[dict[str, Any]] = []
        for state in states:
            entity_id = state.get("entity_id", "")
            if not entity_id.startswith(("lawn_mower.", "vacuum.")):
                continue

            attrs = state.get("attributes", {})
            raw_slug = entity_id.split(".", 1)[-1]
            robot_name = self._resolve_robot_slug(raw_slug, all_sensor_ids)
            extras = self._collect_extras(robot_name, all_sensors)
            if eco := self._is_ecovacs(attrs):
                self._ecovacs_error_code(extras)
            battery = self._resolve_battery(attrs, extras)
            name = self._display_name(attrs.get("friendly_name", robot_name))
            robot_state = self._resolve_state(entity_id, state.get("state", "unknown"), extras, config)
            if eco:
                robot_state = self._ecovacs_state(robot_state, robot_name, all_sensors, extras)
            self._record_current_errors(
                entity_id,
                state.get("state", "unknown"),
                state.get("last_changed", ""),
                extras,
            )
            vacuum_cfg = (robots_config.get("vacuum_configs") or {}).get(entity_id) or {}
            extra_fields = {"water": bool(self._ecovacs_water(robot_name, states)[0])} if eco else {}
            robots.append(
                {
                    **extra_fields,
                    "entity_id": entity_id,
                    "sensor_slug": robot_name,  # aufgelöster Prefix für Sensor-Lookups
                    "domain": entity_id.split(".")[0],
                    "name": name,
                    "state": robot_state,
                    "base_state": state.get("state", "unknown"),
                    "battery": battery,
                    "extras": extras,
                    "last_changed": state.get("last_changed", ""),
                    "attributes": attrs,
                    "config": vacuum_cfg,
                }
            )

        all_entity_ids = {state.get("entity_id", "") for state in states}
        for robot in robots:
            slug = robot["entity_id"].split(".", 1)[-1]
            robot["_score"] = sum(1 for entity_id in all_entity_ids if slug in entity_id)

        seen: dict[str, dict[str, Any]] = {}
        for robot in sorted(robots, key=lambda item: item.get("_score", 0)):
            seen[robot["name"]] = robot
        result = sorted(seen.values(), key=lambda item: item["name"].lower())
        if config is not None:
            if robots_config.get("enabled") is False:
                return []
            selected = [str(item) for item in robots_config.get("selected_entities") or [] if str(item)]
            if selected:
                selected_set = set(selected)
                result = [robot for robot in result if robot.get("entity_id") in selected_set]
        try:
            from app.modules.robots import winter
            winter.apply(result)
        except Exception:  # noqa: BLE001 — ohne Winterschlaf bleibt der normale Zustand
            pass
        return result

    def get_error_log(self, entity_id: str, config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        robot_name = entity_id.split(".", 1)[-1]
        sensor_entity_id = f"sensor.{robot_name}_fehler"
        self._sync_error_history_from_ha(entity_id)

        mower_state = self.ha.get_state(entity_id)
        if isinstance(mower_state, dict):
            self._store_error_entry(
                entity_id,
                entity_id,
                (mower_state.get("state") or "").strip(),
                mower_state.get("last_changed", ""),
                "ha_state",
            )

        sensor_state = self.ha.get_state(sensor_entity_id)
        if isinstance(sensor_state, dict):
            self._store_error_entry(
                entity_id,
                sensor_entity_id,
                (sensor_state.get("state") or "").strip(),
                sensor_state.get("last_changed", ""),
                "ha_sensor",
            )

        return self._read_local_error_history(entity_id, limit=20, config=config)

    def command(self, entity_id: str, command: str) -> dict[str, Any]:
        domain = entity_id.split(".")[0]
        allowed = self._LAWN_COMMANDS if domain == "lawn_mower" else self._VACUUM_COMMANDS
        if command not in allowed:
            raise ValueError(f"Unbekannter Befehl: {command}")
        ok = self.ha.call_service(domain, command, {"entity_id": entity_id})
        out = {"ok": ok, "entity_id": entity_id, "command": command}
        if command in ("return_to_base", "stop"):
            from app.modules.watches import robot_after
            out["dropped"] = robot_after.drop(entity_id)
        return out

    # Admin/Display bilden Saugleistung & Wassermenge als 0-3-Skala ab (Labels
    # "Leise/Normal/Stark/Turbo" bzw. "Kein Wasser/Leicht trocken/Feucht/Nass").
    # Direkte Index-Zuordnung auf die tatsächlichen Dreame-HA-Optionen:
    # select.{slug}_suction_level: quiet/standard/strong/turbo (4 Stufen, 1:1).
    # select.{slug}_mop_pad_humidity: slightly_dry/moist/wet (nur 3 Stufen) —
    # 0 heißt "kein Wasser" (Modus nutzt den Wischmopp gar nicht) und wird
    # bewusst nicht gesendet, nicht auf "slightly_dry" verfälscht.
    _SUCTION_OPTIONS = ["quiet", "standard", "strong", "turbo"]
    _WATER_OPTIONS = [None, "slightly_dry", "moist", "wet"]

    # Ecovacs (Deebot): Die Räume stehen als {"kuche": 5} am Sauger selbst, ein Raum kann die Nummer 0 haben,
    # gestartet wird über vacuum.send_command. Die Betriebsart gibt es nur bei manchen Modellen als Auswahlfeld.
    _ECO_MODES = {"vacuum": "sweeping", "mop": "mopping", "vacuum_and_mop": "sweeping_and_mopping", "mop_after_vacuum": "mopping_after_sweeping"}
    _ECO_AREA_FEATURE = 16384
    # Home Assistant legt die Betriebsart bei Ecovacs an, schaltet sie aber ab Werk aus
    _ECO_HINT = ("Saugen und Wischen lassen sich noch nicht getrennt wählen. Falls dein Modell das kann: In Home Assistant beim Gerät "
                 "die ausgeblendete Entität für den Arbeitsmodus (Work mode) aktivieren, eine Minute warten und hier noch einmal importieren.")
    _ECO_WORDS = {"kuche": "Küche", "buro": "Büro", "draussen": "Draußen", "gastezimmer": "Gästezimmer", "gaste": "Gäste", "gastebad": "Gästebad", "gaste_wc": "Gäste-WC", "wc": "WC",
                  "nahzimmer": "Nähzimmer", "ankleide": "Ankleide", "waschekuche": "Waschküche", "waschkuche": "Waschküche", "wascheraum": "Wäscheraum", "wohnkuche": "Wohnküche",
                  "kaminzimmer": "Kaminzimmer", "obergeschoss": "Obergeschoss", "tur": "Tür", "eingang": "Eingang", "fur": "für", "und": "und", "der": "der", "im": "im"}

    _ECO_STATION = {"emptying_dustbin": "auto_emptying", "washing_mop": "washing", "drying_mop": "drying"}

    @classmethod
    def _is_ecovacs(cls, attrs: dict[str, Any]) -> bool:
        return bool(cls._ecovacs_rooms(attrs)) or "max_plus" in (attrs.get("fan_speed_list") or [])

    @staticmethod
    def _ecovacs_error_code(extras: dict[str, dict[str, Any]]) -> None:
        """„312“ → „deebot_312“, „0“ → „no_error“; sonst hieße „alles in Ordnung“ schon Fehler."""
        for key in ("fehler", "error"):
            if (e := extras.get(key)) and re.fullmatch(r"-?\d+(?:\.0)?", str(e.get("state") or "")):
                code = int(float(e["state"]))
                extras[key] = {**{k: v for k, v in e.items() if k != "description"}, "state": "no_error" if code in (0, 100) else f"deebot_{code}"}

    def _ecovacs_state(self, state: str, slug: str, sensors: dict[str, dict[str, Any]], extras: dict[str, dict[str, Any]]) -> str:
        """Die Integration setzt jede Nummer auf „error“, auch „Staubbeutel voll“; was die Station tut, steht in einem eigenen Sensor."""
        code = str((extras.get("fehler") or extras.get("error") or {}).get("state") or "")
        if state == "error" and code in self._STATUS_NOTES | {"no_error"}:
            state = "idle"
        if state in ("idle", "docked"):
            for eid, s in sensors.items():
                if eid.startswith(f"sensor.{slug}_") and str(s.get("state")) in self._ECO_STATION:
                    return self._ECO_STATION[str(s["state"])]
        return state

    @staticmethod
    def _ecovacs_water(slug: str, states: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        """Feld für die Wassermenge, je nach Modell eine Zahl oder eine Auswahl."""
        for s in states:
            eid, attrs = str(s.get("entity_id") or ""), s.get("attributes") or {}
            if str(s.get("state")) in ("unavailable", "None") or not eid.startswith((f"number.{slug}_", f"select.{slug}_")):
                continue
            if eid.startswith("select.") and {"low", "medium", "high"} <= set(attrs.get("options") or []) or eid.startswith("number.") and re.search(r"_(?:wasser|water)", eid):
                return eid, attrs
        return "", {}

    @staticmethod
    def _ecovacs_rooms(attrs: dict[str, Any]) -> list[tuple[int, str]]:
        """Räume aus dem Attribut ``rooms`` von Ecovacs; bei Dreame stehen dort Listen mit Karten."""
        rooms = attrs.get("rooms")
        if not isinstance(rooms, dict):
            return []
        out: list[tuple[int, str]] = []
        for key, ids in rooms.items():
            ids = ids if isinstance(ids, list) else [ids]
            if not ids or not all(isinstance(x, (int, str)) and not isinstance(x, bool) and str(x).isdigit() for x in ids):
                return []
            words = RobotService._ECO_WORDS
            name = words.get(str(key)) or " ".join(words.get(w) or w.capitalize() for w in str(key).split("_") if w)
            out += [(int(x), name if n == 1 else f"{name} {n}") for n, x in enumerate(ids, 1)]
        return sorted(out)

    def _ecovacs_mode_select(self, slug: str, state_map: dict[str, Any]) -> tuple[str, list[str]]:
        """Auswahlfeld der Betriebsart; der Name hängt von der Sprache in Home Assistant ab, die Werte nicht."""
        for eid, s in state_map.items():
            options = (s.get("attributes") or {}).get("options") or []
            if eid.startswith(f"select.{slug}_") and options and set(options) <= set(self._ECO_MODES):
                return eid, list(options)
        return "", []

    def _ecovacs_config(self, entity_id: str, slug: str, state_map: dict[str, Any], rooms: list[tuple[int, str]]) -> dict[str, Any]:
        attrs = (state_map.get(entity_id) or {}).get("attributes") or {}
        speeds = attrs.get("fan_speed_list") or []
        level = min(speeds.index(attrs["fan_speed"]), 3) if attrs.get("fan_speed") in speeds else 1
        labels = {"sweeping": "🧹 Nur saugen", "mopping": "💧 Nur wischen", "sweeping_and_mopping": "🧹+💧 Saugen & Wischen", "mopping_after_sweeping": "🧹→💧 Wischen nach Saugen"}
        keys = [self._ECO_MODES[o] for o in self._ecovacs_mode_select(slug, state_map)[1]]
        modes = ([{"key": k, "label": labels[k], "cleaning_mode_option": k, "suction_level": level, "water_volume": 0} for k in keys]
                 or [{"key": "standard", "label": "🧹 Reinigen", "cleaning_mode_option": "standard", "suction_level": level, "water_volume": 0}])
        picture = next((e for e in state_map if e.startswith((f"image.{slug}_", f"camera.{slug}_")) and e.rsplit("_", 1)[-1] in ("map", "karte")), "")
        return {"entity_id": entity_id, "slug": slug, "map_camera": picture, "rooms": [{"id": i, "name": n} for i, n in rooms], "modes": modes, "default_mode": modes[0]["key"],
                "hint": "" if keys else self._ECO_HINT}

    def _clean_ecovacs(self, entity_id: str, segments: list[Any], body: dict[str, Any], state_map: dict[str, Any], slug: str) -> dict[str, Any]:
        attrs = (state_map.get(entity_id) or {}).get("attributes") or {}
        mode = str(body.get("cleaning_mode_option") or "")
        select, options = self._ecovacs_mode_select(slug, state_map)
        if want := next((o for o in options if self._ECO_MODES[o] == mode), None):
            self.ha.call_service("select", "select_option", {"entity_id": select, "option": want})
            time.sleep(1)
        speeds = attrs.get("fan_speed_list") or []
        try:
            level = int(body["suction_level"])
        except (KeyError, TypeError, ValueError):
            level = -1
        if speeds and level >= 0 and mode != "mopping" and speeds[min(level, len(speeds) - 1)] != attrs.get("fan_speed"):
            self._remember(entity_id, entity_id, str(attrs.get("fan_speed") or ""), speeds[min(level, len(speeds) - 1)], "fan_speed")
            self.ha.call_service("vacuum", "set_fan_speed", {"entity_id": entity_id, "fan_speed": speeds[min(level, len(speeds) - 1)]})
        try:
            wet = int(body.get("water_volume") or 0)
        except (TypeError, ValueError):
            wet = 0
        water, about = self._ecovacs_water(slug, list(state_map.values()))
        if water and wet in (1, 2, 3) and mode != "sweeping":
            if water.startswith("select."):
                self.ha.call_service("select", "select_option", {"entity_id": water, "option": ("low", "medium", "high")[wet - 1]})
            else:
                low, high = float(about.get("min") or 0), float(about.get("max") or 100)
                self.ha.call_service("number", "set_value", {"entity_id": water, "value": round(low + (high - low) * (0.2, 0.5, 0.8)[wet - 1])})
        ids = [int(s) for s in segments]
        try:
            as_list = bool(int(attrs.get("supported_features") or 0) & self._ECO_AREA_FEATURE)
        except (TypeError, ValueError):
            as_list = False                   # ältere Fassungen erwarten „0,4“ als Text
        times = max(1, int(body.get("cleaning_times") or 1))
        ok, why = self._start_ecovacs(entity_id, slug, {
            "area": [("spot_area", {"rooms": ids if as_list else ",".join(map(str, ids)), "cleanings": times})],
            "free": [("setCleanCount", {"count": times}),
                     ("clean_V2", {"act": "start", "content": {"type": "freeClean", "value": ";".join(f"1,{i}" for i in ids)}})]})
        out: dict[str, Any] = {"ok": ok, "segments": segments, "mode": mode}
        if not ok:
            out.update(error=why.get("text", ""), error_kind=why.get("kind", ""), error_detail=why.get("detail", ""))
        return out

    def _start_ecovacs(self, entity_id: str, slug: str, ways: dict[str, list[tuple[str, dict[str, Any]]]]) -> tuple[bool, dict[str, str]]:
        """Neuere Modelle lehnen den Raumbefehl der Integration ab („unknown type“, nur im HA-Protokoll), HA meldet
        trotzdem Erfolg. Deshalb nachsehen, ob er losfährt, sonst das neue Format schicken und das passende merken."""
        key = f"ecovacs_start:{entity_id}"
        with get_connection() as conn:
            row = conn.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
        known = row["value"] if row and row["value"] in ways else ""
        order = sorted(ways, key=lambda w: w != known)
        running = self._robot_started(entity_id)      # fährt er schon, ist kein Unterschied zu sehen
        washing = self._ecovacs_washing(slug)         # wäscht die Station noch vom letzten Mal, sagt das nichts
        accepted, kind, detail = False, "", ""
        for way in order[:1] if running else order:
            for command, params in ways[way]:         # das Ergebnis des letzten Befehls zählt
                ok, kind, detail = self._call_segment_service({"entity_id": entity_id, "command": command, "params": params})
            accepted = accepted or ok
            if running and ok:
                return True, {}
            for _ in range(self._ECO_CHECKS):
                time.sleep(1)
                if self._robot_started(entity_id) or (not washing and self._ecovacs_washing(slug)):
                    if way != known:
                        with get_connection() as conn:
                            conn.execute("INSERT OR REPLACE INTO system_state(key, value) VALUES (?, ?)", (key, way))
                    return True, {}
        why = {"kind": "not_started", "detail": "", "text": "Der Roboter hat den Auftrag bekommen, ist aber nicht losgefahren. Bitte in der "
               "Ecovacs-App nachsehen, ob er etwas meldet."} if accepted else self._explain_start_failure(kind, detail, "Ecovacs")
        try:
            from app.audit.service import AuditService
            AuditService().log_warn(source="robots", message=f"Start von {entity_id} fehlgeschlagen ({' und '.join(order)}): {why['kind']}")
        except Exception:  # noqa: BLE001
            pass
        return False, why

    def _ecovacs_washing(self, slug: str) -> bool:
        """Vor dem Wischen feuchtet die Station erst die Pads an."""
        return any(str(s.get("entity_id") or "").startswith(f"sensor.{slug}_") and s.get("state") == "washing_mop" for s in self.ha.get_states())

    def strengths(self, entity_id: str) -> tuple[bool, bool]:
        """(Saugstufe, Wassermenge): Was sich bei diesem Roboter einstellen lässt. Ohne Auskunft gilt: geht."""
        try:
            states = self.ha.get_states() or []
            state_map = {s.get("entity_id", ""): s for s in states}
            if entity_id not in state_map:
                return True, True
            attrs = state_map[entity_id].get("attributes") or {}
            slug = self._resolve_robot_slug(entity_id.split(".", 1)[-1], set(state_map))
            if self._is_ecovacs(attrs):
                return bool(attrs.get("fan_speed_list")), bool(self._ecovacs_water(slug, states)[0])
            return f"select.{slug}_suction_level" in state_map, f"select.{slug}_mop_pad_humidity" in state_map or f"number.{slug}_wetness_level" in state_map
        except Exception:  # noqa: BLE001
            return True, True

    @staticmethod
    def _remember(robot: str, entity_id: str, before: str, now: str, attr: str = "", usual: str = "") -> None:
        """Für das Zurückstellen nach der Fahrt (robot_restore); darf den Start nie stören."""
        try:
            from app.modules.watches import robot_restore
            if usual and usual == now:
                robot_restore.forget(robot, entity_id)        # Fahrt wie eingerichtet: nichts zurückzustellen
            else:
                robot_restore.remember(robot, entity_id, before, now, attr)
        except Exception:  # noqa: BLE001
            pass

    def _usual_suction(self, entity_id: str, mode: str) -> str:
        """Die im Admin eingerichtete Saugstufe für diese Betriebsart, sonst leer."""
        try:
            from app.services.integration_config_service import IntegrationConfigService
            robots = (IntegrationConfigService().get_config() or {}).get("robots") or {}
            modes = ((robots.get("vacuum_configs") or {}).get(entity_id) or {}).get("modes") or []
            return next((self._SUCTION_OPTIONS[int(m["suction_level"])] for m in modes if mode and mode in (m.get("cleaning_mode_option"), m.get("key"))), "")
        except Exception:  # noqa: BLE001
            return ""

    def _unlock_settings(self, robot: str, slug: str, state_map: dict[str, Any]) -> None:
        """„Individuell je Raum“ aus der Dreame-App sperrt Betriebsart, Saugstufe und Wassermenge: Home Assistant
        meldet die Felder dann als nicht verfügbar, und „nur saugen“ wischte trotzdem. Wie CleanGenius ausschalten."""
        switch = f"switch.{slug}_customized_cleaning"
        if str((state_map.get(switch) or {}).get("state") or "").lower() != "on":
            return
        self._remember(robot, switch, "on", "off")
        self.ha.call_service("switch", "turn_off", {"entity_id": switch})
        for _ in range(10):
            time.sleep(1)
            st = (self.ha.get_state(f"select.{slug}_cleaning_mode") or {}).get("state")
            if str(st or "unavailable").lower() != "unavailable":
                return

    def clean_segments(self, body: dict[str, Any]) -> dict[str, Any]:
        entity_id = str(body.get("entity_id") or "")
        if not entity_id:
            raise ValueError("Kein Saugroboter ausgewählt")
        segments = body.get("segments", [])
        mode_option    = body.get("cleaning_mode_option", "")
        suction_level  = body.get("suction_level")
        water_volume   = body.get("water_volume")
        cleaning_times = int(body.get("cleaning_times") or 1)
        if not segments:
            raise ValueError("Keine Räume ausgewählt")

        raw_slug = entity_id.split(".", 1)[-1]
        states = self.ha.get_states()
        state_map = {s.get("entity_id", ""): s for s in states}
        slug = self._resolve_robot_slug(raw_slug, set(state_map.keys()))
        if self._ecovacs_rooms((state_map.get(entity_id) or {}).get("attributes") or {}):
            return self._clean_ecovacs(entity_id, segments, body, state_map, slug)

        if mode_option:
            # CleanGenius (Dreame-KI-Automatikmodus) übersteuert die manuelle
            # cleaning_mode-Auswahl, solange es aktiv ist: lief der letzte Auftrag im
            # CleanGenius-Modus (statt eines manuell gewählten Modus), ignoriert der
            # Roboter die hier gesetzte Stufe und nutzt weiter seine eigene
            # KI-Einschätzung — daher "letzte Einstellung" statt der neu gewählten.
            # Explizit ausschalten, sofern der Roboter die Entity überhaupt hat
            # (nicht jedes Modell/jede Dreame-Integration bringt CleanGenius mit).
            cleangenius_entity = f"select.{slug}_cleangenius"
            if cleangenius_entity in state_map:
                self.ha.call_service(
                    "select",
                    "select_option",
                    {"entity_id": cleangenius_entity, "option": "off"},
                )
                time.sleep(1)
            self._unlock_settings(entity_id, slug, state_map)
            self.ha.call_service(
                "select",
                "select_option",
                {"entity_id": f"select.{slug}_cleaning_mode", "option": mode_option},
            )
            time.sleep(2)

        try:
            suction_idx = int(suction_level) if suction_level is not None else None
        except (TypeError, ValueError):
            suction_idx = None
        if suction_idx is not None and 0 <= suction_idx < len(self._SUCTION_OPTIONS):
            suction_entity = f"select.{slug}_suction_level"
            if suction_entity in state_map:
                if mode_option != "mopping":
                    # Zurück geht es auf die eingerichtete Stufe, nicht auf den Rest einer früheren Turbo-Fahrt.
                    usual = self._usual_suction(entity_id, mode_option)
                    self._remember(entity_id, suction_entity, usual or str(state_map[suction_entity].get("state") or ""), self._SUCTION_OPTIONS[suction_idx], usual=usual)
                self.ha.call_service(
                    "select",
                    "select_option",
                    {"entity_id": suction_entity, "option": self._SUCTION_OPTIONS[suction_idx]},
                )

        try:
            water_idx = int(water_volume) if water_volume is not None else None
        except (TypeError, ValueError):
            water_idx = None
        if water_idx is not None and 0 <= water_idx < len(self._WATER_OPTIONS):
            water_option = self._WATER_OPTIONS[water_idx]
            water_entity = f"select.{slug}_mop_pad_humidity"
            wetness = state_map.get(f"number.{slug}_wetness_level")
            if water_option and wetness and mode_option != "sweeping":
                # Neuere Modelle haben statt drei Stufen eine Zahl (1–32); bis 5 gilt als leicht, ab 27 als nass
                about = wetness.get("attributes") or {}
                low, high = float(about.get("min") or 1), float(about.get("max") or 32)
                self.ha.call_service("number", "set_value", {"entity_id": wetness["entity_id"], "value": round(low + (high - low) * (4, 15, 26)[water_idx - 1] / 31)})
            elif water_option and water_entity in state_map:
                self.ha.call_service(
                    "select",
                    "select_option",
                    {"entity_id": water_entity, "option": water_option},
                )

        service_data: dict[str, Any] = {
            "entity_id": entity_id,
            "segments":  segments,
        }
        if cleaning_times > 1:
            service_data["repeats"] = cleaning_times

        ok, why = self._start_segments_detail(entity_id, service_data)
        if ok:
            # Für die Restlaufzeit mitschreiben, was genau gestartet wurde
            # (Räume, Modus, Zyklen) — HA kennt bei Starts nicht alles davon.
            try:
                from app.modules.robots.eta import EtaService, record_start
                attrs = (state_map.get(entity_id) or {}).get("attributes") or {}
                rooms = EtaService(ha=self.ha, provider=object()).segment_names(entity_id, segments, attrs)
                suction = (self._SUCTION_OPTIONS[suction_idx]
                           if suction_idx is not None and 0 <= suction_idx < len(self._SUCTION_OPTIONS) else None)
                record_start(entity_id, rooms, mode_option or "", cleaning_times, suction)
            except Exception:  # noqa: BLE001 — Mitschreiben darf den Start nie stören
                pass
        out: dict[str, Any] = {"ok": ok, "segments": segments, "mode": mode_option}
        if not ok:
            out["error"] = why.get("text", "")
            out["error_kind"] = why.get("kind", "")
            out["error_detail"] = why.get("detail", "")
        return out

    _START_CHECK_S = 5.0
    _ECO_CHECKS = 7
    _WORKING_STATES = {"cleaning", "room_cleaning", "segment_cleaning", "zone_cleaning", "sweeping",
                       "mopping", "sweeping_and_mopping", "customized_cleaning"}

    def _robot_started(self, entity_id: str) -> bool:
        st = self.ha.get_state(entity_id) or {}
        attrs = st.get("attributes") or {}
        return (str(st.get("state") or "").lower() == "cleaning"
                or str(attrs.get("status") or "").lower() in self._WORKING_STATES)

    def _start_segments(self, entity_id: str, service_data: dict[str, Any], sleep: Any = None) -> bool:
        return self._start_segments_detail(entity_id, service_data, sleep)[0]

    def _call_segment_service(self, service_data: dict[str, Any]) -> tuple[bool, str, str]:
        service = ("vacuum", "send_command") if "command" in service_data else ("dreame_vacuum", "vacuum_clean_segment")
        detail_fn = getattr(self.ha, "call_service_detail", None)
        if callable(detail_fn):
            return detail_fn(*service, service_data)
        ok = self.ha.call_service(*service, service_data)
        return bool(ok), ("" if ok else "unknown"), ""

    def _start_segments_detail(self, entity_id: str, service_data: dict[str, Any],
                               sleep: Any = None) -> tuple[bool, dict[str, str]]:
        """Dreame-Roboter werden über die Cloud gesteuert. Hängt die (16.12.,
        19:39: "Read timed out", HA antwortet 500), ist der Befehl manchmal
        trotzdem angekommen — erst nachsehen, dann einmal neu versuchen.

        Klappt es nicht, sagt das zweite Element, woran es lag. Nicht jeder
        Fehler ist die Cloud: am 17.12. war es ein Fehler in der Dreame-
        Integration v2.0.4 (TypeError), der nur im HA-Log stand."""
        sleep = sleep or time.sleep
        ok, kind, detail = self._call_segment_service(service_data)
        if ok:
            return True, {}
        for attempt in range(2):
            sleep(self._START_CHECK_S)
            try:
                if self._robot_started(entity_id):
                    return True, {}
            except Exception:  # noqa: BLE001
                pass
            if attempt == 0:
                ok, kind, detail = self._call_segment_service(service_data)
                if ok:
                    return True, {}
        why = self._explain_start_failure(kind, detail, "Ecovacs" if "command" in service_data else "Dreame")
        try:
            from app.audit.service import AuditService
            AuditService().log_warn(
                source="robots",
                message=f"Start von {entity_id} fehlgeschlagen (2 Versuche): {why['kind']}"
                        + (f" — {why['detail']}" if why.get("detail") else ""),
            )
        except Exception:  # noqa: BLE001
            pass
        return False, why

    def _explain_start_failure(self, kind: str, detail: str, maker: str = "Dreame") -> dict[str, str]:
        if kind == "no_token":
            return {"kind": "no_ha", "detail": "",
                    "text": "Home Assistant ist nicht verbunden, der Roboter kann nicht gestartet werden."}
        if kind in ("timeout", "connection"):
            return {"kind": "timeout", "detail": detail,
                    "text": "Der Roboter hat den Startbefehl nicht angenommen: Home Assistant hat nicht "
                            f"rechtzeitig geantwortet, meist hängt dann die {maker}-Cloud. "
                            "Bitte gleich nochmal versuchen."}
        # HA hat geantwortet, aber abgelehnt — der echte Grund steht oft nur im HA-Log
        log_err = ""
        log_fn = getattr(self.ha, "recent_log_error", None)
        if callable(log_fn):
            try:
                log_err = log_fn(maker.lower()) or ""
            except Exception:  # noqa: BLE001
                log_err = ""
        if log_err:
            return {"kind": "integration", "detail": log_err,
                    "text": "Der Roboter hat den Startbefehl nicht angenommen: Die " + f"{maker}-Integration in "
                            f"Home Assistant meldet einen Fehler ({log_err}). Oft hilft ein Update der "
                            "Integration in HACS."}
        if detail:
            return {"kind": "ha_error", "detail": detail,
                    "text": f"Der Roboter hat den Startbefehl nicht angenommen. Home Assistant meldet: {detail}."}
        return {"kind": "unknown", "detail": "",
                "text": "Der Roboter hat den Startbefehl nicht angenommen. Bitte gleich nochmal versuchen; "
                        "Details stehen im Home-Assistant-Protokoll."}

    def detect_vacuum_config(self, entity_id: str) -> dict[str, Any]:
        """Liest Räume, Kamera und Modi automatisch aus HA-Entities."""
        import re as _re

        raw_slug = entity_id.split(".", 1)[-1]
        states = self.ha.get_states()
        state_map = {s.get("entity_id", ""): s for s in states}

        slug = self._resolve_robot_slug(raw_slug, set(state_map.keys()))

        if eco := self._ecovacs_rooms((state_map.get(entity_id) or {}).get("attributes") or {}):
            return self._ecovacs_config(entity_id, slug, state_map, eco)

        # Räume: select.{slug}_room_N_name
        rooms: list[dict[str, Any]] = []
        for eid, s in state_map.items():
            m = _re.match(rf"select\.{_re.escape(slug)}_room_(\d+)_name$", eid)
            if not m:
                continue
            room_id = int(m.group(1))
            name = (s.get("state") or "").strip()
            if state_map.get(f"select.{slug}_room_{room_id}_visibility", {}).get("state") == "invisible":
                continue
            if name and name not in ("unknown", "unavailable"):
                rooms.append({"id": room_id, "name": name})
        rooms.sort(key=lambda r: r["id"])

        # Kamera
        map_camera = ""
        for candidate in [f"camera.{slug}_map", f"camera.{slug}_current_map"]:
            if candidate in state_map:
                map_camera = candidate
                break

        # Modi
        _MODE_DEFAULTS: dict[str, dict[str, Any]] = {
            "sweeping":               {"label": "🧹 Nur saugen",              "suction_level": 3, "water_volume": 0},
            "mopping":                {"label": "💧 Nur wischen",             "suction_level": 0, "water_volume": 3},
            "sweeping_and_mopping":   {"label": "🧹+💧 Saugen & Wischen",     "suction_level": 3, "water_volume": 3},
            "sweeping_then_mopping":  {"label": "🧹→💧 Saugen, dann Wischen", "suction_level": 3, "water_volume": 3},
            "mopping_after_sweeping": {"label": "🧹→💧 Wischen nach Saugen",  "suction_level": 3, "water_volume": 3},
        }

        # 1. Versuch: globaler cleaning_mode Select
        raw_options: list[str] = []
        mode_select = state_map.get(f"select.{slug}_cleaning_mode")
        if mode_select:
            raw_options = mode_select.get("attributes", {}).get("options") or []

        # 2. Fallback: eindeutige Werte aus per-Raum cleaning_mode Selects
        if not raw_options:
            seen: set[str] = set()
            for eid, s in state_map.items():
                if not _re.match(rf"select\.{_re.escape(slug)}_room_\d+_cleaning_mode$", eid):
                    continue
                opt = (s.get("state") or "").strip()
                if opt and opt not in ("unknown", "unavailable") and opt not in seen:
                    seen.add(opt)
                    raw_options.append(opt)

        modes: list[dict[str, Any]] = []
        for opt in raw_options:
            key = opt.lower().replace(" ", "_")
            defaults = _MODE_DEFAULTS.get(key, {})
            modes.append({
                "key":                  key,
                "label":                defaults.get("label", opt),
                "cleaning_mode_option": opt,
                "suction_level":        defaults.get("suction_level", 3),
                "water_volume":         defaults.get("water_volume", 0),
            })

        return {
            "entity_id":    entity_id,
            "slug":         slug,
            "map_camera":   map_camera,
            "rooms":        rooms,
            "modes":        modes,
            "default_mode": modes[0]["key"] if modes else "",
        }

    def get_robot_sensors(self, robot_name: str) -> dict[str, dict[str, Any]]:
        states = self.ha.get_states()
        all_ids = {s.get("entity_id", "") for s in states}
        slug = self._resolve_robot_slug(robot_name, all_ids)
        sensors: dict[str, dict[str, Any]] = {}
        selects: dict[str, dict[str, Any]] = {}
        for state in states:
            entity_id = state.get("entity_id", "")
            if not entity_id.startswith(("sensor.", "select.")):
                continue
            if not entity_id.startswith((f"sensor.{slug}_", f"select.{slug}_")):
                continue
            attrs = state.get("attributes", {})
            entry = {
                "state": state.get("state", ""),
                "unit": attrs.get("unit_of_measurement", ""),
                "name": attrs.get("friendly_name", entity_id),
                "options": attrs.get("options", []),
            }
            if entity_id.startswith("sensor."):
                sensors[entity_id] = entry
            else:
                selects[entity_id] = entry
        return {"sensors": sensors, "selects": selects}

    @staticmethod
    def _resolve_robot_slug(raw_slug: str, all_entity_ids: set[str]) -> str:
        """vacuum.carsten_carsten hat Entities mit Prefix 'carsten', nicht 'carsten_carsten'.
        Probiert progressiv kürzere Prefixe bis einer auf tatsächliche Entities passt."""
        parts = raw_slug.split("_")
        for length in range(len(parts), 0, -1):
            candidate = "_".join(parts[:length])
            if (any(eid.startswith(f"sensor.{candidate}_") for eid in all_entity_ids)
                    or any(eid.startswith(f"select.{candidate}_room_") for eid in all_entity_ids)
                    or f"camera.{candidate}_map" in all_entity_ids):
                return candidate
        return raw_slug

    def _collect_extras(
        self,
        robot_name: str,
        all_sensors: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        extras: dict[str, dict[str, Any]] = {}
        for key in self._ROBOT_EXTRA_KEYS:
            for prefix in (f"sensor.{robot_name}", f"binary_sensor.{robot_name}"):
                sensor_data = all_sensors.get(f"{prefix}_{key}")
                if not sensor_data:
                    continue
                raw = (sensor_data.get("state") or "").strip()
                if raw in ("unavailable", "unknown", ""):
                    break
                attrs = sensor_data.get("attributes", {})
                extras[key] = {
                    "state": raw,
                    "unit": attrs.get("unit_of_measurement", ""),
                    "name": attrs.get("friendly_name", key),
                    "last_changed": sensor_data.get("last_changed", ""),
                }
                if key in ("fehler", "error") and attrs.get("description"):
                    extras[key]["description"] = str(attrs["description"])   # Klartext des Geräts
                break
        return extras

    @staticmethod
    def _resolve_battery(attrs: dict[str, Any], extras: dict[str, dict[str, Any]]) -> float | int | None:
        battery = attrs.get("battery_level") or attrs.get("battery")
        for key in ("batterie", "battery_level"):
            if battery is None and key in extras:
                try:
                    battery = float(extras[key]["state"])
                except ValueError:
                    pass
        return battery

    @staticmethod
    def _display_name(raw_name: str) -> str:
        words = raw_name.split()
        midpoint = len(words) // 2
        if len(words) >= 2 and len(words) % 2 == 0 and words[:midpoint] == words[midpoint:]:
            return " ".join(words[:midpoint])
        return raw_name

    def _resolve_state(
        self,
        entity_id: str,
        base_state: str,
        extras: dict[str, dict[str, Any]],
        config: dict[str, Any] | None = None,
    ) -> str:
        robot_state = base_state
        detailed_state = (extras.get("state", {}).get("state") or "").strip().lower()
        if entity_id.startswith("vacuum.") and detailed_state not in ("", "unknown", "unavailable"):
            robot_state = detailed_state

        rules = self._robot_state_rules(config, entity_id)
        error_extra = extras.get("fehler") or extras.get("error") or {}
        error_state = self._normalize_error_state(error_extra.get("state") or "")
        if error_state in self._STATUS_NOTES:
            return robot_state
        if error_state in rules["warn"]:
            return error_state
        if error_state in rules["critical"]:
            return "error"
        if error_state and error_state not in rules["no_error"]:
            return "error"
        return robot_state
