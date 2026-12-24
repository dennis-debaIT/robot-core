@echo off
rem Startet LM Studio und den Modell-Anschluss. Mehrfach starten schadet nicht.
if exist "%ProgramFiles%\LM Studio\LM Studio.exe" start "" "%ProgramFiles%\LM Studio\LM Studio.exe"
start "" pyw -3 "%~dp0anschluss.py"
