@echo off
rem ESEMPIO: avvia llama-server con un modello. Modifica i tre percorsi qui sotto.
rem VISTA e' il file mmproj del modello: serve per leggere foto e scansioni. Senza, lascia vuoto.
set "LLAMA=C:\llama.cpp\llama-server.exe"
set "MODELLO=C:\modelli\modello.gguf"
set "VISTA="

set "OPZ_VISTA="
if not "%VISTA%"=="" set OPZ_VISTA=--mmproj "%VISTA%"
"%LLAMA%" -m "%MODELLO%" %OPZ_VISTA% -c 32768 -ngl 99 --jinja --host 127.0.0.1 --port 8080
pause
