# Erika kostenlos und Erika Plus

Grundsatz: Kostenlos ist Erika eine vollständige Haussteuerung mit dem Stand von jetzt. Plus liefert Rückblick, Auswertung und alles, was Erika persönlich macht.
Maßgeblich ist nur die eingetragene, gültige Lizenz (`FeatureService.has_feature`), nie die Vorschau im Admin.

| Bereich | Kostenlos | Erika Plus |
|---|---|---|
| Licht, Szenen, Timer, Notizen, Kalender, Wetter, Radio, Roboter | alles | alles |
| Roboter-Protokoll | heute, wann ein Raum zuletzt dran war, übliche Dauer | jeder Zeitraum: wie oft, wie lange, welche Räume, Störungen |
| Saugroboter nacheinander („wenn er fertig ist, danach den Flur“) | alles | alles |
| Etagen (Licht und Saugroboter) | alles | alles |
| Solaranlage | gerade und heute | jeder Zeitraum, Ersparnis, Autarkie, Statistik (Display und App) |
| Strom | Verbrauch und Netzbezug in kWh | dazu Kosten |
| Auto | aktueller Stand, Verbrauch, Befehle, Bescheid bei Akkustand oder Ankunft, Meldung bei offener Autotür | Lade- und Standortverlauf, gefahrene Kilometer, Ladekosten |
| Klingel, Kameras und Bewegung | aktuelle Bilder (App ab 1.18.0 auch unterwegs) und was gerade ist | Protokoll je Kamera (Bewegung, Person, Fahrzeug, Tier, 14 Tage), auf Wunsch mit Bildern, Push aufs Handy |
| Müll | feste Erinnerung zu einer Uhrzeit | Abfuhrkalender, Fragen, Push |
| Hausaufgaben mit Punkten | nein | ja |
| Fußball | Spielplan, Ergebnisse, Kader | Marktwerte, Transfers, Profile |
| Freie Gespräche | mit eigenem Schlüssel | dazu das Premium-Sprachmodell |
| Gutenachtgeschichte | kurz (mit Sprachmodell) | lang, mit Namen und Roboter aus dem Haus, mit Fortsetzung |
| Freie Wünsche, Morgensendung, Charakter, Rückblick auf Tag und Woche | nein | ja |
| Stromcheck: Abschlag, Monatsende, Dauerverbrauch, Tagesverlauf, auffällige Tage | nein | ja |
| Strom je Gerät (Steckdosen mit Strommessung) | was es gerade zieht, Warnung bei ausgeschalteter oder verschwundener Steckdose eines Kühlgeräts und bei vergessenem Backofen | Kosten, Verbrauch über Tage, Standby, Meldung bei Mehrverbrauch |
| Anwesenheit über das Handy, Regeln fürs Gehen und Heimkommen | „Wer ist zu Hause?“ über Home Assistant | ja |
| Monatsbericht in Euro (Display, Admin, App, Sprache) | nein | ja |
| Brief oder Rechnung fotografieren: Termine und Fristen übernehmen (App, eigenes Modell auf dem PC nötig) | nein | ja |
| Gewohnheiten beim Licht erkennen und übernehmen | nein | ja |
| Abläufe mit Bedingung („um 7 Uhr das Auto vorheizen, wenn es unter 3 Grad ist“) | einmalig | auch werktags, täglich, bis zu einem Datum, mit Sonnenstand, Klingel und Akkustand vom Auto |
| Aus anderen Apps an Erika teilen | Text als Notiz oder Termin, Rezepte von Webseiten | Bilder und PDF lesen (eigenes Modell auf dem PC nötig) |
| Tagesrückblick der Kameras und Pakete erkennen (eigenes oder geteiltes Modell nötig, der Rückblick geht auch ohne) | nein | ja |
| Warum ging das Licht an, warum fährt der Roboter? | nein | ja |
| Rezepte suchen, eigene anlegen, Schritt für Schritt kochen, Bilder und Notizen ansehen, Reste verwerten, fehlende Mengen auf die Einkaufsliste (Sprache und Display) | alles | dazu in der App, auch ohne Netz, mit Fotografieren und Einlesen von Webseiten |
| Essensplan mit Vorgaben und Wünschen der Familie, Erinnerung am Vorabend | nein | ja |
| Neue Rezeptideen, Rezept abfotografieren (eigenes Modell auf dem PC nötig) | nein | ja |
| Auto-Akte: TÜV, Inspektion, Reifen, Versicherung | Auto ohne Verbindung anlegen | ja |
| Dokumentenmappe: behalten, fragen, an Kündigungen erinnern, Fassungen vergleichen | vorhandene ansehen, öffnen und löschen | ja |
| Belege aufheben, vor Ende der Garantie erinnern | vorhandene ansehen und löschen | ja |
| Prognose: Sonne für Auto und Geräte, günstige Zeiten zum Tanken | nein | ja |
| Gefrierschrank: eintragen, herausnehmen, fragen, was drin ist (Sprache, Display, App) | ja | dazu Erinnerung von allein und passendes Rezept |
| Alles durchsuchen (App, Sprache) | ja, Dokumente nach Name und Kurztext | dazu der Inhalt der Dokumente und die Auto-Akte |
| Störungsübersicht | ja | ja |
| Unwetter-Wächter (amtliche Warnungen, offene Fenster, Mäher) | ja | dazu die Mülltonnen bei Wind |
| Was kostet das Gerät? | Rechnen mit Watt und Stunden, übliche Werte je Ladung | gemessene Kosten je Lauf, in der Fertig-Meldung und auf Nachfrage |
| Sicherung von Home Assistant | nein | wöchentlich und per Knopf |

## Wo gesperrt wird

Neue Plus-Funktion: in `FEATURES` (`services/feature_service.py`) eintragen, Absage in `premium.TEXT`, dann alle Wege schließen:

1. **Sprache:** `skills/007_upgrade.py` mit `premium.blocked()`, vor allen Skills mit Hausdaten. Wer das Gerät nicht hat, bekommt keine Werbung, sondern „nicht eingerichtet“.
2. **Endpunkte:** `Depends(premium.require("…"))` oder leere Daten, wenn das Display den Endpunkt immer abfragt.
3. **Datenquelle selbst** (`WasteService`, `equipment.waste`, `today.energy_summary`), damit kein vergessener Weg antwortet.
4. **Sprachmodell:** Lagebild (`premium.SITUATION`), Werkzeuge (`premium.private_history`) und der Hinweis `premium.prompt_line`, dass nichts geschätzt wird.
5. **Hintergrundmeldungen:** Schleifen prüfen die Lizenz bei jedem Durchlauf.

