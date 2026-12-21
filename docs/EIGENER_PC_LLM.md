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
- Erika lädt das gewählte Modell selbst mit 8192 Tokens Kontext (Prompt + Werkzeuge ≈ 5.500).

Getestet am 22.12.2026 (RTX 5070, 12 GB) mit dem echten Prompt und 15 Werkzeugen:

| Modell | Grafikspeicher | Ergebnis |
|---|---|---|
| qwen/qwen3.5-9b | ~6,7 GB | gewählt: beste Folgefragen, behauptet gelegentlich Aktionen |
| google/gemma-4-e4b | ~4,5 GB | inhaltlich sauber, bietet ständig Erinnerungen an |
| gemma-4-12b-it-qat | ~8 GB | liest interne Lageangaben mit vor |
| ministral-3-8b-instruct-2512 | ~6,2 GB | unterhaltsam, schaltet aber ungefragt Licht und erfindet Wetter |
| qwen/qwen3.5-4b | ~3,9 GB | ungeeignet: ruft Werkzeuge ungefragt auf |

Code: `backend/app/brain/home_llm.py`
