@echo off
rem Crea l'ambiente Python di N43 (cartella venv) e installa le dipendenze. Basta una volta sola.
rem Per usare un Python preciso:  installa.bat "C:\Program Files\Python310\python.exe"
cd /d "%~dp0"
set "PY=%~1"
if "%PY%"=="" set "PY=python"
"%PY%" -m venv venv || goto errore
venv\Scripts\python.exe -m pip install -U pip || goto errore
venv\Scripts\python.exe -m pip install -r requirements.txt || goto errore
echo.
echo Fatto. Avvia llama-server (avvia_llama.bat) e poi avvia_N43.bat
pause
exit /b 0

:errore
echo.
echo ERRORE: installazione non riuscita, leggi il messaggio qui sopra.
pause
exit /b 1
