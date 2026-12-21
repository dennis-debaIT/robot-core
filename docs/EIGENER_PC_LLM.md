# Sprachmodell auf einem eigenen PC (LM Studio)

Erika fragt zuerst einen PC im Haus; ist er nicht bereit, antwortet das externe Modell.
Standard ist aus. Einstellung: Admin → Sprachmodell → „Sprachmodell auf eigenem PC“.

- LM Studio läuft auf dem PC, Server an (Port 1234, nur `127.0.0.1`).
- Verbindung: SSH-Tunnel **vom PC zu Erika**. LM Studio hat keine Anmeldung und bleibt so
  aus dem Heimnetz heraus unerreichbar, an der Windows-Firewall ändert sich nichts:

  `ssh -N -R 127.0.0.1:18082:127.0.0.1:1234 <benutzer>@<erika>`

- Adresse im Admin: `http://127.0.0.1:18082`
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
