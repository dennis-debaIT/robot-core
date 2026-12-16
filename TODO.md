# ToDo – offene Punkte aus der Bugsuche vom 17.12.2026

Bewertet und bewusst **nicht** direkt umgesetzt: Entweder braucht es eine Entscheidung,
das Risiko ist größer als der Nutzen im Moment, oder es ist Ausbau statt Fehlerbehebung.
Sortiert nach Wichtigkeit.

## Braucht eine Entscheidung

1. **API ohne Anmeldung (kritisch).** Die Admin-PIN schützt nur die Oberfläche. Jedes Gerät
   im LAN kann direkt ohne PIN zugreifen: `GET /local-admin/integrations/config` (HA-Token,
   MQTT-Passwort im Klartext), `GET /system/backup/download` (DB + `.env`), Restore, WLAN,
   Neustart, Lizenz löschen.
   - **Vorschlag:** `/admin/pin/verify` gibt ein Sitzungs-Token aus, eine FastAPI-Dependency
     prüft es auf Admin-, Setup-, Backup-, System- und Lizenz-Routen. Das Display liest seine
     Einstellungen über eine eigene, gefilterte Route. Geheimnisse in GET-Antworten maskieren.
   - **Betrifft:** Display, local-admin, ErikaCompanion (LAN-Modus).
   - **Schon erledigt:** Sperre gegen Durchprobieren der PIN.
2. **Schlüssel des Cloud-Backups.** Er wird aus dem Sync-Token abgeleitet. Bei Anmeldung per
   E-Mail ist das ein JWT, das stündlich wechselt, und nach einer Neu-Kopplung ein neuer
   Device-Token. Das Backup lässt sich dann nicht mehr entschlüsseln, ausgerechnet im Fall
   „neues Gerät“.
   - **Vorschlag:** einen festen Backup-Schlüssel nehmen, abgeleitet aus `license_key` mit
     Salt oder zufällig erzeugt und im Server-Konto hinterlegt. Beim Restore zusätzlich den
     alten Schlüsselweg versuchen.
   - **Schon erledigt:** verständliche Fehlermeldung.
3. **TLS-Prüfung zum Sync-Server ist aus** (`CERT_NONE` in `sync_service.py`, `sync/router.py`,
   `admin_members.py`). Wer sich im Netz dazwischenschaltet, kann den Device-Token abgreifen.
   Zertifikats-Pinning wurde bisher bewusst nicht gemacht. Alternative: Server-Zertifikat
   von einer echten CA plus normale Prüfung.
4. **sudoers-Wildcard** `rm -rf $INSTALL_DIR/*.flag` (`install-complete.sh`). `*` passt auch
   auf `../`, als root lassen sich damit beliebige Pfade löschen. Feste Pfade eintragen.
5. **Standard `ROBOT_HA_URL=http://192.168.1.246:8123`** in `docker-compose.yml` leeren.
   Auf fremden Geräten ist das eine falsche IP. Vorher prüfen, ob ein Gerät sich darauf
   verlässt.

## Technische Schulden mit spürbarem Nutzen

- **Sync auf Dirty-Flag + `server_time`-Cursor umstellen**, statt Zeitstempel-Wasserzeichen
  pro Tabelle. Die Einzelfehler sind behoben, die Bauart bleibt anfällig.
- **Steigender Backoff** im Relay- und Einkaufs-Loop bei Serverausfall (jetzt 1 s/3 s bei 8 s Timeout).
- **SQLite aus async-Code in Threads verlagern** (`_timer_watcher_loop` jede Sekunde, SSE `stream_items`).
- **`robot_error_history_loop` überspringen**, wenn Roboter abgeschaltet sind. Er lädt jetzt alle 15 s alle HA-States.
- **Warnungen zusätzlich auf stdout** schreiben, damit `docker logs` nach einem Neustart nicht leer ist.
- **Ein gemeinsamer Parser für Dauer und Uhrzeit** („halb acht“, Wochentage, „früh/abends“).
  Bisher gibt der Skill solche Sätze ans Sprachmodell weiter.
- **Regressionstabelle mit echten Whisper-Sätzen pro Skill** (Satz → erwartete Antwort bzw. `None`).
- **Frontend: `fetchJson`-Helfer** mit Timeout und `r.ok`-Prüfung statt der vielen `fetch(...).then(r=>r.json())`.

## Ideen (klein, bei Gelegenheit)

- Display nach längerer Ruhe zur Startseite zurück. PV-Statistik, Drucker- und
  Energie-Overlay bleiben sonst tagelang offen; das PV-Live-Tab fragt alle 5 s ab.
- Klingel-Erkennung in jedem Modus, nicht nur auf der Startseite im Leerlauf.
- Display-Uhr im Minutentakt statt alle 10 s (bis zu 10 s Verzug).
- Kraftstoff-Hinweis (`insight_service._check_fuel_price`) nutzt die günstigste Tankstelle
  aller Sensoren, nicht die eingestellte.
- Die Morgen-Zusammenfassung lässt laufende Mehrtagestermine weg (Urlaub seit gestern).
- `charged_pct` im Fahrzeugmodul ist max−min des Tages und zählt Fahrten mit. Umbenennen
  oder nur steigende Abschnitte zählen (wird im Frontend derzeit nicht genutzt).
- `_FACT_PATTERNS` in `robot_core.py` und `_WORD_NUMBERS` sind ungenutzt: entfernen.
- Wikipedia-404 bei ganzen Suchsätzen als Debug statt Warnung protokollieren.
- Woher kommen HA-Abfragen auf `select.krumel_knecht_task_status` (404 am 16.12.)?
  `eta.py` nutzt `sensor.` – Quelle bei Gelegenheit suchen.

## Aufräumen auf erika (nur nach Rückfrage)

- `/data/robot_core_vor_protokoll_bereinigung.db` (2,5 GB vom 11.12.) löschen, wenn nicht mehr gebraucht.
- Alte `pre_update_*.zip` in `/data/backups` (497 MB). Bei der nächsten Update-Installation über den Admin bleiben nur die 10 neuesten (das nächtliche update.sh legt keine an).
