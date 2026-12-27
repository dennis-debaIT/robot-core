from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.homeassistant_service import HomeAssistantService
from app.services.integration_config_service import IntegrationConfigService

logger = logging.getLogger(__name__)


class CalendarWriteService:
    def __init__(self, ha: HomeAssistantService | None = None) -> None:
        self.ha = ha or HomeAssistantService()

    def default_write_entity(self) -> str:
        cfg = IntegrationConfigService().get_config()
        return str((cfg.get("calendar") or {}).get("default_write_entity") or "").strip()

    def write_entity_for_person(self, person_name: str | None) -> str | None:
        if not person_name:
            return None
        try:
            from app.database.db import get_connection
            with get_connection() as conn:
                row = conn.execute(
                    """SELECT ppf.value FROM person_profile_facts ppf
                       JOIN persons p ON p.id = ppf.person_id
                       WHERE lower(p.name) = lower(?) AND ppf.trait_type = 'write_calendar_entity'
                       LIMIT 1""",
                    (person_name,),
                ).fetchone()
                if row:
                    return str(row["value"]).strip() or None
        except Exception:
            # Bewusst weiter mit None/Fallback auf default_write_entity() statt
            # den Termin-Erstellungs-Flow abzubrechen — aber geloggt, damit ein
            # echter DB-Fehler nicht wie "keine Präferenz gesetzt" aussieht und
            # der Termin lautlos im falschen (Default-)Kalender landet.
            logger.error(
                "Konnte Kalender-Präferenz für Person '%s' nicht laden", person_name, exc_info=True
            )
        return None

    def resolve_entity(self, person_name: str | None) -> str | None:
        """Kalender der Person, sonst der gemeinsame. Darf Erika in ihrem nur lesen, ebenfalls der gemeinsame."""
        own, shared = self.write_entity_for_person(person_name), self.default_write_entity()
        if own and shared and own != shared:
            from . import events
            try:
                known = events.features()
            except Exception:  # noqa: BLE001 — ohne Auskunft gilt die Einstellung
                known = {}
            if own in known and not known[own] & events.CREATE and known.get(shared, 0) & events.CREATE:
                return shared
        return own or shared or None

    def create_event(
        self,
        entity_id: str,
        summary: str,
        start_dt: datetime,
        end_dt: datetime,
        description: str = "",
    ) -> bool:
        fmt = "%Y-%m-%d %H:%M:%S"
        data: dict[str, Any] = {
            "entity_id": entity_id,
            "summary": summary,
            "start_date_time": start_dt.strftime(fmt),
            "end_date_time": end_dt.strftime(fmt),
        }
        if description:
            data["description"] = description
        return self.ha.call_service("calendar", "create_event", data)

    def create_all_day(self, entity_id: str, summary: str, first: Any, last: Any) -> bool:
        """Ganztägig von ``first`` bis einschließlich ``last`` (Home Assistant zählt den letzten Tag nicht mit)."""
        from datetime import timedelta
        return self.ha.call_service("calendar", "create_event", {
            "entity_id": entity_id, "summary": summary, "start_date": first.isoformat(),
            "end_date": (last + timedelta(days=1)).isoformat()})

    @staticmethod
    def list_calendar_entities() -> list[dict[str, str]]:
        try:
            ha = HomeAssistantService()
            states = ha.get_states()
            return [
                {"entity_id": s["entity_id"], "name": (s.get("attributes") or {}).get("friendly_name", s["entity_id"]),
                 "writable": bool(int((s.get("attributes") or {}).get("supported_features") or 0) & 1)}
                for s in states
                if s.get("entity_id", "").startswith("calendar.")
            ]
        except Exception:
            # Fallback bleibt leere Liste (Admin-Dropdown zeigt dann "keine
            # Kalender") — aber geloggt, damit ein HA-Ausfall nicht wie eine
            # echte "keine Kalender konfiguriert"-Situation aussieht.
            logger.error("Konnte Kalender-Entities von Home Assistant nicht laden", exc_info=True)
            return []
