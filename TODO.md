# ToDo – offene Punkte aus der Bugsuche vom 17.12.2026

Bewertet und bewusst **nicht** direkt umgesetzt: Entweder braucht es eine Entscheidung,
das Risiko ist größer als der Nutzen im Moment, oder es ist Ausbau statt Fehlerbehebung.
Sortiert nach Wichtigkeit.

## Braucht eine Entscheidung

1. **TLS-Prüfung zum Sync-Server ist aus** (`CERT_NONE` in `sync_service.py`, `sync/router.py`,
   `admin_members.py`). Wer sich im Netz dazwischenschaltet, kann den Device-Token abgreifen.
   Zertifikats-Pinning wurde bisher bewusst nicht gemacht. Alternative: Server-Zertifikat
   von einer echten CA plus normale Prüfung.
2. **sudoers-Wildcard** `rm -rf $INSTALL_DIR/*.flag` (`install-complete.sh`). `*` passt auch
   auf `../`, als root lassen sich damit beliebige Pfade löschen. Feste Pfade eintragen.
3. **Standard `ROBOT_HA_URL=http://192.168.1.246:8123`** in `docker-compose.yml` leeren.
   Auf fremden Geräten ist das eine falsche IP. Vorher prüfen, ob ein Gerät sich darauf
   verlässt.

## Technische Schulden mit spürbarem Nutzen

- Personen-, Profil- und Gedächtnis-Änderungen sind noch ohne PIN erreichbar, weil das Display
  sie nutzt. Bei Gelegenheit für das Display eigene, eng gefasste Routen anbieten.
- Admin-Sitzungen liegen nur im Speicher: nach jedem Neustart einmal PIN eingeben.
- Cloud-Backups von vor dem 17.12. mit E-Mail-Anmeldung sind evtl. nicht mehr zu
  entschlüsseln. Nach dem Update einmal ein neues Backup anstoßen.

## Ideen (klein, bei Gelegenheit)

- Display nach längerer Ruhe zur Startseite zurück. PV-Statistik, Drucker- und
  Energie-Overlay bleiben sonst tagelang offen; das PV-Live-Tab fragt alle 5 s ab.
- Display-Uhr im Minutentakt statt alle 10 s (bis zu 10 s Verzug).
- Woher kommen HA-Abfragen auf `select.krumel_knecht_task_status` (404 am 16.12.)?
  `eta.py` nutzt `sensor.` – Quelle bei Gelegenheit suchen.

## Aufräumen auf erika (nur nach Rückfrage)

- `/data/robot_core_vor_protokoll_bereinigung.db` (2,5 GB vom 11.12.) löschen, wenn nicht mehr gebraucht.
- Alte `pre_update_*.zip` in `/data/backups` (497 MB). Bei der nächsten Update-Installation über den Admin bleiben nur die 10 neuesten (das nächtliche update.sh legt keine an).
