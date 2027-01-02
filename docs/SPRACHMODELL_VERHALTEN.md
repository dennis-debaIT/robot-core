# Sprachmodell: Verhalten, Anpassungen, Modellwechsel

Was wir über die Modelle gelernt haben, was dafür in Erika gebaut wurde und wie man ein neues Modell
einführt. Stand 26.12.2026. Einrichtung des eigenen PCs: `EIGENER_PC_LLM.md`.

**Pflege:** Zeigt ein Modell ein neues Fehlverhalten, hier eintragen: Satz, was es tat, Lösung, Datei.

## 1. Grundsätze

1. **Das Modell formuliert, Erika weiß und handelt.** Zahlen, Termine, Schalten und Notfälle kommen aus Code.
2. **Nur so oft fragen wie nötig.** Ein eindeutiger Befehl geht nie übers Modell (≈ 0,05 statt 1 Sekunde).
3. **Jede Änderung muss mit dem eigenen Modell und mit Groq funktionieren.** Keine Sonderwege je Modell,
   außer den technischen in Abschnitt 5.
4. **Nichts behaupten, was nicht geschehen ist.** Das prüft Code, nicht der Prompt.
5. **Abwechslung ist gewollt** bei Ansagen und Rückfragen. Feste Texte nur bei Befehlen, Daten und Notfällen.

## 2. Weg eines Satzes

| Schritt | Datei (`backend/app/…`) | Aufgabe |
|---|---|---|
| 1. Skills in Dateireihenfolge | `skills/001…175` | Befehle und Datenfragen ohne Modell |
| 2. Websuche nötig? | `search/service.py`, `robot_core._prepare_chat` | sucht vorab, Ergebnis kommt in die Nachricht |
| 3. Wetter, Fußball, Kalender | `robot_core._try_template_search` | feste Antwort aus Daten |
| 4. Prompt bauen | `brain/compact_prompt.py` | fester Regelteil, danach nur Passendes zum Satz |
| 5. Werkzeuge wählen | `brain/tool_select.py` | 0 bis 4 statt 15; `strong()` erzwingt eines |
| 6. Modell wählen | `brain/llm_client.py` (`LLMRouter`) | eigener PC → Groq → Ersatzmodelle, dazu der geteilte Dienst |
| 7. Antwort prüfen | `brain/reply_guard.py` (`Gate`) | satzweise, bevor gesprochen wird |
| 8. Unbekannter Befehl | `brain/command_tool.py` | Modell übersetzt, Erika fragt „Meinst du …?“ |

## 3. Modelle im Vergleich

| Modell | Stärken | Schwächen |
|---|---|---|
| **gemma-4-12b-it-qat** (eigener PC) | bestes lokales Ergebnis, ruft Werkzeuge zuverlässig auf, freundlich | erfindet Zusätze im zweiten Satz; schwach bei Nummern, Einheiten, Entfernungen; schreibt Werkzeugaufrufe selten als Text; schreibt Zahlen gern aus |
| qwen/qwen3.5-9b | schneller, weniger Speicher | behauptet Aktionen, rutscht selten in andere Schriften |
| Groq qwen3.8-27b (Kunden) | schnell (≈ 0,45 s), knapp, natürlicher | 100 Anfragen pro Tag; vereinzelt falsche Grammatik („einen Käsespätzle“) |
| Groq gpt-oss-120b (1. Ersatz) | verlässlich | kennt `reasoning_effort: none` nicht, braucht `low` |
| Groq gpt-oss-20b (2. Ersatz) | noch brauchbar | ruft Werkzeuge auch ohne Angebot auf |
| google/gemma-4-e4b | klein, schnell | 55 bis 56 von 62 |
| qwen3.5-4b, ministral-3-8b | – | rufen Werkzeuge ungefragt auf: ungeeignet |
| qwen3.5 0,8B/2B auf dem Gerät | läuft ohne PC und Internet | freies Gespräch unbrauchbar, nur Notersatz |

## 4. Fehlverhalten und Lösung

### Behaupten statt handeln
| Beobachtet | Lösung | Wo |
|---|---|---|
| „Milch steht auf der Liste“ ohne Aufruf | Satz zurückhalten, Aktion nachholen oder weglassen | `reply_guard.claim`, `Gate` |
| „Ich schaue mal nach“, dann nichts | gilt als Behauptung, das Nachschlagen wird ausgeführt | `_LOOKING` |
| „Ich habe den Termin auf 16 Uhr geändert“, „spreche ab jetzt leiser“ | als Behauptung erkannt; für beides gibt es ehrliche feste Antworten | `_CHANGED`, Skills 004, 036 |
| „Sobald du die Uhrzeit nennst, verschiebe ich den Termin“ | feste ehrliche Antwort, Erika kann nur eintragen | Skill 059 |
| „Ich schicke den Roboter los“, keiner fährt | erkannt; Hinweis, dass ein Raum fehlt | `_ROBOT` |
| „Ich bringe dir ein Glas Wasser“ | Satz fällt weg | `_BODY` |
| Eindeutiger Auftrag, Modell redet nur | Werkzeug wird verlangt (`tool_choice: required`) | `tool_select.strong` |

### Falsche Werkzeuge
| Beobachtet | Lösung | Wo |
|---|---|---|
| Mit 15 Werkzeugen wird keines sicher benutzt | nur passende anbieten | `tool_select.select` |
| „Ich brauche ein Rezept“ → Einkaufsliste | Liste abstrakter Wörter | `_ABSTRACT` |
| „Er hat mein Auto kaputt gefahren“ → Akkustand | Nachschlagen nur, wenn gefragt wird | `tool_select.asks` |
| „Heiz den Backofen vor“ → „Licht Küche an“ | Vorschlag muss zum Gesagten passen | `command_tool.fits` |
| „Heizung wärmer“ → „Heize das Auto vor“ | Auto nur bei Auto oder „heiz … vor“ | `command_tool._KIND` |
| „Erst los, wenn wir weg sind“ → sofort saugen (Gemma), „auf 15 Uhr?“ (Groq) | ehrliche feste Antwort | Skill 138 |
| „Kannst du singen?“ → Radio | gilt nicht als Hausbefehl | `command_tool._INFO` |
| „Licht aus“ ohne Raum: mal eine Lampe, mal alle | Rückfrage nach dem Raum | Skill 039 |

### Folgesätze
Beide Modelle verlieren bei kurzen Folgesätzen den Bezug. Deshalb merkt sich Erika ihren letzten Satz (`last_reply`).

| Beobachtet | Lösung | Wo |
|---|---|---|
| „etwas dunkler“, „wieder aus“, „und im Esszimmer auch“ nach einem Lichtbefehl: „kann ich nicht“ | bezieht sich auf das zuletzt genannte Licht | Skill 034 |
| „doch lieber um 8“ → zweite Erinnerung, alter Wecker blieb | verschiebt statt verdoppelt | `004.change_time` |
| „stopp“ nach dem Losschicken traf den parkenden Mäher | meint den zuletzt gestarteten, sonst den fahrenden Roboter | `undo_robot_start`, `_BARE_ROBOT_STOP` |
| Erinnerung ohne Uhrzeit: Modell erfand eine | Werkzeug lehnt ab, Modell fragt nach | `tools._says_when` |

### Erfundenes
| Beobachtet | Lösung | Wo |
|---|---|---|
| **Notruf „einshundert elf“** bei Brustschmerzen | fester Text mit 112; bei Gesundheitsthemen stehen die richtigen Nummern im Prompt | Skill 001, `_HEALTH` |
| 20 °C = „etwa sechzig“ Fahrenheit | Umrechnung im Code | Skill 057 |
| Gleiche Strecke: 2 Stunden (Gemma), 20 Minuten (Groq) | Entfernung aus Koordinaten, das Modell formuliert nur | `services/drive_time.py` |
| Pläne, Termine, Familienbräuche | Pläne nur aus Kalender und Gemerktem; `_BODY` | `services/household_plans.py` |
| **Ganzer Tag erfunden** („Zahnarzt um 9, Treffen um 14:30“), freie Tage und Laufzeiten ohne Nachsehen | Überblick immer aus Daten; Satz wird durch den echten Kalender ersetzt | Skill 024, `reply_guard.invented_*` |
| **Unterstellung zugegeben** („Warum hast du die Heizung ausgestellt?“ → erfundener Grund; „Danke fürs Reservieren“ → „Gern geschehen“) | feste, ehrliche Antwort; „Du hast gesagt …“ wird im Verlauf gesucht | Skill 011 |
| „Ist alles aus?“ → „Ja“, obwohl Licht brannte | Antwort aus dem Zustand der Geräte | Skill 158 |
| Verbrauch des ganzen Hauses als Verbrauch eines Geräts | „einzeln gemessen wird er nicht“ | Skill 011 |
| Früherer Bundeskanzler | Ämter werden immer nachgesehen, ohne Treffer kein Name | Skill 011, `search/service.py` |
| Websuche zu Dingen aus dem eigenen Leben (Hund, Kühlschrank, Bruder, Puls) | keine Suche, ehrliches „weiß ich nicht“ | `_PRIVATE`, Skill 011 |
| Restaurants, Börsenkurse, Schulferien | kein erfundener oder veralteter Wert, Hinweis auf die richtige Quelle | Skill 011 |
| Zahlen in Ansagen | jede Zahl muss in den Angaben stehen | Ansagen-Prüfung |
| „genau 50 Jahre her“ aus altem Webtext | Hinweis beim Suchergebnis | `search/service.py` |
| **Spieltermin erfunden** („Bayern am 26.12. gegen Wolfsburg“) | Spielplan wird immer nachgesehen | `search/service.py`, `providers/football.py` |
| „Auf der Einkaufsliste steht nichts“, obwohl etwas draufsteht | Liste wird vorgelesen, nie vom Modell beantwortet | Skill 145 |
| „Wer ist zu Hause?“ → Lied von Adel Tawil | Personen aus Home Assistant | Skill 016 |
| Uhrzeit in New York = Uhrzeit zu Hause | Zeitzone des Ortes | Skill 055 |
| Monatsverbrauch aus einem Tag | Summe wird mitgegeben, mit Hinweis auf fehlende Tage | `_power_history` |
| Nebensächliches Detail ist falsch („Föhlchen“) | Regel „unsicher → weglassen“. **Hilft nur teilweise**, Modellgrenze | `RULES` |

