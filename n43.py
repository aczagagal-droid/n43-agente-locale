# -*- coding: utf-8 -*-
"""
N43 - versione a riga di comando dell'agente Architect.
Per l'interfaccia nel browser usare avvia_N43.bat (interfaccia.py).

Comandi:  /esci  /reset  /aiuto
Per allegare un file scrivi il suo percorso (anche con altro testo dopo una riga vuota).
"""

import os
import sys

import agente as A


def main():
    print("\n=== ARCHITECT v11 (N43) - riga di comando ===")
    print(f"Server llama: {A.LLAMA_URL}")
    print(f"Cartella di lavoro: {A.CARTELLA_LAVORO}")
    ag = A.Agente()
    try:
        print(f"Modello: {ag.controlla_server()}")
    except Exception as e:
        print(f"\nERRORE: il server llama non risponde su {A.LLAMA_URL}\n  {e}\n"
              "Avvia llama-server (avvia_llama.bat) e riprova.")
        sys.exit(1)
    print("Vista (foto): " + ("attiva" if ag.vista_attiva() else "NON attiva (avvia llama con --mmproj)"))
    print("Scrivi la tua richiesta. /esci per uscire, /reset per ricominciare.\n")

    while True:
        try:
            testo = input("\nUtente: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not testo:
            continue
        comando = testo.lower()
        if comando in ("/esci", "exit", "quit"):
            break
        if comando == "/reset":
            ag.azzera()
            print("Conversazione azzerata.")
            continue
        if comando == "/aiuto":
            print("Strumenti: " + ", ".join(A.STRUMENTI) +
                  "\nScrivi il percorso di un file per allegarlo (PDF, Word, Excel, foto).")
            continue

        allegati = []
        if os.path.isfile(A.percorso(testo)):
            allegati = [A.percorso(testo)]
            testo = ""
        contenuto, note = A.prepara_messaggio(testo, allegati)
        for n in note:
            print(f"[allegato: {n}]")

        in_testo = False
        try:
            for ev in ag.rispondi(contenuto):
                if ev[0] == "testo":
                    if not in_testo:
                        print("\nArchitect:")
                        in_testo = True
                    print(ev[1], end="", flush=True)
                elif ev[0] == "strumento":
                    breve = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in ev[3].items())
                    print(f"\n[strumento] {ev[2]}({breve})")
                elif ev[0] == "risultato":
                    print(A.taglia(ev[3], 600))
                elif ev[0] == "fine":
                    if not in_testo:
                        print("\nArchitect:\n" + ev[1])
                    print()
                    in_testo = False
        except KeyboardInterrupt:
            ag.stop.set()
            print("\n(interrotto)")
    print("\nArrivederci.")


if __name__ == "__main__":
    main()
