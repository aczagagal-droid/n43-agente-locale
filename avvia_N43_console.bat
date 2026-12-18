@echo off
rem Avvia l'agente N43 nella finestra a riga di comando (senza browser).
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" "%~dp0n43.py"
pause