Tests: `tests/test_premium_gate.py` (Fixture `free_tier`), Probelauf mit `bash modelltest/run.sh <Name> "@frei" QWEN frei`.

## Modul `app/modules/plus`

- **Freie Wünsche:** Erika schlägt vor und wartet auf ein Ja. Nur Licht, Rollläden, Jalousien, Vorhänge (`shutter`, `blind`, `curtain`, `shade`) und Radio, nie Tore oder Türen. Änderungen („ja, aber heller“, „lieber im Flur“) gelten sofort. Nach dem dritten unveränderten Ja fragt sie nicht mehr. Das Sprachmodell nennt bei unbekannten Stimmungen nur Helligkeit und Farbe.
- **Morgensendung:** ersetzt das Morgenbriefing (abschaltbar). Begrüßung und Witz sind fest, das Modell schreibt den Mittelteil; fehlende Uhrzeiten werden ergänzt, erfundene Zahlen führen zur festen Fassung.
- **Charakter:** Zeile am Ende des Prompts, mit zwei Tonbeispielen. Bei ernsten Themen und Wissensfragen aus.
- **Geschichten:** Anweisung für den normalen Gesprächsweg mit vorgegebenem Kern (Problem, Helfer). Ohne Sprachmodell vier feste Geschichten.
- **Wochenrückblick:** jede Quelle liefert einen Satz oder nichts. Der Vergleich zur Vorwoche beginnt mit der zweiten ausgewerteten Woche.

## Einstellungen in der App (`services/app_settings.py`)

Die App zeichnet nur die Liste, die Erika liefert (`/app/info/settings`, `/app/action` mit `setting_set`, unterwegs `app_info`/`app_action` über den Sync-Server). Neue Einstellung: ein `Item` in `_catalog`, keine neue App-Version.

- Nur Personen aus `sync.settings_persons` (Admin → Companion-App, anfangs niemand). Im Heimnetz zählt allein der Geräteschlüssel (`app_keys.verified_person`), unterwegs das Konto; dort lässt der Sync-Server nur den Hauptnutzer durch.
- Nicht hinein gehören Passwörter, Schlüssel, Lizenz, Home Assistant, Netzwerk, Personen und die Freigabe selbst.
- Plus-Punkte tragen `feature`, sind ohne Lizenz sichtbar, aber gesperrt. Jede Änderung steht im Protokoll.

## Mehrwert zeigen (`app/modules/plus/discover.py`)

- `THINGS` listet jede Plus-Funktion mit Beispielsatz und der Bedingung, ob es das Gerät im Haus gibt. Jedes Beispiel muss wirklich zur Funktion führen (`test_every_example_really_leads_to_that_feature`).
- **Mit Lizenz:** Admin → Erika Plus zeigt, was im Monat genutzt wurde und was noch nicht ausprobiert ist. „Was hat mir Erika Plus gebracht?“ und „Was kann ich noch ausprobieren?“ antworten daraus. Der Wochenrückblick am Sonntag endet mit einem Tipp, jeder kommt nur einmal. Gezählt wird nur die Anzahl, nur auf dem Gerät, drei Monate lang.
- **Ohne Lizenz:** dieselbe Liste ohne Zahlen, passend zum Haus: im Admin, am Display hinter „Was bringt es uns?“ und auf „Was bringt mir Erika Plus?“.

## Geschlossene Wege (25.12.2026)

Beim Durchgehen aller Lese-Endpunkte ohne Lizenz gefunden: Einspeisung und Ladeverlauf vergangener Tage in `/ha/energy/history`, Klingelzeitpunkt in `/ha/doorbell` (jetzt eine Kennung statt der Uhrzeit), Kamera-Zeitpunkte in `/ha/debug/ring-entities` (jetzt nur Admin), Ladeverlauf in `/app/info/vehicle_details`, „im Juli erzeugt“ und „Ertrag von gestern“ per Sprache. Der Stromverbrauch bleibt für jeden Zeitraum frei, der Anteil der Solaranlage daran nicht.

## Foto zu Termin oder Notiz (`app/modules/plus/photo_note.py`)

- Weg: App → Kalender oder Notizen → Kamera. Im Heimnetz `POST /app/photo`. Von unterwegs `POST /erika/photo` am Sync-Server: Er hält das Bild nur im Arbeitsspeicher (höchstens zwei Minuten, je Konto eines), Erika holt es genau einmal ab (`erika_relay`, `photo_read`) und liest es in einem eigenen Thread, weil das bis zu 45 Sekunden dauert.
- Gelesen wird nur mit dem Modell auf dem eigenen PC, nie bei Groq oder über das geteilte Modell. Das Bild wird nicht gespeichert. Ohne eigenes Modell sagt Erika das.
- Das Modell schlägt vor, fester Code prüft Datum und Uhrzeit: ohne Jahr gilt das nächste Mal, „Dezember 2027“ wird kein Termin, passt der Wochentag nicht zum Datum, kommt ein Hinweis.
- Eingetragen wird erst, wenn jemand in der App den Termin gesehen und bestätigt hat.
- Im Gespräch (`photo_talk.py`, App ab 1.10.0): Büroklammer neben dem Textfeld (bis 1.24.0 eine Kamera), mitgeschickt wird `talk`. Erika nennt, was sie gelesen hat, schlägt Einträge vor und fragt nach. Antworten wie „Ja“, „nur den ersten“, „alles außer dem Ausflug“, „der Elternabend ist um 18 Uhr“ oder „als Notiz“ versteht `003_photo_offer.py` ohne Modell. Was schon im Kalender steht oder vorbei ist, lässt sie weg. An Fristen erinnert sie am Tag vorher.
- Der offene Vorschlag liegt 20 Minuten im Arbeitsspeicher. Im Verlauf steht der Text 30 Tage nur für die eine Person und geht nie in das Gesprächsgedächtnis fürs Sprachmodell.

## Aktuelles Kamerabild (`app/modules/cameras/still.py`)

- Gezeigt wird das neuere aus letzter Aufnahme und laufendem Standbild (ring-mqtt). Ist es älter als 45 Sekunden und schaut jemand hin, bestellt Erika ein neues; bei Akkukameras nach zehn Minuten Zusehen nur noch alle zehn Minuten.
- Die angezeigte Zeit ist die, seit der es genau dieses Bild gibt: Ring gibt nach einer Bewegung manchmal minutenlang dasselbe mit neuem Zeitstempel heraus.
- Von unterwegs: Befehl `camera_pictures` mit `live` statt `ids`, sonst derselbe Weg wie die Bilder zum Protokoll (nur Arbeitsspeicher, einmal abholbar, nur Hauptnutzer, Bereich „Gespräch“). Nur ausgewählte Kameras. Kostenlos und unabhängig vom Schalter `cameras.pictures`, denn gespeichert wird nichts.

