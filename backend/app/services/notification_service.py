from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.database.db import get_connection, read_state, write_state
from app.services.homeassistant_service import HomeAssistantService


# Rückkehr-Zustände von Robotern: Saugroboter fahren mitten in der Reinigung
# zur Station (Absaugen, Mopp waschen, Nachladen) und putzen nach ~30 s
# weiter. Solche Zwischenstopps wurden als "fertig" gemeldet (bis zu 11
# Meldungen am Tag statt 6). Darum wird bei diesen Zuständen erst nach
# RETURN_SETTLE_SECONDS gemeldet, und nur, wenn er nicht weiterarbeitet.
RETURN_STATES = {"returning", "returning_to_charge", "returning_home", "return_to_base", "seeking_charger"}
WORKING_STATES = {
    "cleaning", "room_cleaning", "segment_cleaning", "zone_cleaning", "spot_cleaning",
    "mopping", "sweeping", "mowing", "edgecut",
}
RETURN_SETTLE_SECONDS = 300
PENDING_PREFIX = "notification_pending:"

_DEVICE_KINDS = {"vacuum": "Saugroboter", "lawn_mower": "Mähroboter"}


def _seconds_since(iso: Any) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(str(iso))).total_seconds()
    except Exception:
        return float("inf")   # kaputter Eintrag → nicht ewig warten


