# Changelog — Erika Robot Core

Alle nennenswerten Änderungen am Projekt werden hier dokumentiert.  
Format: neueste Einträge oben.

---

## [Unreleased]

### Sicherheit
- **Admin-API nur noch mit PIN:** Konfiguration, Backup/Restore, Updates, Neustart, WLAN, Lizenz und Einstellungen brauchen jetzt eine PIN-Sitzung (12 h, Kopfzeile `X-Admin-Token`). Aufrufe vom Gerät selbst und Geräte ohne PIN bleiben frei. HA-Token, Passwörter und API-Schlüssel werden in Antworten maskiert; der maskierte Wert überschreibt beim Speichern nichts.
- PIN ändern oder löschen unterliegt jetzt derselben Sperre gegen Durchprobieren.

### Geändert
- **Gespräche: ein kurzer Prompt für alle Modelle** (rund 1.000 statt 5.500 Tokens), dazu nur die passenden Werkzeuge und Hausdaten. Schnellerer Start, deutlich seltener am Groq-Limit. Zurück zum langen Prompt: `system_state` `chat_prompt` = `lang`.
- **Antworten werden satzweise geprüft:** Behauptete Aktionen („Milch steht auf der Liste“) werden nachgeholt, wenn die Person sie wollte, sonst weggelassen. Höchstens rund 300 Zeichen, ganze Sätze.
- **Klare Aufträge ohne Sprachmodell:** „Wir brauchen noch …“, „schreib dir auf, dass …“, „ja bitte“ auf ein Licht-Angebot, „sag Bescheid, wenn der Dacia voll ist“, Stromverbrauch gestern/letzte Woche, Witze.
- **Eigener PC als Sprachmodell** (LM Studio, Standard aus), siehe `docs/EIGENER_PC_LLM.md`.
- Kalender: „am Wochenende“ und „nächste Woche“ nennen nur diesen Zeitraum, auch als Rückfrage („und nächste Woche?“).
- **Cloud-Backup mit festem Schlüssel** aus dem Lizenzschlüssel. Ältere Backups werden weiter mit den bisherigen Schlüsseln versucht. Ein Restore überschreibt die Lizenz eines anderen Geräts nicht mehr.
- **Sync über Änderungsmarker:** Notizen, Erinnerungen und Haushaltsaufgaben werden über ein Dirty-Flag statt über Zeitstempel synchronisiert; Änderungen während des Sendens gehen nicht mehr verloren.
- Bei Serverausfall warten Relay und Einkaufsliste schrittweise länger (bis 60 s).
- **Zeitangaben in Sprachbefehlen:** „halb acht“, „viertel nach sieben“, „am Freitag abends um 8“, „nächsten Montag“, „in 3 Tagen“, „Weck mich morgen um 7“ werden jetzt lokal verstanden.
- Die Klingel erscheint in jeder Display-Ansicht, nicht nur auf der Startseite.
- Warnungen stehen zusätzlich in `docker logs`.

- **Nachricht an jemanden im Haus:** „Sag Martina, dass das Essen fertig ist“ erscheint am Display und als Mitteilung auf dem Handy.
- **Mehr ohne Sprachmodell:** Einkaufsliste vorlesen und streichen, Schlagzeilen, „Lohnt es sich, jetzt die Waschmaschine anzumachen?“, Raumtemperatur, Türen und Fenster (sofern Home Assistant Sensoren hat), „Wer ist …?“ und „Was mag …?“ für Leute im Haus, Prozentrechnung, „Musik an“, Radio lauter/leiser.
- **Namen aus dem Haushalt gehen nicht mehr an Suchmaschinen.**
- **Zurücknehmen und ändern:** „Nein, doch nicht“ und „mach 7 draus“ direkt nach Einkaufsliste, Timer, Wecker, Erinnerung oder Lichtauftrag. „Verschieb den Wecker auf sieben“.
- **Zwei Befehle in einem Satz:** „Mach das Radio an und das Licht im Flur aus“.
- „Wie viele Tage noch bis …?“, Sonnenauf- und -untergang, „Ich muss morgen früh raus“ (bietet Wecken an), längere Gutenachtgeschichten.
- **Behoben:** Fragen nach dem Licht schalten nicht mehr, „überall aus außer im Flur“ lässt den Flur an, „alle Saugroboter nach Hause“ meint nicht den Mähroboter, Erzähltes über Auto oder Kälte löst keinen Akkustand und kein Wetter aus.
- **Sprachmodell als Dienst des Sync-Servers** (Standard aus): Eine Erika mit Modell auf dem eigenen PC kann es bereitstellen, andere nutzen es über den Sync-Server, wenn der Betreiber das Gerät freigibt. Kein direkter Zugriff auf den PC, keine gespeicherten Texte, Tageslimit je Gerät. Siehe `docs/EIGENER_PC_LLM.md`.
- **Notfälle mit festem Text:** Brustschmerzen, Atemnot, Gasgeruch, Feuer und Krisen beantwortet Erika sofort mit den richtigen Nummern, nie das Sprachmodell.
- **Mehr ohne Sprachmodell:** Einheiten umrechnen, „Wer hat zuletzt …?“ bei Hausaufgaben, Hausakku, „Was hast du gesagt?“. Fahrzeiten werden aus der Entfernung geschätzt.
- **Licht:** „alle Lichter aus“ über das Sprachmodell schaltete höchstens zwölf Lampen, jetzt alle. Ohne Raum fragt Erika nach. „Licht aus und erzähl mir …“ macht beides.
- **Behoben:** „Ich brauche ein Rezept“ landet nicht mehr auf der Einkaufsliste, „Wetter an Silvester“ sucht keinen Ort namens Silvester, Erika behauptet keine Terminänderungen mehr.
- **Geteiltes Sprachmodell aus dem Support-Portal** freigeben, einschalten und für alle anhalten. Der Besitzer kann es an seinem Gerät jederzeit abschalten.
- **Folgesätze:** „etwas dunkler“, „wieder aus“, „und im Esszimmer auch“, „doch lieber um 8“ (verschiebt Wecker und Erinnerung statt einen zweiten anzulegen).
- **Neu:** „Wer ist zu Hause?“, „Sag allen, dass das Essen fertig ist“, „Wer saugt gerade?“, Reichweite bei 80 Prozent, Solarertrag und Verbrauch für Woche und Monat, Lichtfarben („Licht im Flur blau“).
- **Behoben:** „stopp“ schickt nie mehr den parkenden Mähroboter los, Erinnerungen ohne Uhrzeit bekommen keine erfundene, Dieselpreis nennt nicht den Akku des Autos.
- **Behoben:** Uhrzeit in anderen Städten, „Heizung wärmer“ meint nicht das Auto, Einkaufsliste wird nie mehr falsch als leer gemeldet, keine erfundenen Spieltermine, Monatsverbrauch, „Was steht am 27. an?“, bis zu 15 Sekunden Warten auf Fußballdaten.
- Verhalten der Sprachmodelle und Anleitung zum Modellwechsel: `docs/SPRACHMODELL_VERHALTEN.md`.
- **Groq-Ersatzkette:** Ist das Tageskontingent des Hauptmodells aufgebraucht, übernimmt zuerst gpt-oss-120b, dann gpt-oss-20b. Gesperrte Modelle werden erst nach der genannten Wartezeit wieder gefragt.
- **Hängende Verbindungen** (Wetter, Fußball, Sprachmodell) werden nach 1,5 s neu aufgebaut.
- „Etwas dunkler“ dimmt jetzt, statt ein ausgeschaltetes Licht einzuschalten. Erinnerungen anderer Personen stehen nicht mehr in der eigenen Zusammenfassung.
- **Pläne aus dem Kalender:** „Was machen wir an Weihnachten?“, „Wann sind wir zurück?“ und „Wer kommt mit?“ beantwortet Erika aus dem Kalender und aus erwähnten Reisen. Steht dort nichts, sagt sie das, statt Pläne zu erfinden.
- **Reisen merken:** Zeitraum und Mitreisende („ich fahre vom 22. bis 24.12. nach Oslo“, „es kommen alle mit“). Vergessen nach Ende; „ich fahre …“ erfährt nur die Person selbst.
- **Unbekannte Befehle:** Kennt Erika eine Formulierung nicht, schlägt das Sprachmodell den passenden Befehl vor und sie fragt „Meinst du: …?“. Ausgeführt wird erst nach einem Ja. Nicht Übersetzbares steht als „Nicht verstanden“ im Protokoll.
- **Websuche über mehrere Suchseiten** (`ddgs`: Google, Bing, Yahoo, Brave), weiter ohne Schlüssel und Kosten. DuckDuckGo war regelmäßig gesperrt.
- **Wetter ohne lange Pause:** Nach 2,5 Sekunden nimmt Erika den letzten Stand oder den zweiten Wetterdienst (Yr.no).
- „Was kannst du?“ nennt Beispiele mit den eigenen Räumen und Geräten, „was noch?“ weitere.

### Behoben
- „Schalte dann auch das Licht im Arbeitszimmer aus“ nach einem Lichtbefehl mit Uhrzeit schaltete sofort statt zur selben Zeit.
- „Carsten nach Hause“ schickte den Mähroboter heim, wenn einer vorhanden ist. „Nein, doch nicht“ direkt nach dem Losschicken holt den Saugroboter zurück.
- „Kannst du mir bei den Hausaufgaben helfen?“ trug eine erledigte Aufgabe ein.
- Räume, Geräte und Befehlswörter gelten nicht mehr als Interessen einer Person.
- **Saugroboter ohne Namen:** „die Küche muss gesaugt werden“, „das Bad müsste mal gewischt werden“ und „mach die Küche sauber“ schicken den Roboter los, der den Raum kennt. Bei „die Küche ist dreckig“ oder „ich muss noch saugen“ fragt Erika erst. „Schick Carsten“ fragt nach den Räumen, „nach Hause“, „Pause“ und „stopp“ steuern den genannten Roboter.
- „Ich putze gerade die Küche“, „Küche bitte nicht saugen“ und „die Fenster in der Küche müssen geputzt werden“ starten keinen Roboter mehr.
- „Die Treppe müsste mal gesaugt werden“ wurde als erledigte Hausaufgabe eingetragen.
- „Wer sind wir?“ suchte bei Wikipedia; Erika nennt jetzt die Personen im Haushalt.
- Erikas eigene Nachfragen („Wie ist es gelaufen: …?“) fehlten im Gesprächsverlauf, die Antwort darauf wurde nicht verstanden.
- „Erinnere mich morgen früh an …“ las den Kalender vor; „sag Bescheid, wenn das Auto voll ist“ nannte nur den Akkustand.
- Ansagen nennen nicht mehr das heutige Datum oder eine falsche Tageszeit.
- Der Tank-Hinweis nutzt die eingestellte Tankstelle statt der günstigsten aller Sensoren.
- Die Morgen-Zusammenfassung nennt laufende Mehrtagestermine („Urlaub, läuft noch bis …“).
- Der Ladeanteil im Fahrzeugmodul zählt nur Ladevorgänge, keine Fahrten.
- Display-Abfragen brechen nach einer Zeitspanne ab, statt zu hängen; Serverfehler zeigen den Ersatzinhalt.
- Datenbankzugriffe in Hintergrundschleifen blockieren den Server nicht mehr; der Roboter-Fehlerverlauf ruht, wenn Roboter abgeschaltet sind.
- Wikipedia-404 bei ganzen Suchsätzen erzeugen keine Warnung mehr.

### Behoben
- **Sprachbefehle verstehen besser:**
  - „Schreib Milch auf die Einkaufsliste“ speicherte „Schreib Milch“.
  - „Was hast du notiert?“ speicherte die Notiz „t“, und „Merk dir, ich mag Lasagne“ speicherte „, ich mag Lasagne“.
  - „Wie lange dauert ein Flug nach Mallorca?“ ergab „Es läuft kein Timer“.
  - „Lösche die Erinnerung an den Zahnarzt“ löschte alle Erinnerungen, „Lösche alle Erinnerungen“ las sie nur vor.
  - „Erinnere mich in 20 Minuten daran, den Ofen auszuschalten“ verlor den Text.
  - „morgen um 20 Uhr“ feuerte heute; „15.30 Uhr“ und „15 Uhr 30“ wurden falsch gelesen.
  - „achtzehn Minuten“ wurden 10. „eine halbe Stunde“ und „anderthalb Stunden“ werden jetzt verstanden.
  - Ein Timer für zehn Minuten hieß „Zehn“.
  - „Timer stoppen“ löschte alle Timer; „Stopp den Nudel-Timer“ stoppt jetzt nur diesen.
  - „Ich trage heute ein rotes Kleid“ legte einen Termin an.
  - Das Löschen von „Milch“ von der Einkaufsliste nahm auch „Hafermilch“ mit.
  - Die Notizsuche findet Umlaute.
  - Unklare Zeitangaben gibt Erika ans Sprachmodell, statt zu raten.
- **Gesprochene Texte:**
  - „Termin.“ wurde zu „Terminimal“ und „Mallorca.“ zu „Mallorcirca“.
  - „Platz 1. Dortmund folgt“ wurde zu „Platz erste Dortmund“.
  - „1 Minuten“ und „0 Stunden“ sind korrigiert.
  - Antworten ohne Streaming klebten an Stückgrenzen zusammen („kann esleicht“).
  - Brach der Stream mittendrin ab, sprach Erika den Anfang doppelt.
- **Sync mit der App:**
  - In der App angelegte Notizen vervielfachten sich, lokal gelöschte Notizen blieben in der App.
  - Erledigte Hausaufgaben aus der App wurden doppelt hochgeladen, die Punkte verdoppelt.
  - Einträge der Einkaufsliste, die offline geändert wurden, galten als synchronisiert, obwohl sie den Server nie erreichten.
  - Erledigte Erinnerungen wurden jede Minute neu gemeldet. Beim ersten Sync kamen für alte Erinnerungen Push-Nachrichten.
  - Scheiterte ein einzelner Eintrag, wurde er nie wieder gesendet.
  - Die Einkaufsliste lud bei abweichender Uhr endlos hoch. Ein falsches Passwort löste alle 3 s einen Login aus.
  - Scheiterte die Rückmeldung an den Server, führte Erika einen Befehl aus der App (z. B. Reinigung starten) ein zweites Mal aus.