## Live-Video (`app/modules/cameras/live.py`, App ab 1.20.0)

- Kostenlos wie das aktuelle Bild. Das Video läuft per WebRTC direkt zwischen Kamera und Handy, nie über Erika oder den Sync-Server. Dort geht nur der Verbindungsaufbau durch (`camera_live` mit `do`: start, keep, stop; gleiche Rechte wie die Bilder).
- Herstellerunabhängig: Home Assistant beantwortet das Angebot (`camera/webrtc/offer`). Ring hat eine eigene Gegenstelle im Internet, deshalb geht es auch von unterwegs. Andere Kameras bedient Home Assistant im Haus über go2rtc, von unterwegs fehlt dort meist ein direkter Weg.
- Kommt kein Video zustande (Kamera ohne Strom, unbekanntes Format, kein Weg), zeigen App und Display laufend neue Bilder. Bei Ring nicht, weil dort das Standbild nicht laufend neu entsteht.
- Die Verbindung zu Home Assistant bleibt offen, solange jemand zusieht; 75 Sekunden ohne Lebenszeichen beenden das Video.
- Display: Ring läuft wie bisher über HLS, alle anderen über `POST /ha/cameras/{id}/webrtc`.

## Unwetter-Wächter (`app/modules/storm`)

- Quelle sind die amtlichen Warnungen des Deutschen Wetterdienstes über Bright Sky, alle zehn Minuten, mit auf zwei Nachkommastellen gerundetem Ort. Nur Deutschland. Kostenlos, denn eine Warnung verkauft man nicht.
- Warnungen nur für Lagen „oberhalb … m“ zählen erst ab dieser Höhe; die Höhe des Wohnorts kommt einmalig von Open-Meteo.
- Stufe 1 und 2 warten bis zum Morgen, ab Stufe 3 (Unwetter) kommt die Meldung auch nachts. Ein zweites Mal meldet sich Erika kurz vorher, aber nur, wenn noch etwas offen oder der Mäher draußen ist.

## Kosten je Lauf (`app/modules/plugs/runs.py`)

- Gerät und Netzzähler werden Schritt für Schritt verglichen. Aus dem Netz kommt höchstens, was das Haus gerade bezogen hat, der Rest ist eigener Strom und zählt mit null Euro. Fehlen Werte vom Netzzähler, gilt der volle Preis und Erika sagt „bis zu“.

## Sicherung von Home Assistant (`app/services/ha_backup.py`)

- Home Assistant erstellt und verschlüsselt sie selbst, ohne Verlaufsdaten. Der Schlüssel entsteht aus dem Lizenzschlüssel und verlässt das Gerät nicht. Ablage auf dem Sync-Server, eine je Haushalt, höchstens 400 MB. Danach nimmt Erika ihre Sicherung wieder aus Home Assistant heraus; fremde rührt sie nicht an.
- Jede Woche nachts um 2 Uhr oder per Knopf. Stammt die gespeicherte von einem anderen Gerät, ersetzt Erika sie nie von allein: Ein frisch aufgestelltes Home Assistant würde sonst die gute Sicherung überschreiben.
- Neues Gerät: erst Home Assistant (Datei und Schlüssel bei dessen Ersteinrichtung), dann Erika. So passt der alte Zugang wieder.

## Bilder zum Kameraprotokoll (`app/modules/cameras/pictures.py`)

- Schalter `cameras.pictures`, von Haus aus aus (Admin → Kameras, App → Einstellungen). Ausschalten löscht alle Bilder.
- Ein Tippen auf den Eintrag am Display oder in der App (ab 1.11.0) öffnet die Bilder, ein Push führt direkt dorthin.
- Ablage nur auf dieser Erika unter `/data/kamerabilder`, bis zu 10 Bilder je Eintrag (1280 px plus Vorschau, rund 130 KB), nach 14 Tagen weg, höchstens 600 MB. Nicht in Sicherungen.
- Nach unterwegs: Auftrag `camera_pictures`, Erika legt die Bilder in den Arbeitsspeicher des Sync-Servers (`PUT /erika/pictures/{id}`, höchstens zwei Minuten), die App holt sie genau einmal.

| Hersteller | Woher das Bild kommt | Stand |
|---|---|---|
| Ring (Integration und ring-mqtt) | Aufnahme aus der Cloud, daraus die Momente mit der meisten Bewegung. Braucht ein Ring-Abo, sonst Standbild davor und danach | mit echten Kameras geprüft |
| Frigate, Eufy, DoorBird, EZVIZ | Ereignisbild (`image.<kamera>_…`), dazu Standbilder | nach den Entitäten der Integrationen vorbereitet |
| Reolink, UniFi Protect, Hikvision, Tapo, ONVIF und andere mit Dauerbild | Standbild sofort, nach 2, 5 und 10 Sekunden | vorbereitet |
| Blink und andere Akkukameras | erst das neue Bild zählt, das alte wird erkannt und verworfen | vorbereitet |
| Nest, Arlo | nur, wenn Home Assistant ein Standbild liefert | offen |

Melder gehören zur Kamera, wenn ihr Name mit dem der Kamera beginnt (`camera.hof_live` → `binary_sensor.hof_person`).

Einträge und Push: Bei Kameras mit eigenen Aufnahmen (Ring) ist jede Aufnahme ein Eintrag, sonst werden Meldungen unter zwei Minuten Abstand zusammengefasst. Jeder Eintrag meldet sich auf dem Handy, eine Sperrzeit gibt es nicht. Derselbe Eintrag noch einmal nur, wenn etwas Neues erkannt wurde.

## PV-Statistik in der App (`app/modules/pv/app_view.py`)

- Ansicht `pv_stats` mit `period` (`today`, `7days`, `month`) und `month`. Zahlen, Texte und die Nachbarmonate kommen fertig von Erika, die App zeichnet nur. Ohne Lizenz kommt nur `licensed: false`.
- Strom je Stunde (`app/services/energy_hours.py`) kommt aus dem Zählerstand, sonst aus der Leistung. Am Display steht er unter Strom → Heute, frei wie die Tageswerte.
- Manche Hybrid-Wechselrichter zählen den Ertrag hinter dem Hausakku. `pv_after_battery` erkennt das daran, dass zwischen Leistung und Zähler genau die Akkuladung fehlt. Dann wird der Akku beim Hausverbrauch nicht noch einmal abgezogen.