class NotificationService:
    def __init__(self, ha: HomeAssistantService | None = None) -> None:
        self.ha = ha or HomeAssistantService()

    # ── Regeln ───────────────────────────────────────────────────

    def list_rules(self) -> list[dict[str, Any]]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM notification_rules ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_rule(self, payload: dict[str, Any]) -> dict[str, Any]:
        label = str(payload.get("label") or "").strip()
        entity_id = str(payload.get("entity_id") or "").strip()
        condition_type = str(payload.get("condition_type") or "").strip()
        if not label or not entity_id or not condition_type:
            raise ValueError("label, entity_id und condition_type sind Pflichtfelder")
        now = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            cur = conn.execute(
                """INSERT INTO notification_rules(label, entity_id, condition_type, condition_value, message, enabled, use_llm, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (label, entity_id, condition_type,
                 str(payload.get("condition_value") or "").strip() or None,
                 str(payload.get("message") or "").strip() or None,
                 1 if payload.get("enabled", True) else 0,
                 1 if payload.get("use_llm") else 0, now),
            )
            rule_id = cur.lastrowid
        return {"id": rule_id, "label": label}

    def update_rule(self, rule_id: int, payload: dict[str, Any]) -> None:
        with get_connection() as conn:
            conn.execute(
                """UPDATE notification_rules SET label=?, entity_id=?, condition_type=?,
                   condition_value=?, message=?, enabled=?, use_llm=? WHERE id=?""",
                (str(payload.get("label") or "").strip(),
                 str(payload.get("entity_id") or "").strip(),
                 str(payload.get("condition_type") or "").strip(),
                 str(payload.get("condition_value") or "").strip() or None,
                 str(payload.get("message") or "").strip() or None,
                 1 if payload.get("enabled", True) else 0,
                 1 if payload.get("use_llm") else 0,
                 rule_id),
            )

    def set_rule_enabled(self, rule_id: int, enabled: bool) -> None:
        """Beim Einschalten zählt der Zustand von jetzt als bekannt, sonst meldet die Regel sofort etwas Altes."""
        now_value = ""
        if enabled:
            rule = next((r for r in self.list_rules() if r["id"] == rule_id), None)
            if rule and not rule["enabled"] and rule["condition_type"] in ("changed", "changed_to"):
                try:
                    now_value = str((self.ha.get_state(rule["entity_id"]) or {}).get("state") or "").strip()
                except Exception:  # noqa: BLE001 — Home Assistant weg: dann gilt der letzte bekannte Zustand
                    now_value = ""
        with get_connection() as conn:
            conn.execute("UPDATE notification_rules SET enabled=? WHERE id=?", (1 if enabled else 0, rule_id))
            if now_value and now_value not in ("unavailable", "unknown"):
                conn.execute("INSERT OR IGNORE INTO notification_rule_state(rule_id, last_value, condition_active) VALUES (?,?,0)", (rule_id, now_value))
                conn.execute("UPDATE notification_rule_state SET last_value=? WHERE rule_id=?", (now_value, rule_id))

    def forget_rule_state(self, rule_id: int) -> None:
        """Nach einer Änderung am Auslöser zählt nichts Altes mehr."""
        with get_connection() as conn:
            conn.execute("DELETE FROM notification_rule_state WHERE rule_id=?", (rule_id,))
            write_state(conn, PENDING_PREFIX + str(rule_id), None)

    def delete_rule(self, rule_id: int) -> None:
        with get_connection() as conn:
            conn.execute("DELETE FROM notification_rules WHERE id=?", (rule_id,))
            conn.execute("DELETE FROM notification_rule_state WHERE rule_id=?", (rule_id,))

    # ── Benachrichtigungen ────────────────────────────────────────

    def list_notifications(self, unread_only: bool = False) -> list[dict[str, Any]]:
        with get_connection() as conn:
            if unread_only:
                rows = conn.execute(
                    "SELECT * FROM notifications WHERE read=0 ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM notifications ORDER BY created_at DESC LIMIT 50"
                ).fetchall()
        from app.services.chat_feed_service import buttons_for
        buttons = buttons_for([r["id"] for r in rows])
        from app.services.push_target import area
        where = {e: area(e) for e in {r["entity_id"] for r in rows}}     # dahin springt die App ab 1.22.0 beim Tippen
        return [{**dict(r), "area": where[r["entity_id"]], **({"buttons": buttons[r["id"]]} if buttons.get(r["id"]) else {})} for r in rows]

    def unread_count(self) -> int:
        with get_connection() as conn:
            row = conn.execute("SELECT COUNT(*) as n FROM notifications WHERE read=0").fetchone()
        return row["n"] if row else 0

    def mark_read(self, notification_id: int) -> None:
        with get_connection() as conn:
            conn.execute("UPDATE notifications SET read=1 WHERE id=?", (notification_id,))
        self._relay_changed()

    def mark_all_read(self) -> None:
        with get_connection() as conn:
            conn.execute("UPDATE notifications SET read=1")
        self._relay_changed()

    def delete_notification(self, notification_id: int) -> None:
        with get_connection() as conn:
            conn.execute("DELETE FROM notifications WHERE id=?", (notification_id,))
        self._relay_changed()

    def delete_all(self) -> None:
        with get_connection() as conn:
            conn.execute("DELETE FROM notifications")
        self._relay_changed()

    def _create_notification(
        self, conn: Any, rule_id: int | None, message: str, entity_id: str | None, title: str = "Erika",
        quiet: bool = False, actions: Any = None,
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        silent = 1 if quiet or not self._is_within_announce_window() else 0
        # Nur speichern — den Push verschickt der Aufrufer per _send_push()
        # NACH dem Commit (Netzwerk + DB-Schreiben im Push-Dienst würden sonst
        # in der offenen Schreibtransaktion hängen).
        cur = conn.execute(
            "INSERT INTO notifications(rule_id, message, entity_id, read, created_at, silent) VALUES (?,?,?,0,?,?)",
            (rule_id, message, entity_id, now, silent),
        )
        # Auch in den Gesprächsverlauf der App (Erika meldet sich von selbst)
        try:
            from app.services import chat_feed_service
            chat_feed_service.add(conn, message, title="" if title == "Erika" else title,
                                  kind="rule" if rule_id else "notice",
                                  notification_id=cur.lastrowid, actions=actions)
        except Exception as exc:  # noqa: BLE001 — die Glocke darf daran nicht scheitern
            from app.audit.service import AuditService
            AuditService().log_warn(source="chat_feed", message=f"Meldung nicht im Verlauf: {type(exc).__name__}: {exc}")
        self._relay_changed()
        return cur.lastrowid

    def _send_push(self, title: str, message: str, channel: str = "reminders", person: str | None = None,
                   entity_id: str | None = None, actions: Any = None) -> None:
        try:
            from app.services import push_target
            from app.services.push_service import send_notification
            kw = {"person": person} if person else {}
            send_notification(title=title, body=message, channel=channel, data=push_target.data(entity_id, actions), **kw)
        except Exception as exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="push", message=f"Push-Weiterleitung fehlgeschlagen: {type(exc).__name__}: {exc}")
        # nach dem Commit erneut, falls der Relay schon vorher gelesen hat
        self._relay_changed()

    @staticmethod
    def _relay_changed() -> None:
        """Erika-Relay: geänderte Liste binnen ~1 s an die App (nur ein Flag,
        das eigentliche Hochladen macht erika_relay_loop)."""
        try:
            from app.modules.sync.erika_relay import notify_changed
            notify_changed()
        except Exception:
            pass

    @staticmethod
    def _is_within_announce_window() -> bool:
        """Bestimmt, ob eine neue Benachrichtigung gerade laut vorgelesen
        werden darf (TTS) — außerhalb des Zeitfensters kommt sie trotzdem
        auf dem Handy (Push) und in der Glocke an, bleibt aber still.
        Nutzt dasselbe Wochentag-Zeitfenster wie die "Proaktive Ansprache"
        (attention.proactive_weekday_*/proactive_weekend_*)."""
        try:
            from app.services.integration_config_service import IntegrationConfigService
            attention = IntegrationConfigService().get_config().get("attention") or {}
            if not attention.get("proactive_enabled", True):
                return False
            now = datetime.now()
            is_weekend = now.weekday() >= 5
            if is_weekend:
                start_str = attention.get("proactive_weekend_start") or "08:00"
                end_str = attention.get("proactive_weekend_end") or "22:00"
            else:
                start_str = attention.get("proactive_weekday_start") or "06:00"
                end_str = attention.get("proactive_weekday_end") or "22:00"
            sh, sm = (int(part) for part in start_str.split(":"))
            eh, em = (int(part) for part in end_str.split(":"))
            cur = now.hour * 60 + now.minute
            start = sh * 60 + sm
            end = eh * 60 + em
            if start <= end:
                return start <= cur < end
            return cur >= start or cur < end
        except Exception:
            return True  # bei kaputter Config lieber laut als Meldungen stillschweigend zu unterdrücken

    # ── Regel-Check-Loop ─────────────────────────────────────────

    def check_rules(self) -> list[dict[str, Any]]:
        """Prüft alle aktiven Regeln gegen HA-Zustände. Gibt neue Benachrichtigungen zurück."""
        # Ablauf: 1. HA lesen (ohne DB-Transaktion), 2. Zustände in einer
        # kurzen Schreibtransaktion fortschreiben, 3. erst danach Texte (LLM)
        # bilden, speichern und Push senden — nichts davon in offener Transaktion.
        with get_connection() as conn:
            rules = [dict(r) for r in conn.execute(
                "SELECT * FROM notification_rules WHERE enabled=1"
            ).fetchall()]

        current: dict[int, str] = {}
        entity_cache: dict[str, Any] = {}
        for rule in rules:
            entity_id = rule["entity_id"]
            if entity_id not in entity_cache:
                entity_cache[entity_id] = self.ha.get_state(entity_id)
            state_row = entity_cache[entity_id]
            if not state_row:
                continue
            value = str(state_row.get("state") or "").strip()
            if value in ("unavailable", "unknown", ""):
                continue
            current[rule["id"]] = value

        to_fire: list[tuple[dict[str, Any], str]] = []
        with get_connection() as conn:
            for rule in rules:
                rule_id = rule["id"]
                condition_type = rule["condition_type"]
                condition_value = rule["condition_value"] or ""
                if rule_id not in current:
                    continue
                current_value = current[rule_id]

                pending = read_state(conn, PENDING_PREFIX + str(rule_id))
                if isinstance(pending, dict):
                    if current_value.lower() in WORKING_STATES:
                        # Zwischenstopp: er arbeitet weiter → keine Meldung
                        write_state(conn, PENDING_PREFIX + str(rule_id), None)
                    elif _seconds_since(pending.get("since")) >= RETURN_SETTLE_SECONDS:
                        write_state(conn, PENDING_PREFIX + str(rule_id), None)
                        to_fire.append((rule, str(pending.get("value") or current_value)))
                        conn.execute(
                            "UPDATE notification_rule_state SET last_fired_at=? WHERE rule_id=?",
                            (datetime.now(timezone.utc).isoformat(), rule_id),
                        )
                    conn.execute(
                        "UPDATE notification_rule_state SET last_value=? WHERE rule_id=?",
                        (current_value, rule_id),
                    )
                    continue

                prev = conn.execute(
                    "SELECT last_value, condition_active, last_fired_at FROM notification_rule_state WHERE rule_id=?",
                    (rule_id,)
                ).fetchone()
                last_value = prev["last_value"] if prev else None
                condition_active = bool(prev["condition_active"]) if prev else False

                fire = False
                now_iso = datetime.now(timezone.utc).isoformat()
                last_fired = prev["last_fired_at"] if prev else None

                is_change_type = condition_type in ("changed_to", "changed")

                if is_change_type:
                    # Für Zustands-Änderungen: feuert bei echter Transition, Cooldown 5 Min.
                    condition_met = self._evaluate(condition_type, current_value, condition_value, last_value)
                    cooldown_ok = True
                    if last_fired:
                        try:
                            from datetime import timedelta
                            elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(last_fired)
                            cooldown_ok = elapsed.total_seconds() >= 300
                        except Exception:
                            pass
                    if condition_met and cooldown_ok:
                        fire = True
                else:
                    # Für Schwellwerte: einmal feuern wenn Bedingung eintritt, Reset wenn nicht mehr
                    condition_met = self._evaluate(condition_type, current_value, condition_value, last_value)
                    if condition_met and not condition_active:
                        fire = True
                    elif not condition_met and condition_active:
                        conn.execute(
                            "INSERT OR REPLACE INTO notification_rule_state(rule_id, last_value, last_fired_at, condition_active) VALUES (?,?,?,0)",
                            (rule_id, current_value, last_fired),
                        )

                if fire and condition_type == "changed_to" and condition_value.strip().lower() in RETURN_STATES:
                    # Erst abwarten, ob es ein Zwischenstopp ist (siehe RETURN_STATES)
                    # last_fired_at bleibt alt: ein verworfener Zwischenstopp
                    # darf die echte Fertig-Meldung nicht per Cooldown sperren.
                    write_state(conn, PENDING_PREFIX + str(rule_id), {"since": now_iso, "value": current_value})
                    conn.execute(
                        "INSERT OR REPLACE INTO notification_rule_state(rule_id, last_value, last_fired_at, condition_active) VALUES (?,?,?,1)",
                        (rule_id, current_value, last_fired),
                    )
                elif fire:
                    to_fire.append((rule, current_value))
                    conn.execute(
                        "INSERT OR REPLACE INTO notification_rule_state(rule_id, last_value, last_fired_at, condition_active) VALUES (?,?,?,1)",
                        (rule_id, current_value, now_iso),
                    )
                else:
                    conn.execute(
                        "INSERT OR IGNORE INTO notification_rule_state(rule_id, last_value, condition_active) VALUES (?,?,?)",
                        (rule_id, current_value, 1 if condition_active else 0),
                    )
                    conn.execute(
                        "UPDATE notification_rule_state SET last_value=? WHERE rule_id=?",
                        (current_value, rule_id),
                    )

        triggered: list[dict[str, Any]] = []
        for rule, value in to_fire:
            try:
                triggered.append(self._fire(rule, value))
            except Exception as exc:
                from app.audit.service import AuditService
                AuditService().log_warn(source="notification", message=f"Meldung zu Regel {rule.get('label')} fehlgeschlagen: {type(exc).__name__}: {exc}")
        return triggered

    def _fire(self, rule: Any, current_value: str) -> dict[str, Any]:
        """Formuliert, speichert und verschickt die Meldung einer ausgelösten
        Regel — außerhalb jeder offenen Transaktion (LLM/Push dauern)."""
        rule_id = rule["id"]
        entity_id = rule["entity_id"]
        condition_type = rule["condition_type"]
        condition_value = rule["condition_value"] or ""
        custom_msg = rule["message"] or ""
        label = rule["label"]
        if rule["use_llm"]:
            from app.services import narration
            device_name, device_kind = self._device_info(entity_id)
            with get_connection() as conn:
                style_examples = self._sibling_style_examples(conn, label, rule_id)
            history_key = f"rule:{rule_id}"
            from app.services import phrase_stock
            # Sagt die Regel immer dasselbe, kommt der Satz aus dem gegengelesenen Vorrat
            fixed = condition_type in ("changed_to", "eq") and bool(custom_msg.strip())
            llm_msg = phrase_stock.take(history_key, custom_msg, device_name, device_kind,
                                        "Ein Saugroboter hat Bürsten, keine Klingen, und mäht nicht. " if device_kind == "Saugroboter" else "",
                                        ) if fixed else self._llm_message(label, condition_type, condition_value, current_value,
                                        style_examples, narration.recent(history_key),
                                        meaning=custom_msg, device_name=device_name, device_kind=device_kind)
            if llm_msg:
                narration.record(history_key, llm_msg)
            msg = llm_msg or custom_msg or self._auto_message(label, condition_type, condition_value, current_value)
        else:
            msg = custom_msg or self._auto_message(label, condition_type, condition_value, current_value)
        title = label or "Erika"
        with get_connection() as conn:
            notif_id = self._create_notification(conn, rule_id, msg, entity_id, title=title)
        self._send_push(title, msg, entity_id=rule["entity_id"])
        return {"id": notif_id, "message": msg, "entity_id": entity_id}

    def _device_info(self, entity_id: str | None) -> tuple[str, str]:
        """(Gerätename, Gerätetyp) zum Regel-Entity, z.B. ("Krümel Knecht",
        "Saugroboter") für sensor.krumel_knecht_status. Ohne Treffer ("", "").
        Das Sprachmodell kannte den Typ nicht und machte aus dem Saugroboter
        einen Mähroboter ("Mäharbeit erledigt", "kräuselt die Klingen")."""
        if not entity_id or "." not in entity_id:
            return "", ""
        domain, object_id = entity_id.split(".", 1)
        try:
            states = self.ha.get_states()
        except Exception:
            return "", ""

        def _names(st: dict[str, Any]) -> list[str]:
            raw = str((st.get("attributes") or {}).get("friendly_name") or "").strip()
            # HA doppelt Namen manchmal ("Carsten  Carsten")
            first = raw.split("  ")[0].strip()
            return [n for n in dict.fromkeys((first, " ".join(raw.split()))) if n]

        by_id = {st.get("entity_id"): st for st in states if isinstance(st, dict)}
        if domain in _DEVICE_KINDS:
            own = by_id.get(entity_id) or {}
            return ((_names(own) or [""])[0]), _DEVICE_KINDS[domain]
        rule_name = " ".join(str(((by_id.get(entity_id) or {}).get("attributes") or {}).get("friendly_name") or "").split())
        best: tuple[int, str, str] = (0, "", "")
        for eid, st in by_id.items():
            d = str(eid or "").split(".", 1)[0]
            if d not in _DEVICE_KINDS:
                continue
            oid = str(eid).split(".", 1)[1]
            for name in _names(st):
                if rule_name.lower().startswith(name.lower() + " ") and len(name) > best[0]:
                    best = (len(name), name, _DEVICE_KINDS[d])
            if object_id.startswith(oid + "_") and len(oid) > best[0]:
                best = (len(oid), (_names(st) or [oid])[0], _DEVICE_KINDS[d])
        return best[1], best[2]

    @staticmethod
    def _evaluate(condition_type: str, current: str, target: str, last: str | None) -> bool:
        try:
            if condition_type == "lt":
                return float(current) < float(target)
            if condition_type == "gt":
                return float(current) > float(target)
            if condition_type == "eq":
                return current.lower() == target.lower()
            if condition_type == "changed_to":
                return current.lower() == target.lower() and (last is None or last.lower() != target.lower())
            if condition_type == "changed":
                return last is not None and current != last
        except (TypeError, ValueError):
            pass
        return False

    def create_manual_notification(self, message: str, entity_id: str | None = None, title: str = "Erika",
                                   quiet: bool = False, channel: str = "reminders",
                                   actions: Any = None, person: str | None = None) -> int:
        """Für Benachrichtigungen ohne zugehörige Regel (z.B. proaktive
        Kalender-Erinnerungen, Insights) — nutzt dieselbe Zustellung
        (Glocke + TTS + Push) wie regelbasierte Benachrichtigungen.
        ``person``: Push nur an deren Handys (falls zugeordnet)."""
        with get_connection() as conn:
            notif_id = self._create_notification(conn, None, message, entity_id, title=title, quiet=quiet,
                                                 actions=actions)
        self._send_push(title, message, channel=channel, person=person, entity_id=entity_id, actions=actions)
        return notif_id

    def create_quiet_note(self, message: str, entity_id: str | None = None, title: str = "Erika") -> int:
        """Nur zum Nachlesen im Verlauf: kein Push, keine Ansage, gilt schon als gelesen."""
        with get_connection() as conn:
            notif_id = self._create_notification(conn, None, message, entity_id, title=title, quiet=True)
            conn.execute("UPDATE notifications SET read=1 WHERE id=?", (notif_id,))
        return notif_id

    def _entities_with_enabled_rules(self) -> set[str]:
        """Entity-IDs, für die bereits eine aktive Benachrichtigungsregel
        existiert — genutzt vom Roboter-Status-Insight, um Roboter nicht
        doppelt zu melden, die schon über eine eigene Regel abgedeckt sind."""
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT entity_id FROM notification_rules WHERE enabled=1"
            ).fetchall()
        return {row["entity_id"] for row in rows if row["entity_id"]}

    @staticmethod
    def _sibling_style_examples(conn: Any, label: str, exclude_rule_id: int) -> list[str]:
        """Holt vorhandene eigene Texte anderer Regeln zum selben Gerät
        (grobe Zuordnung über das erste Wort des Labels, z.B. "Robert") als
        Stilvorlage fürs LLM — damit generierte Meldungen zum etablierten
        Ton passen statt generisch zu klingen."""
        prefix = (label or "").split()[0] if label else ""
        if not prefix:
            return []
        rows = conn.execute(
            "SELECT message FROM notification_rules WHERE id != ? AND message IS NOT NULL AND label LIKE ?",
            (exclude_rule_id, f"%{prefix}%"),
        ).fetchall()
        return [r["message"] for r in rows if r["message"]]

    @staticmethod
    def _llm_message(label: str, condition_type: str, target: str, current: str, style_examples: list[str] | None = None,
                     recent_messages: list[str] | None = None, *, meaning: str = "", device_name: str = "",
                     device_kind: str = "") -> str | None:
        """Lässt das LLM eine natürliche Formulierung für ein ausgelöstes
        Ereignis bauen. Gibt bei jedem Fehler/leerer Antwort None zurück —
        der Aufrufer fällt dann auf die feste Vorlage zurück, es entsteht
        nie eine leere Benachrichtigung.

        meaning = der Text, den der Nutzer in der Regel hinterlegt hat; er gibt
        den Inhalt vor (früher sah das Modell ihn nicht und hat geraten).
        device_name/device_kind = z.B. "Krümel Knecht"/"Saugroboter"."""
        try:
            # Rohe HA-Zustandswerte (z.B. "outside_wire") sagen dem LLM nichts —
            # es hat "outside_wire" zuletzt fälschlich als "wartet auf sein Kabel"
            # gedeutet statt "außerhalb des Begrenzungsdrahts". Über dieselbe
            # Übersetzungstabelle wie im Roboter-Fehlerprotokoll auflösen, bevor
            # der Wert in den Prompt wandert.
            from app.services.robot_service import RobotService
            _translate = RobotService()._translate_error_state
            target_de = _translate(target) if target else target
            current_de = _translate(current) if current else current

            cond_map = {
                "lt": f"ist unter {target_de} gefallen (aktuell {current_de})",
                "gt": f"ist über {target_de} gestiegen (aktuell {current_de})",
                "eq": f"hat den Wert {target_de} erreicht",
                "changed_to": f"neuer Zustand: {target_de}",
                "changed": f"neuer Zustand: {current_de}",
            }
            event = cond_map.get(condition_type, f"{condition_type} ({current_de})")

            lines = []
            if device_name:
                kind = f" ({device_kind})" if device_kind else ""
                lines.append(f"Gerät: {device_name}{kind}.")
            lines.append(f"Ereignis: {label} — {event}.")
            if meaning.strip():
                lines.append(
                    f"Bedeutung (gibt den Inhalt vor, nur umformulieren): {meaning.strip()}"
                )
            examples_block = ""
            if style_examples:
                examples_lines = "\n".join(f"- {e}" for e in style_examples[:4])
                examples_block = (
                    "\n\nSo klangen frühere Meldungen zu diesem Gerät (genau diesen Ton treffen):\n"
                    f"{examples_lines}"
                )

            prompt = (
                "\n".join(lines)
                + f"{examples_block}\n\n"
                "Formuliere daraus eine kurze, NEUE Benachrichtigung "
                "(max. 1 Satz, kein Markdown, keine Anführungszeichen, auf Deutsch). "
                "Nur mitteilen, was passiert ist — keine Fragen, Aufforderungen oder Tipps an die Familie "
                "(z.B. nicht 'Weg freihalten'), wenn die Bedeutung sie nicht enthält. "
                "Den Zustand in eigenen Worten sagen, nie in Anführungszeichen zitieren. "
                "Nicht eines der Beispiele wiederholen, sondern eine eigene, passende Formulierung finden."
            )

            if device_kind == "Saugroboter":
                device_rules = (
                    "Das Gerät ist ein Saugroboter (saugt und wischt Böden): Er hat Bürsten, keine "
                    "Klingen, und er mäht nicht — nie von Mähen, Rasen oder Klingen sprechen. "
                )
            else:
                device_rules = (
                    "Ein Mähroboter hat z.B. Klingen, keine Gabel, und atmet nicht. "
                    "'Außerhalb Begrenzungsdraht' bedeutet, dass der Mähroboter beim Mähen den "
                    "Begrenzungsdraht verloren hat, nicht dass er irgendwo weggelaufen oder "
                    "geflohen ist. "
                )
            from app.services import narration
            import random
            return narration.generate(
                (
                            "Du bist Erika, ein Haushaltsassistent mit trocken-humorvollem, leicht "
                            "süffisantem Tonfall — kein neutraler Systemton. Bei Fehlern oder Problemen "
                            "(feststecken, blockiert, Kabel verloren, hängengeblieben o.ä.) darf es ruhig "
                            "sarkastisch werden. Bei normalen Status-Meldungen (läuft, ist fertig, ist "
                            "zurück) bleibt der Ton locker mit einem Augenzwinkern, nicht übertrieben. "
                            "Erfinde dabei keine Gegenstände, Werkzeuge, Körperteile oder biologischen "
                            "Handlungen (Atmen, Luft anhalten, Gefühle spüren o.ä.), die zum jeweiligen "
                            "Gerät nicht passen — es ist eine Maschine, kein Lebewesen. "
                            f"{device_rules}"
                            "Ein Zustand wie 'Angehoben' "
                            "bedeutet, dass der Hubsensor kurz ausgelöst hat (z.B. weil er hochgehoben "
                            "wurde) — nicht, dass er dauerhaft in der Luft schwebt oder darauf wartet, "
                            "wieder den Boden zu berühren. Boden-Roboter (Mähroboter, Saugroboter) fahren "
                            "oder rollen — sie schweben oder fliegen nie, auch nicht metaphorisch beim "
                            "Zurückfahren zur Ladestation. "
                            "Der Humor darf die Formulierung würzen, aber NIE die tatsächliche Bedeutung "
                            "des Ereignisses verändern oder durch eine erfundene Handlung/Erklärung "
                            "ersetzen — kein zusätzliches Ölen, Reinigen, Reparieren o.ä. erwähnen, das im "
                            "Ereignis nicht genannt ist, und keine alternative Geschichte erfinden. "
                            "Keine Aussagen über Wochentage, Wochenende oder Feierabend-Zeiten, die nicht aus "
                            "dem Zeitpunkt folgen, und keine Pausen, Mahlzeiten oder Tagesabläufe dazuerfinden. Vermeide Formulierungen, die sich innerhalb eines Satzes "
                            "selbst widersprechen (z.B. nicht 'schleppt sich selbstbewusst'). Schreibe den "
                            "Gerätenamen exakt wie im Ereignis angegeben, inklusive Umlauten. "
                            "Antworte ausschließlich auf Deutsch, kurz und natürlich."
                ),
                prompt,
                avoid=recent_messages,
                angle=random.choice(narration.STATUS_ANGLES),
            )
        except Exception as exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="notification", message=f"LLM-Formulierung fehlgeschlagen ({label}): {type(exc).__name__}: {exc}")
            return None

    @staticmethod
    def _auto_message(label: str, condition_type: str, target: str, current: str) -> str:
        try:
            from app.services.robot_service import RobotService
            _translate = RobotService()._translate_error_state
            target = _translate(target) if target else target
            current = _translate(current) if current else current
        except Exception:
            pass
        cond_map = {
            "lt": f"unter {target}",
            "gt": f"über {target}",
            "eq": f"ist {target}",
            "changed_to": f"gewechselt zu {target}",
            "changed": f"hat sich geändert auf {current}",
        }
        cond = cond_map.get(condition_type, condition_type)
        return f"{label}: {cond}"