- **Dienste:**
  - Benachrichtigungen hielten die Datenbank während Home-Assistant-, Sprachmodell- und Push-Aufrufen gesperrt („database is locked“).
  - Die Wochen-Zusammenfassung des Gedächtnisses behielt nur den letzten Tag, und der Tagesrückblick verpasste die erste Stunde nach Mitternacht.
  - `pending_notifications` wuchs endlos.
  - Beim Start wartete die API auf das komplette Home-Assistant-Logbuch.
  - Die Feature-Vorschau im Admin schaltet Bezahlfunktionen nicht mehr frei; sie gilt nur noch für die Anzeige.
- **PV-Statistik: Einspeisung und Netzbezug waren vertauscht.** Der Netzsensor auf erika (`sensor.stromzahler_wirkleistung`) meldet positiv = Einspeisung, nachts also negativ. Die Statistik rechnete umgekehrt, und Ersparnis und Autarkie stimmten nicht. Auch der Admin-Hilfetext war falsch. Der laufende Monat in der Jahresansicht wird nicht mehr auf den ganzen Monat hochgerechnet (am 17.12. etwa 1,8-fach zu viel). Sensoren in kW werden umgerechnet.
- **Unwetterwarnung:** Endete eine Warnung, merkte sich Erika ihre Überschrift trotzdem. Beim nächsten Sturm mit derselben DWD-Überschrift kam dann keine Warnung.
- **Wochensieger der Hausaufgaben:** Gruppiert wird jetzt nach ISO-Kalenderwoche in Ortszeit. Vorher war die KW um eins verschoben, und der Jahreswechsel 2026/27 hätte eine Woche in zwei geteilt, mit zwei Siegern.
- **Morgen-Zusammenfassung** sagt wieder das Wetter an. Sie las das falsche Feld und nutzte fest Open-Meteo statt des eingestellten Anbieters.
- **Kalender-Kurzlage:**
  - Ein laufender mehrtägiger Termin (Urlaub) blendet „heute“ nicht mehr aus.
  - Der Zeitraum („nächste N Tage“) kommt aus der Einstellung.
  - Ohne Termine heißt es „keine Termine“.
- **Termin per Sprachmodell** mit Zeitzone (`…Z`) landete eine bis zwei Stunden falsch.
- **Haushaltsgeräte:** Fiel die Steckdose nach dem Waschgang aus, hing das Gerät in „endet“. Der nächste Lauf meldete dann z. B. „Laufzeit 26 Std“.
- **Kleinigkeiten:**
  - Deutsche Wochentage im Lade-Diagramm.
  - Die Wetter-Kurzlage meldet kein veraltetes Wetter als „heute“.
  - Die Müll-Erinnerung fragt an Abenden ohne Abholung nicht mehr jede Minute Home Assistant.
  - Der HA-Wächter räumt alte Einträge auf.
- **Display im Dauerbetrieb:**
  - Kalendertermine, News-Titel und HA-Namen werden escaped. Ein Termin mit HTML im Titel (z. B. aus einer fremden Einladung) konnte sonst Code im Display ausführen. Feed- und Artikel-HTML wird vor dem Anzeigen entschärft.
  - Wird ein Timer per Sprache oder an einem anderen Gerät quittiert, hört das Piepen jetzt auf. Timer von anderen Geräten erkennt das Display jetzt auch, und OK bzw. Abbrechen am Timer geht nicht mehr verloren.
  - Piepen und Ansagen nutzen einen gemeinsamen AudioContext, damit das Tablet nach Tagen nicht verstummt.
  - Der 30-s-Rücksprung nach „Wie ist das Wetter?“ überschreibt keine andere Ansicht mehr.
  - Intervalle für Fahrzeuge, Roboter und Kamera-Snapshots stapeln sich nicht mehr.
  - Die Liga-Tabelle lädt alle 15 Min neu, bei Live-Spielen alle 2 Min. Vorher blieb sie auf dem Stand des Seitenaufrufs.
  - Wake-Word und Gesichtserkennung folgen Änderungen im Admin ohne Neuladen. Ohne Kamera sammeln sich keine Video-Elemente mehr an.
  - Erinnerungen, die anderswo quittiert wurden, verschwinden; mehrere stehen jetzt übereinander statt deckungsgleich.
  - Ein hängender Status-Abruf blockiert die Aktualisierung höchstens 8 s.
  - Beim zweiten Klingeln wird der alte Kamerastream beendet. Ein verspätet geladener Artikel landet nicht mehr im falschen Fenster.