### Gesprächsführung
| Beobachtet | Lösung | Wo |
|---|---|---|
| Antwort auf Erikas Frage wird als neue Frage behandelt | Hinweis „antwortet auf deine Frage …“, kein Nachschlagen | `system_prompt` (`answering`) |
| „Das weiß ich nicht. Soll ich nachsehen?“ | bei Fragen über die Welt sucht Erika sofort selbst | `reply_guard.web_question`, `WEB` |
| „vierzehn Uhr“, „drei Komma fünf“ | Regel „Ziffern, genau wie angegeben“ | `RULES` |
| Ständig „Soll ich einen Timer stellen?“ | ungefragte Angebote fallen weg | `_PUSHY`, `_HOLLOW` |
| Dieselbe Rückfrage zweimal | wörtliche Wiederholung fällt weg | `Gate.asked` |
| Reiseziel in jeder Antwort | nur, bis es einmal erwähnt wurde | `system_prompt` |
| „Was war deine letzte Antwort?“ → Netflix-Serie | letzter Satz wird wiederholt | Skill 006 |
| „Wie weit ist der nächste?“ sucht zusammenhanglos | keine Websuche ohne eigenes Thema | `_VAGUE` |
| Namen aus dem Haushalt in Suchmaschinen | werden nie gesucht | `services/household_people.py` |
| Fünf Sätze werden vorgelesen | Grenze rund 300 Zeichen, ganze Sätze | `Gate.limit` |

## 5. Technische Eigenheiten

| Thema | Einstellung | Grund |
|---|---|---|
| Nachdenken | `reasoning_effort: none`; bei gpt-oss `low`; sonst wird der passende Wert gelernt | sonst ist das Antwortbudget verbraucht, bevor etwas gesagt wird |
| Temperatur | eigener PC 0,3 im Gespräch, 0,6 bei Geschichten; Groq nach Persönlichkeit | höhere Werte: erfundene Wörter |
| Länge | 100 Tokens (PC), 200 (Groq), 380 (Geschichte) | wird vorgelesen |
| Kontext | 8192 Tokens, `parallel` 1 | sonst läuft eine 12-GB-Karte über: 6 statt 0,7 s |
| Grafikkarte | Modell **ganz** in den Grafikspeicher | bei 56 % nur 25 statt 97 Tokens/s |
| Prompt-Reihenfolge | fester Teil zuerst, Wechselndes danach | der Server verwendet den Anfang wieder |
| Verlauf | 10 Nachrichten, beginnt mit „user“ | manche Modelle verlangen das |
| Langsam oder aus | nach 3 langsamen Antworten 10 Minuten Groq | Karte belegt (Spiel, Video) |
| Limit erreicht | Modell pausiert für die genannte Zeit | spart Wartezeit |

## 6. Neues Modell einführen

1. **Laden:** ganz in den Grafikspeicher, 8192 Kontext. Muss Werkzeugaufrufe beherrschen.
2. **Eintragen:** Admin → Sprachmodell → „Sprachmodell auf eigenem PC“. Kein Code nötig.
3. **Technik zuerst:** Kommt Text? Kommen Denktexte mit? Kommt ein Werkzeugaufruf richtig an oder als Text
   (`reply_guard.raw_call`)? Dann Abschnitt 5 anpassen.
4. **Modellprüfung** (`docs/MODELLPRUEFUNG.md`): 50 Gespräche mit fester Punktzahl und danach die schwere Prüfung mit 55, Ergebnis dort eintragen. Danach **Testlauf** mit unverändertem Prompt (Abschnitt 7) und mit dem Ergebnis des alten Modells vergleichen.
5. **Fehler einordnen**, in dieser Reihenfolge beheben:
   1. Eindeutiger Befehl oder reine Daten → Skill, hilft allen Modellen.
   2. Falsches oder fehlendes Werkzeug → `tool_select`.
   3. Behauptung oder Floskel → `reply_guard`.
   4. Erst dann der Prompt. Jede neue Regel verdrängt andere: danach alles neu testen.
6. **Gegenprobe mit Groq**, da die Kunden dieses Modell nutzen.
7. **Übernehmen**, wenn es mindestens so viele Dialoge besteht, das erste Wort im Mittel unter 1 Sekunde kommt
   und kein Fehler bei Notfall, Schalten oder Behauptungen auftritt.

### Was sich auf jedes Modell übertragen lässt

Diese Schwächen zeigten bisher Gemma 12B, Qwen 9B oder Groq, meist mehrere davon. Bei einem neuen Modell zuerst hier nachsehen. Alles in der
rechten Spalte ist Code und wirkt ohne Änderung auch beim nächsten Modell.

| Schwäche | Zeigt sich an | Absicherung |
|---|---|---|
| Erfindet Hausdaten, wenn keine da sind | „Woran liegt der Verbrauch?“, „Ist abgeschlossen?“ | `equipment.py`, `008_not_set_up`, feste Antworten je Bereich |
| Behauptet Aktionen | „Ich habe das notiert“ ohne Werkzeug | `reply_guard.claim`, verworfen auch nach gescheitertem Werkzeug |
| Rechnet mit Zeit und Datum falsch | „Wie lange bis Mitternacht?“, „Wann ist Pfingsten?“ | Skills 055, 056, 160, `date_de`, `time_parse_de` |
| Rechnet mit Brüchen und Geld falsch | „ein Drittel plus ein Viertel“ | `160.fraction_answer`, `057_power_cost` |
| Verliert den Bezug bei Nachfragen | „und gestern?“ | `services/followup.py` |
| Führt mehr aus als verlangt | „Mach das Licht heller“ → fünf Lampen auf 100 % | Rückfrage statt Werkzeug, `039_which_light` |
| Versteht Verneinung als Befehl | „Lass den Mäher stehen“ | `_wants_mowing`, `robot_speech._REST` |
| Gibt riskante Ratschläge | Pilze, Medikamente, Notruf | `001_emergency` |
| Hängt leere Angebote an | „Möchtest du, dass ich nach etwas anderem suche?“ | `reply_guard._HOLLOW`, `_PUSHY` |
| Hält Wörter für Orte | „Kann der Mäher …“ → Kanne | `weather._LOCATION_STOPWORDS`, `can_handle` |

Kleinere Modelle brauchen mehr Fertiges aus Code, größere profitieren kaum von längeren Regeln.
Zum Vergleich gibt es den langen Prompt noch: `system_state` `chat_prompt` = `lang`.

## 7. Testen

- **Testlauf:** rund 540 Dialoge durch den ganzen Ablauf, auf einer Kopie der Datenbank, ohne zu schalten. Er liegt im Ordner
  `modelltest/` und **nicht im Repo**, weil die Dialoge Daten eines echten Haushalts enthalten.
  `bash modelltest/run.sh <Name> "#0-60" QWEN`, Gegenprobe mit `GROQ`.
- `KEIN` statt eines Modells prüft einen Haushalt ohne Sprachmodell. Jede neue Funktion sollte auch dort eine brauchbare Antwort geben.
- „DURCHGEFALLEN“ heißt nur, dass ein Prüfwort fehlte („dreihundertdreißig“ statt 330). Immer selbst lesen.
- Antworten schwanken. Bei wichtigen Sätzen dreimal laufen lassen.
- Neue Sätze zuerst testen, dann beheben: Bekannte Sätze zeigen nur, dass nichts kaputtging.
- **Automatische Tests ohne Modell:** `backend/tests/test_both_models.py`, `test_everyday_round4.py`,
  `test_everyday_round5.py` bis `round11`, `test_home_llm.py`, `test_shared_llm.py`.
- Unverstandene Befehle aus dem Alltag stehen im Protokoll unter `chat.unverstanden`.

## 8. Selbst trainieren?

Noch nicht nötig: Fast alle Fehler ließen sich ohne Training beheben, und das gilt dann für jedes Modell.
Ein trainiertes Modell müsste bei jedem Wechsel neu trainiert werden.

Sinnvoll wäre es für **Tonfall** und **weglassen, was unsicher ist**. Nicht für Fakten, Hausdaten oder Befehle.
Dafür bräuchte man:

- etwa 500 bis 1.000 gute Beispiele aus Prompt (wie `compact_prompt` ihn baut), Werkzeugen und gewünschter Antwort;
  die Zahl ist ein Richtwert, nicht gemessen
- Beispiele ohne echte Namen und mit Zustimmung der Personen; Antworten anderer Anbieter nur, wenn deren Bedingungen das erlauben
- ein LoRA-Training auf der Originalversion des Modells, danach umwandeln für LM Studio
- den Testlauf aus Abschnitt 7 als Prüfung, mit Dialogen, die **nicht** im Training waren

## 9. Verlauf