## Abläufe (`app/skills/001_routines.py`, `app/modules/watches/routine.py`)

- Ein Satz wird in Auslöser (Uhrzeit, Sonnenstand, Klingel oder Eintreten der Bedingung), Bedingungen (Temperatur, Regen, Schnee, Dunkelheit, jemand zu Hause) und Aktion (Licht, Auto, Saugroboter, Radio aus) zerlegt. Ganz ohne Sprachmodell.
- Fehlt bei Licht und Auto die Angabe, wie oft, fragt Erika: nur einmal, werktags oder jeden Tag. Auch „drei Tage lang“, „diese Woche“ oder „bis März“ gehen. Saugroboter fahren ohne „jeden“ oder „immer“ nur einmal, da wird nicht gefragt.
- Geprüft wird die Bedingung erst zur Uhrzeit. Fehlt der Messwert, versucht Erika es zehn Minuten lang, schaltet dann nicht und sagt es. War Erika zur Uhrzeit aus, wird nichts nachgeholt (Grenze 30 Minuten).
- Ein einmaliger Auftrag meldet sich auch, wenn nicht geschaltet wurde. Regelmäßige melden nur Fehler, der letzte Stand steht in der App unter Aufträge.
- Kennt Erika eine Bedingung nicht, sagt sie das. Früher hörte der Auto-Befehl nur die Uhrzeit und überging „wenn es unter 3 Grad ist“.
- Aussetzen per Sprache („Lass die Klimaanlage morgen aus“, „Diese Woche nicht“) oder mit „Pause“ in der App. Ohne Lizenz ruhen regelmäßige Abläufe.
- Die Klingel zählt nur bei Kameras, deren Melder im Admin ausgewählt sind: Nur sie kommen sofort an.

## Aus anderen Apps teilen (`app/modules/plus/share.py`, App ab 1.24.0)

- App-Eintrag „An Erika“ für Text, Bilder und PDF (siehe „Dateien lesen“). Im Heimnetz `POST /app/photo` mit `share`, von unterwegs `POST /erika/photo?share=1`, auch dort nur im Arbeitsspeicher.
- Das Modell auf dem eigenen PC entscheidet erst zwischen Rezept, Beleg und allem übrigen, danach liest der passende Leser. Lag es falsch, wählt man in der App „Es ist ein Beleg“ oder „Es ist ein Rezept“.
- Gespeichert wird auf Erika nichts, bevor jemand in der App zustimmt. Nie Groq, nie das geteilte Modell.
- Text geht auch ohne Modell: Fester Code sucht Datum und Uhrzeit. Rezepte aus Text und Links erkennt das Handy selbst.

## Dateien lesen und im Gespräch fragen (`app/modules/plus/document.py`, `003_photo_ask.py`, App ab 1.25.0)

- App → Erika → Büroklammer → „PDF oder andere Datei“. Was schon im Textfeld steht, geht als Frage dazu hinterher.
- Aus einem PDF holt das Handy den Text selbst heraus (Android 15, oder ab Android 11 mit aktuellen Systemmodulen). Eingescannte PDFs und ältere Handys schicken die Seiten als Bilder, Erika weist dann darauf hin, Zahlen zu vergleichen.
- Begrenzt ist nur die Datei: 20 MB. Ab 90.000 Zeichen oder mehr als acht Scanseiten (App ab 1.25.1) antwortet Erika sofort, liest im Hintergrund zu Ende und meldet sich mit Push (`long_read.py`). Im Push steht kein Inhalt. Fragen gehen schon währenddessen, solange macht das Lesen Pause. Wege: `POST /app/document`, von unterwegs `POST /erika/photo?talk=1&doc=1`.
- Gelesen wird in Stücken: Text zu 14.000 Zeichen, Bilder in halben Seiten, eine Seite je Anfrage. Gemessen: Vier Seiten auf einmal ergaben schon eine falsche Kaution, in Stücken stimmte alles.
- Zwanzig Minuten lang, bei langen Dateien zwei Stunden, beantwortet Erika Fragen dazu. Steht es nicht darin, sagt sie das. Ohne „im Vertrag“ oder „in der Datei“ entscheidet eine kurze Ja-Nein-Frage ans Modell, ob überhaupt die Datei gemeint ist.
- Frage und Antwort stehen nur im Verlauf dieser Person (`photo_answer`), nie im Gesprächsgedächtnis. Sonst ginge der Inhalt mit der nächsten Frage an ein fremdes Modell.
- Ein Rezept bietet sie für die Rezepte an, einen Kaufbeleg zum Aufheben. Dafür schickt die App das Bild nach.

## Gewohnheiten (`app/modules/plus/habits.py`)

- Eigenes Protokoll `habit_log` (Lichter und Lampen-Steckdosen, sechs Wochen, nur auf dem Gerät), einmal am Tag aus dem Verlauf von Home Assistant. Ohne Lizenz oder ausgeschaltet wird nichts mitgeschrieben.
- Helligkeit: Home Assistant speichert sie nicht im Verlauf. Erika schreibt sie deshalb selbst mit (`habit_level`, 17 bis 24 Uhr, je halbe Stunde). Vorschläge zu gedimmtem Licht brauchen darum nach dem Einschalten mindestens sieben bis zehn Abende.
- Abendstand: „ab 22 Uhr aus oder nur auf 1 %“ und „ab 20 Uhr auf rund 30 % gedimmt“. Gedimmt wird einmal am Abend, sobald das Licht an ist. Wer es danach heller stellt, behält recht.
- Antworten: Ja und Nein zum Antippen im Push, im Gespräch der App und am Display, oder sagen.
- Vorschlag nur, wenn ein Licht an mindestens 70 % der Tage (mindestens 7 von 10) im selben halbstündigen Fenster geschaltet wird und das nicht schon durch häufiges Schalten Zufall sein kann. Automationen zählen nicht.
- Höchstens ein Vorschlag pro Woche, zwischen 17 und 20 Uhr. Ein Nein gilt für immer.
- Übernommen wird als Auftrag (`kind = "habit"`), still und höchstens einmal am Tag. Eingeschaltet wird nicht, wenn sicher niemand zu Hause ist. Fällt die Lizenz weg, ruht er.
- Ganz ohne Sprachmodell.

## Urlaubsmodus (`app/modules/plus/holiday.py`, `skills/003_holiday.py`)