- **Admin-PIN-Eingabe** zeigt nach zu vielen Fehlversuchen, wie lange man warten muss.
- **Backup und Wiederherstellung:** Backups kopierten die laufende Datenbank als Datei. Was noch im WAL stand, fehlte dann. Beim Restore wurde die Datei unter offenen Verbindungen überschrieben, und eine alte `-wal` daneben konnte die DB beschädigen. Beides läuft jetzt über die SQLite-Backup-API, und ein Restore prüft die Datei vorher (`integrity_check`). Der angekündigte Neustart nach einem Restore kam nie, weil der Cron-Wächter nur auf `requested_at` reagiert. Ein Cloud-Backup, das sich nicht entschlüsseln lässt, meldet das jetzt verständlich statt mit einem leeren Fehler 500.
- **`restore.env` als Verzeichnis:** Fehlte die Datei, legte Docker ein Verzeichnis an, das root gehört. Ein Restore scheiterte dann an den Einstellungen; auf erika war das so. `update.sh` entfernt ein solches Verzeichnis jetzt auch ohne sudo und legt die Datei an. Nach einem Restore leert es die Datei, statt sie zu löschen. `install.sh` und `install-complete.sh` legen `restore.env` mit an, `install.sh` auch `tts-model.flag`.
- **Automatische Sicherungen vor Updates:** Sie wuchsen unbegrenzt (erika: 497 MB). Es bleiben jetzt die 10 neuesten `pre_update_*.zip`; manuelle Backups bleiben unberührt.
- **Lizenz-Verlängerung löscht die Gerätekopplung nicht mehr:** Die tägliche Abo-Verlängerung überschrieb `license.json` und verlor dabei `sync_device_token` und `sync_email`.
- **Person löschen:** Gesichtsmerkmale, Beziehungsstand und Personennotizen werden jetzt mitgelöscht.
- **Admin-PIN:** Nach 5 Fehlversuchen sperrt Erika die Eingabe 30 s, danach jeweils doppelt so lang (höchstens 15 Min). Vorher ließen sich die 10.000 möglichen PINs in Sekunden durchprobieren.
- **Setup-Wächter:** Ein Sonderzeichen wie `|` oder `&` im MQTT-Passwort ließ `sed` scheitern, und der Wächter beendete sich wegen `set -e`. WLAN, Hostname, TTS und Drucker liefen danach bis zum nächsten Neustart nicht mehr. `.env` wird jetzt per Python geschrieben. Der WLAN-Scan liefert auch bei Namen mit `:`, `"` oder `\` gültiges JSON.
- **Mosquitto-Daten** stehen in `.gitignore`. Vorher stashte das nächtliche Update auf Geräten mit HA-Profil die Mosquitto-Konfiguration weg.
- **Liga-Abrufe fluten nicht mehr das Protokoll:** football-data.org sperrt BL2, BL3 und einige Teamseiten im freien Tarif (403). Erika fragte trotzdem alle paar Minuten neu, verbrauchte damit das Limit von 10 Anfragen pro Minute, und BL1 bekam dann „429“. Am 15./16.12. waren das ~500 Warnungen, drei Viertel des Protokolls. Gesperrte Adressen fragt Erika jetzt 24 h nicht mehr, bei 429 pausiert sie wie vom Dienst verlangt. Hängt OpenLigaDB, wartet sie 60 s bis zum nächsten Versuch statt bei jedem Display-Aufruf bis zu vier Abrufe à 8 s zu starten.
- **„database is locked“:** Hielt ein Hintergrund-Loop die Datenbank länger als 5 s, scheiterten alle anderen (16.12., 06:34: fünf Loops in derselben Sekunde). Sie warten jetzt bis zu 30 s.
- **Kamera-Stream:** Hängt Home Assistant beim Kamerabild, endet der Stream jetzt sauber statt mit einem Traceback im Log.
- **Roboter-Start am Display:** Hängt die Dreame-Cloud, hat Home Assistant den Start abgelehnt (16.12., 19:39), und das Display meldete trotzdem „Reinigung gestartet“. Erika prüft jetzt, ob der Roboter trotzdem losgefahren ist, und versucht es sonst einmal neu. Klappt es dann immer noch nicht, sagt das Display das ehrlich. Ebenso der Sprachbefehl und die Companion-App.
- **Restzeit nach abgebrochenem Start:** Eine ganze Reinigung, die nach wenigen Sekunden abgebrochen wurde, und die Raumreinigung direkt danach zählte Erika als einen Auftrag. Für den Flur zeigte sie deshalb 173 statt ~32 Min. Ein Wechsel der Art beginnt jetzt einen neuen Auftrag, und Läufe unter 3 Min lernt Erika nicht mit.
- **Roboter-Restzeit bei Raumreinigung:** Die Fahrt von der Station durch den Flur zählte als „Flur offen“. Bei Krümels HWR-Reinigung am 16.12. zeigte Erika deshalb „fertig gegen 19:59“, fertig war er um 19:32. Neu berechnet: 19:30–19:33. Ungeplante Räume zählen jetzt nur noch, wenn dort wirklich geputzt wurde. Der geplante Auftrag wird über die ganze Reinigung gemerkt, auch über einen Neustart hinweg, und mit ins Protokoll geschrieben. Das kurze „completed“ zwischen Saugen und Wischen beendet den Auftrag nicht mehr.
- **Preise wie gesprochen:** „2,089 €“ sagt Erika jetzt als „2 Euro 8“, die Zehntel-Cent beim Sprit fallen weg. Ebenso „12 Euro 50“ und „99 Cent“. Auf dem Display bleibt der genaue Preis stehen.

### Neu
- **Eigene Stimme „Erika“** (Supertonic 3, Sprecher 1): Lokal auf dem Gerät erzeugt, natürlicher als die Piper-Stimmen und schneller als Edge TTS (auf erika ~0,8 s für einen kurzen Satz statt ~1,5 s online). Installierbar unter Admin → Stimme → Sherpa ONNX → „Erika“. Nach der Installation spricht Erika sofort damit, auch wenn vorher Edge TTS gespeichert war. `sherpa-onnx` jetzt 1.13.x: erst ab 1.13.2 kann Supertonic Deutsch, und 2.x spricht Piper-Stimmen nicht mehr ohne externen Phonemizer. Neue Einstellungen `ROBOT_TTS_SUPERTONIC_DIR`, `ROBOT_TTS_NUM_STEPS`, `ROBOT_TTS_LANG`.
- **Abfahrts-Erinnerung**: Steht in einem Termin ein Ort, meldet sich die Termin-Erinnerung rechtzeitig zum Losfahren statt fest 30 Minuten vorher: „Zahnarzt um 14:30 Uhr (Praxis Dr. Müller): ca. 25 Min Fahrt, also spätestens um 13:55 Uhr los.“ Bei Frost kommen 5 Minuten zum Scheibenkratzen dazu. Die Fahrzeit ist grob geschätzt (Luftlinie von `zone.home` × 1,3 mit 30/50/75 km/h je Entfernung, plus 10 Min Puffer); den Ort sucht OpenStreetMap, jeder Ortstext wird nur einmal nachgeschlagen. Termine ohne Ort oder zu Fuß erreichbar bleiben wie bisher.
- **Haus-Gedächtnis**: „Merk dir, der Reisepass liegt in der Schublade im Arbeitszimmer“ oder „Ich habe den Ersatzschlüssel in die Dose im Flur gelegt“; später „Wo ist der Reisepass?“. Gespeichert als Haushalts-Notiz „Ablageort: …“ (für alle auffindbar, ein neuer Ort ersetzt den alten). Weiß Erika nichts dazu, antwortet sie wie bisher („Wo ist der Dacia?“).
- **Müll-Erinnerung mit Nachfassen**: Am Vorabend der Abholung erinnert Erika jetzt über Glocke, Ansage und Push statt nur per Push, und um 20:30 noch einmal, wenn niemand „Müll ist draußen“ gesagt hat (`waste.push_notifications.second_time`, leer = aus). Früher kam nur genau in der Minute 18:00 etwas; lief Erika da nicht (Neustart), fiel die Erinnerung aus.
- **Erika schlägt nach statt alles mitzuschicken**: Jedes Gespräch bekommt nur noch eine Kurzlage mit Datum, Uhrzeit und dem, was gerade auffällt (Termin in den nächsten 3 Stunden, Müll heute/morgen, Aufgabe fällig, Akku unter 20 %, Roboter putzt, Wetter jetzt). Details holt sich das Sprachmodell über das neue Werkzeug „nachschlagen“: Wettervorhersage, Termine der Woche, Fahrzeuge mit Standort-Adresse und mehr. Eine Gesprächsanfrage ist damit rund 14 % kleiner (auf erika 12.137 → 10.435 Zeichen, etwa 500 Tokens weniger). Den gleichen Anteil hat das Straffen doppelter Regeln im Systemtext (Sprache, Recherche, Erinnerungen). Eine Detailfrage braucht dafür zwei Anfragen; die zweite geht ohne Werkzeuge raus. Module liefern die Kurzlage über `ModuleSpec.highlight`. Ist „nachschlagen“ abgeschaltet, geht wie bisher alles in jedes Gespräch. Die Admin-Vorschau zeigt beides.
- **Dauer vor dem Start und Reinigungs-Protokoll**: Unter der Raumauswahl im Display steht live, wie lange die gewählte Reinigung ungefähr dauert („⏱ Dauer ca. 33 Min · aus 5 gleichen Reinigungen“), passend zu Räumen, Modus und Zyklen. Mehr Zyklen werden aus der 1×-Dauer hochgerechnet, bis Erika echte Läufe kennt. Erika schreibt jede abgeschlossene Reinigung dauerhaft in die Tabelle `robot_runs` (Räume mit Minuten, Modus, Zyklen, Saugleistung, Quelle) und lernt aus dem ganzen Protokoll statt nur aus den ~10 Tagen Home-Assistant-Historie. Über Erika gestartete Reinigungen bringen die exakten Angaben mit (Räume, Modus, Zyklen); bei Starts aus der Handy-App nimmt sie, was Home Assistant meldet. `GET /ha/robots/{entity_id}/eta/preview?segments=4,7&mode=…&cycles=2`.
- **HA-Wächter**: Erika lädt hängende Integrationen in Home Assistant selbst neu. Sie greift nur bei sicheren Anzeichen ein: Home Assistant führt eine Integration seit 30 Minuten als fehlgeschlagen, bei einem Roboter meldet eine Integration seit 5 Minuten „reinigt“, während die andere seitdem schweigt (Krümel am 15.12.: Dreame-Integration ab 04:01 still), oder ein Saugroboter putzt, aber seine Reinigungszeit steht seit 15 Minuten still (normal ändert sie sich jede Minute, längste Pause in 25 Reinigungen: 3 Minuten). Je Integration höchstens ein Neuladen in 6 Stunden; jeder Eingriff kommt als stille Meldung, und hilft es nicht, sagt Erika einmal Bescheid. Abschaltbar mit Protokoll unter Admin → Erweiterungen → HA-Wächter.
- **Erika handelt im Gespräch selbst (Aktionen)**: Das Sprachmodell bekommt Werkzeuge und nutzt sie unabhängig von der Formulierung. Bisher erkannten nur feste Satzmuster Befehle. Verfügbar sind: Erinnerung anlegen, Timer stellen, Notiz speichern, Einkaufsliste ergänzen („Die Eier sind alle“), Termin eintragen, Licht schalten und Hausaufgabe abhaken. Die festen Skills bleiben der schnelle Weg davor. Klappt eine Aktion, bestätigt Erika selbst ohne zweite Anfrage. Bei einem Fehler fragt sie das Modell erneut, damit es nachfragen kann („Welches Licht?“). Jede Aktion steht im Protokoll und lässt sich unter Admin → Erweiterungen → Lagebild & Aktionen einzeln abschalten. Module bringen Werkzeuge über `ModuleSpec.tools` mit (`app/brain/tools.py`).
- **Erika denkt mit**: Der Systemtext bremst nicht mehr. Erika darf höchstens einen wirklich passenden Hinweis aus dem Lagebild von sich aus erwähnen (Termin bald, Regen, Müll, Auto-Akku), Hilfe anbieten („Soll ich dich um 15 Uhr erinnern?“, ein „Ja“ führt es aus) und Meinung sowie Humor zeigen. „Nichts erfinden“ gilt nur noch für Fakten, eigene Gedanken und Vorschläge sind ausdrücklich erwünscht. Die Begrüßung nutzt das Lagebild und nennt den wichtigsten Punkt („Deine Weihnachtsfeier beginnt in wenigen Minuten“). Sie wird in den Gesprächsverlauf geschrieben, damit ein „Ja“ darauf passt.
- **Restlaufzeit der Saugroboter**: Erika lernt alle 6 Stunden aus der Home-Assistant-Historie (30 Tage), wie lange jeder Saugroboter für einen Auftrag braucht — gleiche Räume im gleichen Reinigungsmodus (z.B. „nur Küche, erst saugen dann wischen“ oder der morgendliche Hausdurchgang); Zwischenstopps an der Station zählen dazu, Durchfahrten durch den Flur nicht. Während einer Reinigung zeigt das Display in der Roboter-Ansicht „⏱ noch ca. 25 Min · fertig gegen 14:40“, Erika beantwortet „Wie lange braucht Krümel noch?“ und das Lagebild nennt laufende Reinigungen. Unbekannte Raumkombinationen werden aus den einzelnen Räumen geschätzt und als „grob“ gekennzeichnet; dauert es länger als üblich, steht das dort statt einer falschen Zeit. Rückblickend nachgerechnet: wiederkehrende Aufträge im Median ~6 Min daneben (Carsten < 1 Min). `GET /ha/robots/{entity_id}/eta`.
- **Lagebild im Gespräch**: Das Sprachmodell bekam bisher nur Akkustand und Display-Status, nicht einmal Datum und Uhrzeit. Jetzt bekommt es in jedem Gespräch ein kurzes Lagebild: Wochentag, Datum, Uhrzeit, laufende Timer, anstehende Erinnerungen, Wetter (jetzt, heute, morgen, die nächsten Tage), Termine der nächsten 7 Tage (nur Uhrzeit und Titel), fällige Hausaufgaben, Fahrzeuge (Akku/Tank, Reichweite, Laden, zu Hause/unterwegs), PV (Erzeugung, Tagesertrag, Hausverbrauch, Netz, Hausakku) und Müllabfuhr. Fragen wie „Brauche ich morgen einen Schirm?“ oder „Was steht heute an?“ beantwortet Erika direkt, statt nur anzubieten nachzuschlagen. Module liefern ihre Zeile über das neue Feld `ModuleSpec.context`. Alle Zeilen haben zusammen 1,5 s, werden 60 s zwischengespeichert, und ein verspätetes Ergebnis wird beim nächsten Gespräch genutzt. Ein Fehler kostet nur die eine Zeile. Auf erika sind es rund 1.400 Zeichen.
- **Admin → Erweiterungen → Lagebild**: Das Lagebild lässt sich ganz oder je Quelle abschalten, etwa die Termine, weil das Sprachmodell in der Cloud laufen kann. Eine Vorschau zeigt, was Erika gerade sieht (`/situation/sources`, `/situation/preview`).
- **Module bringen ihre Oberfläche selbst mit**: Ein Modul kann `web/display.js` und `web/admin.js` in seinen Ordner legen; Display und Admin laden sie automatisch (`GET /modules/web`, ausgeliefert werden nur diese beiden Dateinamen). Display-Widgets meldet ein Modul mit `ErikaDisplay.registerWidget(...)` an und über `ModuleSpec.widgets` im Layout-Editor; Admin-Seiten erscheinen über `ErikaAdmin.registerPage(...)` unter der neuen Gruppe „Erweiterungen“ (mit `getConfig`/`saveConfig`/`escapeHtml`). Damit braucht ein neues Modul keine Änderungen mehr an `display.html`, `local-admin.html` oder der Layout-Liste.
- **Anleitung mit „Hallo Welt“-Tutorial** (`docs/MODULE_ENTWICKLUNG.md`): Schritt für Schritt ein Modul, dessen Text im Admin eingegeben und als Widget auf dem Display gezeigt wird (Backend, Einstellungen, Admin-Seite, Display-Widget, Test). Der Beispielcode ist so getestet (Backend auf einer Kopie, Admin und Display im Browser).
- **Push bei längeren Ausfällen** (Modul `outage_alerts`): Ist ein Dienst (Wetter, Sprachmodell, Kraftstoff, Fahrzeug-Cloud, News …) länger als 30 Minuten nicht erreichbar, kommt ein Push aufs Handy, bei Wiederkehr eine Entwarnung. Einmal pro Ausfall, kurze Aussetzer bleiben still. Einstellbar unter Protokoll → Ausfälle. Die Geräteliste für Push wird zwischengespeichert, damit der Push auch klappt, wenn der Sync-Server (nur IPv4) gerade nicht erreichbar ist.
- **Wiederkehrende Hausaufgaben** (Plus): Pro Aufgabe „alle N Tage“; fällig N Tage nach der letzten Erledigung. Display und Admin zeigen „heute fällig“ / „seit X Tagen fällig“, Sprachabfrage „Welche Hausaufgaben sind fällig?“.
- **Hausaufgaben-Erinnerungen** (Modul `chore_reminders`, Plus): tägliche Ansage fälliger Aufgaben (Standard 17:30) und sonntags um 19:00 der Wochensieger — Ansage, Glocke und Push. Nach 22 Uhr wird nichts nachgeholt.
- **Displays laden sich nach einem Update selbst neu**: Meldet das Backend eine neue Version, lädt das Display neu, sobald es ruhig ist (kein Gespräch, keine Ansage, kein Zuhören), zeitversetzt um 5–30 s und nur, wenn die neue Seite erreichbar ist. Vorher lief der alte Display-Code bis zum nächsten manuellen Neuladen weiter.
- **Anleitung für die Modul-Entwicklung** (`docs/MODULE_ENTWICKLUNG.md`): Aufbau eines Moduls (`ModuleSpec`), Konfiguration, Endpunkte, Hintergrund-Loops, Display (Sammelabfrage, Offline-Stand), Admin, Ansagen/Skills, Plus-Funktionen, Tests und Checkliste. Das Display übernimmt Schalter neuer Module jetzt automatisch (`_enabledModules.<id>`).
- **Webhooks — Meldungen von außen** (neues Modul `webhooks`): Home Assistant, NAS oder Skripte schicken per `POST /hook` (Header `X-Erika-Token` oder `Authorization: Bearer`, Body JSON `{"message", "title"}` oder Klartext) eine Meldung an Erika — Glocke, Push und je Webhook wahlweise Ansage oder still. Eigener Schlüssel je Webhook (nur als Hash gespeichert, einmalig angezeigt), max. 20 Meldungen/Minute, Nachrichten auf 500 Zeichen gekürzt, Eingänge im Protokoll. Verwaltung im Admin unter Benachrichtigungen mit curl- und Home-Assistant-Beispiel.
- **Hausaufgaben per Sprache** (Plus): „Ich habe den Müll rausgebracht“, „Lena hat das Bad geputzt“ oder „Spülmaschine ausräumen erledigt“ trägt die Erledigung für die genannte bzw. erkannte Person ein (mit Punkten und Wochenstand). Eingetragen wird nur bei eindeutigem Aufgabennamen und „erledigt“-Aussage — Fragen, Verneinungen und „muss noch“ lösen nichts aus, doppelte Meldungen innerhalb von 10 Minuten werden erkannt. Abfragen: „Wer führt bei den Hausaufgaben?“, „Wie viele Punkte hat Max?“, „Welche Hausaufgaben gibt es?“
- **Geräte fertig melden** (neues Modul `appliances`): Erika sagt an, wenn Waschmaschine, Trockner, Spülmaschine & Co. fertig sind — per Leistungssensor einer smarten Steckdose (läuft ab Startschwelle, fertig nach x Minuten unter der Stoppschwelle; Programm-Pausen und kurze Blips unter der Mindestlaufzeit lösen nichts aus) oder per Status-Sensor des Geräts (Wechsel auf z.B. `Finished`). Ansage mit abwechslungsreichem Text inkl. Laufzeit über Glocke, Sprache und Push. Einrichtung im Admin unter Benachrichtigungen → „Geräte fertig melden“ mit Sensor-Vorschlägen aus Home Assistant und Probe-Ansage; Zustand übersteht Neustarts.
- **Display fragt gebündelt ab**: Display-Status, Klingel, Erinnerungen, Gerätestatus, Layout und Theme kommen über eine Sammelabfrage (`GET /display/bundle?parts=…`, Teile werden parallel geholt) statt sechs einzelner Anfragen; auch das PV-Feld (5→4 s) und die Untertitel im Leerlauf (1,5→2 s) laufen darüber, während eines Gesprächs bleiben die Untertitel beim schnellen 400-ms-Einzelabruf. Jeder Teil behält seinen Takt auf einem 2-Sekunden-Raster (Klingel 3→2 s, Erinnerungen/Status 5→4 s); im Leerlauf 5 statt rund 23 Anfragen je 10 Sekunden und Display. Schlägt die Sammelabfrage fehl, laufen die Teile einzeln wie bisher; die Einzel-Endpunkte bleiben bestehen.
- **Ausfall-Übersicht im Admin**: Im Tab Protokoll zeigt „Ausfälle der letzten 30 Tage“ alle Zeiten, in denen Wetter, Kraftstoff, News, Fahrzeug oder das Sprachmodell nicht erreichbar waren – mit Modul, Ziel, Beginn, Ende und Dauer, laufende Ausfälle rot markiert (`GET /audit-log/outages`). Ausfälle des Sprachmodells (Primär- und Fallback-Modell nicht erreichbar) werden jetzt ebenfalls erfasst.
- **Protokoll: Aufbewahrung & Bereinigung** (Modul `app/modules/log_maintenance/`): Einträge älter als 30 Tage bzw. über 100.000 Stück werden jede Nacht um 03:30 gelöscht (erster Lauf 10 Min nach dem Start), danach wird die Datenbank bei Bedarf per `VACUUM` verkleinert. Im Admin unter **Protokoll** lassen sich beide Grenzen einstellen; dazu „Jetzt bereinigen“ und „Alles löschen“ sowie eine Anzeige von Anzahl und Datenbankgröße. Endpunkte: `GET /audit-log/stats`, `PUT /audit-log/retention`, `POST /audit-log/cleanup`. Auf erika: 10,1 Mio. Einträge gelöscht, Datenbank 2,5 GB → 43 MB in 15 s.
- **Protokoll: gleiche Warnungen werden gedrosselt**: Bei Internet-Ausfällen schrieben die Sekundentakt-Loops jede Fehlermeldung einzeln (erika: bis zu 8 Mio. Einträge im Monat). Warnungen/Fehler, die sich nur in Zahlen oder Query-Parametern unterscheiden, werden jetzt höchstens alle 10 Minuten einmal geschrieben; der nächste Eintrag nennt die Zahl der unterdrückten Wiederholungen. Info-Einträge sind nicht betroffen.
- **Modul-System (`app/modules/`)**: Ein Funktionsmodul liegt jetzt in einem eigenen Ordner und beschreibt sich selbst (`MODULE = ModuleSpec(...)`): Router, Hintergrund-Loops, Standard-Konfiguration, Konfig-Bereinigung und Display-Schalter. Der Core findet Module beim Start automatisch (wie die Skills) — keine Einträge mehr in `main.py`, `content.py` oder `IntegrationConfigService` nötig. Ein Modul, das beim Laden scheitert, wird protokolliert und übersprungen, statt den Start zu verhindern.
- **Abfall-Modul als Pilot umgezogen** nach `app/modules/waste/` (Router `/ha/waste`, Push-Loop am Vorabend, Standard-Tonnen, Konfig-Bereinigung, Display-Schalter). Verhalten unverändert. Display-/Admin-Oberfläche und der Sync-Upload folgen in späteren Schritten.
- **Offline: letzter Stand statt „nicht verfügbar“**: Wetter (bis 24 h), Kraftstoffpreise (bis 6 h) und News (bis 48 h) liefern bei Internet-Ausfall den zuletzt erfolgreich geladenen Stand (`app/services/last_good.py`, in der DB — übersteht auch Neustarts). Das Display zeigt dann „⚠ Offline · Stand HH:MM Uhr“. Vorher verschwand das Wetter bei jedem Aussetzer, und News fielen nach einem Neustart ganz weg.

### Geändert
- **Alle Funktionsbereiche sind jetzt Module** (`app/modules/`): Hausaufgaben (inkl. Erinnerungen, vorher eigenes Modul `chore_reminders`), Lichter (mit den beiden Sync-Loops), Kameras und Klingel, Kalender, News, Kraftstoff, Fahrzeuge (mit Standort-Loop), Strom, PV-Statistik (Plus, `pv/stats.py`), Wetter, Nachrichten und Companion-App-Sync (mit beiden Sync-Loops). Standardwerte, Bereinigung, Endpunkte, Loops und Display-Schalter kommen aus den Modulen statt aus `main.py`, `content.py` und `IntegrationConfigService`. Endpunkte (293), Konfiguration und Display-Schalter sind unverändert (verglichen mit einer Kopie von erikas Datenbank); einzige Ausnahme: die Erinnerungs-Einstellungen der Hausaufgaben stehen jetzt im Abschnitt `chores`. Im Kern bleiben Gespräch, Sprache, Skills, Personen, Erinnerungen, Notizen, Lizenz, Backup, Updates und der Sync-Server-Client.

### Tests
- Neue Tests für Modul-System und Offline-Stand. Direkt ausgeführte Testdateien (`python tests/…`) nutzen jetzt immer eine Wegwerf-DB — im Container zeigt `ROBOT_CORE_DB_PATH` auf die echte Datenbank.
- `test_openai_compatible_request_body` ist unabhängig von der gerade aktiven DB (schlug je nach Testreihenfolge fehl).

### Behoben
- **Müllkalender im Kalender und im Gespräch**: Müll-/Abfuhrkalender werden überall ausgeblendet, im Kalender-Widget, im Monatskalender, in der Kalender-Antwort, im Lagebild, bei der Termin-Ansage, in der App-Synchronisierung und bei den Hinweisen. Erkannt werden sie am konfigurierten Abfallkalender und am Namen (Abfall, Müll, Waste, Tonne, Entsorgung). Auf erika waren es zwei, deshalb tauchten die Tonnen doppelt auf. Wer einen Müllkalender ausdrücklich unter „Kalender“ auswählt, sieht ihn weiterhin. Die Tonnen zeigt nur noch der Abfall-Bereich.
- **„Was steht heute an?“ war viel zu lang**: Erika las 7 Tage Termine einzeln mit vollem Datum vor. Jetzt antwortet sie nur zum gefragten Zeitraum, z. B. „Heute: 07:00–12:00 Selbstbehauptungskurs, 20:00–20:30 Radio Hamburg. Morgen: …“. Bei „morgen“ nennt sie nur morgen, bei „diese Woche“ höchstens 5 Tage. Doppelte Einträge fallen weg, die Kalenderauswahl aus der Verwaltung gilt auch hier.
- **„Wo ist der Dacia gerade?“**: Erika antwortete „unterwegs, genauer Standort steht mir nicht zur Verfügung“, obwohl die Koordinaten vorlagen. Beim Nachschlagen kommt jetzt die Adresse dazu, z. B. „Musterdorfer Straße 87, Neustadt (geortet 07:48 Uhr)“. Die Adresse kommt per Reverse-Geocoding über OpenStreetMap/Nominatim, das der Fahrtenverlauf schon nutzt, und wird je Koordinate gespeichert. Ein Fahrzeug in einer Home-Assistant-Zone wird mit deren Namen genannt. Erkennbare Fragen („wo ist der Dacia“, „Schirm“, „Müll“ …) bekommen die passenden Details gleich mit, ohne zweite Anfrage. Wird genau dieselbe Frage noch einmal gestellt, lässt Erika die alte Antwort aus dem Verlauf weg. Vorher wiederholte das Sprachmodell manchmal wörtlich „steht mir nicht zur Verfügung“, obwohl der Standort im Prompt stand.
- **Ersatz-Sprachmodell scheiterte bei jeder Anfrage**: `openai/gpt-oss-20b` lehnt `reasoning_effort=none` ab (HTTP 400). Für gpt-oss wird jetzt `low` gesendet.
- **Erika plapperte bei Sprachmodell-Ausfall nach**: Wenn Haupt- und Ersatzmodell nicht erreichbar waren (z. B. Groq-Limit 429), kam die Testantwort „Klar. <deine Frage>“. Jetzt sagt sie ehrlich, dass sie gerade nicht an ihr Sprachmodell kommt. Meldungstexte und Begrüßung nutzen wie bisher ihre festen Rückfalltexte.
- **Roboter-Meldungen**: Zwischenstopps (Saugroboter fährt mitten in der Reinigung zum Absaugen/Nachladen zur Station und putzt weiter) werden nicht mehr als „fertig“ gemeldet. Bei Rückkehr-Zuständen wartet Erika 5 Minuten und meldet nur, wenn er nicht weiterarbeitet (erikas Montag nachgespielt: 5 statt 11 Meldungen). Das Sprachmodell bekommt Gerätetyp (Saug-/Mähroboter, aus Home Assistant) und den eigenen Regeltext als Bedeutung — vorher wurde der Saugroboter zum Mäher („Mäharbeit erledigt“, „Klingen“). Für Gerätemeldungen nur noch neutrale Satzvorgaben (keine erfundenen Fragen/Tipps wie „Weg zur Ladestation freihalten“, kein „vor dem Wochenende“ am Montag); Zustände wie `completed` oder `room_cleaning` sind übersetzt.
- **Websuche bei IPv4-Störung**: DuckDuckGo ist nur per IPv4 erreichbar. Findet keine Suche etwas, fragt Erika jetzt zum Schluss Wikipedia (auch per IPv6). „Such im Internet, was der Tankrabatt ist“ sucht nach „Tankrabatt“ statt nach dem ganzen Nebensatz.
- **Leeres Turnier-Overlay verdeckte das Gesicht**: Waren die Turnierdaten nicht abrufbar, galt das Turnier als laufend und „Keine Spiele verfügbar“ lag über dem Gesicht. Ohne Spieldaten bleibt das Overlay jetzt aus.
- **Lieblingsverein: nur 1. Bundesliga auswählbar**: War die Quelle für 2./3. Liga (OpenLigaDB) nach einem Neustart kurz nicht erreichbar, fehlten diese Ligen in der Auswahl. Jetzt wird die zuletzt geladene Vereinsliste genommen. Ein gespeicherter Verein bleibt in der Auswahl stehen, auch wenn seine Liga gerade fehlt — vorher hätte „Speichern“ ihn gelöscht.
- **Gelöschte Hausaufgabe ließ sich nicht neu anlegen**: Umbenennen auf den Namen einer gelöschten Aufgabe scheiterte still. Jetzt wird die alte Aufgabe samt Statistik zurückgeholt; Speicherfehler zeigt der Admin an.
- **Doppelte Trennlinien im Home-Panel**: Kraftstoff- und Fahrzeug-Kachel zeichneten zusätzlich zur Kachel-Trennlinie eine eigene Linie oben — jetzt nur noch eine Linie, das Panel wird kürzer.
- **Nächtliches Update scheiterte komplett, wenn GitHub nicht erreichbar war**: Der Transfermarkt-Dienst wird bei jedem Update direkt aus einem fremden GitHub-Repo gebaut; klappte das nicht (z.B. IPv4-Ausfall – GitHub hat kein IPv6), brach das ganze Update samt robot-core ab. `update.sh` baut jetzt robot-core zuerst und allein; scheitert danach der Transfermarkt-Neubau, läuft er mit dem vorhandenen Image weiter und das Update gilt trotzdem als erfolgreich.
- **Leere Fahrzeugkarte bei Ausfall, kompaktere Stand-Anzeige**: Ist die Hersteller-Cloud des Fahrzeugs nicht erreichbar, meldet Home Assistant alle Werte als „nicht verfügbar“ – das Display zeigte dann nur noch den Fahrzeugnamen. Jetzt erscheinen die letzten Werte (bis 48 h) mit „Stand HH:MM Uhr“ rechts in der Kopfzeile, Lade-Knöpfe werden dabei ausgeblendet; ohne gespeicherte Werte steht „Fahrzeugdaten gerade nicht verfügbar“. Ausfälle landen wie bei Wetter/Sprit im Protokoll (Ziel „Fahrzeug-Cloud über Home Assistant“). Beim Wetter steht der Stand jetzt rechts neben den Min/Max-Temperaturen statt in einer eigenen Zeile, beim Kraftstoff entfällt er (die Zeile „Letzte Preisänderung“ genügt).
- **Offline-Anzeige ruhiger, Ausfälle im Protokoll**: Bei Internet-Ausfall zeigen Wetter und Kraftstoff einfach den letzten Stand, darunter dezent „Stand HH:MM Uhr“ (bei älteren Daten mit Datum) – kein orangefarbenes „⚠ Offline“ mehr über den Daten. Stattdessen protokolliert Erika jeden Ausfall (Quelle „offline“): beim Beginn Modul, nicht erreichbares Ziel und Fehler, beim Ende Beginn, Ende und Dauer (z.B. „Wieder online: Wetter – Ziel api.open-meteo.com; offline von 11.12. 06:12 bis 11.12. 09:40 Uhr (Dauer 3 Std 28 Min)“). Gilt für Wetter, Kraftstoff und News; offene Ausfälle überstehen einen Neustart, nie eingerichtete Quellen erzeugen keine Einträge.
- **Offline trotz Internet (IPv6)**: robot-core lief im Docker-Bridge-Netz, das nur IPv4 kann. Fällt beim Anbieter IPv4 aus (z.B. DS-Lite/CGNAT), war Erika offline – kein Sprachmodell, keine News –, obwohl das Gerät per IPv6 weiter online war (bei erika hunderte „Network is unreachable“ pro Stunde). robot-core läuft jetzt im Host-Netz (`network_mode: host`) und nutzt dieselbe Verbindung wie das Gerät, inklusive IPv6; am System wird nichts umgestellt. Port 8000 bleibt gleich (lauscht wie bisher auf IPv4). Der Transfermarkt-Dienst ist dafür nur noch lokal auf `127.0.0.1:18080` erreichbar (`TRANSFERMARKT_API_URL`). Dienste ohne IPv6 (z.B. Open-Meteo, Tankerkönig, football-data, GitHub) bleiben bei einem IPv4-Ausfall weiterhin nicht erreichbar.
- **Ansagen klangen immer gleich bzw. passten nicht**: Erikas eigene Formulierungen (Sprit, PV-Überschuss, Wetter morgen, Roboter, Fahrzeug, Unwetter, Benachrichtigungsregeln, Termin-Erinnerungen) laufen jetzt über einen gemeinsamen Baustein (`app/services/narration.py`): pro Ansage ein zufällig gewählter Blickwinkel/Satzbau, Zeitkontext (Wochentag, Uhrzeit, Tageszeit), die letzten 5 Formulierungen als Negativbeispiele (vorher 3, bei Regeln und Terminen gar keine), eine Ähnlichkeitsprüfung mit einem zweiten Versuch und eine etwas höhere Temperatur nur für diese Ansagen (0,7; der Chat bleibt unverändert). Termin-Ansagen kennen jetzt die Minuten bis zum Termin und den Ort – vorher hieß es z.B. um 6:30 zu „Theater um 07:00“, man müsse eher schlafen gehen als aufstehen. Sprit nennt nicht mehr jedes Mal Wochentief *und* Höchstwert, das Wetter rät nicht mehr immer zur Jacke. Ist kein Sprachmodell erreichbar, kommt der feste Text statt einer Platzhalter-Antwort.
- **Display: Live-Fußball überlagerte das Gesicht**: Bei Live-Spielen schwebte die Spielübersicht ohne Hintergrund über dem Gesicht, die dritte Spalte lief rechts aus dem Bild und ab einigen Spielen war die Mitte kaum noch nutzbar. Die Live-Anzeige ersetzt jetzt das Gesicht (wie das WM-Turnier-Overlay): Kopfzeile „LIVE · N Spiele“, das Spiel des Lieblingsvereins (bzw. das einzige Spiel) groß mit Wappen, Spielstand, Minute und Ereignissen, darunter alle weiteren Spiele je Liga in einem Raster, das nie breiter als die Mitte wird; bei vielen Spielen scrollbar, in der News-Ansicht auf 300 px begrenzt. Spricht Erika oder hört zu, kommt sofort das Gesicht zurück. Ohne Live-Spiel bleibt der kleine Hinweis aufs nächste Spiel wie bisher.
- **Nachrichten: Display bekam jede Sekunde dieselbe Nachricht erneut**: Der Nachrichten-Stream setzte den `since`-Zeitstempel unkodiert in die URL — das „+“ in `+00:00` kam beim Sync Server als Leerzeichen an, der Server lieferte dann bei jedem Sekunden-Poll die letzte Nachricht noch einmal (auf erika seit August, pro Display ein Request plus Antwort pro Sekunde). `since` wird jetzt URL-kodiert, auch beim Abruf von Einkaufsliste, Notizen, Erinnerungen und Aufgaben-Erledigungen (dort ohne sichtbare Auswirkung, aber vom Server-Verhalten abhängig). Auf erika: Stream-Ereignisse von 1/s auf 0 im Leerlauf.
- **Backend friert bei Internet-Aussetzern nicht mehr ein**: Die Hintergrund-Loops (Sync, Lichtbefehle, PV, Einkaufsliste, Roboter, Erinnerungen, Termine, Abfall, Benachrichtigungen, Fahrzeuge, Gedächtnis, Lizenz) riefen Netzwerk-/LLM-Funktionen direkt in der Event-Loop auf — jeder Timeout (bis 8 s) blockierte Display, Sprache und Timer. Die Arbeit läuft jetzt per `asyncio.to_thread`; der Thread-Pool ist auf 32 vergrößert.
- **Home Assistant: Keep-Alive statt neuer Verbindung pro Abfrage** — der Verbindungspool liegt jetzt in `app/services/http_pool.py` und wird von Sync Server und HA-Provider gemeinsam genutzt (HA mit regulärer Zertifikatsprüfung). Auf erika: neue Verbindungen von ~437/min auf ~91/min.
- **Display: weniger Polling** — `/reply/latest` nur noch während einer Interaktion im 400-ms-Takt (sonst 1,5 s), unsichtbare Tabs fragen Display-Status, Klingel und Untertitel nicht mehr ab.
- **Update: keine täglichen Stashes mehr** — `tts-model.flag` fehlte in `.gitignore`, `update.sh` legte deshalb jede Nacht einen `auto-update-safety`-Stash an.
- **Update: unbenutzte Images werden aufgeräumt** — `docker image prune -af --filter until=168h` entfernt auch benannte, unbenutzte Images (z.B. altes `robot-core-test`, ~2 GB).
- **Sync: Verbindungsflut zum Sync Server beseitigt** — jeder Sync-Request öffnete bisher eine eigene TCP+TLS-Verbindung inkl. DNS-Lookup (urllib), bei den Sekundentakt-Loops (Lichtbefehle, Nachrichten-Stream, Einkaufsliste, PV) mehrere neue Verbindungen pro Sekunde (auf erika gemessen: >190/min allein zum Sync Server). Das kann das Verbindungslimit eines CGNAT-Anschlusses ausreizen. `sync_service` nutzt jetzt einen Keep-Alive-Verbindungspool (`http.client`, keine neue Abhängigkeit) mit einmaligem Retry bei serverseitig geschlossener Verbindung (nach dem Update auf erika: ~6–9/min). Zusätzlich werden Personen, Aufgaben, Abfall, Kalender, Lichter/Szenen und PV nur noch bei Änderung hochgeladen (spätestens alle 30 Min bzw. 5 Min/60 s als Sicherheitsnetz).

### Neu
- **Auth-System: E-Mail/Passwort-Login + Tenant/Lizenz-Verwaltung** (Sync Server v3.0.0):
  - Benutzer melden sich mit E-Mail + Passwort an statt mit einem statischen Lizenz-Token. Die Lizenz ist unsichtbar und wird dem Account zugeordnet.
  - **Activation-based Licensing**: `activated_at` + `expires_at` bleiben NULL bis zum **ersten Login** auf einem Gerät. Wer eine Erika bestellt aber noch nicht eingerichtet hat, verliert keine Lizenzlaufzeit.
  - **Tiers**: `community`, `plus`, `family`. Family-Tier erlaubt mehrere User pro Tenant (master + member). Master kann über `POST /auth/invite` weitere Mitglieder einladen.
  - **Admin-Endpoints** (`X-Admin-Key`-Header): `POST /admin/users` (Account für Tester, Kunden, interne Zwecke anlegen), `PATCH /admin/users/{id}` (Tier ändern, Laufzeit verlängern, Passwort zurücksetzen, deaktivieren), `GET /admin/users` (Übersicht aller Tenants + User), `GET /admin/tenants/{id}` (Detail-Ansicht).
  - **JWT-Rotation**: Access-Token (1 h), Refresh-Token (30 Tage, rotierend — altes Token wird bei Refresh widerrufen).
  - **Nachrichten-System**: `POST /messages` (Erika → Erika, Erika → App, Broadcast an alle Geräte im Tenant), `GET /messages/inbox` (mit optionalem `?since=` für Polling), `PATCH /messages/{id}/read`. FCM-Push wird bei jeder Nachricht gefeuert (fire-and-forget).
  - **Geräte-Token mit User-Zuordnung**: Neuer Endpoint `POST /devices/token/auth` speichert FCM-Token mit `user_id` — Push-Nachrichten an `recipient_type=user` landen nur auf den Geräten des richtigen Benutzers.
  - **Backward-Compat**: `SYNC_STATIC_TOKEN`-Env-Var weiterhin unterstützt; alter `license_id`-JWT-Claim ebenfalls akzeptiert.
- **robot-core: Sync-Auth via E-Mail/Passwort**: `sync_service.get_credentials()` unterstützt jetzt `sync_email` + `sync_password` in `license.json` (oder Env-Vars `SYNC_EMAIL` / `SYNC_PASSWORD`). Login via `/auth/login`, Token-Cache mit automatischem Refresh (5 Minuten Puffer vor Ablauf). Alter `sync_jwt`-Pfad bleibt als Fallback erhalten.

### Neu
- **Erweitertes Audit-Protokoll mit Level-Unterstützung**: Das Protokoll unterscheidet jetzt drei Schweregrade — `info` (normale Ereignisse), `warning` (Unregelmäßigkeiten ohne Ausfall), `error` (Fehler, die eine Reaktion erfordern). Die `audit_log`-Tabelle hat eine neue `level`-Spalte (Migration erfolgt automatisch); bestehende Einträge erhalten `info`. Neue Kurzfunktionen `_audit.log_info(source, message)`, `log_warn(...)`, `log_error(...)` — kein langer `log()`-Aufruf mehr nötig.
- **Protokoll-Tab Filter-UI**: Der „Protokoll"-Tab im Admin zeigt jetzt eine Filterleiste: Level-Dropdown (Alle / Info / Warnung / Fehler), Aktions-Suchfeld (Freitext, Suche per `LIKE`), Limit-Auswahl (50 / 100 / 200 / 500). Jede Zeile hat ein farbiges Level-Badge (grün = info, gelb = warning, rot = error). Der Filter feuert mit 300 ms Debounce. Der Query-Parameter `GET /audit-log?level=error&action=llm&limit=200` ist vollständig filterbar.
- **Personen: Rolle und eigenes Emoji**: Im Personen-Tab des Admins lassen sich jetzt zwei neue Felder pro Person setzen: **Rolle** (Erwachsener ♂ / Erwachsene ♀ / Kind ♂ / Kind ♀) als Dropdown und ein **eigenes Emoji** als Freitext-Eingabe. Die Rolle (Werte `adult_male`, `adult_female`, `child_male`, `child_female`) ersetzt das bisherige `gender`-Feld konzeptionell; das Emoji wird im Avatar der Personenliste angezeigt. Beide Felder werden per `PATCH /profiles/{id}` mit `{role, emoji}` gespeichert und fließen in den LLM-Kontext ein. DB-Migration läuft automatisch.
- **Admin-PIN: Protokoll-Einträge**: Jede PIN-Aktion wird jetzt geloggt — PIN gesetzt/geändert (`info`), PIN entfernt (`info`), falsche PIN-Eingabe (`warning`).

### Verbessert
- **Mehr Events im Protokoll**: Die folgenden Systemereignisse schreiben jetzt Einträge ins Protokoll:

  | Aktion | Level | Quelle |
  |--------|-------|--------|
  | `reminder.light` — Licht-Erinnerung ausgeführt | info | main.py |
  | `reminder_watcher.light` — Licht konnte nicht angesteuert werden | error | main.py |
  | `reminder.push` — Erinnerung per Push ausgelöst | info | main.py |
  | `reminder.push` — Push-Benachrichtigung fehlgeschlagen | warning | main.py |
  | `waste.push` — Mülltonnen-Benachrichtigung gesendet | info | main.py |
  | `reminder_watcher_loop` — Fehler im Reminder-Loop | error | main.py |
  | `waste_push_loop` — Fehler im Müll-Push-Loop | error | main.py |
  | `notification_check_loop` — Fehler im Benachrichtigungs-Check | error | main.py |
  | `memory_maintenance` — Memory-Fehler pro Person | error | main.py |
  | `llm.fallback` — LLM-Fallback verwendet | warning | robot_core.py |
  | `llm` — LLM nicht erreichbar | error | robot_core.py |
  | `admin.pin.set` — Admin-PIN gesetzt / geändert | info | admin_pin.py |
  | `admin.pin.removed` — Admin-PIN entfernt | info | admin_pin.py |
  | `admin.pin.verify.fail` — Falsche PIN-Eingabe | warning | admin_pin.py |
  | `admin.diagnostics.run` — Diagnose abgeschlossen (X OK / Y Warnungen / Z Fehler) | info / warning / error | diagnostics.py |
  | `admin.backup.create` — Cloud-Backup erstellt (X KB) | info | backup_service.py |
  | `admin.backup.restore` — Backup wiederhergestellt, Neustart eingeleitet | info | backup_service.py |
  | `admin.backup.error` — Backup-Fehler (Erstellen oder Wiederherstellen) | error | backup_service.py |

  Bereits vorher geloggte Aktionen (weiterhin aktiv): `device.updated`, `profile.preferences_updated`, `persona.global_reset/person_reset`, `interest.auto_promoted`, `memory.approved/rejected`, `person.deleted`, `system.update_install`, `system.backup_created/downloaded/restored`, `system.reboot`, `llm.config_updated`, `config.updated`, `license.activated/installed/removed`, `personality.updated`.

### Behoben
- **Cloud-Backup SSL-Fehler**: `_upload()` und `_download()` in `backup_service.py` nutzten bisher `urlopen()` ohne SSL-Kontext — schlägt bei selbst-signierten Zertifikaten (Erika-Sync-Server) fehl. Fix: SSL-Kontext (`check_hostname=False`, `CERT_NONE`) aus `sync_service._SSL_CTX` wird jetzt übergeben.
- **Diagnose HA-Verbindungstest (`AttributeError`)**: `_chk_ha()` rief `.get()` auf `HomeAssistantRuntimeConfigService` auf, das diese Methode nicht hat. Fix: `test_connection()` classmethod verwenden, der direkt `{"ok": bool, "detail": str}` zurückgibt.
- **Neuerstellte Personen mit 0 Einträgen zeigten leere Detailansicht**: Der frühe `if (!total) { return; }`-Guard verhinderte das Rendern aller Sections für Personen ohne bisherige Interaktionen (z. B. Jonas). Fix: Guard entfernt — alle Sections werden immer gerendert.
- **`no such column: person_id` flood im Log**: Der Reminder-Loop in `main.py` enthielt `SELECT person_id FROM reminders`, aber die Tabelle hat keine `person_id`-Spalte (nur `person_name`). Fix: `SELECT id, text FROM reminders` (der Wert wurde im Loop ohnehin nicht genutzt).
- **`--keep-storage` Deprecation in `update.sh`**: Docker 25+ hat das Flag in `--reserved-space` umbenannt. Beide Vorkommen (reguläres Prune + monatlicher Cron) wurden aktualisiert.

### Neu
- **FCM Push-Notifications**: Erika sendet Push-Benachrichtigungen direkt auf das Android-Smartphone — ohne dauerhaft geöffnete App. Zwei Kanäle: `reminders` (Prio: Hoch) für fällige Erinnerungen, `waste` (Prio: Normal) für Müllabfuhr am nächsten Tag. Der Versandzeitpunkt für die Mülltonnen-Benachrichtigung ist im Admin unter **Abfall → Push-Benachrichtigung** frei konfigurierbar (Standard: 18:00 Uhr). Technisch: Firebase Admin SDK in robot-core (`push_service.py`), FCM-Token-Speicherung im Sync Server (`device_tokens`-Tabelle, tenant-isoliert), automatische Token-Registrierung beim App-Start. Firebase-Credentials werden bei der ersten `update.sh`-Ausführung automatisch in `.env` eingetragen — kein manueller Setup-Schritt.
- **Cloud-Backup**: Im Admin-Panel unter **System → Cloud-Backup** lässt sich mit einem Klick ein verschlüsseltes Backup (Datenbank + alle `.env`-Einstellungen inkl. HA-Token, LLM-Key usw.) in der Cloud speichern. Verschlüsselung per Fernet/AES256, Key abgeleitet vom Sync-Token — nur wer den richtigen Tenant-Token kennt, kann das Backup entschlüsseln. Wiederherstellung: Neues Gerät aufsetzen, Sync-Token eintragen, im Admin „Wiederherstellen" klicken → Datenbank und alle Einstellungen werden zurückgeladen, Erika startet automatisch neu. Kein manuelles Kopieren von Dateien nötig. Backup im Sync Server (`backups`-Tabelle, max 50 MB, ein Backup pro Tenant).
- **Android Companion App — Startseite neu gestaltet**: Statt „ErikaCompanion" in der TopAppBar erscheinen jetzt das App-Logo + „ERIKA" (fett). Erster Block auf der Startseite ist der nächste bevorstehende Kalendertermin (alle Kalendertypen inkl. Ganztags-Termine, korrekt sortiert). Die Überschrift „Nachrichten" wurde entfernt — der News-Feed folgt direkt darunter.
- **Android Companion App — Kalender-Sortierung ganztägiger Termine**: `CalendarRepository` warf bisher eine Exception bei datums-only Strings wie `"2026-07-04"` und sortierte diese Events durch den Fallback auf `OffsetDateTime.MIN` immer ganz nach vorne. Ganztägige Termine werden jetzt korrekt als Tagesbeginn in der lokalen Zeitzone interpretiert.
- **Android Companion App — Navigation neu**: Navigationslabels „Hausaufgaben" → „Aufgaben" und „Erinnerungen" → „Erinnerung" (Zeilenumbruch in der Navigationleiste vermieden). `alwaysShowLabel = false` für inaktive Tabs.
- **Android Companion App — Benachrichtigungs-Permission**: Beim ersten App-Start (Android 13+) wird die System-Abfrage für Push-Benachrichtigungen automatisch ausgelöst.

- **Einkaufsliste Sprachsteuerung**: Artikel können jetzt per Stimme hinzugefügt und gelöscht werden. Erkannte Phrasen: „füge Milch zur Einkaufsliste hinzu", „pack Brot auf den Einkaufszettel", „schreib Käse auf die Einkaufsliste", „lösche Milch von der Einkaufsliste", „entferne Brot von der Einkaufsliste" u.v.m. Nach einem Sprachbefehl wechselt das Display automatisch zur Einkaufsliste. Erika bestätigt jede Aktion per Sprache.

### Verbessert
- **Sync Server — Device-Token-Verwaltung**: Neue Endpoints `POST /devices/token` (App registriert FCM-Token) und `GET /devices/tokens` (robot-core holt Tokens, tenant-isoliert). Neue Tabelle `device_tokens (device_id, tenant_id, fcm_token, updated_at)`.
- **Sync Server — Cloud-Backup-Endpoint**: `POST /backup/upload`, `GET /backup/download`, `GET /backup/info`, `DELETE /backup` — verschlüsselte Binärdaten, max 50 MB, ein Slot pro Tenant.
- **update.sh — automatische Firebase-Credentials-Injektion**: Prüft bei jedem Aufruf ob `FIREBASE_CREDENTIALS_B64` in `.env` fehlt und trägt den Wert einmalig ein. Neu aufgesetzte Instanzen erhalten damit Push-Notifications ohne manuelle Konfiguration.
- **update.sh — Backup-Restore-Unterstützung**: Wenn beim Restore eine `restore.env`-Datei geschrieben wurde, wird sie vor dem Docker-Rebuild als neue `.env` übernommen und danach gelöscht.

---

### Neu
- **Liga-Modul Plus-Feature-Split**: Marktwerte, Spielerprofile, letzte 5 Spiele, Mini-Tabelle und Transfermarkt-Vereinsinfos sind jetzt hinter dem `liga_plus`-Feature-Flag (Erika Plus). Kader-Übersicht, Liga-Spielplan und Turnier-Modus bleiben kostenlos. Ohne Plus erscheint beim Klick auf einen Spieler oder die Plus-Inhalte eine Upgrade-Box.
- **Edition-Preview (server-seitig)**: Im Admin kann ein Test-Override für das Edition-Featureset gesetzt werden (`POST /features/preview`), ohne die Lizenz zu entfernen. Der Override wird in der DB gespeichert und von allen Geräten über `/features` abgerufen (`preview: true`-Flag) — Cross-Device funktionsfähig. Zuvor war der Override nur per localStorage pro Browser-Tab gespeichert.
- **Liga Live-Spielminute**: Die Spielminute wird aus der Anstoßzeit (`utcDate`) berechnet (`_liveMinute()`). Live-Karten zeigen jetzt z. B. „LIVE 67'" statt nur „LIVE". Halbzeit wird via `status: PAUSED` (football-data.org) exakt erkannt statt zeitbasiert geschätzt. Compact-Karten zeigen während der Pause „HZ".
- **Liga Event-Ticker Nachspielzeit**: Toreinträge im Live-Ticker zeigen jetzt `45+2'` statt nur `45'` wenn ein `injuryTime`-Feld vorhanden ist. Beide Datenquellen (football-data.org und OpenLigaDB) liefern das Feld. Minute-0-Bug (falsy-Check) behoben.
- **News: Artikel-Reader-Modus**: Klick auf einen News-Eintrag öffnet ein Vollbild-Overlay im aktuellen Display-Theme. Der Backend-Endpoint `GET /news/article?url=…` lädt die Seite mit Browser-User-Agent und extrahiert per `trafilatura` den bereinigten Artikeltext (kein Iframe, keine Werbung, kein Cookie-Banner). RSS-Teaser (`description` / `content:encoded`) wird sofort angezeigt während der Volltext lädt. Schlägt trafilatura fehl (DSGVO-Consent-Wall), erscheint ein Button „🌐 Im Browser öffnen" der die Originalseite als Iframe lädt. Schließen-Button immer im Overlay sichtbar (kein Browser-Zurück nötig im Vollbild-Modus).
- **News: Link-Feld aus RSS/Atom**: Backend extrahiert jetzt `<link>` (RSS) und `<link href=…>` (Atom) sowie `<description>` und `<content:encoded>` (RSS) / `<summary>` und `<content>` (Atom) aus den Feeds und liefert sie im `/news`-Response mit.

- **Einkaufsliste**: Neues Modul — Einkaufsliste im Display (Nav-Button 🛒 „Einkauf"), Artikel hinzufügen/abhaken/löschen, automatischer Hintergrund-Sync (alle 60 s) mit dem neuen `erika-sync-server` auf Port 9000. Robot-Core pusht lokale Änderungen und pulled neue Einträge der Android-App via Delta-Sync (`?since=<ISO>`). Offline-fähig: lokale SQLite-Tabelle bleibt Quelle, Sync läuft still im Hintergrund. Admin: Modul ein-/ausschalten + manuellen Sync-Trigger. Konfiguration via `.env`: `SHOPPING_SYNC_URL` + `SHOPPING_SYNC_TOKEN`.

### Verbessert
- **News: Stichwort-Filter (Hervorheben / Ausblenden)**: Im Admin-Tab „News" können jetzt beliebig viele Schlüsselwörter als Chips eingetragen werden. Artikel, deren Titel eines der Wörter enthält, werden auf dem Display farblich hervorgehoben (Accent-Rahmen links, Titelfarbe) oder ganz ausgeblendet — Theme-adaptiv, case-insensitive. Konfiguration wird gemeinsam mit dem Haupt-Save gespeichert (kein separater Schritt mehr nötig).
- **News: Titelbild im Reader bleibt erhalten**: `trafilatura` wird jetzt mit `include_images=True` aufgerufen. Liefert die Extraktion trotzdem kein `<img>`, wird das erste Bild aus dem RSS-`content:encoded`-Teaser gesichert und vor dem Volltext eingefügt — das Headline-Bild (z. B. FAZ) verschwindet nicht mehr wenn der Volltext lädt.
- **WM/Nationalteams Kader-Anreicherung**: Poll-Delays für Kader-Enrichment auf insgesamt 120 Sekunden erweitert (vorher 35 s). Nationalteams wie Schweden oder Deutschland benötigen 26 individuelle TM-Anfragen da `get_club_players(„Sweden")` leer zurückkommt, was das alte Zeitfenster regelmäßig überschritt und die Spieler grau anzeigte.

### Neu
- **WM/EM Turnier-Modus (Community)**: Neuer optionaler Display-Modus, der das Gesichts-Center-Panel mit dem aktuellen Spieltag des laufenden Turniers überlagert. Konfigurierbar im Admin unter „Turnier" (API-Key von football-data.org, Wettbewerbs-Code wie „WC"/„EC", Ein-/Abschalten). Solange kein Spiel läuft, wird der aktuelle Spieltag mit Ergebnissen und Anstoßzeiten angezeigt; wenn ein Spiel live ist, wechselt die Anzeige automatisch zur Live-Ansicht. Bei jedem Tor erscheint 5 Sekunden lang eine Torjubel-Animation (⚽ + „TOOOOR!") im Vollbild. Das Feature steht in der Community-Edition kostenlos zur Verfügung.
- **Geschlecht pro Person (Admin)**: Im Personen-Tab des Admins lässt sich pro Person „Mann"/„Frau"/„–" wählen. Je nach Auswahl zeigt die Personenliste im Hausaufgaben-Modul (und der Admin-Avatar) das passende Symbol (🙋‍♂️/🙋‍♀️ statt 🙋). Außerdem fließt die Information in den LLM-Kontext ein: das System-Prompt nennt explizit, dass die aktuell erkannte/adressierte Person männlich bzw. weiblich ist, inkl. Hinweis auf passende Anredeformen.
- **Hausaufgaben-Modul (Plus/Family)**: Neuer Navigationspunkt „🧹 Hausaufgaben" (zwischen „Start" und „Fahrzeuge", über die Modul-Liste ein-/ausblendbar) für die Verwaltung von Haushaltsaufgaben. Im Admin lassen sich beliebig viele Aufgaben (Name + Icon) anlegen, sortieren und löschen (Soft-Delete, Historie bleibt erhalten). Im Display zeigt die linke Liste alle Aufgaben; ein Klick öffnet im Center eine Statistik mit Tabs „Woche"/„Monat"/„Jahr" (analog zum Ladeverlauf des Fahrzeugs) — Erledigungen pro Person als Balkendiagramm (eigene Farbe je Person, Achse nur in ganzen Zahlen, da Erledigungen nicht gebrochen sein können) plus „Wochensieger dieser Aufgabe". Ein Klick auf eine Person (in den Totals oder im Diagramm) zeigt deren einzelne Erledigungen mit Zeitstempel; jeder Eintrag (sowie die allgemeine „Letzte Erledigungen"-Liste) lässt sich einzeln löschen, falls sich jemand verklickt hat. Die rechte Liste zeigt alle Personen aus den bestehenden Personenprofilen; ein Klick darauf loggt sofort eine Erledigung für die gerade ausgewählte Aufgabe. Zusätzlich gibt es einen separat schaltbaren Gesamt-Wochensieger über alle Aufgaben hinweg. Sprachsteuerung ist bewusst noch nicht enthalten (siehe Roadmap).
- **Akku-Verlauf des Fahrzeugs: gepflegte Statistik mit Jahresübersicht**: Neben „7 Tage" und „Monat" gibt es jetzt einen dritten Tab „Jahr" im Ladeverlauf des Fahrzeugs, der den Akku-Verlauf (Min/Max je Monat) über das laufende Jahr zeigt. Dafür wird bei jedem Poll ein kleines Tages-Aggregat (`vehicle_charging_daily`, min/max/geladene % pro Tag, ohne Lösch-Frist) fortgeschrieben und einmalig aus der vorhandenen 35-Tage-Rohhistorie befüllt — die Jahresübersicht baut sich dadurch von Monat zu Monat von selbst auf. „7 Tage"/„Monat" lesen jetzt ebenfalls aus diesem Aggregat (statt die Rohdaten bei jeder Anfrage neu zu gruppieren), mit unverändertem HA-History-Fallback für Tage ohne lokales Aggregat.