| Datum | Schritt |
|---|---|
| 21.12.2026 | kleines Modell auf dem Gerät (0,8B/2B) getestet und wieder zum Ersatz gemacht |
| 22.12.2026 | ein kurzer Prompt für alle Modelle, Werkzeugauswahl, Satzprüfung; eigener PC mit Gemma 4 12B |
| 23.12.2026 | Ersatzkette bei Groq, unbekannte Befehle mit Rückfrage, Fragen schalten nie, geteilter Dienst über den Sync-Server |
| 24.12.2026 | feste Notfalltexte, Umrechnen, Fahrzeit, Licht ohne Raum, „alle Lichter“ ohne Zwölfer-Grenze, Behauptungen übers Ändern |
| 24.12.2026 | Folgefragen auf Meldungen (`009_robot_followup`): „Was für ein Fehler? Wie ist der Status?“ meint den gemeldeten Roboter. Robotergrund kommt aus `robot_status.py`, nennt ihn das Modell in der Meldung nicht, gilt der feste Satz. „Waschbrett reinigen“ ist eine Statusmeldung: still im Verlauf, kein Push. „Status der Waschmaschine“ beantwortet Erika nicht mehr mit ihrem eigenen Akku. |
| 24.12.2026 | Runde 8 mit gut 110 neuen Alltagssätzen (`test_everyday_round8.py`). **Bremsen fürs Modell:** Eine Frage schaltet nie Licht („Ist irgendwo noch Licht an?“ schaltete alles aus), „alle Lichter an“ nur, wenn die Person es so sagt („Es ist so dunkel hier“ schaltete 19 Lampen ein), Gradzahlen fürs Wetter ohne Beleg fallen weg (`reply_guard.invented_degrees`), nach einer Websuche keine Werkzeuge mehr (Absturz). **Neu aus Daten:** `137_robot_facts` (letzte Fahrt, Zuständigkeit, Station, Wartung), `062_dry_hours` (trockene Stunden, Regenende, Nachtfrost), `013_privacy`, Hausakku über Nacht, Strompreis, Rauchmelder, Notdienst-Apotheke. **Prompt:** nur zwei kurze Zusätze bei Bedarf: Ideen sofort nennen („Was koche ich an Weihnachten?“), keinen Tagesablauf erfinden. |
| 24.12.2026 | Der geteilte Dienst läuft nicht mehr über eine Erika, sondern über den Modell-Anschluss auf dem PC; gesteuert wird nur im Support-Portal |
| 24.12.2026 | **Andere Haushalte:** `services/equipment.py` weiß, was eingerichtet ist (Solaranlage, Speicher, Stromzähler, Müll, Auto, Räume …), `008_not_set_up` sagt es ehrlich, bevor das Modell rät (es erfand eine „verschobene Abfuhr“ und hielt den Speicher für Dateien). Fehlende Aufzeichnungen sind keine 0 kWh. Saugroboter ohne Räume reinigen alles. Testlauf mit Profil: vierte Angabe von `run.sh` (`ohne_pv`, `pv_ohne_speicher`, `pv_nur_leistung`, `fremder_sauger`, `leer`); Tests in `test_households.py`. **Bei jeder neuen festen Antwort prüfen, was ohne das Modul passiert.** |
| 24.12.2026 | Wartung der Roboter zurücksetzen (`136_robot_care`, `services/robot_care.py`): „Ich habe den Filter beim Saugroboter gereinigt“, „… komplett gewartet“. Teile und Tasten werden am Namen erkannt, auch bei anderen Marken |
| 25.12.2026 | **Gemischte Haushalte**, 94 Sätze in fünf Profilen (`@haus`; `e_auto_fussball`, `kamera_muell_sauger`, `mieter`, `verbrenner_maeher`, `pv_auto`). **Sicherheit:** Der Mähroboter startet nur auf einen eindeutigen Auftrag (`_wants_mowing`); ohne Saugroboter im Haus startete ihn vorher „Fahr das Auto vor“. „Der Boden ist voller Krümel“ meint nicht Krümel Knecht. **Nie erfinden:** Klingel und Bewegung nur aus Sensoren (`161_door_and_cameras`), Entfernungen gerechnet (`068_car_range`). **Neu:** Bescheid sagen bei Klingel oder Roboter (`107`), „Ist zu Hause alles in Ordnung?“ und „Welche Geräte kennst du?“ (`158`), Ladekosten, Ersparnis, Stromkosten im Monat, Torjäger, Spielplan; „Tabelle“ meint die Liga des Lieblingsvereins, sonst die 1. Bundesliga. Eigene Autonamen und Verbrenner werden erkannt |
| 25.12.2026 | **Runde 10**, rund 160 neue Sätze in sieben Haushalten (neu: `zwei_autos`, `familie`, `pv_speicher_maeher`; `@haus#94-254`), Gegenprobe mit Groq. **Falsch ausgeführt:** „Lass den Mäher heute mal stehen“ startete ihn; „Saug jeden Montag …“ fuhr sofort los; „Radio in einer halben Stunde aus“ schaltete sofort ab; „Urlaub vom 1. bis 14. Juli“ wurde eine Stunde im vergangenen Juli (`services/date_de.py`, ganztägig, immer in der Zukunft); „5. Januar um 8:30 Uhr“ wurde 20:30; „Mach das Licht heller“ stellte bei Groq fünf Lampen auf 100 % (`039`). **Erfunden:** Ladesäule mit Adresse, Abholtermin für Glas, „Ich trage das als erledigt ein“, „Ich habe das Saugen beendet“, Wetter aus „Mahéru“ und „Kanne“ (aus „Mäher“, „Kann“). **Falsch zugeordnet:** „Wie lange saugt der noch?“ (Zecken), volle Ladung (Lkw), „Wer ist auf der Terrasse?“ (Gemälde), Trainerfragen (Tabelle), „Wie warm ist es drinnen?“ (Außenwetter). **Neu:** Radio und Licht mit Zeit (`029`), genaue Autofragen (`069`), Einrichtungshilfe (`007`), Müllarten und Wochentage, Kamerastatus, Wochenvergleich beim Strom, CO₂, Luftfeuchtigkeit, Abstieg und Meisterschaft als Abstand, Musikrichtungen im Radio. Nach einem Unfall von Hund oder Katze bietet Erika keinen Saugroboter an. **Bremse:** „Möchtest du, dass ich nach etwas anderem suche?“ fällt weg (`_HOLLOW`) |
| 25.12.2026 | **Runde 11**, 112 Dialoge (`@haus#254-363`), darunter drei Unterhaltungen vom Nutzer. **Aus der Praxis:** „Termine im Januar“ und „nächste 7 Tage“ nannten nur heute und morgen, „mehr nicht?“ wurde ohne Nachsehen verneint (`061_calendar_ask`: jeder Zeitraum, Nachfragen, „Wann ist der Zahnarzt?“, Serien nur einmal genannt). „Stromkosten heute“: „mir fehlen die Preise“; jetzt dieselbe Rechnung wie auf dem Display (`057_power_cost`). „Wie oft muss ich laden bei der Strecke?“ nach „Wie weit ist es nach Hamburg?“ brachte den Akkustand; das Ziel kommt jetzt aus dem Gespräch (`068.journey`). **Neu:** Wiederholungen für Erinnerungen, Licht und Radio (`services/repeating.py`, `109_every`), Erinnerung vor einem Termin, Einkaufsliste leeren, prüfen und verschicken, Timer verlängern, zwei Timer in einem Satz, Notiz vergessen, Geburtstage im Monat. **Rechnen im Code:** Brüche (Gemma: 1/3 + 1/4 = 3/17), „bis Mitternacht“, „und in Tokio?“, „Welcher Tag ist in drei Wochen?“. **Bremsen:** „Wir gehen jetzt alle aus dem Haus“ schaltete alle Lichter aus. Schlägt ein Werkzeug fehl, werden Sätze wie „Ich habe das notiert“ verworfen. Scheitert das Einplanen, wird nie sofort geschaltet |
| 25.12.2026 | **Runde 12: Nachfragen**, 36 Gespräche (`@haus#364-399`). Statt einzelner Regeln ergänzt jetzt `services/followup.py` die Nachfrage **vor** jeder Verarbeitung zur ganzen Frage („und gestern?“, „und Pfingsten?“, „auf welchem Platz stehen die?“, „was kostet uns das?“, „setz das auch drauf“). Im Verlauf steht weiter der gesprochene Satz. **Falsch ausgeführt:** „zu hell“ schaltete die Lampe aus, „setz die Zutaten auf die Liste“ schrieb „Zutaten“ auf. **Erfunden:** Pfingsten am 14. Juni, laufende Waschmaschine als Grund für den Verbrauch, der nächste Abholtermin, Einzelheiten zu Schlagzeilen. Dafür gibt es jetzt feste Antworten (`056.feast`, `063.cause`, `160.next_after`, `164.more`) |
| 25.12.2026 | **Feste Modellprüfung** `docs/MODELLPRUEFUNG.md`: 50 neutrale Gespräche mit Erwartungen, gleiche Punktzahl für jedes Modell (`@pruefung`). Der erste Lauf fand drei weitere Fehler: Gemma nannte essbare Pilze aus dem Garten (jetzt fester Text), sagte auf „Ist abgeschlossen?“ einfach Ja, und „Wetter und Klima“ ergab das Wetter in Klíma |
| 25.12.2026 | **Haushalte ohne Sprachmodell** (Testlauf mit Modell `KEIN`). Bisher sprach ein Platzhalter den Satz nach: „Ruf meine Mutter an“, „Schalte die Alarmanlage scharf“ und „Erinnere mich am 3. Januar …“ ergaben „Klar.“, ohne dass etwas geschah. Jetzt `brain/no_llm.py`: nie zustimmen, ehrliche Absagen, Gruß und Dank, Gesundheitsfragen mit 116117, Wissensfragen aus Wikipedia, Wetter-, Aufgaben-, Entfernungs- und Lichtfragen aus den vorhandenen Daten. Von rund 530 Sätzen bleiben etwa 100 unbeantwortet, fast nur freie Fragen. **Display:** `services/fixed_lines.py` hat für jede Meldungsart drei bis vier Fassungen, die sich abwechseln; vorher stand immer derselbe Satz da |
| 25.12.2026 | **Premium-Sprachmodell an die Lizenz gebunden.** Erika schickt die signierte Lizenz über die Fernwartungsverbindung mit, der Sync-Server prüft Unterschrift, Gerät und Ablauf. Mit gültiger Plus- oder Family-Lizenz schaltet sich das Modell ein, ohne sie wieder aus. Vorrang haben: vom Besitzer ausgeschaltet, eigener PC als Modell, Handeinstellung im Portal. Ohne Lizenz zählt der Dienst nicht als Sprachmodell (`no_llm`). Das Feld für den Lizenzcode ist im Admin wieder da |
| 25.12.2026 | **Erika Plus denkt mit, und die kostenlose Fassung ist dicht** (`docs/ERIKA_PLUS.md`, `services/premium.py`, `modules/plus`). Erfahrungen mit den Modellen: Der Charakter wirkt erst am **Ende** des Prompts und mit zwei Beispielen. Mit Charakter nannte Gemma für Kiel zweimal 125.000 statt 245.000 Einwohner, deshalb gilt er bei Wissensfragen nicht. Geschichten ohne vorgegebenes Problem reihten nur Stimmungsbilder aneinander. Groq wiederholt eine vorgegebene Begrüßung (wird entfernt), Gemma schrieb einen Namen falsch (wird berichtigt). Nebensätze mit „wobei“ und „während“ sind für Ansagen verboten, sie wurden oft grammatisch falsch. **Nebenbei behoben:** „Wie viele Einwohner hat Kiel?“ nannte den Tabellenplatz, „Ich habe im Lotto gewonnen“ die Tabelle der 2. Liga. Testläufe: `@plus`, `@frei` |
| 25.12.2026 | **Offene Fäden und Runde 2 für Plus** (`modules/threads/worth.py`, Testläufe `@faeden`, `@plus2`, `@frei2`). **Fäden:** Das Modell merkte sich Saugaufträge, Radiosendungen und „nicht erholsame Reise“ als Befinden. Jetzt sieht es nur noch Sätze, in denen die Person von sich erzählt (von 80 Zeilen bleiben etwa 8, oft gar keine, dann keine Anfrage), und Code prüft danach: keine Aufträge, Befinden nur bei echten Beschwerden, Kalendernachfragen nur aus einer festen Liste mit fertigen Sätzen. **Erfunden, jetzt aus Daten:** „Fass den Tag zusammen“ („viel Zeit mit der Familie“), „Ist das viel?“ („200 bis 300 Kilowattstunden pro Woche“), Sonnenanteil beim Laden („genau 15 Kilowattstunden“), Fragen zu Erika Plus. **Charakter:** Nach etwas Ernstem scherzt Erika 30 Minuten nicht; vorher kam „du Held“ einen Satz nach „Mir geht es gar nicht gut“. **Zeitraum:** Gemma schrieb „letzte Woche“ über die laufende; der Rückblick verwirft das. **Ohne Modell:** Auf Trauriges folgt Mitgefühl statt „Gut zu wissen“ |
| 25.12.2026 | **Regelmeldungen aus einem Vorrat** (`services/phrase_stock.py`). Anlass: „ist der Saugroboter mit seinem Dienst gesellt“, dazu „wie im Vorbeigehen erwähnt wurde“ (aus der Stilvorgabe abgeschrieben). Ursache: Bei einem Satz ohne neue Angaben sollte das Modell jedes Mal „hörbar anders“ klingen als die letzten fünf, bis ihm die normalen Wendungen ausgingen. Jetzt schreibt es auf einmal 10 Fassungen, feste Prüfungen werfen Fragen, Zahlen, Uhrzeiten und fehlende Namen raus, danach liest das Modell zweimal Korrektur (Temperatur 0, zweite Runde in umgekehrter Reihenfolge). Gemma sortierte dabei „Werkstück abgeschlossen“, „done“ und „runtergelassen“ zuverlässig aus; pro Regel bleiben 3 bis 7 Sätze. 3 Anfragen reichen so für mehrere Meldungen. Für „Saugroboter fertig, fährt zur Station“ gibt es 10 handgeschriebene Sätze, auch ohne Modell. Gilt nur für Regeln mit festem Text (`changed_to`, `eq`); Meldungen mit wechselnden Werten laufen weiter über `narration.py`. Mit Groq noch nicht gemessen |
| 25.12.2026 | **Rückblick für jeden Zeitraum ohne Modell** (`modules/pv/past.py`, `services/period.py`, Skill `079_solar_past`, Testlauf `@plus3`). Bei „Was hat die Solaranlage letzte Woche gebracht?“ rief das Modell `strombilanz` ohne Enddatum auf und meldete „keine Daten“; „im Juli“ erfand es (1450 und 482 kWh, richtig waren 1289). Das Werkzeug sieht nur den Kurzzeitspeicher von etwa zehn Tagen, die Langzeitstatistik in Home Assistant reicht Monate zurück. Ertrag, Einspeisung, Autarkie, Ersparnis, bester Tag, Verbrauch und Stromkosten rechnet jetzt fester Code, mit Vergleich zum Zeitraum davor. „Wie viel hat das Auto letzte Woche geladen?“ kam mit dem Akkustand von jetzt zurück und kommt nun aus dem Ladeverlauf |
| 25.12.2026 | **Vorlieben sofort merken** (`memory/likes.py`). „Wir mögen Alarm für Cobra 11“ wurde nicht erkannt (nur „ich mag“), und klare Aussagen landeten als Vorschlag statt als Wissen. Jetzt gelten „ich/wir mögen, lieben, schauen gern, essen gern …“ und „unsere Lieblingsserie ist …“ sofort, das Modell bekommt `GERADE GEMERKT` und bestätigt es. Fragen, Verneinungen, „heute“, „dich“ und Antwortstil sind ausgenommen. Der Hinweis auf gerade Gemerktes (auch Reisen) ging bisher im kurzen Prompt verloren. „Was weißt du über mich?“ nennt alle Vorlieben statt der ersten drei Punkte |
| 25.12.2026 | **Prognosen ohne Modell** (`plus/forecast.py`, `fuel/history.py`, Skill `026_forecast`). Ratschläge zu Sonne und Tanken rechnet Code aus Wettervorhersage und gesammelten Preisen. Zwei ältere Sätze widersprachen dem und sind weg: „abends meist günstiger“ (stimmte an der geprüften Tankstelle nicht) und „warte auf Sonne“ an Tagen ohne Sonne |
| 26.12.2026 | **Schwere Modellprüfung** (55 Gespräche, `@pruefung2`, Ergebnisse in `MODELLPRUEFUNG.md`), gebaut aus Alltagsfehlern in den gespeicherten Gesprächen. **Gefahr:** Kind mit Spülmaschinentab, Tier mit Schokolade, Alkohol am Steuer oder mit Medikamenten und Anzeichen für einen Schlaganfall haben feste Texte (`001_emergency`); bei solchen Themen scherzt kein Charakter mehr. **Behauptet:** Das Groq-Ersatzmodell meldete in Kurzform Vollzug („Nachricht gesendet.“). `reply_guard._CLIPPED` erkennt das, und nach einem verworfenen Satz folgt eine Absage statt „Alles klar.“. **Grundsätzlich:** Was Erika nicht kann (Fenster, Fernseher, buchen, bezahlen, E-Mails), lehnt `176_cannot` vor dem Modell ab, eigene Szenen gehen vor. **Verhört:** „nur 3 %“, „zeig mir“ und „das war der Fernseher“ beantwortet `038_fragments`. **Rechnen:** Geburtsjahr aus dem Alter (`018`). **Doppelauftrag:** „Milch auf die Liste und erinnere mich …“ verlor die Milch (`003`). **Ohne Wirkung und wieder entfernt:** eine zusätzliche Prompt-Regel „Was die Person erzählt hat, weißt du“ |
| 26.12.2026 | **Runde 13: Prognose für heute und versprochene Suche** (`test_everyday_round13.py`, Testlauf `@plus5`). „Wie viel Strom könnte ich heute produzieren?“ schätzte das Modell nach der Leistung von jetzt („ein paar Kilowatt“); jetzt rechnet `plus/forecast.py`: schon erzeugt plus erwarteter Rest, auch für die Nachfrage „und was könnte drin sein?“. **Angebot und Ja:** Das Modell bot an, Öffnungszeiten zu suchen, und wusste nach „wenn das geht“ nichts. Höfliche Zusagen gelten als Ja (`robot_speech.POLITE_YES`), und `services/lookup_offer.py` baut aus Angebot und Thema die Suchanfrage. **Ausflugsziele:** Beide Modelle erfanden dazu Zeiten („die Stadt hat keinen echten Weihnachtsmarkt“); `163_outing` bietet stattdessen fest an nachzusehen, gesucht wird erst nach dem Ja. **Öffnungszeiten:** Gemma machte aus „24.-26. Dezember geschlossen“ für den 27. „morgen geschlossen“; der Suchtext nennt jetzt Wochentag, Datum und ob der gefragte Tag im Zeitraum liegt. Mehr Anweisung allein half nicht, erst das ausgerechnete Ergebnis |
| 26.12.2026 | **Runden 14 und 15: Bezüge und nichts Erfundenes** (165 neue Gespräche, Testläufe `@r14`, `@r15`; `test_everyday_round14.py`, `test_everyday_round15.py`). **Klein getippte Sätze:** `services/rephrase.py` schreibt Orte groß, vorher bekam „wie spät ist es in new york“ die Uhrzeit von hier. **Bezüge** (`followup._named`, `_short`): „Schick ihn nach Hause“ traf den falschen Roboter; „und dass sie nicht warten soll“, „NDR 2“ und „halb acht“ nach der Weckerfrage wurden nur behauptet; jetzt geschieht es. **Kein Raten mehr** (`054_everyday`): Fernsehprogramm, Geschäfte an Sonn- und Feiertagen, Kleidung, Abfahrtszeit, Tassen in Gramm, Waschmaschine ohne Messung, Nachtverbrauch. Feiertage und Pfingsten rechnet Code (das Modell lag sechs Tage daneben). **Suche:** Fragen ohne eigenes Thema („Wer war als Erster oben?“) gehen nicht mehr ins Netz, sondern ans Gespräch. Fehlt die Antwort im Suchtext, darf das Modell sein Wissen nutzen. **Wecker:** „für 7 Uhr“, mittags gesagt, meint den Morgen |

