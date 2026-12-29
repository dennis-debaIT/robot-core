# Sprachmodell auf einem eigenen PC (LM Studio)

Erika fragt zuerst einen PC im Haus; ist er nicht bereit, antwortet das externe Modell.
Standard ist aus. Einstellung: Admin → Sprachmodell → „Sprachmodell auf eigenem PC“.

- LM Studio läuft auf dem PC, Server an (Port 1234) und für das lokale Netz freigegeben:
  in LM Studio „Serve on Local Network“ oder `lms server start --port 1234 --bind 0.0.0.0`.
  Die Einstellung bleibt nach einem Neustart erhalten.
- Windows-Firewall: LM Studio eingehend erlauben (bestehende Sperr-Regeln „LM Studio“ gehen vor).
- Adresse im Admin: `http://<IP des PCs>:1234`. Die IP sollte im Router fest vergeben sein.
- LM Studio fragt in dieser Einstellung nach keinem Passwort: jedes Gerät im Heimnetz kann
  das Modell nutzen. Den Port nie im Router nach außen freigeben. Wer das nicht möchte, lässt
  den Server auf `127.0.0.1` und nimmt einen SSH-Tunnel vom PC zu Erika.
- Erika lädt das gewählte Modell selbst: 8192 Tokens Kontext, **ein** gleichzeitiges Gespräch
  (`parallel` 1). LM Studio reserviert sonst Platz für vier, dann läuft eine 12-GB-Karte über und
  die erste Antwort dauert 6 statt 0,7 Sekunden.
- Das Modell muss **vollständig** auf die Grafikkarte. Der Anteil steht in LM Studio in den
  Voreinstellungen des Modells („GPU Offload“) und lässt sich über die Schnittstelle nicht setzen.
  Bei 56 % schaffte Qwen 9B 25 statt 97 Tokens pro Sekunde.
- Braucht die Antwort dreimal in Folge über 4 Sekunden bis zum ersten Wort (Karte anderweitig
  belegt), übernimmt für 10 Minuten das externe Modell.

Messung vom 22.12.2026, RTX 5070 (12 GB): 62 Sätze durch Erikas vollständigen Ablauf, gleicher
kurzer Prompt für alle Modelle (`compact_prompt.py`), feste Bestehenskriterien. „Erstes Wort“ ist
der erste vollständige Satz, den Erika ausgibt (Median, nur Sätze über das Modell).

| Modell | bestanden | erstes Wort | fertig | Grafikspeicher |
|---|---|---|---|---|
| gemma-4-12b-it-qat (gewählt) | 61–62 von 62 | 0,7 s | 1,0 s | ~8,0 GB |
| qwen/qwen3.5-9b | 58–59 von 62 | 0,4 s | 0,7 s | ~6,5 GB |
| google/gemma-4-e4b | 55–56 von 62 | 0,3 s | 0,7 s | ~4,5 GB |
| Groq qwen3.8-27b | 14 von 14 Sätzen (Kontingent) | 0,4 s | 0,4 s | – |

Mit dem früheren langen Prompt (≈ 5.500 Tokens, alle Werkzeuge) begann Qwen 9B erst nach 3,8 s und
behauptete Aktionen, ohne sie auszuführen; Gemma 12B las interne Lageangaben vor.
Ungeeignet: qwen3.5-4b und ministral-3-8b (rufen Werkzeuge ungefragt auf).

Code: `backend/app/brain/home_llm.py`, `compact_prompt.py`, `tool_select.py`, `reply_guard.py`

Eigenheiten der Modelle, Anpassungen und Anleitung zum Wechsel: `SPRACHMODELL_VERHALTEN.md`.

## Das Modell anderen Erikas bereitstellen

Weg: andere Erika → Sync-Server (`/llm/chat`) → Modell-Anschluss auf dem PC → LM Studio. Keine Erika ist beteiligt.
Der Anschluss (`tools/modell-anschluss`) baut die Verbindung selbst auf, der PC braucht keine Portfreigabe.

- Starten: „Erika-Modell starten.cmd“ öffnet LM Studio und den Anschluss. Kein Autostart. Ohne geladenes Modell meldet er
  sich beim Server als nicht bereit, dann antwortet das externe Modell der fragenden Erika.
- Einrichten: Ordner auf den PC kopieren, einmal starten. Die Prüfsumme aus `kennung.txt` wird auf dem Sync-Server
  hinterlegt (`llm_share.set_connector`). Der Schlüssel selbst bleibt, für den Windows-Benutzer verschlüsselt, auf dem PC.
- Steuern: nur im Support-Portal des Sync-Servers.
- Nutzen: Admin → Sprachmodell → „Sprachmodell vom Sync-Server“ (zuerst oder nur als Ersatz).
- Freigeben: Support-Übersicht des Sync-Servers → Gerät → „Geteiltes Sprachmodell“ → „Freigeben und einschalten“.
  Das Gerät schaltet sich dann selbst ein. Der Besitzer sieht das in seinem Admin; stellt er es auf „Aus“, bleibt
  es aus. Ist das Gerät offline oder veraltet, wird es nachgeholt. „Sperren und ausschalten“ macht es rückgängig.
- Alle anhalten: Support-Übersicht → Feld „Sprachmodell-Dienst“ ganz oben → „Dienst für alle anhalten“.
- Wer den Dienst selbst einschaltet, erscheint in der Übersicht als „möchte Sprachmodell“.
- Kein Tageslimit, gezählt wird trotzdem. Auf der Karte läuft immer nur eine fremde Anfrage; ist sie nach
  5 Sekunden nicht frei, antwortet das externe Modell der anfragenden Erika.
- Ist der PC aus, übernimmt ebenfalls das externe Modell; nach 60 Sekunden wird wieder gefragt.
- Gesprächstexte gehen an den Sync-Server und an diesen PC. Gespeichert wird nur die Zahl der Anfragen.
  Wer das nutzt, sollte das wissen, bevor er es einschaltet.

Code: `backend/app/brain/shared_llm.py`, `tools/modell-anschluss/anschluss.py`, Sync-Server `app/routers/llm_share.py`.