### Behoben
- **Ladeverlauf des Fahrzeugs zeigte Lücken in „Monat"**: `charging_history()` nutzte HA-History als primäre Quelle und fiel nur bei komplett leerem Ergebnis auf die lokale DB zurück. Da Home Assistant rohe History standardmäßig nur ~10 Tage aufbewahrt, fehlten ältere Tage der Monatsansicht. Die lokale DB (35 Tage, dichter erfasst) ist jetzt primär; HA-History dient nur noch als Fallback für Tage, die lokal noch nicht erfasst sind.
- **Strom-Migration jetzt wirklich einmalig**: Die automatische Übernahme von `pv.sensors.grid`/`pv.tariffs` in den neuen `energy`-Bereich wurde bisher bei jedem Config-Aufruf neu berechnet statt einmalig gespeichert — spätere Änderungen an den PV-Einstellungen hätten die migrierten Strom-Werte sonst weiter überschrieben, solange im Strom-Tab nie gespeichert wurde. Wird jetzt sofort persistiert.

### Tests
- Neue Tests für das Geschlecht-Feld (`test_person_gender_api.py`): `set_gender`/`get_person`/`list_people`, Ablehnung ungültiger Werte, sowie das System-Prompt enthält den Geschlechtshinweis für die aktuell adressierte Person.
- Neue Tests für das Hausaufgaben-Modul (`test_chore_service.py`): Aufgaben-CRUD inkl. Soft-Delete (inaktive Aufgaben verschwinden aus `list_tasks()`, Completions bleiben zuordenbar), `log_completion` + `task_stats` (Counts pro Person, Ermittlung des „Wochensiegers") für Woche/Monat/Jahr inkl. Kalendergrenzen, `overall_weekly_stats()` über mehrere Aufgaben hinweg, sowie `list_completions()` (Filter nach Periode/Person, Sortierung) und `delete_completion()`.
- Neue Tests für den Akku-Verlauf des Fahrzeugs (`test_vehicle_charging_history.py`): Backfill und inkrementelle Fortschreibung des Tages-Aggregats, „7 Tage"/„Monat" aus dem Aggregat inkl. HA-Fallback für fehlende Tage, sowie die neue Jahresübersicht (Monatsaggregation, leeres Jahr).
- Neue Tests für den Strom-Bereich: Sanitizing von Sensor-Liste und Tarifen, die einmalige PV→Strom-Migration (inkl. Persistenz) sowie `/ha/energy/history` (Saldo/Kosten-Berechnung, Netzbezugs- vs. Gerätesensoren).
- Neue Tests für die PV-Langzeitstatistik (`/ha/pv/history`): kWh-Ableitung aus dem Leistungssensor via History (inkl. Lücken-/Negativwert-Behandlung) und Langzeitstatistik, Stats→History-Fallback und -Merge für den heutigen Tag, sowie die Endpoint-Views today/7days/year mit und ohne Tagesertrags-Sensor.
- `test_openai_compatible_request_body` setzt `LLM_MAX_TOKENS` jetzt explizit und ist damit unabhängig von der Docker-Compose-Umgebung lauffähig (vorher schlug der Test bei direktem `pytest`-Lauf fehl, weil der erwartete Wert 320 nur per Compose-Env-Var injiziert wurde).

### Geändert
- **Display**: Der orange Balken „Keine Verbindung: …“ unten ist entfallen — längere Ausfälle kommen jetzt als Push, die Kacheln zeigen währenddessen den letzten Stand.
- **Liga, PV, Drucker, Turnier und Roboter im Modul-System** (`app/modules/liga`, `pv`, `printer`, `tournament`, `robots`): Router, Hintergrund-Loops (Liga-Cache, PV-Schnell-Sync, Roboter-Fehlerhistorie), Standardwerte, Konfig-Bereinigung und Display-Schalter liegen jetzt beim jeweiligen Modul statt verteilt in `main.py`, `content.py` und `IntegrationConfigService`. Endpunkte, Konfiguration und Verhalten unverändert (Vorher/Nachher-Vergleich auf einer Kopie der Gerätedaten identisch). Modul-Abschnitte werden jetzt auch beim Speichern bereinigt.
- **`max_tokens`-Default vereinheitlicht (220 → 320)**: Der Code-Fallback in `llm_client.py`, `core/settings.py` und den `/llm/config`-Defaults entsprach nicht dem in `.env.example`/`docker-compose.yml` dokumentierten Standard von 320. Jetzt überall 320, damit Anzeige und effektiver Wert auch ohne gesetzte Env-Variablen übereinstimmen.
- **`topic_interest_threshold`/`-window_days`-Defaults in `CoreSettings` korrigiert**: Die Field-Defaults (8/30, `le=20`) waren praktisch nie wirksam (immer durch `load_env_defaults()` überschrieben: 3/14) und widersprachen den tatsächlichen Grenzen aus `schemas.py`/Admin-UI (`le=10`). Jetzt 3/14 mit `le=10`, passend zu den real genutzten Werten.

### Sonstiges
- **`CameraStreamService._HLS_DIR.mkdir`** nutzt jetzt `parents=True`, damit das Modul auch importierbar ist, wenn `/tmp` selbst noch nicht existiert (z. B. lokale Entwicklung auf Windows).

---

## 2026-06-14

### Neu
- **Strom-Bereich: Verbrauch je Sensor (frei) + Kostenauswertung für Gerätesensoren (Plus)**: Im Admin gibt es einen neuen Bereich „Strom" mit einer frei konfigurierbaren Liste von Verbrauchssensoren (z. B. Waschmaschine, Trockner) mit eigenem Anzeigenamen, sowie optional einem „Gesamt-Netzbezug"-Sensor, und einem „Modul aktiv"-Schalter (analog PV/Kalender) zum Ein-/Ausblenden des Navigationspunkts. Im Display zeigt der neue Navigationspunkt „⚡ Strom" für Heute/7 Tage/Monat/Jahr den Verbrauch (kWh) aller konfigurierten Sensoren, inkl. Einspeisung/Netzbezug des Gesamt-Netzbezugssensors — das bleibt für alle Editionen kostenlos. Die Kostenauswertung (€) der selbst angelegten Gerätesensoren ist Teil von Erika Plus; ohne Plus-Lizenz erscheint dort ein Hinweis auf das Upgrade. Saldo & anteiliger Grundpreis des Gesamt-Netzbezugssensors erscheinen weiterhin (wie bisher) in der PV-Statistik. Bestehende PV-Stromtarife und der bisherige PV-Netzbezugssensor wurden automatisch in die neue Strom-Konfiguration übernommen (inkl. „Modul aktiv" = an).

### Geändert
- **PV-Statistik: Netzbezug/Saldo jetzt aus dem neuen Strom-Bereich**: Die Einspeisung-/Netzbezug-/Saldo-Anzeige in der PV-Statistik (Erika Plus) zeigt weiterhin den Gesamt-Netzbezugssensor mit Saldo & Grundpreis — die Daten kommen jetzt aus `/ha/energy/history` statt dem entfernten `/ha/pv/grid-history`. Die „Stromtarife"-Sektion im PV-Admin wurde entfernt und lebt als „Strom"-Tab weiter (siehe oben). Im „⚡ Strom"-Overlay zeigt der Gesamt-Netzbezugssensor dagegen nur noch Einspeisung/Netzbezug in kWh (alle Editionen, ohne Saldo/Kosten) — die Kostenanzeige dort ist den selbst angelegten Gerätesensoren (Waschmaschine etc., Erika Plus) vorbehalten.
- **Kamera-Ereignisliste & Fahrzeug-Verlauf jetzt korrekt Erika Plus**: Beide Features waren in der Feature-Registry bereits als „Plus" hinterlegt, im Display aber ungated und damit für alle Editionen frei nutzbar. Die Ereignis-/Türklingel-Historie im Kamera-Bereich sowie der Standort-/Ladeverlauf der letzten 14 Tage bei Fahrzeugen zeigen ohne Plus-Lizenz jetzt eine Upgrade-Box; Live-Kamerabild, Schnappschuss und der aktuelle Fahrzeug-Status bleiben wie gewohnt kostenlos.

---

## 2026-06-13

### Neu
- **PV-Energiekosten (Plus): Grundpreis & weitere Gebühren**: Im Admin (PV → Stromtarife) können zusätzlich zu Einspeisevergütung und Strombezugstarif jetzt ein jährlicher Grundpreis und weitere feste Jahresgebühren hinterlegt werden (jeweils brutto inkl. 19% USt). Beide Beträge werden tagesgenau (inkl. Schaltjahr-Berücksichtigung) auf den jeweiligen Statistik-Zeitraum (Heute/7 Tage/Monat/Jahr) umgelegt und im Saldo der PV-Statistik als „Grundpreis & Gebühren" ausgewiesen.

---

## 2026-06-12

### Neu
- **PV-Energiekosten (Plus)**: Im Admin (PV → Stromtarife) können Einspeisevergütung und Strombezugstarif (ct/kWh) hinterlegt werden. In der PV-Statistik (Heute/7 Tage/Monat/Jahr) werden daraus Einspeiseerlös, Netzbezugskosten und Saldo berechnet und unter den Einspeisung-/Netzbezug-Werten angezeigt — nicht im Widget. Erfordert konfigurierten Netz-Sensor; ohne hinterlegte Tarife bleibt die Anzeige unverändert.
- **Zeitabhängiges Design (Plus)**: Im Admin (Design → Zeitabhängiges Design) kann ein automatischer Tag/Nacht-Theme-Wechsel aktiviert werden — eigenes, gedämpftes Nacht-Theme (per Presets oder Farbwähler) plus konfigurierbare Uhrzeiten für Tag-/Nachtbeginn. Manuelle Theme-Wahl unter Design → Farben bleibt Community und unverändert; das Display übernimmt einen Wechsel innerhalb von ~10 Sekunden über den neuen Endpunkt `GET /display/theme/effective`. Ohne Plus-Lizenz bleibt unabhängig vom gespeicherten Zeitplan immer das manuelle Theme aktiv.

### Verbessert
- **PV-Statistik Ladezeit (7 Tage/Monat/Jahr)**: Einspeisung/Netzbezug und Tagesertrag (Fallback ohne Tagesertrags-Sensor) werden für Zeiträume über ~1,5 Tage jetzt aus der HA-Langzeitstatistik (1 WebSocket-Aufruf `recorder/statistics_during_period`) statt einer Anfrage pro Tag berechnet — deutlich kürzere Ladezeiten bei Monats- und Jahresansicht. Der heutige Tag wird für den Leistungssensor-Fallback weiterhin per History nachgeladen.

### Behoben
- **PV-Statistik Monats-/Jahresansicht begann am 2. statt am 1. / Jahresansicht unvollständig oder mit Dopplern**: Zwei Ursachen behoben. (1) Der Zeitraumstart wurde aus der bereits nach UTC konvertierten Mitternacht abgeleitet (`.replace(day=1)`), was bei Zeitzonen-Offset auf den 2. lokalen Tag verschob — Start wird jetzt korrekt aus der lokalen Zeit berechnet. (2) Die Langzeitstatistik-Abfrage nutzte einen nicht existierenden REST-Endpunkt (`/api/statistics_during_period`, 404) und fiel dadurch immer auf die rohe History zurück, die Home Assistant standardmäßig nur ~10 Tage aufbewahrt — ältere Monats-/Jahresdaten fehlten oder waren durch einen Mitternachts-Rundungsfehler in der History-Auswertung verdoppelt. Statistiken werden jetzt über die HA-WebSocket-API (`recorder/statistics_during_period`) abgerufen, die dauerhaft gespeicherte Tages-/Stundenwerte liefert. Hinweis: Die Jahresansicht zeigt weiterhin nur Monate, für die Home Assistant selbst Langzeitstatistiken gespeichert hat.
- **Abfall-Widget (Plus) zeigte nach einem Backend-Neustart/Update vorübergehend „Kein Abfalltermin"**: Fragt `/ha/waste` ausgerechnet während des Neustarts ab (z. B. unmittelbares Laden beim Seitenaufruf oder der 15-Minuten-Kalender-Refresh), liefert die Anfrage eine leere Liste, die bis zum nächsten Kalender-Refresh (bis zu 15 Minuten) unverändert angezeigt blieb. Das Abfall-Widget aktualisiert sich jetzt zusätzlich alle 60 Sekunden im Hintergrund und überschreibt die Anzeige nur bei einem gültigen (nicht-leeren) Ergebnis — ein leerer Zwischenzustand korrigiert sich dadurch innerhalb einer Minute selbst, ohne die zuvor angezeigten Termine zwischenzeitlich zu löschen.

### Sicherheit
- **CORS eingeschränkt**: Die API erlaubte bisher Cross-Origin-Zugriffe von jeder Webseite (`allow_origins="*"` + `allow_credentials=True`). Da Admin-Panel und Display-Panel same-origin von dieser API ausgeliefert werden, ist Cross-Origin-Zugriff im Normalfall nicht nötig — er ist jetzt standardmäßig deaktiviert. Über `ROBOT_CORS_ORIGINS` (kommagetrennte Liste) kann er für lokale Entwicklung gezielt wieder freigegeben werden. Verhindert, dass eine im selben Netzwerk geöffnete fremde Webseite per Browser-JS Antworten dieser API (z. B. `/llm/config`, `/audit-log`) auslesen kann.
- **Backup-Restore ohne Zip-Extract**: `/system/backup/restore` hat das hochgeladene ZIP bisher vollständig in ein temporäres Verzeichnis entpackt, bevor nur `robot_core.db` übernommen wurde. Jetzt wird ausschließlich dieser eine Eintrag direkt gelesen und geschrieben — verhindert Zip-Slip-Pfadtraversal über manipulierte Dateinamen in anderen Zip-Einträgen.
- **SSH-Key nicht mehr im Laufzeit-Container**: Der Update-Check (`/system/update/check`) hat bisher `~/.ssh` des Hosts read-only in den `robot-core`-Container gemountet, um per SSH von GitHub zu fetchen. Da das Repo öffentlich ist, läuft der Fetch jetzt über HTTPS — der SSH-Mount entfällt vollständig. Reduziert die Angriffsfläche: ein RCE im laufenden App-Container hätte keinen Zugriff mehr auf den privaten SSH-Key des Hosts. Der eigentliche Update-Rebuild (`update.sh`, auf dem Host) ist davon unberührt.
- **Aufgeräumt**: Verwaiste Altdateien `backend/llm_client.py` / `backend/test_llm_client.py` entfernt (Vorgänger von `backend/app/brain/llm_client.py`, nirgends mehr referenziert). README/ANLEITUNG korrigiert: `/` ist die lokale Konsole, nicht das Display-Panel (`/display`); Admin-Panel-URL einheitlich mit `https://` + Port dokumentiert.
- **Audit-Log für sicherheitsrelevante System-Aktionen**: Neustart, Update-Installation, Backup erstellen/herunterladen/wiederherstellen, Änderungen an der LLM-Konfiguration sowie Lizenz-Aktivierung/-Installation/-Entfernung werden jetzt im Audit-Log (`/audit-log`) protokolliert — sichtbar im Admin-Panel, auch ohne dass diese Aktionen aktuell durch eine Anmeldung geschützt sind.

---

## 2026-06-08

### Neu
- **Theme-System**: Vollständiges CSS-Custom-Property-System für das Display. 12 konfigurierbare Farbvariablen (Hintergrund, Oberfläche, Akzent, Text, Rand usw.) — gespeichert in der DB (`display_theme`), beim Display-Start geladen. Admin-Tab "Design" mit Farbwählern. Endpunkte `GET/POST /display/theme`, `POST /display/theme/reset`.
- **6 vorgefertigte Themes**: Cyan (Standard), Grün, Amber, Violett, Rot, Hell (Light Theme). Klick auf Preset befüllt die Farbwähler — Speichern erst auf Knopfdruck.
- **Widget-Slot-System**: Panel-Layout vollständig konfigurierbar im Admin (Design → Layout). Linkes und rechtes Panel bestehen aus frei wählbaren Widgets mit Größengewicht. Kompakte Widgets (PV, Fuel, EV) nehmen natürliche Höhe und scrollen nie; flexible Widgets (Kalender, Wetter, Kameras) füllen verbleibenden Raum und scrollen intern. Endpunkte `GET/POST /display/layout`, `POST /display/layout/reset`.
- **6 Panel-Widgets**: Wetter, Kalender, Kameras, Kraftstoff, PV-Anlage, Fahrzeug/EV — frei auf linkes/rechtes Panel verteilbar, jedes Widget nur einmal verwendbar.
- **Kamera-Widget**: Neues Panel-Widget zeigt Snapshot der ersten konfigurierten Kamera (ab Größe ≥2) sowie die letzten Kamera-Ereignisse. Klick öffnet Kameraansicht.
- **PV-Energiefluss-Tab**: Neuer Tab "Fluss" (Standard beim Öffnen der PV-Statistiken). Visualisiert den Energiefluss als Diagramm mit runden Nodes (PV, Haus, Netz, Batterie), Glow-Effekten, SVG-Ikonen und animierten fließenden Strichen. Aktualisiert alle 5 Sekunden. Batterie zeigt Ladestand-Grafik und aktuell geladene/entladene Leistung.
- **Slot-Editor ↑↓**: Widgets im Admin-Layout-Editor können per Pfeil-Buttons umsortiert werden, ohne löschen und neu hinzufügen zu müssen.
- **Setup-Checkliste im Admin**: Übersicht-Tab zeigt Einrichtungs-Status für Home Assistant, KI/LLM und Sprachausgabe (TTS) mit ✅/❌/⚠️ und direktem Link zum jeweiligen Tab.
- **Groq als LLM-Option in `install.sh`**: Option [2] konfiguriert Groq Cloud direkt (kostenloser API-Key unter console.groq.com, vorausgefüllter Endpunkt + `llama-3.3-70b-versatile`).

### Verbessert
- **`install.sh` Abschluss-Meldung**: Klarer Fokus auf Admin-Panel als einzige Anlaufstelle. Verweis auf Setup-Checkliste. HA-Schritte nur wenn tatsächlich installiert.
- **PV-Statistik-Charts**: SVG-viewBox-Fix — Charts wurden vorher auf schmalen Displays rechts abgeschnitten.
- **Theme-Farben in Overlays**: Monatskalender, Drucker-Overlay, PV-Statistiken, Wetter-Übersicht, Erinnerungs-Overlay und alle SVG-Charts nutzen jetzt CSS-Variablen statt hardkodierter Hex-Werte — alle funktionieren korrekt im Light Theme.

### Behoben
- **Batterie-Fließrichtung im PV-Fluss**: War immer als "lädt" animiert — korrigiert durch korrekte Energiebilanz (`Batterie = PV − Verbrauch − Netz`). Negatives Ergebnis = Entladen → Pfeil von Batterie zu Haus.
- **PV-Fluss Netzbezug-/Einspeise-Richtung**: Beim Netzbezug floss die Animation fälschlich zu PV. Korrekt: nur Netz → Haus bei Netzbezug, nur PV → Netz bei Einspeisung.
- **Widget-Slots scrollen nicht mehr**: Kompakte Widgets (PV, Fuel, EV) zeigen immer den vollständigen Inhalt, unabhängig von der zugewiesenen Größe.
- **Wetter-Übersicht Tageskarten**: Dunkler Hintergrund durch `var(--surface2)` ersetzt — korrekte Darstellung im Light Theme.

---

## 2026-05-29

### Neu
- **LLM-generierte Begrüßung**: Begrüßungstext wird per KI erzeugt statt aus statischen Templates; deutlich natürlicher und variabler. Fallback auf Templates bei LLM-Timeout (8s)
- **Konfigurierbarer Begrüßungskontext**: Im Admin (Erika → Begrüßung) per Checkbox steuerbar: Tageszeit ("Guten Morgen"), nächster Kalendertermin, PV-Tagesertrag, aktive Gesprächsthemen
- **PV-Widget konfigurierbar**: Im Admin (PV → Widget-Anzeige) kann per Checkbox bestimmt werden welche Felder im Widget angezeigt werden (Leistung, Hausverbrauch, Netz, Tagesertrag, Batterie, Temperatur)
- **PV Netz-Einspeisung / Netzbezug**: Netz-Sensor und Batterie-Leistungs-Sensor konfigurierbar; Hausverbrauch wird daraus berechnet (`PV − Batterie − Netz`)
- **PV-Statistiken: Einspeisung & Netzbezug**: Separates `GET /ha/pv/grid-history` liefert tages-/wochen-/monats-/jahresaufgelöste Einspeisung und Netzbezug; in Statistik-Overlay als eigene Balkendiagramme sichtbar (nur wenn Netz-Sensor konfiguriert)
- **PV-Widget Aktualisierungsintervall**: Auf 5 Sekunden reduziert (vorher 60s) für nahezu-Echtzeit-Anzeige
- **Standort via Koordinaten (zone.home)**: Im Admin (System → Standort) können Koordinaten direkt gespeichert werden — kein mehrdeutiges Geocoding mehr. Button "Von HA übernehmen" liest `zone.home` aus Home Assistant automatisch aus (`GET /ha/zone-home`)
- **Kraftstoff-Widget**: Header "KRAFTSTOFFE" und Stationsname entfernt für kompaktere Darstellung

### Behoben
- **TTS + Gesichtserkennung Race Condition**: Wenn Erika noch sprach, wurde durch Gesichtserkennung das Zuhören bereits gestartet — Erikas Sprache wurde als Nutzereingabe gewertet. Guard um `_ttsPlaying` und `_ttsQueue.length` erweitert
- **PV Hausverbrauch zeigte 0 W**: Netz-Vorzeichen-Konvention bei Huawei korrigiert (positiv = Einspeisung, nicht Netzbezug); Formel `Haus = PV − Batterie − Netz` korrekt dokumentiert

---

## 2026-05-28

### Neu
- **Stimmungsmodell**: Erika hat eine eigene Stimmung (sehr gut / gut / neutral / müde / gereizt) die sich nach jedem Gespräch automatisch entwickelt. Ton und Wortwahl passen sich konkret an — z.B. "Erika ist müde" → kürzere Antworten; "sehr gut drauf" → herzlicher, lebhafter
- **Beziehungsentwicklung mit Wortwahl**: Per-Person Beziehungshinweise sind jetzt konkret formuliert (Wärme ≥ 0.55: "natürlich, sehr gerne klingen authentisch"; Anspannung ≥ 0.55: direkt zur Antwort, keine persönlichen Anmerkungen); Gesprächsanzahl-Schwelle: nach 30+ Gesprächen direkter Ton
- **Admin — Stimmung & Beziehung vollständig kontrollierbar**:
  - Neue Sektion "Aktuelle Stimmung" im Erika-Tab: farbiger Chip, Balken, manueller Slider, Reset
  - Globaler Beziehungsstatus jetzt editierbar (Slider für Wärme/Anspannung/Offenheit + Speichern)
  - Per-Person: Offenheit und Gesprächsanzahl sichtbar; alle 3 Werte manuell setzbar
- **API**: `GET/POST /mood`, `/mood/reset`, `/mood/set`, `/relationship/global/set`, `/profiles/{id}/relationship/set`
- **Sitzungsübergreifendes Gedächtnis**: Erika "vergisst" nach einem Docker-Neustart nicht mehr — die letzten 7 Tagesrückblicke, alle aktiven Gesprächsthemen (bis 60 Tage Inaktivität) und Wochenzusammenfassungen (6 Monate) fließen beim Start automatisch in den LLM-Prompt ein
- **Langzeit-Gedächtnis (Phase 4.1 + 4.2)**:
  - Neue DB-Tabellen: `daily_summaries`, `weekly_summaries`, `active_topics`
  - `MemoryService`: baut Session-Kontext, erstellt/aktualisiert Tageszusammenfassungen, komprimiert 30 Tage alte Tageseinträge zu Wochensummaries, archiviert inaktive Themen nach 60 Tagen, löscht Wochen älter als 6 Monate
  - Stündlicher Hintergrund-Loop `_memory_maintenance_loop` aktualisiert alle Zusammenfassungen für jede bekannte Person
  - System-Prompt enthält jetzt: aktive Themen, Tagesrückblick (letzte 7 Tage), Wochengedächtnis
- **Kiosk-Display mit Kamera & Mikrofon**: `install.sh` richtet Chromium automatisch als Vollbild-Kiosk ein; Kamera und Mikrofon werden per Policy-Datei (`/etc/chromium/policies/managed/erika.json`) vorab freigegeben — kein Browser-Berechtigungsdialog beim Start; Autostart via `~/.config/autostart/erika-kiosk.desktop` mit 8-Sekunden Verzögerung; `INSTALL_MANUAL.md` Schritt 9 vollständig dokumentiert

---

## 2026-05-27

### Neu
- **`.env.example`**: Vollständige Vorlage mit allen Umgebungsvariablen und Standardwerten
- **CI/CD**: GitHub Actions Workflow (`.github/workflows/ci.yml`) — bei jedem Push wird automatisch das Test-Image gebaut und die Testsuite ausgeführt
- **Offline-Banner im Display**: Wenn das Backend nicht erreichbar ist, zeigt das Display einen roten Banner mit Spinner statt still zu versagen
- **Audit-Log Fehler-Einträge**: Hintergrund-Loops (Reminder, Notifications) schreiben Exceptions als `system.error` ins Audit-Log; im Admin-Protokoll-Tab rot hervorgehoben
- **TTS-Watchdog-Metriken**: Jedes Mal wenn der 30s-Watchdog im Frontend auslöst, wird ein Zähler ans Backend gesendet; sichtbar im Admin unter Erika → TTS (nur wenn > 0)
- **Gesichtserkennung Fallback**: Bei Kamera-Fehler (z.B. kein Zugriff) wird der Fehler ans Backend gemeldet und nach 60s automatisch neu versucht — kein stilles Versagen mehr
- **INSTALL_MANUAL.md**: Vollständige manuelle Installationsanleitung Schritt für Schritt

### Verbessert
- **Version**: 0.1.0 → 0.3.0

### Aufgeräumt
- Veraltete `test_*.py` und alte Quell-Kopien (`main.py`, `robot_core.py` usw.) aus dem Repo-Root entfernt

---

## 2026-05-26

### Neu
- **Zeitgesteuerte Lichtbefehle per Sprache**: "Schalte um 19 Uhr das Licht im Wohnzimmer auf 50% ein" — Erika legt einen internen Zeitplan an. Der Watcher-Loop führt den HA-Lichtbefehl zur angegebenen Uhrzeit still aus; bei vergangener Uhrzeit automatisch auf morgen verschoben.
- **Timer-Restzeit per Sprache**: "Wie lange noch beim Nudel-Timer?" liefert die verbleibende Zeit; ohne Namensangabe werden alle laufenden Timer aufgelistet.
- **Timer per Sprache auflisten**: "Welche Timer laufen gerade?" gibt alle aktiven Timer mit Restzeit aus.
- **Timer umbenennen per Sprache**: "Nenn den ersten Timer Nudeln" — erkennt Ordinalzahl, vorhandenes Label oder (bei einem Timer) automatisch den einzigen laufenden.
- **Eigene RSS-Quellen im Admin**: Unter News → Eigene RSS-Quellen können beliebige RSS- oder Atom-Feed-URLs hinzugefügt werden; Favicon wird automatisch befüllt; erscheinen danach in der Quellenliste und können aktiviert werden.
- **Wetter-Anbieter auswählbar**: Im Admin unter Wetter → Datenquelle kann zwischen Open-Meteo (Standard, kein Key), Yr.no/MET Norway (kein Key) und OpenWeatherMap (kostenloser Key) gewählt werden.
- **Gesprächs-Zusammenfassung**: "Was haben wir heute besprochen?" liefert eine kompakte Zusammenfassung der heutigen Konversationsthemen.
- **Tägliches Fazit**: Erika fragt abends proaktiv "Wie war dein Tag heute?" — Uhrzeit im Admin konfigurierbar; Antwort wird als Notiz gespeichert.
- **Zeitpläne-Tab im Admin**: Unter Konfiguration → Zeitpläne sind alle aktiven Erinnerungen und zeitgesteuerten Lichtbefehle sichtbar — mit Feuerzeitpunkt, Status und Lösch-Button.

### Behoben
- **Zeitgesteuerte Befehle 2 Stunden zu spät**: `robot-core`-Container lief in UTC (keine `TZ`-Variable gesetzt). Zeiten wie "19 Uhr" wurden als 19:00 UTC statt 17:00 UTC gespeichert. Behoben durch `TZ: ${TZ:-Europe/Berlin}` im Docker-Compose. Betrifft Lichtpläne und reguläre Erinnerungen.
- **Timer-Label "Nudeln auf"**: `_TIMER_LABEL_RE` extrahierte fälschlich zwei Wörter im `für`-Zweig — jetzt nur ein Wort (kein nachfolgendes "auf", "ein" o.ä.).
- **Wetter-Sprachbefehle**: `WeatherProvider.search()` rief Open-Meteo direkt auf statt den konfigurierten Provider zu nutzen.
- **Wetter-Widget verschwindet bei API-Fehler**: Zeigt jetzt einen Platzhalter statt das Widget komplett auszublenden.
- **Timer-Fehlerresistenz**: `_try_timer_command()` fängt nun alle Exceptions ab.
- **`/chat/log` Endpoint**: Interner Endpoint zum Loggen von Assistenten-Nachrichten.

---

## 2026-05-25

### Neu
- **Zeitgesteuerte Erinnerungen per Uhrzeit**: "Erinnere mich um 14:15 Uhr an Kind abholen" — neben relativer Dauer ("in 30 Minuten") wird jetzt auch eine Uhrzeit erkannt; bei vergangener Uhrzeit automatisch auf den nächsten Tag verschoben
- **Notizen-Overlay per Sprache**: Beim Abfragen einer Notiz ("Was ist mein WLAN-Passwort?") wird das Overlay automatisch geöffnet
- **Notizen-Button entfernt**: Notizen sind nur noch über Sprache abrufbar (kein Nav-Button mehr)

### Behoben
- Notizen-Overlay zeigte globale statt personenspezifische Notizen (`_greetingPersonId` wurde nicht gesetzt)
- Notizen-Overlay las `data.notes` statt `data.items` (falsches API-Feld)
- Lichthelligkeitsbefehl bei ausgeschaltetem Licht schlug still fehl (`\b` nach `%` ist keine Wortgrenze)

### Verbessert
- Dunkle Scrollbalken global im Display (vorher nur rechte Kalender-Spalte)
- Dunkle Scrollbalken im Admin-Panel

---

## 2026-05-24

### Neu
- **Proaktive Ansprache Zeitfenster**: Im Admin (Tab "Erika") konfigurierbar von welcher Uhrzeit bis wann Erika proaktiv ansprechen darf (mit Mitternacht-Wrap-Around-Support)

### Neu (früher in diesem Zeitraum)
- **Personenspezifische Notizen**: Notizen werden einer Person zugeordnet; Abfragen zeigen nur Notizen der aktiven Person
- **Notizen im LLM-Kontext**: Gespeicherte Notizen fließen in den LLM-Prompt ein

---

## 2026-05 (früh)

### Neu
- **Wake Word "Erika"**: Kontinuierliche Spracherkennung; "Erika stop/halt" bricht TTS ab
- **Gesichtserkennung**: Personenidentifikation via Kamera; automatische Begrüßung bei Erkennung
- **Kontextuelle Begrüßung**: Ton (warm/freundlich/neutral/reserviert) und Abwesenheitskontext (kurz/mittel/lang) basierend auf Beziehungsstatus
- **Proaktive Ansprache**: Erika spricht nach 25 Minuten Stille von sich aus
- **Follow-Up Listening**: Nach Erikas TTS-Antwort mit Fragezeichen hört Erika 7 Sekunden automatisch zu
- **Timer per Sprache**: "Stell einen Timer auf 5 Minuten", Mehrere Timer gleichzeitig, Labels ("Timer für die Nudeln"), Abbrechen per Sprache
- **Erinnerungen per Sprache**: "Erinnere mich in 30 Minuten an X" — Piepton + TTS + Overlay bei Fälligkeit
- **Kalendertermine per Sprache eintragen**: LLM-gestützte Datum/Zeit-Extraktion, pro Person konfigurierbar
- **Licht-Szenen**: Szenen speichern/abrufen/löschen, per Sprache aktivieren
- **Proaktive Benachrichtigungen**: Regelbasiert (HA-Entitäten), Glocke, Overlay, TTS
- **Fahrzeugabfrage per Sprache**: Akku, Reichweite, Ladestatus, alle Autos
- **Roboter-Statusabfragen per Sprache**: Staubsauger und Mähroboter
- **Mähroboter per Sprache steuern**: Starten, zur Basis, pausieren
- **Tageszusammenfassung**: Modularer Tagesbriefing-Block (Wetter, Kalender, Roboter etc.), pro Person konfigurierbar, Drag&Drop Reihenfolge
- **Edge TTS**: Microsoft Azure TTS-Provider (kostenlos, Internet), konfigurierbare Stimme und Geschwindigkeit
- **Sherpa ONNX TTS**: Vollständig lokaler TTS-Provider
- **Websuche**: Wikipedia-Provider + breite Trigger-Logik; Affirmations-Handler ("ja" nach LLM-Angebot)
- **Interesse-Tracking**: Wiederholte Themen werden als Interessen erkannt und dem Profil zugeordnet

### Behoben (Auswahl)
- TTS-Ruckeln: kurze Antworten als ein Request; Chunks vorab synthetisieren
- TTS-Watchdog: nach 30 s Timeout wird `done()` erzwungen
- Wake Word Stuck-Detection via Heartbeat
- Kalender-Pattern zu aggressiv ("ich habe morgen Termin" triggert nicht mehr Kalender-Eintrag)
- Ladestatus-Erkennung robuster (charge_in_progress, Fallback auf rct>0)
- Gesichtserkennung Video robuster für Android/iOS

---

## Frühere Basis-Features (initiale Implementierung)

- FastAPI Backend, SQLite Datenbank, Docker-Deployment auf Erika (Raspberry Pi / VM)
- Home Assistant Integration: Lichtsteuerung, Entitäten, Zustände
- LLM-Router (LM Studio / OpenAI-kompatibel, Mock-Fallback)
- Persönlichkeitssystem: Freundlichkeit, Geduld, Direktheit, Humor etc.
- Personenprofile: Fakten, Vorlieben, Abneigungen, Beziehungsstatus
- Memory-System: Vorschläge, Freigabe, Profil-Materialisierung
- Konversationsverlauf mit Themen-Tracking
- Admin-Panel (local-admin.html): vollständige Konfiguration aller Module
- Display-Panel (display.html): Statusleiste, Wetter, Kalender, Fußball, Licht, Kamera, Karte
- Kraftstoffpreise (tankerkoenig.de via HA)
- Fußballergebnisse und Tabelle (football-data.org)
- Wetter (Open-Meteo)
- PV-Anlage Statusanzeige (Solarman)
- Drucker-Status (AnyPrint/MQTT)
- Fahrzeug-Tracking mit Karte (HA Device Tracker)