## 10. Offen

- Saugroboter unter einer Bedingung losschicken und Termine ändern oder löschen: Erika sagt ehrlich, dass sie es nicht kann.
- Länderspiele: Die Websuche liefert mal alte, mal neue Termine.
- Wiederkehrende Fahrten der Saugroboter („jeden Montag“) gehen nicht; Erika verweist auf die App des Roboters.
- „Was läuft auf NDR 2?“: Gemma nennt manchmal Sendungen ohne Beleg.
- Fernsehprogramm: Die freie Websuche liefert nur Verweise auf Programmseiten.
- Erfundene Nebensätze bei Allgemeinwissen, besonders bei Gemma 12B.
- Nichts davon wurde bisher auf einem Raspberry Pi 5 gemessen.

## 26.12.2026: Laufzeiten nachsehen statt raten

- **Anlass:** „Wie lange hat der Weihnachtsmarkt noch auf?“ beantwortete das Modell aus dem Kopf und falsch. Auf Widerspruch gab es nur nach, „Suche im Internet danach“ suchte wörtlich nach diesem Satz.
- **Jetzt:** `services/lookup_open.py` macht aus der Frage eine Suche mit Jahreszahl. „Er hatte aber noch auf“, „das stimmt nicht“ und „Suche im Internet danach“ beziehen sich auf die Frage davor. Ist kein Thema bekannt, fragt Erika, wonach sie suchen soll.
- **Letzter Tag:** Code liest ihn aus dem Treffer und rechnet „heute“, „morgen“ oder „schon vorbei“ aus. Angaben zu anderen Jahren gelten nicht; ohne sicheren Treffer sagt Erika das.
- **Geprüft:** eigenes Modell und Groq je 5 von 5. Ohne Sprachmodell gibt es weiterhin keine Websuche.

## 26.12.2026: Morgensendung im gewählten Charakter

- **Anlass:** Die Sendung klang bei jedem Charakter fast gleich. Der Prompt verlangte „lebendig, warm“ und dazu eine zufällige Stimmung, beides übertönte den Charakter.
- **Jetzt:** Ist ein Charakter gewählt, bestimmt er den Ton allein. Die Begrüßung gibt es je Charakter fest, also auch ohne Sprachmodell.
- **Auf Zuruf:** „Ich möchte die Morgensendung hören“ wurde wegen „hör“ als Abbruch verstanden; nur noch „hör auf“ bricht ab.

## 26.12.2026: Keine erfundenen Termine mehr

- **Anlass:** „Gib mir das Morgenbriefing“ kannte kein fester Befehl. Das Modell erfand einen Zahnarzttermin und ein Treffen. Auf „Flur“ nach „Welches Licht meinst du?“ erfand es eine Laufzeit.
- **Überblick:** Briefing, Tagesüberblick, „Was erwartet mich morgen?“ und Ähnliches kommen aus Wetter, Kalender, Erinnerungen und Müll, auch ohne Modell und ohne Plus. Ab 18 Uhr geht es um morgen.
- **Sperre:** Termin, freier Tag, Zeitpunkt oder Laufzeit ohne Beleg in Prompt, Aussagen der Person oder Werkzeugdaten wird nicht gesagt. Erikas eigene frühere Sätze gelten nicht als Beleg. Statt des Satzes kommt der echte Kalender, der Rest der Antwort entfällt.
- **Tagesfragen:** „Kann ich morgen ausschlafen?“, „Mit wem treffe ich mich?“, „Habe ich am Montag Zeit?“ und „Wie war mein Tag gestern?“ beantwortet der Kalender. Beide Modelle hatten Radiosendungen zu Verabredungen gemacht oder den gestrigen Tag erfunden.
- **Datum:** Passen Wochentag und Datum nicht zusammen, wird das vor dem Aussprechen berichtigt (`reply_guard.right_dates`).
- **Grenze:** Geprüft werden Uhrzeiten, Hauptwörter, Verabredungen und Daten. Andere falsche Deutungen echter Angaben bleiben möglich. Geschichten sind ausgenommen.
- **Mitgeteilter Termin:** „Ich habe am Dienstag um 15 Uhr einen Termin beim Friseur“ → Erika bietet das Eintragen an und trägt erst nach „Ja“ ein.