- Einschalten: Sprache oder App-Gespräch („Urlaubsmodus bis zum 5. Januar“, „Pass auf das Haus auf“), Admin → Erika Plus, Schalter in der App. Am Vorabend einer Reise oder eines mehrtägigen Urlaubstermins fragt Erika von selbst.
- Licht: Jeden Tag wird ein zurückliegender Werk- oder Wochenendtag aus `habit_log` nachgespielt, um bis zu 12 Minuten verschoben, nur im Dunkeln, höchstens bis kurz vor Mitternacht. Lampen am Bewegungsmelder bleiben außen vor, solange Erika selbst wählt. Mit eigener Auswahl (Admin → Erika Plus oder App-Einstellungen) gehen genau die gewählten Lampen jeden Abend an, auch Steckdosen, die als Licht geführt werden. Ausgeschaltet wird nur, was der Urlaubsmodus selbst eingeschaltet hat.
- Aufpassen: Türen, Fenster, Rauch, Gas, CO, Wasser, auf Wunsch Bewegung im Haus (nicht, während ein Saugroboter fährt). Kameras: Klingeln, Personen und Fahrzeuge immer, bloße Bewegung höchstens einmal pro Stunde. Kein Ersatz für eine Alarmanlage.
- Jemand zu Hause (Anwesenheit): Licht und Türmeldungen ruhen, Erika fragt, ob der Urlaub vorbei ist. Anwesenheit unbekannt: Aufpassen beginnt 60 Minuten nach dem Einschalten, bei geplantem Beginn um 18 Uhr.
- Urlaubstage zählen nicht als Gewohnheit. Beim Beenden gibt es einen kurzen Rückblick. Ganz ohne Sprachmodell.

## Monatsbericht (`app/modules/plus/month_report.py`)

- Eine Quelle, vier Wege: Display (`web/display.js`, unter „Strom“, als Kachel `plus_month`, am Monatsanfang als Hinweis), Admin → Erika Plus, App → Zuhause → Monatsbericht, Sprache („Zeig mir den Monatsbericht“ öffnet auch die Ansicht).
- `report()` prüft die Lizenz selbst; `/plus/report` und die App-Ansicht `report` geben ohne Lizenz keine Zahl heraus.
- Ohne Sprachmodell: Alle Zahlen und Sätze kommen aus festem Code. Teile, die es im Haus nicht gibt, fehlen. Fertige Monate werden gemerkt (`plus_month_reports`), unvollständig geladene nicht.
- Am Monatsersten kommt eine kurze Meldung (abschaltbar, Uhrzeit einstellbar); war Erika aus, bis zum dritten Tag.

## Verwaltung in der App (`app/services/app_admin.py`)

- Zustand, eigene Meldungen, Radiosender, Update, Backup, Neustart. Gleiche Freigabe wie die Einstellungen. Neue Ansichten und Aktionen gehören in `app_info.VERIFIED` (Test `test_lan_needs_the_key_for_every_admin_way`) und in die Listen des Sync-Servers.
- Eingriffe brauchen `confirm: true`, stehen mit Namen im Protokoll. Das Protokoll in der App zeigt weder Adressen noch Schlüssel. Radioadressen kommen nur aus der Sendersuche, nie vom Handy.

## Anwesenheit und Regeln (`app/modules/presence`, `skills/002_presence_rules.py`, `watches/presence_rule.py`)

- **Zustimmung:** Jede Person schaltet nur sich selbst frei: App → Einstellungen → Für dich, oder per Sprache in der App. Am Display geht nur das Ausschalten. Ausschalten löscht Stand und Verlauf (sonst 14 Tage).
- **Erkennung:** Meldet sich die App mit ihrem Schlüssel, merkt sich Erika Adresse und Gerätekennung und sieht dann jede Minute selbst nach (`/proc/net/arp`, ohne Ping). Kein GPS, die App muss nicht laufen. Tunnel, VPN und Router zählen nicht. Tablets zählen nur auf Wunsch (Admin → Companion-App).
- **Weg** gilt nach zehn Minuten. Ist der Router nicht zu sehen, ändert sich nichts.
- **Regeln:** Licht, Radio aus, Saugroboter, Erinnerungen. Eine Regel meldet sich nur, wenn etwas nicht geklappt hat. Roboter höchstens einmal am Tag, 8 bis 20 Uhr (nachts im Flugmodus sieht ein Handy aus, als wäre es weg). „Niemand“ meint alle mit Zustimmung; sieht Home Assistant sonst jemanden zu Hause, passiert nichts.
- **Beim Anlegen fährt nie etwas los:** Der Roboter-Code läuft gegen `_DryRun`.

## Prognose (`app/modules/plus/forecast.py`, `app/modules/fuel/history.py`)

- **Sonne:** Einstrahlung je Stunde von Open-Meteo (Ort auf etwa 1 km gerundet) mal einem Faktor je Tagesstunde, gelernt aus den letzten 30 Tagen der eigenen Anlage. Davon ab geht der übliche Hausverbrauch dieser Stunde. Rücktest an 70 Tagen mit den echten Vorhersagen vom Vortag: im Mittel 5,7 kWh am Tag daneben, „wie gestern“ 10,3; ob ein Tag gut oder schwach wird, stimmte an 59 von 70 Tagen.
- **Empfehlung:** bestes zusammenhängendes Zeitfenster in vier Tagen, bei fast gleichen das frühere. Annahmen: Waschmaschine 1 kWh, Trockner 1,8, Geschirrspüler 1, Auto bis 80 % mit 3,7 kW. Reicht die Sonne nicht, wird das gesagt. Es gibt keinen Push, nur auf Wunsch einen Satz in der Morgensendung.
- **Eingerichtete Geräte:** Die Ansicht zeigt die Geräte aus „Geräte fertig“ und von Messsteckdosen, deren Zeitpunkt man wählen kann (Waschmaschine, Trockner, Spülmaschine, Backofen, 3D-Drucker). Nach drei gemessenen Läufen rechnet sie mit deren Verbrauch. Ist keins eingerichtet, stehen dort die drei üblichen mit den Annahmen oben.
- **Ehrlichkeit:** Erika merkt sich abends die Prognose für morgen und zeigt nach fünf Tagen, wie weit sie im Schnitt danebenlag.
- **Tanken:** Home Assistant behält Preisänderungen nur etwa zehn Tage. Erika sammelt sie selbst (`fuel_price_history`, 180 Tage, in jedem Haushalt). Der Tipp daraus ist Plus: ab 5 Tagen „vorläufig“, ab 21 ohne Zusatz. Vorhergesagt wird nur der Verlauf im Tag. Zu sehen ist er hinter dem Kraftstoffpreis (`fuel/details.py`, App „Spritpreise“), nicht in der Stromprognose.

