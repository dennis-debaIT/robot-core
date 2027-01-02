from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.database.db import get_connection, read_state, write_state

_STATE_KEY    = "edition"
_PREVIEW_KEY  = "preview_edition"   # Überschreibt Lizenz für Test-Zwecke (kein Rebuild)

# Gemountete Host-Datei (docker-compose: ./edition:/app/edition).
# update.sh liest sie, um Community-Geräte ohne Paid-Module zu bauen.
# So bleibt die Admin-Auswahl (DB) mit dem nächsten Build synchron.
_EDITION_FILE = Path("/app/edition")

# Update-Trigger (gemountet ./update.flag:/update.flag). Cron prüft minütlich
# und startet update.sh → Rebuild mit der Edition aus der edition-Datei.
_UPDATE_FLAG = Path("/update.flag")

# Secure by default: ohne gesetzte Edition gilt Community. Plus/Family wird
# erst durch den Admin-Schalter bzw. später den Lizenz-Check aktiviert.
DEFAULT_EDITION = "community"

# Feature-ID  →  minimal nötiger Tier
# Alles was hier NICHT steht, ist implizit "community" (immer frei).
# Konvention: nur die kostenpflichtige *Tiefe* eines Moduls wird gegated,
# die Basis-Anzeige (z.B. aktueller PV-Wert) bleibt frei.
FEATURES: dict[str, str] = {
    "pv_stats":        "plus",   # PV-Statistik + Energiefluss-Diagramm
    "camera_events":   "plus",   # Kamera-Ereignisliste + Türklingel-Historie
    "vehicle_history": "plus",   # Fahrzeug-Ladeverlauf
    "waste":           "plus",   # Abfallkalender-Widget
    "theme_schedule":  "plus",   # Zeitabhängiges Design (Tag/Nacht-Theme-Wechsel)
    "energy_costs":    "plus",   # Stromkosten-Berechnung (Verbrauch je Sensor bleibt frei)
    "chores":          "plus",   # Hausaufgaben-Modul (Aufgabenverwaltung + Statistik)
    "liga_plus":       "plus",   # Liga-Modul Plus: Marktwerte, Spielerprofile, letzte Spiele, Mini-Tabelle
    "sync":            "plus",   # Companion-App & Einkaufslisten-Sync (Erika Plus)
    "backup":          "plus",   # Cloud-Backup (verschlüsseltes Backup + Restore)
    "wishes":          "plus",   # Freie Wünsche: Stimmungen vorschlagen, merken, zurückstellen
    "moderation":      "plus",   # Morgensendung
    "character":       "plus",   # Charakter wählbar
    "stories":         "plus",   # Lange Gutenachtgeschichten mit Namen aus dem Haus
    "robot_history":   "plus",   # Roboter: Rückblick auf vergangene Reinigungen
    "week_review":     "plus",   # Wochenrückblick
    "forecast":        "plus",   # Prognosen: Sonne für Auto und Geräte, günstige Zeiten zum Tanken
    "presence":        "plus",   # Anwesenheit über das Handy im Heimnetz und Regeln dazu
    "photo_notes":     "plus",   # Brief oder Rechnung fotografieren, Termine und Fristen übernehmen
    "receipts":        "plus",   # Belege aufheben, vor Ende der Garantie erinnern
    "documents":       "plus",   # Dokumentenmappe: Unterlagen behalten, dazu fragen, an Kündigungen erinnern
    "car_file":        "plus",   # Auto-Akte: TÜV, Inspektion, Reifen und Versicherung, auch für alte Autos
    "why":             "plus",   # „Warum ging das Licht an?“
    "routines":        "plus",   # Abläufe mit Bedingung, die sich wiederholen
    "habits":          "plus",   # Gewohnheiten beim Licht erkennen und übernehmen
    "holiday":         "plus",   # Urlaubsmodus: Licht wie sonst, aufpassen und melden
    "meal_plan":       "plus",   # Wochenplan fürs Essen, Rezept vom Foto, neue Ideen (Rezepte und Kochen bleiben frei)
    "month_report":    "plus",   # Monatsbericht in Euro (Display, Admin, App)
    "admin_members":   "family", # Mitgliederverwaltung (Erika Family)
}

_TIER_RANK = {"community": 0, "plus": 1, "family": 2}


class FeatureService:
    def get_edition(self) -> str:
        # Nur signierte Offline-Lizenz ist maßgeblich.
        # Kein DB-Fallback — verhindert Bypass durch direktes DB-Editieren.
        from app.services.license_service import LicenseService
        lic = LicenseService()
        lic_data = lic.load()
        if lic_data is not None and lic_data.get("signature"):
            edition = lic.current_edition()
            return edition if edition in _TIER_RANK else "community"
        return DEFAULT_EDITION

    def set_edition(self, edition: str) -> str:
        if edition not in _TIER_RANK:
            edition = DEFAULT_EDITION
        with get_connection() as conn:
            previous = read_state(conn, _STATE_KEY)
            write_state(conn, _STATE_KEY, edition)
        # Host-Datei mitschreiben, damit update.sh dieselbe Edition baut.
        # Schlägt still fehl wenn nicht gemountet (z.B. Tests) — DB bleibt führend.
        try:
            _EDITION_FILE.write_text(edition + "\n")
        except OSError:
            pass
        # Edition geändert → Rebuild anstoßen, damit Paid-Module ins Image
        # kommen bzw. verschwinden (z.B. nach Lizenz-Aktivierung/-Entfernung).
        if previous != edition:
            self._trigger_rebuild()
        return edition

    @staticmethod
    def _trigger_rebuild() -> None:
        """Setzt update.flag → Cron baut innerhalb ~1 Min mit der neuen Edition neu."""
        try:
            _UPDATE_FLAG.write_text(
                json.dumps({"requested_at": datetime.now(timezone.utc).isoformat()})
            )
        except OSError:
            pass

    def get_preview_edition(self) -> str | None:
        """Liefert den gesetzten Preview-Override oder None wenn kein Override aktiv."""
        with get_connection() as conn:
            val = read_state(conn, _PREVIEW_KEY)
        return val if val in _TIER_RANK else None

    def set_preview_edition(self, edition: str | None) -> None:
        """Setzt oder löscht den Preview-Override (kein Rebuild, kein Lizenz-Einfluss)."""
        with get_connection() as conn:
            if edition and edition in _TIER_RANK:
                write_state(conn, _PREVIEW_KEY, edition)
            else:
                write_state(conn, _PREVIEW_KEY, None)

    def _effective_edition(self) -> tuple[str, bool]:
        """(edition, is_preview) — Preview überschreibt die Lizenz für Display-Zwecke."""
        preview = self.get_preview_edition()
        if preview:
            return preview, True
        return self.get_edition(), False

    def enabled_features(self) -> dict:
        edition, is_preview = self._effective_edition()
        rank = _TIER_RANK[edition]
        features = {
            feat: rank >= _TIER_RANK[tier]
            for feat, tier in FEATURES.items()
        }
        result = {"edition": edition, "features": features}
        if is_preview:
            result["preview"] = True
        return result

    def has_feature(self, feature_id: str) -> bool:
        required = FEATURES.get(feature_id)
        if required is None:
            return True  # nicht gelistet = community = immer frei
        # Nur die Lizenz zählt — der Admin-Preview gilt bloß für die Anzeige
        # (enabled_features), sonst schaltet er Paid-Funktionen frei.
        edition = self.get_edition()
        return _TIER_RANK[edition] >= _TIER_RANK[required]