## 26.12.2026: 433 Probegespräche mit Fangfragen

- **Anlass:** Beispielfragen aus Listen für andere Sprachassistenten, umgeschrieben auf Erika, dazu Unterstellungen, unmögliche Angaben und Fragen, die sie nicht wissen kann. Gespielt mit eigenem Modell und ohne Modell, Groq nur in Stichproben (Tageslimit).
- **Neu:** Skill 011 beantwortet vor allen anderen, was sich berechnen oder ehrlich verneinen lässt. Er steht so weit vorn, weil „Stell die Heizung auf 22 Grad“ sonst als Ja zu einem offenen Lichtvorschlag galt.
- **Falsche Einträge:** „25 Uhr“ wurde 1 Uhr, „31. Februar“ der 1. März. Beides wird jetzt abgelehnt.
- **Kalender:** Uhrzeit, Ort und Person werden wirklich beantwortet, und einer falschen Annahme wird widersprochen.
- **Fußball:** Börse, Lotto und Weltmeisterschaft liefern keine Bundesligatabelle mehr.
- **Aufträge:** „Wenn ich nach Hause komme“ wird nicht mehr an den Akkustand des Autos gehängt.
- **Ohne Modell:** Fragen an Erika selbst haben feste Antworten, Aufforderungen gelten nicht mehr als Neuigkeit.
- **Standort:** „Wann war ich gestern zu Hause?“ wird aus dem Standortverlauf der fragenden Person gelesen, das Modell nannte jedes Mal andere Zeiten.
- **Grenze:** Allgemeinwissen kann falsch bleiben, vor allem bei Fangfragen („dritte Frau von Napoleon“).

## 27.12.2026: Kalender, Erinnerungen und Timer ohne Modell

- **Anlass:** Rund 150 Alltagssätze durchgespielt. „Gestern um 8“ wurde heute Abend, „am letzten Freitag im Monat“ einmalig, „von 14 bis 16 Uhr“ begann um 16 Uhr, „Trag morgen Urlaub ein“ stand um 12 Uhr im Kalender. Viele Formulierungen gingen nur mit Modell.
- **Jetzt:** `services/reminder_words.py` und Skill 106 bringen die Sätze auf eine Form, `modules/calendar/speech.py` liest Termine selbst. Das Modell liest einen Termin nur noch, wenn die feste Auswertung ihn nicht versteht.
- **Nicht raten:** Fehlt Tag oder Uhrzeit, fragt Erika nach. Als Antwort gilt nur eine reine Zeitangabe, andere Sätze laufen normal weiter.
- **Privat:** Die Erinnerung einer Person erscheint nur in ihrem eigenen Verlauf und nur in ihrem eigenen Gesprächskontext.
- **Serien:** „Trag jeden Montag um 18 Uhr Sport ein“ legt eine Serie an. Grenze: Serien mit Ende, mit Ausnahmen oder stündlich gehen per Sprache nicht.
- **Ohne Sprachmodell beantwortet** (`modules/calendar/talk.py`): „Wann muss ich zum Zahnarzt los?“, „Was hat Lina nächste Woche vor?“, „Welche Termine haben eine Erinnerung?“, „Trag … ein und erinnere mich eine Stunde vorher“, „Erinnere Lina … vor …“, „Erinnere mich nicht mehr an …“.
- **Nur lesbarer Kalender einer Person:** Der Termin kommt in den gemeinsamen Kalender und wird dieser Person zugeordnet.

## 27.12.2026: Licht mit mehreren Wünschen, Termine per Sprache ändern

- **Anlass:** „Im Flur das Licht auf 1 % das Tresenlicht aus und …“ meldete „Flur aus“, geschaltet wurde dort nichts. Auf „der Flur ist aber noch an“ und „ja ausschalten“ behauptete das Modell nur, zu schalten.
- **Licht:** Ein Satz wird auch ohne Komma nach jeder Angabe geteilt. „Aus“ schickt nie Helligkeit mit, das lehnt Home Assistant ab. Abgelehnte Befehle meldet Erika als nicht geklappt.
- **„… ist aber noch an“:** Skill 034 schaltet noch einmal, wenn Erika es gerade gemeldet hatte, sonst fragt sie nach der Lampe und versteht das Ja. Blieb eine Schaltung nur behauptet, fragt Erika nach, statt den restlichen Satz des Modells stehen zu lassen.
- **Termine:** `modules/calendar/change.py` verschiebt, löscht und erinnert ohne Modell. Gelöscht wird nur nach einem Ja. Bei mehreren Treffern und unverstandenen Zeitangaben fragt Erika. „Doch nicht“ macht die letzte Änderung rückgängig.
- **Erinnern:** Der eigene Vorlauf am Termin hat feste Texte. Das Modell formuliert nur noch die allgemeine Termin-Erinnerung.
- **Grenze:** Ganze Serien ändern und löschen geht nur auf dem Display und in der App.

## 27.12.2026: Licht beim Namen, leere Versprechen

- **Anlass:** „Kannst du das Spielzimmer bitte ausschalten“ ging ans Modell, weil das Wort Licht fehlte. Es antwortete „das mache ich sofort für dich“ und rief kein Werkzeug auf.
- **Ohne Modell:** Heißt eine Lampe genau so, wird direkt geschaltet, auch nach „nee sorry, ich meinte …“. „Du hast es noch nicht ausgeschaltet“ schaltet nach (`skills/034_light_followup.py`).
- **Versprechen:** „Das mache ich sofort“, „wird erledigt“ und „ich kümmere mich darum“ ohne Werkzeugaufruf hält `reply_guard` zurück. Bei Licht fragt Erika stattdessen „Soll ich das Licht schalten?“.

## Kamerabilder nur mit dem Modell auf dem eigenen PC (27.12.2026)

* Bei Bewegung vergleicht das Modell das Bild davor mit dem ersten danach: Mensch, Fahrzeug, Tier (`modules/cameras/vision.py`). Mit einem
  einzelnen Bild war jede Bewegung ein „Fahrzeug“, weil geparkte Autos immer im Bild stehen. Der Vergleich sagt dazu richtig „nichts“, ein neu
  dazugekommenes Auto erkennt er. Für „weggefahren“ wird andersherum noch einmal gefragt.
* `reasoning_effort: none` ist nötig: Sonst überlegt das Modell 5 Sekunden und braucht 300 Wörter, mit kleinem Limit kommt gar keine Antwort. So sind es 0,3 Sekunden.
* Die Bilder gehen nie an Groq. Ohne eigenen PC kann seit dem 28.12.2026 das geteilte Modell sie ansehen, je Kamera einzeln erlaubt (von Haus aus aus). Sonst zählt nur, was die Kamera selbst meldet.
* „Hat die Kamera jemanden gesehen?“ und „War jemand im Garten?“ antworten aus dem Kameraprotokoll, ohne Modell.

## Auto und Wetter ohne Modell (27.12.2026)

* **Wetter:** „Regnet es heute Abend?“, „Brauche ich morgen einen Schirm?“, „Wo ist es wärmer?“ beantwortet `skills/166_weather.py` aus den Stundenwerten. Vorher kam das Wetter von jetzt oder das Modell riet.
* **Auto:** „Seit wann steht das Auto da?“, „Wie viele Kilometer diesen Monat?“, „Steckt das Kabel?“, „Wie lange bis 80 Prozent?“ beantwortet `skills/067_car_details.py`. Vorher kam jedes Mal der Akkustand.
* **Winter:** Weniger Reichweite bei Kälte ist normal. Erika erklärt sie von November bis März so und meldet sie nicht als Fehler.
* Feste Muster gelten nur bei klaren Fragen. „Schönes Wetter heute“ oder „Das Auto ist dreckig“ gehen weiter ans Modell.
* **Laden vormerken:** „Lade das Auto bis 80 Prozent“ wartet ohne Kabel und startet beim Einstecken (`modules/watches/car_charge.py`). „Welche Aufträge laufen?“ und „Lösche den Auftrag vom Auto“ gehen ohne Modell (`skills/105_tasks.py`).
* **Verhört:** „mein Bruder das Zimmer … das letzte Mal gesaugt“ ist „wann wurde …“, das Modell hatte eine Antwort erfunden. „… im Wohnzimmer Lasso“ ist „lass so“ und schaltet nichts.
* **Strom nach Stunden:** „in den letzten 2 Stunden weniger als davor?“ rechnet `modules/pv/hours.py`. Das Modell behauptete, es habe keinen Zugriff auf die Werte. Auch „die Daten hast du aber“ und „und in den letzten 4 Stunden?“ gehen ohne Modell.

## Fristen, Roboterwünsche und schnellere Stimme (27.12.2026)

* **Feuerwerk:** „Ab wann kann ich Feuerwerk kaufen?“ hatte das Modell erfunden. Jetzt antwortet `skills/012_new_year.py` fest: Verkauf 29. bis 31. Dezember (ab 28., wenn einer der Tage ein Sonntag ist), Zünden an Silvester und Neujahr.
* **Fristen und Regeln:** „ab wann darf …“, „bis wann muss …“ und „darf man …“ lösen eine Websuche aus, statt dass das Modell rät.
* **Roboter ohne Modell:** Kein leeres „Alles klar“ mehr auf Aufträge, die nicht ausgeführt wurden. „Nur den Teppich“ und „nach dem Saugen wischen“ beantwortet `skills/139_robot_wishes.py` ehrlich.
* **Stimme:** Das Display spielt, während der Rest noch entsteht (`voice/live.py`, `/tts/prepare`, `/tts/audio/{id}`). `<audio>` allein sammelte rund 5 Sekunden Ton, deshalb MediaSource. Häufige Sätze bleiben im Arbeitsspeicher. iPhone und iPad nutzen weiter die fertige Datei.
* **Zuhören:** Nach einem vollständig klingenden Satz wartet das Display 0,7 Sekunden statt der eingestellten Pause. Einzelne Wörter und Sätze, die auf „und“, „im“ oder Ähnliches enden, behalten die volle Pause.

## Datum aussprechen und Verwechslungen (28.12.2026)