## Stromcheck (`app/modules/plus/power_check.py`)

- **Wege:** Display → Strom → „Stromcheck“, Kachel `plus_power`, Sprache („Reicht mein Abschlag?“, „Wie hoch ist unsere Grundlast?“, „Was wird der Strom diesen Monat kosten?“, „Mach einen Stromcheck“ öffnet auch die Ansicht). `/plus/power` und `report()` geben ohne Lizenz keine Zahl heraus.
- **Hochrechnung:** Gemessene Tage zählen echt. Der Rest folgt dem Jahresverlauf: Ein Haus mit großer Solaranlage kauft fast nur im Winter, eins ohne das ganze Jahr. Gemischt wird nach dem Anteil, den die Anlage deckt. Ein voll gemessener gleicher Monat aus dem Vorjahr geht vor. Rücktest an einem Haus mit großer Anlage: 1 Monat voraus 2 %, zwei Monate 11 %, vier Monate 23 % daneben. Danach richtet sich die gezeigte Spanne. Liegt der Unterschied zum Abschlag darin, heißt es „ungefähr“.
- **Dauerverbrauch:** Mittelwert der ruhigsten Stunde (0 bis 5 Uhr) der letzten 14 Nächte. Mit Solaranlage sind die Kosten eine Obergrenze.
- **Auffällige Tage:** ab dem 1,4-fachen des Üblichen und mindestens 5 kWh mehr. Hat das Auto geladen, steht es dabei. Kein Push, nur in der Ansicht und auf Nachfrage.
- **Einstellungen:** Admin → Energie: Abschlag und Beginn des Abrechnungsjahrs. Für echte Werte dort auch den Zählerstand (kWh) eintragen, siehe `services/power_history.py`.
- **Nur der Stromanbieter:** Die Rechnung zeigt, was an den Anbieter nachzuzahlen ist. Einspeisevergütung (zahlt der Netzbetreiber) und getrennt bezahlte Gebühren wie eine PV-Miete zählen nicht mit.

## Strom je Gerät (`app/modules/plugs`, `skills/010_device_power.py`)

- **Finden:** Ein Gerät in Home Assistant mit Schalter und Leistungssensor (W, kW) gilt als messende Steckdose. Zähler, Wechselrichter, Speicher, Wallbox und Balkonkraftwerk fallen über Einrichtung und Namen heraus. Einmalige Meldung, wenn eine neue auftaucht.
- **Benennen:** „An der neuen Steckdose hängt der Gefrierschrank“ oder Admin → Strom je Gerät. Aus dem Namen ergibt sich die Art. Ein neuer Name lässt das Lernen von vorn beginnen. Waschmaschine und Co. kommen dabei gleich in „Geräte fertig“.
- **Werte:** Stundenmittel, kleinster und größter Wert aus der Langzeitstatistik von Home Assistant, Erika speichert sie nicht selbst.
- **Meldungen:** nur für Kühlgeräte und Dauerläufer, denn bei Waschmaschine oder Fernseher hängt der Verbrauch von der Nutzung ab. Mehrverbrauch ab 30 Prozent und 0,15 kWh, an drei vollen Tagen hintereinander, nach zehn Tagen Messung. Kühlgeräte zusätzlich: läuft mindestens sechs Stunden ohne Pause oder springt mindestens fünf Stunden nicht an, jeweils verglichen mit dem eigenen Verhalten. Jede Auffälligkeit einmal, nachts nie. Fehlen Werte, wird nichts behauptet.
- **Vergessener Backofen:** Backofen, Bügeleisen, Heizlüfter und Ähnliches: Nachfrage nach drei Stunden (Bügeleisen und Co. eine), im Admin je Gerät einstellbar. Höchstens zweimal je Lauf, auch nachts aufs Handy, dann ohne Ansage, danach „ist aus“. Heizpausen bis 20 Minuten gelten als Betrieb. Dazu „Ist der Backofen aus?“.
- **Kostenlos:** was ein Gerät gerade zieht, die Warnung, wenn die Steckdose eines Kühlgeräts aus ist oder 30 Minuten nicht antwortet (auch bei Routern, Aquarien und Ähnlichem; andere Stecker zieht man auch einfach heraus), und die zum vergessenen Backofen. Alles andere hängt an `energy_costs`.
- **Ohne messende Steckdose** ändert sich nichts.

## Tagesrückblick und Pakete (`app/modules/cameras/story.py`)

- Sobald die Bilder zu einem Eintrag da sind, beschreibt das Modell auf dem eigenen PC sie in einem Satz (`camera_events.note`). War der PC aus, holt Erika bis zu 36 Stunden nach, dann ohne Meldung aufs Handy.
- Paket: Frage je Bild. Es zählt, wenn eines am Boden steht, das vorher nicht da war, oder jemand auf zwei Bildern eines trägt (mit Klingeln reicht eines). Was außerhalb des Bildes liegt, sieht Erika nicht.
- Genauer seit dem 28.12.2026: Zahl der Personen, Firma auf dem Paket (wenn lesbar), Auto angekommen oder weggefahren mit Farbe (nachts nur hell oder dunkel). Pakete und Autos stehen so auch im Push.
- Ohne eigenen PC: Admin → Kameras → „Bilder ansehen lassen“, je Kamera. Dann sieht das geteilte Modell die Bilder an (`POST /llm/bild` am Sync-Server, ohne Tageslimit, Gespräche gehen vor, nichts wird gespeichert). Mit eigenem PC bleiben sie immer im Haus.
- Rückblick: „Was war heute vor der Tür los?“, App → Kameras → Heute, auf Wunsch um 20 Uhr aufs Handy (je Person, von Haus aus aus). Ohne Modell mit Anzahl und Uhrzeiten.

## Warum-Fragen (`app/modules/plus/why.py`, `app/services/switch_log.py`)

- Erika merkt sich 14 Tage lang jeden eigenen Schaltbefehl mit Anlass (Gewohnheit, Auftrag, Urlaubsmodus, Display, App, Gespräch und Person), nie den Wortlaut. Den Rest liefert das Protokoll von Home Assistant.
- Kam kein Befehl von Erika oder Home Assistant, sagt sie genau das. Schalter, Fernbedienung und App des Herstellers lassen sich nicht unterscheiden. Geht ein Licht jedes Mal nach derselben Zeit aus, nennt sie einen Bewegungsmelder oder Timer als Vermutung.

