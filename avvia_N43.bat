@echo off
rem Avvia l'agente N43 con l'interfaccia nel browser (http://127.0.0.1:7860).
rem Prima avvia llama-server con avvia_llama.bat.
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" "%~dp0interfaccia.py"
pause