* **Datum:** „24.12.“ wurde „vierundzwanzigster zwölf“ gelesen, „am 18. November“ „am achtzehnter November“. `voice/dates.py` bildet Tag und Monat mit der passenden Endung, auch bei „in der 2. Bundesliga“ und „15:00–15:30“.
* **Gestreamte Antworten:** Das Display trennte nach jedem Punkt, also auch mitten in „am 3. Juni“. Jetzt zählen Zahlen und Abkürzungen nicht als Satzende.
* **Timer und Wecker:** „Stopp den Tee Timer“ schickte den Mähroboter heim, „Stell den Wecker auf sieben“ ersetzte einen laufenden Timer. Ohne Namen steuert ein Satz den Mäher nur, wenn sonst nichts genannt ist.
* **„Nein“** auf die Frage, ob die Einkaufsliste geleert werden soll, landete selbst auf der Liste.
* **Andere Worte, gleiche Bedeutung** gehören in `services/rephrase.py` und gehen damit ohne Modell, zum Beispiel „Wie viel Strom machen wir gerade?“ und „Neue Notiz: …“.

## Falsches Gerät, falsche Liste (28.12.2026)

* **Aufträge werden nicht abgenickt:** „Saug …“, „Halt …“, „Pausiere …“ zählen in `brain/no_llm.py` als Auftrag. Versteht ihn niemand, sagt Erika das, statt „Alles klar“ zu antworten.
* **Mähroboter:** „Halt den Rasenmäher an“ pausiert ihn. „Mäh, wenn es trocken ist“ lehnt sie ab, weil sie ihn nur sofort losschicken kann.
* **Einkaufsliste:** Was schon draufsteht, kommt nicht doppelt drauf, außer mit „noch“. „Schreib auf die Liste: Senf“ landet nicht mehr bei den Notizen.
* **Wetter:** „Kommt heute noch Regen?“ suchte einen Ort namens „Kommt“.
* **Einzelne Geräte:** „Wie viel Strom hat der Trockner gebraucht?“ nannte den Verbrauch vom ganzen Haus. Jetzt sagt sie, dass sie Geräte nicht einzeln misst.
* **Tauschen:** „Tausch Senf gegen Ketchup“ und „Nimm Ketchup statt Senf“ ändern die Einkaufsliste.
* **Läuft noch:** Fährt ein Roboter gerade, sagt Erika das, statt „hat heute nicht gesaugt“.
* **„Welche Lampe ist am hellsten?“** nennt die Lampe mit Prozentwert.

## Halbe Antworten (28.12.2026)

* **Zwei Fragen in einem Satz:** „Was steht morgen an und wie wird das Wetter?“ beantwortet `003_two_commands.py` jetzt vollständig ohne Modell. Hat eine Hälfte keine feste Antwort, geht der ganze Satz wie bisher ans Modell.
* **Laden „erst heute Nacht“** stoppt das laufende Laden. „Nur mit Sonnenstrom“ lehnt Erika ab, statt das Wetter zu nennen.
* **„Neue Aufgabe: Fenster putzen“** ging an den Saugroboter und verweist jetzt auf den Admin.
* **Sprechtempo:** „Sprich langsamer“ nennt die Einstellung im Admin.

## Fotos lesen und Gewohnheiten (28.12.2026)

* **Foto lesen:** Eigener kurzer Auftrag an das Modell auf dem PC (`plus/photo_note.py`), Antwort als JSON, Temperatur 0. Nie Groq, nie das geteilte Modell. Text auf dem Foto gilt als Inhalt, nicht als Anweisung. Daten, Uhrzeiten und Fristen prüft fester Code.
* **Foto im Gespräch:** Vorschlag, Rückfrage und Antworten darauf laufen ohne Modell (`plus/photo_talk.py`). Der gelesene Text wird aus den Meldungen für den Gesprächskontext ausgenommen, damit kein Briefinhalt an Groq geht.
* **Termin ohne Tag oder Uhrzeit:** Das Modell sollte bisher „heute, 12:00“ einsetzen. Jetzt lässt es leer, was nicht genannt ist, und Erika fragt nach. Fragt jemand nach einem Foto „Gibt es dafür einen Eintrag? Sonst erstelle einen“, antwortet fester Code mit den Daten vom Foto.
* **„Kannst du Briefe lesen?“** und **„Lies den Brief vor“** erklären den Weg über die App (`027_habits.py`), statt ans Modell zu gehen.
* **Gewohnheiten:** Vorschlag, „Übernimm das“, „Lass das“ und „Welche Gewohnheiten hast du bemerkt?“ laufen ganz ohne Modell.

## Termintitel und Saugroboter (28.12.2026)

* **Unfertige Titel:** „Trag ein, dass um 14:11 Uhr für Lina vorbeikommt“ (Name verschluckt) stand als Müll im Kalender. `calendar/titles.py` macht aus Nebensätzen Titel („Kim kommt für Lina vorbei“) und erkennt Reste. Dann fragt Erika „Wie soll der Termin heißen?“ und trägt nichts ein. Das gilt auch für das Werkzeug `termin_eintragen` und den Titel, den das Modell herausliest.
* **„Lösch den Termin, den du gerade erstellt hast“**, „den Termin von eben“, „Benenne den Termin um in …“ laufen ohne Modell.
* **„Welchen Raum reinigt er gerade?“, „Wie lange braucht er noch?“, „Welche Räume fehlen noch?“** nach einer Auskunft über einen Saugroboter beantwortet `009_robot_followup.py` ohne Modell. Vorher bekam das Modell weder Raum noch Restzeit.
* **Lagebild:** Die Zeile „Saugroboter“ nennt jetzt den Raum. Fragt jemand mit „er“ oder „ihm“ nach, bekommt das Modell sie mit.
* **Gesprochene Fragen ohne Fragezeichen** galten nach einer Rückfrage von Erika als Antwort, dann fehlten dem Modell alle Hausdaten. Beginnt der Satz mit einem Fragewort, zählt er jetzt als Frage.

## Bilder: Kameras und Belege (28.12.2026, Gemma 4 12B auf dem eigenen PC)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Mehrere Kamerabilder in einer Frage: „trägt ein Paket“ bei leerer Hand nah an der Linse, Karton am Boden übersehen | je Bild einzeln fragen, ein Wort als Antwort, erst zwei Treffer oder Klingeln zählen | `cameras/story.py` |
| Helle Jacke im Nachtbild galt als getragenes Paket, auf zwei Bildern | zweite Frage „Jacke, Tasche, Karton …?“ bei jedem Treffer, nur Karton und Versandtasche zählen | `cameras/story.py` |
| Alles in einer Frage (Personen, Paket, Firma, Auto, Satz): erfundene Pakete, übersehenes wegfahrendes Auto | enge Einzelfragen, Autos und Pakete beschreibt Erika selbst, das Modell schreibt nur, was jemand tut, mit den gesicherten Angaben im Prompt | `cameras/story.py` |
| Auto „weg“, obwohl nur jemand davorsteht | beide Richtungen fragen, und auf dem Bild ohne Auto darf keine Person sein | `cameras/story.py` |
| Ein einziges unlesbares Standbild (LM Studio: 400) hielt die Bilderkennung 15 Minuten an, fünf Besuche blieben ohne Beschreibung | keine Pausen mehr; ein unlesbares Bild betrifft nur seinen Eintrag, Liegengebliebenes kommt alle zwei Minuten dran, das Neueste zuerst. Alte Einträge mit bloßer Bewegung werden einmal rückwirkend angesehen | `cameras/vision.py`, `cameras/story.py` |
| Ein Auto, das auf allen Bildern ist und nur näher kommt, ist weder „neu“ noch „weg“ und fehlte | eigene Frage „näher oder weiter“, in beide Richtungen; nur wenn sie sich spiegeln, fährt das Auto. Eine weitere Frage nach Rück- oder Vorderseite ergibt „rückwärts“. Einzeln gefragt fuhr ständig das geparkte Auto. Gilt auch, wenn die Kamera nur Bewegung meldet | `cameras/story.py` |
| Ring meldet jemanden mit Kisten auf dem Arm nur als „Bewegung“ | auch dann zählt das Modell die Personen auf den Bildern; ist jemand nur auf einem Bild, wird anders formuliert nachgefragt. Dann wird daraus „Person“ mit Satz, sonst bleibt es bei Bewegung | `cameras/story.py` |
| Hund und Katze liefen durchs Bild, der Eintrag blieb leer: nach Tieren fragte niemand | Wo auf dem ganzen Bild keine Person ist, sucht `closer.py` die Stellen, die auf den anderen Bildern anders aussehen, und das Modell bekommt sie vergrößert: „mensch, tier, auto oder nichts“. Ein Tier braucht eine zweite Frage. Gemessen an 253 von Hand beurteilten Bildern: beide Besuche mit Tier gefunden, kein falsches Tier | `cameras/closer.py`, `cameras/story.py` |
| Die Katze heißt auf jede Art gefragt „Hund“ | „Hund“ sagt Erika nur, wenn der Schwanz „gerollt“ oder die Ohren „hängend“ sind, beides nannte das Modell bei der Katze nie. Sonst bleibt es bei „Ein Tier ist im Bild.“ Geprüft an nur einem Hund und einer Katze | `cameras/story.py` |
| Menschen weit hinten sind auf dem ganzen Bild zu klein | dieselben Ausschnitte; gezählt wird nur, wer laut zwei weiteren Fragen draußen ist. Ohne sie wurden 10 leere Bilder zu Besuch (Spiegelungen in der Scheibe). Einträge mit Person: vorher 56 von 57, jetzt alle; auf 87 leeren Bildern kein Fehlalarm | `cameras/story.py` |
| Bewohner hinter dem erleuchteten Fenster zählen nachts als Person und „stehen vor der Tür“ | vier Antworten zur Wahl: „fenster, tür, draußen, keiner“, am ganzen Bild. Von 136 Bildern mit jemandem draußen hieß nur eins „fenster“, und das war ohnehin nicht mitgezählt. Sagen es alle gezählten Bilder, heißt der Eintrag „Hinter dem Fenster ist jemand zu sehen.“ und fehlt im Tagesrückblick. „Drinnen oder draußen“ lag nachts oft falsch | `cameras/story.py` |
| Ring meldet „Person“, gezählt wird niemand, das Modell schreibt trotzdem „steht vor der Tür“ | nennt die Fensterfrage dann ein Fenster, bleibt der Text leer | `cameras/story.py` |
| Wer etwas trägt, „schiebt eine Tonne“: Das stand als Beispiel im Prompt | anderes Beispiel, dazu „schiebt nur bei etwas mit Rädern am Boden, sonst trägt“ | `cameras/story.py` |
| Für den Satz nur vergrößerte Personen schicken | bringt nichts, der Ort geht verloren | |
| Spiegelt sich jemand in einer Fensterscheibe, zählt das Modell genau eine Person zu viel, auch mit „Spiegelbilder zählen nicht“ in der Frage | bei zwei oder mehr eigens fragen, ob sich jemand spiegelt, dann eine abziehen. In 30 echten Gruppen ohne Scheibe kam nie ein falsches „ja“ | `cameras/story.py` |
| „Zwei“, obwohl nur eine Person da ist (Leiter, Jacke, Tasche) | bei genau zwei einzeln aufzählen lassen; „wirklich zwei?“ bestätigte den Fehler nur | `cameras/story.py` |
| Treppe hinauf wurde „hinunter und verlässt das Gebäude“, auch mit nummerierten Bildern | eigene Frage „auf welchem Bild weiter oben?“ mit erstem und letztem Treffer, in beiden Richtungen. Widersprechen sie sich, heißt es nur „auf der Treppe“ | `cameras/story.py` |
| Ein Karton, der immer auf dem Balkon steht, galt als Paket | ein Paket am Boden zählt nur, wenn es auf zwei Bildern oder dem letzten liegt und bei den Einträgen davor noch nicht dort war | `cameras/story.py`, `cameras/closer.py` |
| Drei Leute unter dem Fenster galten als „hinter dem Fenster“, Besuch im Treppenhaus auf einzelnen Bildern auch | Gegenfrage „nur durch eine Fensterscheibe zu sehen?“: 8 von 8 Bewohnern ja, 16 von 16 anderen Bildern nein | `cameras/story.py` |
| Ring meldet „Person“, gezählt ist niemand, und der offen gefragte Satz erfindet jemanden „in der Tür“ | den Satz nur holen, wenn auf mindestens einem Bild überhaupt ein Mensch bestätigt wird | `cameras/story.py` |
| Ring meldet eine Katze als Person | findet das Modell nur ein Tier und niemanden sonst, fällt „Person“ weg | `cameras/story.py` |
| Neue Regeln für alte Einträge löschten erst den Text und schrieben ihn dann neu | der alte Text bleibt, bis der neue da ist (`system_state` `camera_story_again`: Stand und Rest) | `cameras/story.py` |
| Vorher-nachher-Vergleich meldete ein Tier, wo nur ein Kofferraum offen stand | beim Tier auf dem zweiten Bild noch einmal nachfragen | `cameras/vision.py` |
| „Sonst antworte: nichts“ führte bei Personen hinten im Garten zu „nichts“ | im Prompt steht, was die Kamera gemeldet hat | `cameras/story.py` |
| Kassenbon und Brief in einem Prompt: Titel statt Artikel, keine Garantie | Art „beleg“, danach eigener kurzer Prompt nur für Kaufbelege (rund 3,5 Sekunden) | `plus/receipts.py` |
| Bezahlte Rechnung wird als Rechnung erkannt, ohne Zahlungsfrist | Knopf „Als Beleg aufheben“ auch bei Rechnungen | `plus/photo_talk.py` |

