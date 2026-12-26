# Konzept: Erika als Produkt

Stand: 17.12.2026. Ergebnis der Diskussion über Installer, Hardware, Plus und einfache Einrichtung.
Umsetzung beginnt, sobald der Raspberry Pi 5 zum Testen da ist.

---

## 1. Ziel

Ein Gerät, auf dem **Home Assistant mit allen Add-ons** und **Erika** laufen, inklusive
Touchscreen-Kiosk. Für den Kunden heißt es einfach „Erika“; Home Assistant läuft darunter und
bleibt für Bastler zugänglich.

Zielhardware: Raspberry Pi 5 (4 GB). Alles bleibt in diesem Repo, keine zweite Codebasis.

## 2. Plattform: HA OS + Erika als Add-on

HA-Add-ons gibt es nur mit dem Supervisor. Den gibt es offiziell nur auf Home Assistant OS.

| Variante | Add-ons | Entscheidung |
|---|---|---|
| **HA OS + Erika als Add-on** | ja, offiziell | **gewählt** |
| Raspberry Pi OS + HA Supervised | ja | nein, nach unserem Stand von HA abgekündigt (vor der Umsetzung prüfen) |
| Raspberry Pi OS + HA OS in VM | ja | nein, 4 GB RAM zu knapp |
| wie heute (HA als Container) | nein | erfüllt die Anforderung nicht |

### Eigenes Add-on-Repository (Ordner `ha-addon/` in diesem Repo)

- **Erika**: der heutige robot-core-Container.
  - Daten in `/data` des Add-ons, damit automatisch in jedem HA-Backup.
  - HA-Zugriff über den Supervisor-Token, kein Long-Lived-Token mehr nötig.
  - WLAN, Neustart, Updates, Backups über die Supervisor-API statt `nmcli`, sudoers,
    `update.sh`, cron und Watcher-Skripte.
  - Admin-Seite zusätzlich über HA-Ingress; Port 8000 bleibt für Tablets und Companion-App.
  - Transfermarkt-API und Anycubic-Bridge integriert oder als optionale Add-ons.
  - Erkennt selbst, ob sie als Add-on oder klassisch läuft. Bestehende Installationen bleiben unverändert.
- **Erika Display** (Kiosk): X/Openbox + Chromium auf `https://localhost:8000/display`,
  nach Vorbild von `kiosk-session.sh`. Zugriff auf `/dev/dri`, `/dev/input` und Supervisor-Audio
  (Mikrofon und Sprachausgabe laufen im Browser).
- Images für **amd64 und arm64**, gebaut über GitHub Actions. Veröffentlichung erst nach Freigabe.

### Bekannte Einschränkungen

- Kein Plymouth-Startbild; bis der Kiosk startet, ist HA-OS-Text zu sehen.
- Helligkeit/Bildschirm aus hängt vom Bildschirm ab (Touch Display 2: `/sys/class/backlight`), auf Hardware prüfen.
- RAM-Schätzung Pi 5 4 GB:
  - HA ca. 1 GB, Chromium ca. 0,6 GB, Erika ca. 0,5 GB, Transfermarkt 0,12 GB, kleine Add-ons ca. 0,3 GB.
  - Zusammen ca. 2,6 GB. Schwere Add-ons (ESPHome beim Kompilieren, Frigate) passen nicht.
- Rechenleistung für Whisper und Stimme auf ARM ist die größte Unbekannte. Muss zuerst gemessen werden.

## 3. Hardware

Testaufbau Pi 5:
- Pi 5 4 GB (ca. 135 €, Stand Dez. 2026)
- offizielles 27-W-Netzteil
- Active Cooler
- NVMe-Aufsatz + SSD
- Micro-HDMI-Kabel oder Touch Display 2
- USB-Ton (der Pi 5 hat keinen Klinkenanschluss)
- microSD für den Erststart

Alternative x86 (z. B. Lenovo ThinkCentre M910x gebraucht, ca. 160 €):
- Vorteile: schneller, 8 GB, kein ARM-Umbau.
- Nachteile: lauter, mehr Strom, kein WLAN (nachrüstbar per interner Intel-Karte).

Die Add-ons werden für beide Plattformen gebaut. Die Produktentscheidung fällt nach der Latenzmessung.

Einkaufspreis des Komplettgeräts aktuell ca. 270 € brutto.

## 4. Einfache Einrichtung: Erika legt sich über Home Assistant

Ziel: Die Einrichtungsstunde wird kürzer und kann per Fernwartung statt vor Ort stattfinden.

1. **Ersteinrichtung ohne HA-Oberfläche.**
   - Am Erika-Touchscreen: Name, Ort, Zeitzone, WLAN.
   - Erika erledigt im Hintergrund die HA-Ersteinrichtung über deren Schnittstelle (Benutzer, Ort, Einheiten).
   - Vorinstalliert über ein vorbereitetes HA-Backup: Erika, Erika Display, Mosquitto.
2. **Geräte-Finder.**
   - Von HA erkannte Geräte (Fritzbox, Shelly, Hue, Sonos, Wechselrichter …) zeigt Erika in einfacher Sprache.
   - Hinzufügen per Tipp, über die Config-Flows von HA.
   - Bei Login-Integrationen fragt Erika nur nach den Zugangsdaten.