## Auto-Akte (`app/modules/vehicles/carfile.py`)

- TÜV, Inspektion (Monate oder Kilometer), Reifen, Versicherung, Kennzeichen, „Gehört“ und „Kümmert sich“ für jedes Auto, auch für alte ohne Home Assistant. Ein Auto ohne Verbindung anzulegen ist frei, die Akte mit Erinnerungen ist Plus.
- Gespeichert in `system_state` (`vehicle_file`), nicht in der Konfiguration, weil Sprache, App und Display sie auch ändern. Fällig wird nur, was eingetragen ist.
- TÜV und Inspektion ab dem Monat davor, Inspektion auch 1.000 km vorher, Versicherung vier Wochen vorher. Winterreifen ab Oktober bei Kälte in der Vorhersage, spätestens ab 1. November; Sommerreifen ab April, spätestens ab 20. April.
- Der Hinweis bleibt am Display und in der App stehen, bis jemand antwortet. „Später“ heißt eine Woche. Die Meldung geht einmal raus, an alle oder nur an die Person, die sich kümmert. „Erledigt“ rechnet den nächsten Termin selbst aus.
- `VehicleService.list_vehicles` liefert nur verbundene Autos (Werte), `GET /vehicles` und der App-Stand hängen die alten an (`"plain": true`).
- Modell, Baujahr, Erstzulassung und FIN sind freiwillig. Die Marke liest Erika ohne Internet aus der FIN, das Modell nur beim VW-Konzern, Opel Astra J, Zafira Tourer und Dacia Spring. Der Rest wird nicht geraten. Sprachmodelle bekommen weder FIN noch Kennzeichen. Ein neues Auto bekommt seinen ersten TÜV aus der Erstzulassung (36 Monate).
- Fahrzeugschein-Foto (`vehicles/registration.py`, App → Fahrzeuge, Admin → Auto-Akte): liest nur das Modell auf dem eigenen PC, nie Groq oder das geteilte. Das Foto wird nicht gespeichert, Name und Anschrift werden nicht übernommen. Gespeichert wird erst nach dem Prüfen (`car_papers`). Ein neues Auto legen in der App nur Personen aus `sync.settings_persons` an.
- Spritkosten fehlen bewusst: Das trägt auf Dauer niemand ein.

## Dokumentenmappe (`app/modules/plus/documents.py`, `compare.py`, `003_documents.py`, App ab 1.26.0)

- Hinein: im Gespräch „In die Mappe“ antippen oder sagen, App → Dokumente → Hinzufügen, oder aus einer anderen App teilen.
- Ein Dokument sieht nur, wer es hineingelegt hat. „Für alle“ gibt es frei. Ohne bekannte Person (Display) zählen nur freigegebene.
- Der Text liegt gepackt in der Datenbank und ist im Backup. Original und Scanseiten liegen in `/data/documents`, nicht im Backup; die App sagt das. Bei weniger als 1,5 GB freiem Platz nimmt Erika nichts mehr an.
- Scans werden im Hintergrund abgeschrieben, Vertragsdaten gesucht. Zahlen zählen nur, wenn sie im Text stehen. Den letzten Kündigungstag rechnet fester Code aus; erinnert wird 28 und 7 Tage vorher, bei privaten Dokumenten nur am Handy der Person.
- Vergleichen: zwei aus der Mappe, eine neue Datei gegen die Mappe oder zwei Dateien hintereinander. Dauert es länger, kommt das Ergebnis ins Gespräch.
- Von unterwegs laufen Original und Abruf durch den Arbeitsspeicher des Sync-Servers (`/erika/photo?original=`, Befehl `document_file`), einmal abgeholt sind sie weg.
- Lesbar: PDF, Word, Excel, PowerPoint, LibreOffice, Text, HTML, Bilder. Den Text holt das Handy selbst heraus. Alte Formate (doc, xls, rtf) lehnt die App mit einem Hinweis ab. Mehrere Fotos werden ein Dokument.

## Alles durchsuchen (`app/services/find_all.py`, `003_find_all.py`, App ab 1.27.0)

- App: Lupe oben neben der Glocke. Ein Tippen öffnet den Bereich, Dokumente und Rezepte direkt; „Zurück“ führt wieder zur Trefferliste. Sprache: „Was hast du alles zur Waschmaschine?“, auch am Display. Im Admin bewusst nicht, dort stünden sonst private Unterlagen.
- Zehn Bereiche: Dokumente, Belege, Notizen, Termine (ein Jahr zurück und voraus), Erinnerungen, Auto-Akte, Gefrierschrank, Einkaufsliste, Aufgaben, Rezepte. Ein neuer Bereich ist eine Zeile in `SOURCES`.
- Fester Code, kein Sprachmodell. Alle Wörter müssen vorkommen. „Beleg Waschmaschine“ sucht nur in den Belegen. Umlaute, ae/oe/ue, ss/ß und einige Synonyme (Auto/Kfz, Handy/Mobilfunk) gelten als gleich. Wörter unter fünf Buchstaben zählen nur am Wortanfang oder als Wortende.
- Private Dokumente, Notizen und Erinnerungen sieht nur die eigene Person. Im Heimnetz zählt allein der Geräteschlüssel (`VERIFIED`). Ohne erkannte Person gibt es nur, was niemandem allein gehört.
- Antwortet ein Bereich nicht, kommen die anderen trotzdem, und der fehlende wird genannt.

## Belege und Garantien (`app/modules/plus/receipts.py`)

- Weg: App → Belege → Fotografieren, oder ein Foto im Gespräch. Das Bild liegt klein gerechnet in der Datenbank, damit es im Backup ist, zusammen höchstens 25 MB.
- Mehrere Dinge auf einem Bon bekommen je einen Eintrag mit eigener Frist, das Foto liegt nur einmal da (`pic`). Lebensmittel, Verbrauchsmaterial, alles unter 5 € und Kleidung unter 30 € bleiben draußen. Ist nichts mit Garantie dabei, bietet Erika nur an, den Bon als „Einkauf bei …“ aufzuheben.
- Ohne Angabe auf dem Beleg gelten bei langlebigen Dingen 24 Monate gesetzliche Gewährleistung (`plus.warranty_months`, im Admin und in der App änderbar), je Beleg im Formular oder per Sprache „Der Toaster hat 5 Jahre Garantie“. Das Ende rechnet fester Code. Erinnerung vier Wochen vorher, einmal.
- Ohne eigenes Modell füllt man das Formular selbst aus. Läuft Plus aus, bleiben vorhandene Belege lesbar und löschbar.