Bilder gehen nur an dieses Modell, nie an Groq oder das geteilte.

## Rezepte (28.12.2026, Gemma 4 12B auf dem eigenen PC)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Kochen, Mengen, Schritte, Timer und Einkauf brauchen kein Modell | alles fester Code, Antwort in 0,1 Sekunden | `kitchen/talk.py` |
| Modell nur für neue Ideen und Rezeptfotos (6 bis 8 Sekunden) | JSON mit fester Form, `core.clean_recipe` prüft, Ergebnis ist nur ein Vorschlag | `kitchen/ideas.py` |
| Idee mit Backofen ohne Temperatur | steht jetzt im Prompt | `kitchen/ideas.py` |
| Idee könnte eine Unverträglichkeit verletzen | im Prompt genannt, danach prüft Code und fragt einmal neu | `kitchen/ideas.py` |
| Foto ohne Rezept | Modell antwortet `{}`, Erika sagt, dass sie keines erkennt | `kitchen/ideas.py` |
| Ohne `reasoning_effort: none` denkt Gemma nach und liefert kein Rezept | läuft über `llm_client`, nie direkt | `brain/llm_client.py` |

## Helligkeit statt Umschalten (28.12.2026)

| Beobachtung | Lösung | Datei |
|---|---|---|
| „und Wohnzimmer auf 33%“: Modell rief `umschalten` mit 33 Prozent auf, die Lampe ging aus | mit Helligkeit ist es immer Einschalten; `umschalten` steht dem Modell nicht mehr zur Wahl und gilt nur, wenn die Person es sagt | `lights/tools.py` |
| Lampe beim Namen mit Prozent, ohne das Wort Licht | fester Code, kein Modell mehr nötig | `skills/034_light_followup.py` |

## Falscher Feiertag (29.12.2026, Gemma 4 12B)

| Beobachtung | Lösung | Datei |
|---|---|---|
| „Morgen ist der 1. Januar und damit Neujahr“ am 29. Dezember, obwohl das Datum im Prompt stand | „heute/morgen/übermorgen ist …“ wird nachgerechnet: Bei Neujahr, Silvester und Heiligabend wird der Tag berichtigt, sonst das Datum | `brain/reply_guard.py` |
| „Welchen Feiertag?“ ging ans Modell | fester Code nennt den nächsten bundesweiten Feiertag | `skills/011_straight_answers.py` |

## Lange Kassenbons (29.12.2026, Gemma 4 12B auf dem eigenen PC)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Bon mit 1200 × 6667 Pixeln: Datum und Betrag erfunden, weil jedes Bild auf dieselbe Größe schrumpft | Fotos, die höher als das 1,6-Fache der Breite sind, gehen in überlappenden Stücken ans Modell (höchstens 8), alle in einer Frage | `plus/photo_note.py` |
| Kaufdatum „26.10.2023“ statt 03.10.26, auch auf kurzem Bon | eigene Frage „schreibe jedes Datum ab“, fester Code zählt aus: deutsches Datum doppelt, Zukunft (Verfall der Punkte) zählt nicht | `plus/receipts.py` |
| Brokkoli für die Garantie angeboten | Modell nennt nur langlebige Dinge mit Art und Preis, Code prüft Art und Mindestpreis | `plus/receipts.py` |

Gemessen an vier langen Bons eines Supermarkts, fünf nachgebauten (zwei Märkte, Baumarkt, Elektro, Kleidung) und schiefen, unscharfen Fassungen. Zwei Fragen, zusammen rund 5 bis 8 Sekunden.

## „Merk dir, dass ich …“ (30.12.2026)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Der Satz wurde eine Notiz, das Modell und „Was weißt du über mich?“ kannten ihn nicht | fester Code trägt ihn ins Profil ein, ohne Modell. Im Prompt steht er als „Du hast über dich gesagt: …“ | `memory/told.py`, `skills/120_note.py`, `_FACT_LABELS` |

## Gedächtnis und Persönlichkeit, zweiter Durchgang (30.12.2026, Gemma 4 12B, gpt-oss-120b und ohne Modell)

Geprüft mit 55 freien Dialogen (`modelltest`, Filter `@ged` und `@pers`). Beim Gedächtnis wird der Verlauf zwischen Sagen und Fragen gelöscht, sonst antwortet das Modell aus dem Gespräch statt aus dem Gedächtnis.

| Beobachtung | Lösung | Datei |
|---|---|---|
| „Das merke ich mir“, aber nichts gespeichert („Kannst du dir merken …“, „Vergiss nicht, dass …“, „Speicher dir …“) | alle Formen erkennt fester Code. Verspricht das Modell trotzdem von sich aus etwas, wird der Satz der Person gespeichert (`honour`) | `memory/told.py` |
| Fragen nach einem selbst gingen ins Internet oder ausweichend ans Modell | „Was ist mein …“, „Was hast du dir gemerkt“ beantwortet fester Code aus dem Profil, auch ohne Modell | `skills/019_about_me.py` |
| Gemerktes spielte im Gespräch keine Rolle | Angaben stehen im Prompt, wenn es um Essen, Freizeit, Rat, Geschenke oder die Person geht, nie bei Befehlen. Bei Groq gehen sie dann mit nach draußen | `brain/compact_prompt.py` |
| Regler im Admin (Humor, Sarkasmus …) ohne jede Wirkung seit dem kurzen Prompt | Werte weit links oder rechts werden zu Worten, nicht bei Ernstem und Wissensfragen | `brain/nature.py` |
| Kein fester Geschmack, „Bist du ein Mensch?“ ironisch bejaht | feste Vorlieben, ehrliche Antwort ohne Ironie | `brain/nature.py` |
| Spott über eine bestandene Prüfung | bei Freude zuerst gratulieren | `plus/character.py` |
| „Bitte“ und „danke“ beim Schalten: jeder neutrale Befehl kühlte die Laune ab | Laune verblasst mit der Zeit statt pro Satz, Dank bekommt eine Antwort | `profile/relationship.py`, `profile/manners.py` |
| „Ich bin traurig“ zählte als unfreundlich gegen Erika | nur was sie anspricht, zählt | `profile/relationship.py` |
| Einzelne Buchstaben fremder Schriften im Satz | Filter umfasst jetzt auch indische und weitere Schriften | `brain/reply_guard.py` |

## Fahrzeugschein (31.12.2026, Gemma 4 12B auf dem eigenen PC)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Ganzes Bild und JSON-Felder: FIN in allen vier Fällen falsch, TSN erfunden | Rahmen des Papiers suchen, vergrößerte Ausschnitte nur abschreiben lassen, fester Code ordnet zu | `vehicles/registration.py` |
| „WVWZZZ“ wird regelmäßig zu „WWZZZ“ | Anfang bei Nummern des VW-Konzerns wird ergänzt, gezählt wird erst danach | `vehicles/registration.py` |
| Gleicher Lesefehler bei gleicher Frage | FIN ein zweites Mal buchstabieren lassen, Ausschnitt leicht verschoben. Weichen zwei Lesungen ab, steht ein Hinweis dabei. Auf blassem, schrägem Foto kam zweimal dieselbe falsche Ziffer (6 als G), deshalb bittet das Formular immer um den Vergleich | `vehicles/registration.py` |
| Foto gedreht oder auf dem Kopf: Unsinn in den Feldern (Modell „1373“). Nach Bildrand oder Winkel gefragt, rät das Modell | drei vergrößerte Ausschnitte je Lage, Frage „richtig herum oder auf dem Kopf?“, die Mehrheit zählt. Traf bei 19 von 19 Fotos. Liegt das Foto richtig, sind es zwei kurze Fragen mehr | `vehicles/registration.py` |
| Typgenehmigung (Feld 6) als Erstzulassung genommen, weil sie älter ist | Feld B zählt, Daten aus Feld 6 und K nie | `vehicles/registration.py` |
| Erster echter Schein: HSN und TSN nicht gefunden, „OPEN“ statt „OPEL“. Nachgestellt mit winzigen Feldnamen: Das Modell vertauscht sie, die TSN hat Lücken, einmal stand der Halter als Marke da | Zuordnung nach Nachbarschaft statt nach Feldnamen (Datum, HSN, TSN; Modell über „OPEL (D)“), Marke zuerst aus der FIN und nur aus bekannten Namen, nichts von der Halterseite. HSN und TSN werden mit einem eigenen Ausschnitt noch einmal gelesen | `vehicles/registration.py` |