3. **Automatische Zuordnung.**
   - Erika schlägt vor, welche Entität PV, Netzbezug, Auto, Kamera, Klingel, Saugroboter, Tankstelle usw. ist.
   - Der Kunde bestätigt nur. Ersetzt die heutige Handauswahl in der Admin-Seite.
4. **Räume per Sprache oder Touch.** Beispiel: „Die Lampe im Flur gehört in den Flur.“ Pflegt die HA-Bereiche.
5. **Fernhilfe auf Knopfdruck.**
   - Der Kunde tippt „Hilfe anfordern“. Erika öffnet über den Sync-Server einen Zugang für den Support.
   - Sicherheitsregeln:
     - nur mit ausdrücklicher Zustimmung am Gerät
     - zeitlich begrenzt (z. B. 60 Min.) und jederzeit beendbar
     - auf dem Display sichtbar, solange er offen ist
     - jede Sitzung im Protokoll
     - kein dauerhafter Zugang, keine Hintertür
   - Damit wird die mitverkaufte Einrichtungsstunde als Fernwartung möglich.

Zusätzlich:
- **Groq-Schlüssel:** geführt anlegen, QR-Code aufs Handy, Schlüssel per Handy übertragen.
- **Mehrere KI-Anbieter:** damit Erika bei Änderungen von Groq weiterläuft.

## 5. Plus-Zuschnitt

Grundsatz: Was lokal läuft, ist kostenlos. Plus ist, was den Server braucht, Familien-Nutzen
bringt oder Verläufe zeigt. Serverbasierte Funktionen sind nicht knackbar.

| Bereich | Kostenlos | Plus |
|---|---|---|
| Sprachassistent, KI-Chat, Timer, Erinnerungen, Notizen | ✓ | ✓ |
| Smart Home, Licht, Szenen, Roboter, Geräte-Hinweise | ✓ | ✓ |
| Display, Designs inkl. Tag/Nacht-Wechsel | ✓ (Tag/Nacht wird frei) | ✓ |
| Kalender, Wetter, Nachrichten, Abfallkalender | ✓ | ✓ |
| Live-Werte PV, Auto, Kameras, Türklingel | ✓ | ✓ |
| Fußball: Spielplan, Ergebnisse, Tabelle | ✓ | ✓ |
| Companion-App, Sync, Push, Zugriff von unterwegs | – | ✓ |
| Cloud-Backup | – | ✓ |
| KI ohne eigenen Schlüssel (über unser Konto) | – | ✓ |
| Haushaltsaufgaben, Familien-Funktionen | – | ✓ |
| Verläufe/Statistiken: PV, Stromkosten, Ladeverlauf, Kamera-Ereignisse | – | ✓ |
| Liga Plus: Marktwerte, Spielerprofile | – | ✓ |
| Fernhilfe | Einrichtung inklusive | ✓ |

Offen:
- Abfallkalender frei oder Plus? Vorschlag: frei, weil Alltagsnutzen und Weiterempfehlung.
- Plus-Funktionen, die heute nur das Display versteckt (Ladeverlauf, Liga Plus, ggf. Abfall,
  Stromkosten), serverseitig absichern.

## 6. Preismodell (Muster, Zahlen legt Tobias fest)

- **Gerät** knapp über Einkauf, inklusive einer Stunde Einrichtung (per Fernhilfe) und 12 Monaten Plus.
- **Plus danach als Jahresabo.** Ohne Verlängerung bleibt die kostenlose Version voll nutzbar.
  Lifetime höchstens für Frühkäufer, weil Server, Push und Backup laufend kosten.
- **Software-Variante:** Erika als Add-on für vorhandenes HA oder eigene Hardware. Ohne Hardwarekosten.
- **Datenschutz:** In der Beschreibung offen nennen, dass KI-Anfragen an einen US-Anbieter gehen (Groq).

## 7. Reihenfolge

1. **Machbarkeitstest auf dem Pi 5**
   - HA OS installieren, Erika-Image arm64 als lokales Add-on starten.
   - Sprachlatenz und RAM messen, Kiosk mit Touch und Ton testen.
2. **Erika-Add-on**
   - Supervisor-Modus mit Rückfall auf den klassischen Betrieb, Ingress.
   - Multi-Arch-Build.
3. **Erika-Display-Add-on**
4. **Einrichtungs-Assistent**
   - Punkte 1–3 aus Abschnitt 4.
   - Groq-Schlüssel geführt anlegen.
5. **Fernhilfe** (Punkt 5): Sicherheitskonzept zuerst, dann Umsetzung über den Sync-Server.
6. **Plus-Zuschnitt umsetzen** und Sperren serverseitig absichern.
7. **Vorbereitetes HA-Backup** als Installer, Kundenanleitung.
8. **Später:**
   - Umstieg der bestehenden x86-Erikas auf HA OS (per Backup/Restore).
   - Räume per Sprache.
   - Mehrere KI-Anbieter.

## 8. Offene Fragen

- Welche HA-Add-ons sind fest dabei (Mosquitto gesetzt; Zigbee2MQTT, Matter)?
- Welcher Bildschirm (Touch Display 2 oder HDMI-Touchscreen)?
- Spritpreise, Turniere, 3D-Drucker: für alle Kunden oder nur intern?
- Sollen bestehende Erikas später auf HA OS umziehen?