## Rezepte und Essensplan (`app/modules/kitchen`)

- **Wo die Daten liegen:** Der Sync-Server führt. Gemeinsame Rezepte gehen an alle Erikas, eigene Rezepte, Plan, Vorlieben und Kochstand nur an den eigenen Haushalt. Erika und jedes Handy halten eine vollständige Kopie.
- **Ausfälle:** Ohne Erika gleicht die App mit dem Server ab, ohne Internet im Heimnetz direkt mit Erika (`/app/kitchen`), ganz ohne Netz arbeitet sie mit ihrer Kopie. Änderungen warten und gehen später hinaus. Ohne Plus oder ohne Sync läuft Erika mit den mitgelieferten Rezepten für sich allein.
- **Regeln:** Dokumente mit `kind`, `id`, `data`, `at` (ms), `base`. Der neuere Stand gewinnt. Haben zwei dasselbe Rezept unabhängig geändert, bleibt die ältere Fassung als „(andere Fassung)“. Kommt der Server aus einer Sicherung zurück, bieten Erika und Handys ihren Stand neu an.
- **Gleich rechnen:** `core.py` und `Kitchen.kt` in der App müssen dasselbe liefern. Gemeinsame Beispiele: `tests/kitchen_cases.json`, neu erzeugen mit `python -X utf8 backend/tests/kitchen_cases.py` und in die App kopieren.
- **Bilder** (`pictures.py`): Dateien in zwei Größen, `full` (bis 1.200 Pixel) und `thumb` (320 Pixel). Die Kennung ist der Anfang der SHA-256 des großen Bildes, ein Bild ändert sich also nie. Bilder des Haushalts stehen in `mark.photo`, mitgelieferte in `recipe.photo`. Das Handy verkleinert und lässt Ort und Aufnahmedaten weg. Ein fehlendes Bild hält das Rezept nie auf.
- **`mark`** hält fest, was der Haushalt zu einem Rezept weiß: Bewertung, zuletzt gekocht, Notiz, Bild. Das gemeinsame Rezept bleibt dabei unverändert.
- **`wish`**: ein Dokument je Person, gilt 14 Tage oder bis es das Gericht gab. Der Plan zieht Gewünschtes vor.
- **Vorgaben im Plan:** Gewohnheiten je Wochentag in `prefs.week`, Ausnahmen in `plan.rule`. Zeit, Personen, auswärts oder Reste.
- **Einkaufen** verrechnet nur dieselbe Zutat in derselben Einheit. Steht etwas ohne Menge auf der Liste, entscheidet der Mensch.
- **Vorabend:** feste Regeln für Auftauen und Schritte über Nacht, abschaltbar, höchstens einmal am Tag. Kein Sprachmodell.
- **Einlesen** (nur App): maschinenlesbare Rezepte von Webseiten und kopierter Text, ohne Sprachmodell und ohne fremde Bilder. Gespeichert wird erst nach dem Prüfen im Formular.
- **Sperre:** Feature `meal_plan` für Plan, Ideen und Foto. Schalter: Admin → Küche, Abgleich in Admin → Companion-App.
- Unverträglichkeiten prüft fester Code an den Namen der Zutaten. Das ist eine Hilfe, keine Zusage bei Allergien, und so steht es auch in der App.

## Gefrierschrank (`app/modules/kitchen/freezer.py`, `freezer_talk.py`)

- **Bleibt im Haus:** Tabelle `freezer_items`, kein Abgleich mit dem Sync-Server, kein Sprachmodell. Kein Schalter, gehört zum Küchenmodul.
- **Haltbarkeit** sind Richtwerte je Art von Lebensmittel, im Formular änderbar. „Bald“ heißt: noch höchstens 14 Tage.
- **Orte:** Gefriergeräte an Messsteckdosen und schon benutzte Namen. Fällt so ein Gerät aus, nennt die Warnung, was darin liegt.
- **Plus** (`meal_plan`): eine Erinnerung je Eintrag, tagsüber, und das Rezept dazu. Die Einkaufsliste weist auf Eingefrorenes hin.

## Störungsübersicht (`app/modules/faults`)

- **Für alle frei.** Sammelt nur, was Erika schon weiß, und verschickt nichts. Läuft alles, ist nichts davon zu sehen.
- **Quellen** (`SOURCES`): Home Assistant, ausgefallene Roboter und Kameras, Roboterfehler, Messsteckdosen, Dienste, Kameras mit altem Bild, Batterien bis 10 Prozent, Speicherplatz, zurückgerolltes Update, alte Sicherung. Fällt eine beim Nachsehen aus, fehlen nur ihre Zeilen.
- **Keine Störung:** Aussetzer unter 10 Minuten (Dienste 30), nie gesehene Geräte, Mäher im Winter, Akkus von Handy, Auto und Roboter.
- **Internet:** Antworten drei verschiedene Ziele nicht, steht dort eine Zeile statt vieler.
- **Ausblenden** gilt, bis der Eintrag von selbst verschwindet.

## Nächtliche Cloud-Sicherung (30.12.2026)

- `backup_service.auto_backup`, gegen 4 Uhr, nach einer verpassten Nacht auch tagsüber. Schalter im Admin unter „Updates und Backup“.
- Ohne Entscheidung im Admin: an, wenn der Haushalt die Cloud-Sicherung schon benutzt, sonst aus. Ein frisch aufgestelltes Gerät überschreibt die Sicherung des alten nie von allein.
- Nicht enthalten: Kamerabilder (14 Tage), Home Assistant, Zertifikat. Rezeptbilder kommen vom Sync-Server zurück.
- Nach dem Zurückspielen beendet sich der Prozess selbst (`restart_self`), damit die Datenbank auf den neuen Stand gebracht wird.

## Fortschritt auf dem Sperrbildschirm (02.01.2027, App ab 1.23.0)

- **Für alle frei:** Es sind nur Werte von jetzt. `modules/house_events/progress.py`, Schalter `house_events.progress`.
- Stille Daten-Nachricht (`kind=progress`) bei Beginn, Ende, anderem Text, mindestens zwei Minuten verschobenem Ende oder fünf Prozentpunkten mehr. Die Restzeit zählt das Handy.
- Ohne `title`, damit ältere Apps die Nachricht übergehen.
- Roboter ohne gelernte Restzeit stehen ohne Balken da. Mähroboter sind nicht dabei.