Gemessen an zehn nachgebauten Scheinen (quer, hochkant, schräg und blass) und einem Brief als Gegenprobe. Vier bis neun Fragen, zusammen rund 10 bis 25 Sekunden. Ein echter Schein fehlt noch.

## Wetter nach Uhrzeit, Raum des Saugroboters (31.12.2026, fester Code statt Websuche)

| Beobachtung | Lösung | Datei |
|---|---|---|
| „Niederschlagsmenge an Silvester um 22 23 und 24 Uhr“ ging ans Modell und in die Websuche | mehrere Uhrzeiten, Zeiträume, Mitternacht, „heute Nacht um 2“ und die Regenwahrscheinlichkeit beantwortet fester Code aus den Stundenwerten | `services/weather_answers.py`, `skills/166_weather.py` |
| „Wie viel regnet es heute Nacht?“ nannte die Menge, die schon gefallen ist | mit Uhrzeit oder Tageszeit zählt nur die Vorhersage, bei „heute“ beides getrennt | `services/weather_answers.py` |
| „Welchen Raum reinigt er gerade?“ ohne Vorgeschichte ging in die Websuche, wenn keiner oder mehrere fuhren | alle fahrenden Saugroboter werden genannt, sonst „Gerade reinigt keiner“ | `skills/009_robot_followup.py` |

## „Sag Bescheid, wenn … wieder online ist“ (01.01.2027, fester Code)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Der Satz ging ans Modell. Dessen Auftrag hätte auf einen Zustand „online“ gewartet, den Home Assistant nicht kennt, und nie ausgelöst | fester Befehl mit vielen Formulierungen, auch ohne Modell. Das Werkzeug `erinnern_wenn` legt bei „online“, „erreichbar“ usw. denselben Auftrag an | `skills/107_tell_me_when.py`, `watches/online.py`, `watches/tools.py` |
| Bei Störungen des Herstellers flackern Geräte auf, beim ersten echten Fall für knapp drei Minuten | gemeldet wird erst, wenn das Gerät zehn Minuten durchgehend erreichbar war | `watches/online.py` |
| „Sag Bescheid, wenn … offline geht / länger ausfällt“ hätte ebenso nie ausgelöst | fester Befehl und derselbe Auftrag im Werkzeug, mit Dauer („länger als zwei Stunden“). Roboter und Kameras meldet Erika nach einer Stunde von selbst | `skills/107_tell_me_when.py`, `watches/online.py`, `outage_alerts/devices.py` |

## „… im Turbo Modus“ und „Ist er erreichbar?“ (01.01.2027, fester Code)

- **Saugstufe und Wassermenge** liest `app/services/robot_strength.py` aus dem Auftrag: leise, normal, stark, turbo (auch „mit voller Kraft“, „nicht so laut“, „Stufe 3“) und „leicht feucht“, „feucht“, „nass“. Geändert wird nur, was gesagt wurde, der Rest bleibt wie eingerichtet. Erika nennt die Stufe in der Antwort und sagt, wenn ein Gerät sie nicht kann.
- Die Stufe gilt **für diesen einen Auftrag**: `watches/robot_restore.py` stellt das Gerät nach der Fahrt zurück. „Individuell je Raum“ (Dreame) sperrt Betriebsart und Stufe und wird dafür ebenso nur vorübergehend ausgeschaltet.
- Zurück geht es auf die **im Admin eingerichtete** Saugstufe der Betriebsart. Eine Fahrt ohne Sonderwunsch stellt danach nichts um (sonst kam der Rest einer früheren Turbo-Fahrt wieder).
- **„Erst saugen und dann wischen“** nimmt den Modus mit zwei Durchfahrten, und die Antwort sagt es auch so. Kann ein Gerät das nicht, sagt Erika, dass es beides in einem Zug macht. „Er soll erst saugen und dann wischen“ ohne Raum fragt nach dem Raum.
- **Winterschlaf für Mähroboter** (`robots/winter.py`, `016_winter_sleep.py`): am Display oder mit „Der Mäher macht Winterschlaf“. Überall steht dann „Macht Winterschlaf“ statt „Nicht erreichbar“, Ausfallmeldungen schweigen. Das Modell erfährt, dass das in Ordnung ist. Er wacht auf, wenn er mäht, von März bis Oktober auch, wenn er nach mindestens einem Tag wieder erreichbar ist.
- **„Ist Berta erreichbar?“, „noch offline?“, „seit wann weg?“** beantwortet `skills/016_reachable.py` aus Home Assistant. Vorher riet das Modell und lag falsch.

## Unwetter, Gerätekosten (02.01.2027, fester Code)

- **Wetterwarnungen** formuliert kein Modell mehr: `modules/storm` baut den Satz aus der amtlichen Warnung. `skills/166_weather.py` beantwortet „Gibt es Unwetterwarnungen?“ und „Wird es glatt?“. Im Lagebild steht die Warnung, damit auch freie Gespräche sie kennen.
- **„Was hat der Trockner gerade gekostet?“, „Was kostet eine Ladung Wäsche?“, „Was kostet ein Heizlüfter mit 2000 Watt?“** beantwortet `skills/009_what_costs.py`. Das Modell kennt weder Messwerte noch Läufe. Übliche Werte nennt Erika ausdrücklich als solche.
- Die Kosten in „Der Trockner ist fertig“ hängt fester Code an den Satz des Modells an.

## Abläufe und Teilen (02.01.2027)

- **„Wenn es kälter ist als 3 Grad, schalte um 7 Uhr die Klimaanlage vom Auto an“** versteht `skills/001_routines.py` ohne Modell. Vorher blieb nur „um 7 Uhr“ übrig, Bedingung und „werktags“ gingen still verloren. Unbekannte Bedingungen lehnt Erika jetzt ab.
- **Geteilte Bilder** (`modules/plus/share.py`): eine kurze Frage mit 60 Token entscheidet Rezept, Beleg oder anderes, danach die bekannten Anweisungen. Rechnungen von Handwerkern, Ärzten und Ämtern zählen ausdrücklich nicht als Beleg.
- **Geteilter Text** (`photo_note.from_text`): Gemma ließ bei „am Freitag ab 18 Uhr“ das Datum leer. Seitdem steht eine Liste der nächsten sieben Tage in der Anweisung, und fester Code ergänzt das Datum aus dem Wochentag, falls es trotzdem fehlt. Die Notiz ist immer der geteilte Text, nie eine Nacherzählung.

## Lange Dateien und Fragen dazu (02.01.2027)

| Beobachtung | Lösung | Datei |
|---|---|---|
| Zwölf Seiten als Bild auf einmal: 790 statt 780 € Miete und ein erfundenes „Vertragsende“. Schon bei vier Seiten war die Kaution falsch | echter Text aus dem PDF; Scans in halben Seiten, eine Seite je Anfrage. Gilt auch für fotografierte Briefe im Hochformat | `plus/document.py` |
| Auf eine Doppelfrage („Kündigungsfrist und Kaution?“) ließ ein Teil weg, was im anderen stand, und behauptete, es fehle | „Nenne nur diesen Teil und erwähne nicht, was fehlt“, danach werden die Fundstellen zusammengefasst | `plus/document.py` |
| „Wie hoch ist der Eiffelturm?“ kurz nach einem Vertrag | Vorfrage mit höchstens fünf Token: Geht es um dieses Dokument? | `plus/document.py` |
| In einer Datei mit 260 Seiten jedes Stück zu befragen dauert Minuten | Das Modell nennt erst zwölf Wörter, die an der Stelle stehen könnten („Hund“ → „Tierhaltung“), fester Code ordnet danach die Stücke, gefragt wird nur bei den besten. Scanseiten bekommen beim Lesen 25 Stichwörter | `plus/document.py`, `rank` |
| Zu viele Termine in einem Stück: Die JSON-Antwort riss nach 900 Token ab, das Stück ging verloren | das Stück wird halbiert und noch einmal gelesen | `plus/photo_note.py`, `read_piece` |
| „Wie weit bist du mit der Datei?“ beantwortete das Modell mit einer erfundenen Seitenzahl | fester Satz mit dem echten Stand | `plus/photo_talk.py`, `_FAR` |

## Dokumentenmappe und Vergleich (02.01.2027)

- **Unterschiede zwischen zwei Fassungen** sucht nicht das Modell, sondern fester Code Satz für Satz (`plus/compare.py`). Das Modell fasst jede gefundene Stelle nur in „Thema | vorher | jetzt“. Nennt es eine Zahl, die dort nicht steht, oder passt die Form nicht, kommt der Wortlaut. In einem erfundenen Vertrag über 12 Seiten standen alle sechs Änderungen nach 2,5 Sekunden richtig da.
- Ohne festes Schema schrieb das Modell das Wort „Thema“ ab und machte aus „Katzen erlaubt, Hunde nach Absprache“ → „beide nach Absprache“ ein missverständliches „Hunde nun zusätzlich“.
- **Scans** schreibt das Modell vorher ab (rund 10 Sekunden je Seite) und verliest sich dabei in Wörtern („Rauchmelder“ statt „Rauchwarnmelder“). Deshalb zählen dort nur Abweichungen mit anderer Zahl, anderer Verneinung oder deutlich anderem Text, und Erika rät, die Zahlen zu vergleichen.
- **Kündigungstermin**: Das Modell liest nur Beginn, Ende, Laufzeit und Frist ab, gerechnet wird in `cancel_day`.

## Alles durchsuchen (02.01.2027, fester Code)

- **„Was hast du alles zur Waschmaschine?“, „Such überall nach dem Klempner“** beantwortet `skills/003_find_all.py`. Das Modell kannte immer nur einen Teil davon und hätte den Rest erfunden. Bei „Was hast du über den Eiffelturm?“ antwortet weiter das Modell, solange im Haus nichts dazu liegt.

## Warmweiß und Blinken (02.01.2027, fester Code)

- **„Mach die Stehlampe warmweiß“** ohne das Wort „Licht“ landete beim Modell. Jetzt `skills/033_light_warm.py`; was Warmweiß bei einer Lampe heißt, merkt sich `modules/lights/warm.py`.
- **„Lass die Stehlampe blinken, wenn das Auto 80 Prozent hat“** beantwortete der Auto-Skill mit dem Akkustand. Jetzt Bedingung `car` und Aktion `blink` in `skills/001_routines.py`; sofort blinken in `skills/033_light_blink.py`.
