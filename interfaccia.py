# -*- coding: utf-8 -*-
"""
N43 - interfaccia nel browser per l'agente Architect.
Si apre su http://127.0.0.1:7860 (raggiungibile solo da questo PC).

- Trascina o scegli file (PDF, Word, Excel, testo, foto) con il pulsante del graffetta.
- Incolla foto e screenshot con Ctrl+V nella casella di testo.
- Le azioni delicate (eseguire codice, sovrascrivere file) chiedono conferma con i pulsanti.
"""

import os
import json
import time
import queue
import threading

import gradio as gr

import agente as A
import avanzamento as AV
import manuale as M
import strumenti as STR
import studio as S
import traduzione as T

PORTA = int(os.environ.get("N43_PORTA", "7860"))

MEMORIA = A.Memoria()          # una sola memoria condivisa
SESSIONI = {}                  # una sessione per scheda del browser
_blocco_sessioni = threading.Lock()

NOMI_STRUMENTI = {
    "list_dir": "Elenco cartella",
    "read_file": "Lettura file",
    "write_file": "Scrittura file",
    "execute_python": "Esecuzione Python",
    "docker_python": "Esecuzione in Docker",
    "web_search": "Ricerca web",
    "fetch_web_page": "Lettura pagina web",
    "self_evolve": "Modifica del codice dell'agente",
    "crea_manuale": "Creazione manuale",
    "traduci": "🌍 Traduzione",
    "claude_esegui": "🖐️ Claude (le mani) al lavoro",
    "genera_immagine": "🎨 Generazione immagine (ComfyUI)",
    "genera_video": "🎬 Generazione video (MiniMax H3)",
    "genera_musica": "🎵 Composizione musica (MiniMax Music 3)",
    "modifica_foto": "🖌️ Modifica foto (Qwen-Image-Edit)",
}


# =========================================================
# SESSIONE: collega il thread dell'agente all'interfaccia
# =========================================================

class Sessione:
    def __init__(self):
        self.coda = queue.Queue()
        self.thread = None
        self.evento_conferma = threading.Event()
        self.risposta_conferma = False
        self.in_attesa_conferma = False
        self.agente = A.Agente(conferma_fn=self._conferma, memoria=MEMORIA)
        self.agente.avanzamento_fn = lambda id_, testo: self.coda.put(("avanzamento", id_, testo))
        self.percorso = None           # barra della foto o del video in corso
        self.agente.progresso_fn = self._progresso
        self.chat = []
        self._azzera_tracce()

    def _azzera_tracce(self):
        self.msg_ragionamento = None
        self.msg_testo = None
        self.msg_strumenti = {}

    # chiamata dal thread dell'agente: si ferma finche' l'utente non risponde
    def _conferma(self, domanda, dettaglio=""):
        self.risposta_conferma = False
        self.evento_conferma.clear()
        self.in_attesa_conferma = True
        self.coda.put(("conferma", domanda, dettaglio))
        while not self.evento_conferma.wait(0.5):
            if self.agente.stop.is_set():
                break
        self.in_attesa_conferma = False
        return self.risposta_conferma

    def _progresso(self, stato):
        if stato is None:
            self.percorso = AV.Percorso()
        if self.percorso is not None:
            self.percorso.progresso(stato)
        if stato is not None and not stato:    # finita
            self.percorso = None
        self.coda.put(("progresso",))

    def html_barra(self):
        p = self.percorso
        return gr.update(value=AV.barra(p.vista()), visible=True) if p else gr.update(value="", visible=False)

    def occupata(self):
        return self.thread is not None and self.thread.is_alive()

    def avvia(self, contenuto):
        def lavoro():
            try:
                for ev in self.agente.rispondi(contenuto):
                    self.coda.put(ev)
            except Exception as e:
                self.coda.put(("fine", f"ERRORE: {e}"))
            finally:
                self.coda.put(("_fine_thread",))
        self.thread = threading.Thread(target=lavoro, daemon=True)
        self.thread.start()

    # ---------------------------------------------------- aggiornamento della chat
    def _chiudi_ragionamento(self):
        if self.msg_ragionamento is not None:
            self.msg_ragionamento["metadata"]["title"] = "💭 Ragionamento"
            self.msg_ragionamento["metadata"]["status"] = "done"
            self.msg_ragionamento = None

    def applica(self, ev):
        tipo = ev[0]
        if tipo == "ragionamento":
            if self.msg_ragionamento is None:
                self.msg_ragionamento = {"role": "assistant", "content": "",
                                         "metadata": {"title": "💭 Sto ragionando...", "status": "pending"}}
                self.chat.append(self.msg_ragionamento)
            self.msg_ragionamento["content"] += ev[1]
        elif tipo == "testo":
            self._chiudi_ragionamento()
            if self.msg_testo is None:
                self.msg_testo = {"role": "assistant", "content": ""}
                self.chat.append(self.msg_testo)
            self.msg_testo["content"] += ev[1]
        elif tipo == "strumento":
            self._chiudi_ragionamento()
            self.msg_testo = None
            _, id_, nome, argomenti = ev
            log = ", ".join(f"{k}: {str(v).splitlines()[0][:80] if str(v) else ''}"
                            for k, v in argomenti.items() if k not in ("content", "code", "new_code"))
            msg = {"role": "assistant", "content": "",
                   "metadata": {"title": f"🔧 {NOMI_STRUMENTI.get(nome, nome)}", "log": log, "status": "pending"}}
            codice = argomenti.get("code") or argomenti.get("content")
            if nome == "claude_esegui":
                msg["content"] = ("**Istruzioni del cervello:**\n\n> " +
                                  str(argomenti.get("istruzioni", "")).replace("\n", "\n> ") +
                                  "\n\n**Avanzamento:**\n")
                codice = None
            if codice:
                lingua = "python" if "code" in argomenti else ""
                msg["content"] = f"```{lingua}\n{str(codice)[:4000]}\n```\n"
            self.msg_strumenti[id_] = msg
            self.chat.append(msg)
        elif tipo == "avanzamento":
            _, id_, testo = ev
            msg = self.msg_strumenti.get(id_)
            if msg is not None:
                msg["content"] += f"- {testo}\n"
        elif tipo == "risultato":
            _, id_, nome, risultato = ev
            msg = self.msg_strumenti.get(id_)
            if msg is not None:
                msg["content"] += "**Risultato:**\n```\n" + A.taglia(risultato, 2500) + "\n```"
                msg["metadata"]["status"] = "done"
            # immagini, video e brani generati: li mostro nella chat, fuori dal riquadro dello strumento
            for riga in risultato.splitlines():
                segno = next((s for s in A.SEGNI_MEDIA if riga.startswith(s)), None)
                percorso = riga[len(segno):].strip() if segno else ""
                if percorso and os.path.isfile(percorso):
                    self.chat.append({"role": "assistant", "content": {"path": percorso}})
                    self.msg_testo = None
        elif tipo == "conferma":
            _, domanda, dettaglio = ev
            self._chiudi_ragionamento()
        elif tipo == "fine":
            self._chiudi_ragionamento()
            testo = ev[1]
            gia_scritto = self.msg_testo["content"].strip() if self.msg_testo else ""
            if testo and testo.strip() != gia_scritto:
                self.chat.append({"role": "assistant", "content": testo})
            for msg in self.msg_strumenti.values():
                msg["metadata"]["status"] = "done"
            self._azzera_tracce()


def sessione(request: gr.Request) -> Sessione:
    chiave = request.session_hash if request else "locale"
    with _blocco_sessioni:
        if chiave not in SESSIONI:
            SESSIONI[chiave] = Sessione()
        return SESSIONI[chiave]


# =========================================================
# FUNZIONI DELL'INTERFACCIA
# =========================================================

def stato_server():
    ag = A.Agente(memoria=MEMORIA)
    try:
        modello = ag.controlla_server()
    except Exception:
        return (f"🔴 **Server llama non raggiungibile** su `{A.LLAMA_URL}` — avvialo con "
                f"`avvia_llama.bat`, poi premi *Ricontrolla server*.")
    vista = "👁️ foto attive" if ag.vista_attiva() else "⚠️ foto NON attive (avvia il server con avvia_llama.bat)"
    if A.MANI_CLAUDE:
        return (f"🧠 Cervello: **{modello}** · {vista} · 🖐️ Mani: **Claude Code**  \n"
                f"📂 Progetto su cui lavora Claude: {A.CARTELLA_MANI or A.CARTELLA_LAVORO}")
    return f"🟢 **{modello}** · {vista}  \n📂 Cartella di lavoro: {A.CARTELLA_LAVORO}"


def _uscite(s, attesa=False, dettaglio_conferma=""):
    """Valori per: chat, casella, pannello conferma, testo conferma, pulsante ferma, barra."""
    occupata = s.occupata()
    return (
        list(s.chat),
        gr.update(interactive=not occupata),
        gr.update(visible=attesa),
        gr.update(value=dettaglio_conferma) if attesa else gr.update(),
        gr.update(interactive=occupata),
        s.html_barra() if occupata else gr.update(value="", visible=False),
    )


def consuma(s: Sessione):
    """Legge gli eventi dell'agente e aggiorna la pagina finche' serve."""
    ultimo = 0.0
    while True:
        try:
            ev = s.coda.get(timeout=0.1)
        except queue.Empty:
            if not s.occupata() and s.coda.empty():
                yield _uscite(s)
                return
            continue
        if ev[0] == "_fine_thread":
            yield _uscite(s)
            return
        if ev[0] == "progresso":       # si aggiorna solo la barra, la chat resta com'e'
            yield (gr.skip(),) * 5 + (s.html_barra(),)
            continue
        s.applica(ev)
        if ev[0] == "conferma":
            _, domanda, dettaglio = ev
            testo = f"### ⚠️ {domanda}"
            if dettaglio:
                lingua = "python" if "Python" in domanda else ""
                testo += f"\n\n```{lingua}\n{dettaglio[:6000]}\n```"
            yield _uscite(s, attesa=True, dettaglio_conferma=testo)
            return  # l'agente aspetta: si riprende con i pulsanti Esegui/Annulla
        adesso = time.time()
        if ev[0] not in ("testo", "ragionamento") or adesso - ultimo > 0.08:
            ultimo = adesso
            yield _uscite(s)


def invia(messaggio, request: gr.Request):
    s = sessione(request)
    if s.occupata():
        yield _uscite(s)
        return
    messaggio = messaggio or {}
    testo = (messaggio.get("text") or "").strip()
    files = [f if isinstance(f, str) else (f.get("path") if isinstance(f, dict) else getattr(f, "path", None))
             for f in messaggio.get("files") or []]
    files = [f for f in files if f]
    if not testo and not files:
        yield _uscite(s)
        return

    for f in files:
        s.chat.append({"role": "user", "content": {"path": f}})
    if testo:
        s.chat.append({"role": "user", "content": testo})

    if files:
        s.chat.append({"role": "assistant", "content": "",
                       "metadata": {"title": "📎 Preparo gli allegati...", "status": "pending"}})
        yield (list(s.chat), gr.update(value=None, interactive=False), gr.update(visible=False),
               gr.update(), gr.update(interactive=True), gr.skip())
    contenuto, note = A.prepara_messaggio(testo, files)
    if files:
        s.chat[-1] = {"role": "assistant", "content": "\n".join(f"- {n}" for n in note),
                      "metadata": {"title": f"📎 Allegati: {len(files)}", "status": "done"}}

    s.avvia(contenuto)
    yield (list(s.chat), gr.update(value=None, interactive=False), gr.update(visible=False),
           gr.update(), gr.update(interactive=True), gr.skip())
    yield from consuma(s)


def rispondi_conferma(si: bool, request: gr.Request):
    s = sessione(request)
    if s.in_attesa_conferma:
        s.chat.append({"role": "assistant", "content": "✅ *Confermato*" if si else "❌ *Annullato*"})
        s.risposta_conferma = si
        s.evento_conferma.set()
    yield _uscite(s)
    yield from consuma(s)


def conferma_si(request: gr.Request):
    yield from rispondi_conferma(True, request)


def conferma_no(request: gr.Request):
    yield from rispondi_conferma(False, request)


def ferma(request: gr.Request):
    s = sessione(request)
    s.agente.stop.set()
    if s.in_attesa_conferma:
        s.risposta_conferma = False
        s.evento_conferma.set()
    yield _uscite(s)
    yield from consuma(s)


def nuova_conversazione(request: gr.Request):
    s = sessione(request)
    if s.occupata():
        s.agente.stop.set()
        s.evento_conferma.set()
        s.thread.join(timeout=10)
    while not s.coda.empty():
        s.coda.get_nowait()
    s.agente.azzera()
    s.chat = []
    s._azzera_tracce()
    return _uscite(s)


def cambia_stile(scelta, valore, request: gr.Request):
    """Scelto uno stile pronto: lo slider si sposta sul suo valore (Automatico e Manuale lo lasciano dov'e')."""
    sessione(request).agente.stile = float(valore) if scelta == A.STILE_MANUALE else scelta
    fissa = A.STILI.get(scelta)
    return gr.update() if fissa is None else fissa


def cambia_temperatura(valore, request: gr.Request):
    """Mosso lo slider: vale il suo numero e lo stile passa a Manuale."""
    sessione(request).agente.stile = float(valore)
    return A.STILE_MANUALE


def apri_cartella():
    os.makedirs(A.CARTELLA_LAVORO, exist_ok=True)
    os.startfile(A.CARTELLA_LAVORO)


def apri_cartella_manuali():
    os.makedirs(M.CARTELLA_MANUALI, exist_ok=True)
    os.startfile(M.CARTELLA_MANUALI)


def crea_manuale_ui(file, titolo, sottotitolo, azienda, autore, versione, revisione, colore, formati):
    if not file:
        yield "⚠️ Carica prima un documento.", None, gr.update(interactive=True)
        return
    if not formati:
        yield "⚠️ Scegli almeno un formato (Word o PDF).", None, gr.update(interactive=True)
        return
    M.salva_preferenze(azienda=azienda, autore=autore, colore=colore)
    passi = []
    try:
        for ev in M.crea_manuale(file, titolo=titolo.strip(), sottotitolo=sottotitolo.strip(),
                                 azienda=azienda.strip(), autore=autore.strip(),
                                 versione=versione.strip() or "1.0", colore=colore, formati=formati,
                                 revisione=revisione.strip()):
            if isinstance(ev, str):
                passi.append(ev)
                yield "\n\n".join(passi) + "\n\n⏳ *in corso...*", None, gr.update(interactive=False)
            else:
                passi.append(f"✅ **Fatto in {ev['secondi']} secondi.** Salvato in:\n`{ev['cartella']}`")
                passi += [f"⚠️ {a}" for a in ev["avvisi"]]
                yield "\n\n".join(passi), ev["file"], gr.update(interactive=True)
    except Exception as e:
        msg = str(e)
        if "Connection" in msg or "connect" in msg.lower():
            msg = f"il server llama non risponde su {A.LLAMA_URL}. Avvialo con avvia_llama.bat e riprova."
        passi.append(f"❌ **Errore:** {msg}")
        yield "\n\n".join(passi), None, gr.update(interactive=True)


def _errore_leggibile(e):
    msg = str(e)
    if "Connection" in msg or "connect" in msg.lower():
        msg = f"il server llama non risponde su {A.LLAMA_URL}: avvia llama-server e riprova."
    return msg


def traduci_ui(file, lingua, formati):
    if not file:
        yield "⚠️ Carica prima un documento.", None, gr.update(interactive=True)
        return
    if not lingua:
        yield "⚠️ Scegli la lingua.", None, gr.update(interactive=True)
        return
    M.salva_preferenze(lingua_traduzione=lingua)
    passi = []
    try:
        for ev in T.traduci(file, lingua, formati or ("Word", "PDF")):
            if isinstance(ev, str):
                passi.append(ev)
                yield "\n\n".join(passi) + "\n\n⏳ *in corso...*", None, gr.update(interactive=False)
            else:
                passi.append(f"✅ **Tradotto in {ev['secondi']} secondi.** Salvato in:\n`{ev['cartella']}`")
                yield "\n\n".join(passi), ev["file"], gr.update(interactive=True)
    except Exception as e:
        passi.append(f"❌ **Errore:** {_errore_leggibile(e)}")
        yield "\n\n".join(passi), None, gr.update(interactive=True)


def traduci_incollato_ui(testo, lingua):
    if not (testo or "").strip():
        return "⚠️ Incolla prima un testo.", None
    if not lingua:
        return "⚠️ Scegli la lingua.", None
    M.salva_preferenze(lingua_traduzione=lingua)
    try:
        risultato, p = T.traduci_incollato(testo, lingua)
        return risultato, [p]
    except Exception as e:
        return f"❌ Errore: {_errore_leggibile(e)}", None


# ---------------------------------------------------------------- Studio creativo
LAVORI_STUDIO = {}   # sessione del browser -> lavoro in corso (per il pulsante Ferma)

AIUTO_DESCRIZIONE = {
    S.FOTO: ("Descrivi la foto che vuoi", "Es. un quadro elettrico industriale ordinato, luce naturale, "
             "con un cartello \"QUADRO GENERALE\""),
    S.MODIFICA: ("Cosa vuoi cambiare nella foto", "Es. cambia il colore del furgone in rosso; togli la persona "
                 "sullo sfondo; metti il logo della foto di riferimento sulla fiancata"),
    S.VIDEO: ("Descrivi la scena", "Es. un elettricista apre un quadro in un garage e controlla gli "
              "interruttori con il tester, luce del pomeriggio"),
    S.VIDEO_UOMO: ("Descrivi la scena e il personaggio", "Es. un elettricista di 40 anni in tuta blu davanti a "
                   "un quadro elettrico in una villetta, sorridente"),
    S.VIDEO_DONNA: ("Descrivi la scena e il personaggio", "Es. una tecnica sorridente con camicia azzurra "
                    "davanti a un impianto fotovoltaico sul tetto, giornata di sole"),
    S.VIDEO_DUE: ("Descrivi la scena e i due personaggi", "Es. un elettricista di 40 anni in tuta blu e una "
                  "cliente in una cucina moderna, davanti al quadro elettrico appena sistemato"),
    S.MUSICA: ("Di cosa parla e che stile deve avere", "Es. canzone pop allegra su un elettricista che torna a "
               "casa la sera; oppure: musica di sottofondo rilassante per un video aziendale"),
}


def studio_cambia_modo(modo):
    video, parla = modo in S.MODI_VIDEO, modo in S.MODI_PARLATI
    etichetta, esempio = AIUTO_DESCRIZIONE.get(modo, ("Descrizione", ""))
    if modo == S.MUSICA:
        secondi = gr.update(visible=True, minimum=10, maximum=240, step=5, value=60,
                            label="Durata massima (secondi)", info="")
    else:
        secondi = gr.update(visible=video, minimum=2, maximum=30, step=1, value=5, label="Durata del video (secondi)",
                            info=INFO_DURATA)
    foto_label = "Foto da modificare" if modo == S.MODIFICA else "Foto (facoltativa): prodotto per lo spot o prima scena"
    return (
        gr.update(label=etichetta, placeholder=esempio, value=""),                         # descrizione
        gr.update(visible=parla, value="", lines=5 if modo == S.VIDEO_DUE else 3,
                  label=ETICHETTA_DIALOGO if modo == S.VIDEO_DUE else ETICHETTA_BATTUTA,
                  placeholder=ESEMPIO_DIALOGO if modo == S.VIDEO_DUE else ESEMPIO_BATTUTA),   # battuta
        gr.update(visible=parla or modo == S.MUSICA),                                     # lingua
        secondi,                                                                          # secondi
        gr.update(visible=modo in (S.FOTO,) + S.MODI_VIDEO,
                  value="quadrato" if modo == S.FOTO else "orizzontale"),                 # formato
        gr.update(visible=modo == S.MODIFICA or video, label=foto_label, value=None),     # foto
        gr.update(visible=modo == S.MODIFICA, value=None),                                # riferimento
        gr.update(visible=modo == S.MODIFICA or video, value="veloce"),                   # qualita
        gr.update(visible=modo == S.FOTO, value=1),                                       # varianti
        gr.update(visible=modo == S.MUSICA, value=S.TIPI_MUSICA[0]),                      # tipo musica
        gr.update(visible=False, value=""),                                               # testo canzone
        gr.update(visible=modo == S.MUSICA),                                              # voce canto
        gr.update(value=""),                                                              # avviso
        gr.update(visible=video, value=S.PRODOTTO),                                       # uso della foto
        gr.update(visible=video, value=""),                                               # suoni d'ambiente
    )


def studio_cambia_tipo(tipo):
    return (gr.update(visible=tipo == S.TIPI_MUSICA[1]),        # testo canzone
            gr.update(visible=tipo != S.TIPI_MUSICA[2]))        # voce canto


INFO_DURATA = ("Fino a 10 s: 2-3 minuti. Oltre 15 s il modello va fuori dal suo allenamento e i tempi "
               "crescono molto (30 s = circa 17 minuti).")
ETICHETTA_BATTUTA = "🗣️ Cosa deve dire il personaggio (esattamente)"
ESEMPIO_BATTUTA = "Es. Con il sole di oggi, risparmi già domani."
ETICHETTA_DIALOGO = "🗣️ Il dialogo: una battuta per riga, con davanti Uomo: o Donna:"
ESEMPIO_DIALOGO = ("Uomo: Buongiorno, ho finito il controllo.\nDonna: E com'è andata?\n"
                   "Uomo: Tutto a norma, può stare tranquilla.")


def studio_controlla_battuta(battuta, secondi, modo):
    if modo not in S.MODI_PARLATI or not (battuta or "").strip():
        return ""
    if modo == S.VIDEO_DUE:
        try:
            battute = S.leggi_dialogo(battuta)
        except ValueError as e:
            return f"⚠️ {e}"
        frasi = " ".join(f for _, f in battute)
        servono = S.stima_secondi_battuta(frasi) + round(0.3 * (len(battute) - 1))
        if servono > float(secondi or 5):
            return (f"⚠️ Il dialogo ha {len(frasi.split())} parole in {len(battute)} battute: servono circa "
                    f"**{servono} secondi** (ne hai scelti {int(float(secondi))}). Allunga la durata o accorcia.")
        return f"✅ {len(battute)} battute: il dialogo sta in {int(float(secondi))} secondi."
    servono = S.stima_secondi_battuta(battuta)
    if servono > float(secondi or 5):
        return (f"⚠️ La frase ha {len(battuta.split())} parole: per dirla con calma servono circa "
                f"**{servono} secondi** (ne hai scelti {int(float(secondi))}). Allunga la durata o accorcia la frase.")
    return f"✅ La frase sta comodamente in {int(float(secondi))} secondi."


def _uscite_studio(log, file=(), prompt="", in_corso=False, modo="", barra=""):
    immagini = [f for f in file if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
    video = next((f for f in file if f.lower().endswith((".mp4", ".webm", ".mov"))), None)
    audio = next((f for f in file if f.lower().endswith((".mp3", ".wav", ".flac"))), None)
    return (log,
            gr.update(value=immagini or None, visible=bool(immagini) or modo in (S.FOTO, S.MODIFICA)),
            gr.update(value=video, visible=bool(video) or modo in S.MODI_VIDEO),
            gr.update(value=audio, visible=bool(audio) or modo == S.MUSICA),
            prompt,
            gr.update(interactive=not in_corso),
            gr.update(interactive=in_corso),
            gr.update(value=barra, visible=bool(barra)))


def studio_genera(modo, descrizione, battuta, lingua, secondi, formato, foto, riferimento, qualita, varianti,
                  tipo_musica, testo_canzone, voce_canto, stessa=False, prompt_prima="", uso_foto=S.PRODOTTO, suoni="",
                  request: gr.Request=None):
    descrizione = (descrizione or "").strip()
    prompt_fisso = (prompt_prima or "").strip() if stessa else ""
    errore = None
    if stessa and not prompt_fisso:
        errore = "⚠️ Non c'e' ancora una sceneggiatura da riusare: togli la spunta e crea prima una volta."
    if errore or prompt_fisso:
        pass
    elif modo != S.MUSICA and not descrizione:
        errore = "⚠️ Scrivi prima la descrizione."
    elif modo == S.MUSICA and not descrizione and tipo_musica != S.TIPI_MUSICA[1]:
        errore = "⚠️ Scrivi di cosa parla la canzone o che musica vuoi."
    elif modo == S.MODIFICA and not foto:
        errore = "⚠️ Carica la foto da modificare."
    elif modo in S.MODI_PARLATI and not (battuta or "").strip():
        errore = "⚠️ Scrivi la frase che deve dire il personaggio."
    elif modo == S.VIDEO_DUE and studio_controlla_battuta(battuta, 99, modo).startswith("⚠️"):
        errore = studio_controlla_battuta(battuta, 99, modo)
    elif modo == S.MUSICA and tipo_musica == S.TIPI_MUSICA[1] and not (testo_canzone or "").strip():
        errore = "⚠️ Scrivi il testo della canzone."
    if errore:
        yield _uscite_studio(errore, modo=modo)
        return

    lavoro = S.Lavoro()
    chiave = request.session_hash if request else "locale"
    LAVORI_STUDIO[chiave] = lavoro
    lavoro.avvia(lambda l: S.esegui(
        modo, l, descrizione=descrizione or "song", battuta=battuta or "", lingua=lingua or "Italiano",
        secondi=secondi, formato=formato, foto=foto, riferimento=riferimento, qualita=qualita,
        varianti=varianti, tipo_musica=tipo_musica, testo_canzone=testo_canzone or "", voce_canto=voce_canto,
        prompt_fisso=prompt_fisso, uso_foto=uso_foto, suoni=suoni or ""))
    inizio = time.time()
    while not lavoro.fine.wait(1.0):
        barra = AV.barra(lavoro.percorso.vista("N43 prepara il lavoro"))
        yield _uscite_studio("\n\n".join(lavoro.passi), prompt=lavoro.prompt, in_corso=True, modo=modo, barra=barra)
    log = "\n\n".join(lavoro.passi)
    if lavoro.errore:
        log += f"\n\n❌ **Errore:** {lavoro.errore}"
    else:
        log += "\n\n✅ **Fatto.** Salvato in:\n" + "\n".join(f"`{f}`" for f in lavoro.file)
    LAVORI_STUDIO.pop(chiave, None)
    barra = "" if lavoro.errore else AV.barra({}, f"✅ Fatto in {AV.tempo(time.time() - inizio)}")
    yield _uscite_studio(log, lavoro.file, lavoro.prompt, modo=modo, barra=barra)


def studio_ferma(request: gr.Request):
    lavoro = LAVORI_STUDIO.get(request.session_hash if request else "locale")
    if lavoro:
        lavoro.stop.set()


def studio_apri_cartella(modo):
    cartella = {S.MUSICA: A.CARTELLA_MUSICA}.get(modo, A.CARTELLA_VIDEO if modo in S.MODI_VIDEO
                                                 else A.CARTELLA_IMMAGINI)
    os.makedirs(cartella, exist_ok=True)
    os.startfile(cartella)


def apri_cartella_traduzioni():
    os.makedirs(T.CARTELLA_TRADUZIONI, exist_ok=True)
    os.startfile(T.CARTELLA_TRADUZIONI)


# =========================================================
# PAGINA
# =========================================================

CSS = """
#chat { flex-grow: 1; }
#conferma { border: 2px solid #e0a800; border-radius: 10px; padding: 8px; }
footer { display: none !important; }
""" + AV.CSS + STR.CSS

with gr.Blocks(title=f"{A.NOME} N43", fill_height=True) as pagina:
    gr.HTML(STR.pannello())        # schede video, CPU e RAM: si vedono da tutte le schede
    with gr.Row(equal_height=True):
        gr.Markdown(f"## 🏛️ {A.NOME} N43", scale=0, min_width=260)
        stato = gr.Markdown(stato_server(), scale=1)
        ricontrolla = gr.Button("🔄 Ricontrolla server", size="sm", scale=0, min_width=160)

    with gr.Tab("💬 Chat"):
        chat = gr.Chatbot(elem_id="chat", show_label=False, height="calc(62vh - 90px)", buttons=["copy"],
                          placeholder="**Ciao!** Scrivi una richiesta, trascina qui PDF, Word, Excel o foto, "
                                      "oppure incolla uno screenshot con **Ctrl+V**.\n\n"
                                      "Con ComfyUI acceso puoi anche chiedere:\n"
                                      "🎨 *«Fammi una foto realistica di un quadro elettrico ordinato»*  \n"
                                      "🖌️ *«Nella foto allegata cambia il colore del furgone in rosso»*  \n"
                                      "🎬 *«Anima questa foto: l'elettricista scende dal furgone, 5 secondi»*  \n"
                                      "🎵 *«Scrivi e canta una canzone pop di 1 minuto sul mio lavoro»*")

        with gr.Group(visible=False, elem_id="conferma") as pannello_conferma:
            testo_conferma = gr.Markdown()
            with gr.Row():
                btn_si = gr.Button("✅ Esegui", variant="primary")
                btn_no = gr.Button("❌ Annulla", variant="stop")

        barra_chat = gr.HTML(visible=False)

        casella = gr.MultimodalTextbox(
            show_label=False, file_count="multiple", sources=["upload"], autofocus=True,
            placeholder="Scrivi qui... (Invio per inviare, Maiusc+Invio per andare a capo)")

        with gr.Row():
            btn_nuova = gr.Button("🗒️ Nuova conversazione", size="sm")
            btn_ferma = gr.Button("⏹ Ferma", size="sm", interactive=False)
            btn_cartella = gr.Button("📂 Apri cartella di lavoro", size="sm")
        with gr.Row():
            stile = gr.Radio([*A.STILI, A.STILE_MANUALE], value=A.STILE_PREDEFINITO, label="Stile delle risposte",
                             info="Automatico sceglie in base alla domanda (tecnica = Preciso). "
                                  "Se muovi lo slider passa a Manuale.")
            temperatura = gr.Slider(0, A.TEMPERATURA_MAX, value=A.STILI["Equilibrato"], step=0.05,
                                    label="Temperatura", info="0 = rigoroso e ripetibile · 0.4 = equilibrato · "
                                                              "0.8 = fantasioso · oltre 1 = imprevedibile")

    with gr.Tab("🎬 Studio creativo"):
        gr.Markdown("Scegli cosa vuoi creare e compila i campi **in italiano**: N43 prepara il prompt per "
                    "ComfyUI e genera il risultato. *ComfyUI deve essere acceso.*")
        with gr.Row():
            with gr.Column(scale=3):
                s_modo = gr.Dropdown(S.MODI, value=S.FOTO, label="Cosa vuoi creare?", interactive=True)
                s_descr = gr.Textbox(label=AIUTO_DESCRIZIONE[S.FOTO][0], lines=4,
                                     placeholder=AIUTO_DESCRIZIONE[S.FOTO][1])
                s_battuta = gr.Textbox(label=ETICHETTA_BATTUTA, lines=3, visible=False, placeholder=ESEMPIO_BATTUTA)
                s_avviso = gr.Markdown("")
                s_suoni = gr.Textbox(label="🔊 Suoni d'ambiente (facoltativo)", lines=1, visible=False,
                                     placeholder="Es. onde del mare e gabbiani; pioggia sui vetri; crepitio del camino",
                                     info="Nei video parlati N43 li genera a parte e li mescola sotto le voci "
                                          "(circa 1 minuto in piu'). Vuoto = sottofondo tranquillo.")
                with gr.Row():
                    s_lingua = gr.Dropdown(S.LINGUE_PARLATO, value="Italiano", label="Lingua", visible=False,
                                           allow_custom_value=True)
                    s_secondi = gr.Slider(2, 30, value=5, step=1, label="Durata del video (secondi)", info=INFO_DURATA,
                                          visible=False)
                with gr.Row():
                    s_formato = gr.Radio(["quadrato", "orizzontale", "verticale"], value="quadrato",
                                         label="Formato")
                    s_varianti = gr.Slider(1, 4, value=1, step=1, label="Quante varianti")
                    s_qualita = gr.Radio(["veloce", "alta"], value="veloce", label="Qualità", visible=False,
                                         info="Alta: più pulita ma diversi minuti")
                with gr.Row():
                    s_foto = gr.Image(label="Foto da modificare", type="filepath", visible=False, height=220)
                    s_rif = gr.Image(label="Foto di riferimento (facoltativa, es. un logo)", type="filepath",
                                     visible=False, height=220)
                s_uso_foto = gr.Radio(S.USI_FOTO, value=S.PRODOTTO, label="Come usare la foto", visible=False,
                                      info="Prodotto: N43 crea la scena e ci mette il tuo oggetto identico "
                                           "(circa 1 minuto in piu'). Prima scena: il video parte dalla foto.")
                s_tipo = gr.Radio(S.TIPI_MUSICA, value=S.TIPI_MUSICA[0], label="Tipo di brano", visible=False)
                s_voce_canto = gr.Radio(S.VOCI_CANTO, value=S.VOCI_CANTO[0], label="Chi canta", visible=False)
                s_testo = gr.Textbox(label="Testo della canzone", lines=10, visible=False,
                                     placeholder="[Verse]\n...\n[Chorus]\n...")
                with gr.Row():
                    s_via = gr.Button("✨ Crea", variant="primary", scale=3)
                    s_ferma = gr.Button("⏹ Ferma", interactive=False, scale=1)
                s_stessa = gr.Checkbox(False, label="🔁 Rifai con la stessa sceneggiatura (cambia solo il seme: "
                                       "risultato simile ma diverso)",
                                       info="Usa il prompt qui a destra, anche se lo hai ritoccato tu. "
                                            "Togli la spunta per una scena nuova.")
            with gr.Column(scale=2):
                s_barra = gr.HTML(visible=False)
                s_log = gr.Markdown("*Avanzamento: qui vedrai i passi della creazione.*")
                s_galleria = gr.Gallery(label="Foto", columns=2, height=360, visible=True)
                s_video = gr.Video(label="Video", visible=False, height=360)
                s_audio = gr.Audio(label="Brano", visible=False, type="filepath")
                with gr.Accordion("Prompt inglese usato (per ComfyUI) - puoi ritoccarlo e rifare con la spunta 🔁", open=False):
                    s_prompt = gr.Textbox(show_label=False, lines=12, buttons=["copy"], interactive=True)
                s_apri = gr.Button("📂 Apri la cartella dei risultati", size="sm")

    with gr.Tab("📘 Crea manuale"):
        pref = M.leggi_preferenze()
        gr.Markdown("Carica un documento **.txt**, **.docx**, **.md** o **.pdf**: N43 lo riorganizza in un "
                    "manuale professionale con copertina, registro revisioni, indice, legenda dei simboli, "
                    "capitoli numerati e glossario, e lo salva in **Word** (modificabile) e **PDF**.")
        with gr.Row():
            with gr.Column(scale=3):
                m_file = gr.File(label="Documento di partenza", type="filepath",
                                 file_types=[".txt", ".docx", ".md", ".pdf"])
                with gr.Row():
                    m_titolo = gr.Textbox(label="Titolo", placeholder="Vuoto = lo propone N43")
                    m_sotto = gr.Textbox(label="Sottotitolo", placeholder="Vuoto = lo propone N43")
                with gr.Row():
                    m_azienda = gr.Textbox(label="Azienda", value=pref.get("azienda", ""))
                    m_autore = gr.Textbox(label="Autore / reparto", value=pref.get("autore", ""))
                with gr.Row():
                    m_versione = gr.Textbox(label="Versione", value="1.0", scale=1)
                    m_revisione = gr.Textbox(label="Descrizione revisione", placeholder="Prima emissione", scale=3)
                with gr.Row():
                    m_colore = gr.Radio(list(M.TEMI), value=pref.get("colore", "Blu"), label="Colore")
                    m_formati = gr.CheckboxGroup(["Word", "PDF"], value=["Word", "PDF"], label="Formati")
                m_crea = gr.Button("📘 Crea il manuale", variant="primary")
            with gr.Column(scale=2):
                m_log = gr.Markdown("*Avanzamento: qui vedrai i passi della creazione.*")
                m_uscita = gr.File(label="File creati (clic per scaricare)", file_count="multiple",
                                   interactive=False)
                m_apri = gr.Button("📂 Apri la cartella dei manuali", size="sm")
                gr.Markdown(
                    "**Per aggiornare un manuale**\n"
                    "- modifica direttamente il file **Word** (stili e indice sono già pronti), oppure\n"
                    "- modifica il file **.md** creato da N43 (si apre con il Blocco note) e ricaricalo qui: "
                    "Word e PDF vengono rigenerati senza riscrivere il testo. Ricordati di alzare la "
                    "**versione** e descrivere la **revisione**.\n\n"
                    "*Nel Word, se l'indice non mostra i numeri di pagina: clic destro sull'indice → "
                    "Aggiorna campo.*")

    with gr.Tab("🌍 Traduci"):
        lingua_pref = M.leggi_preferenze().get("lingua_traduzione", "Inglese")
        gr.Markdown("Traduci **manuali** e **testi** con il modello locale. I manuali creati da N43 vengono "
                    "tradotti completi (anche indice, legenda, avvisi e numeri di pagina) e reimpaginati in "
                    "Word e PDF; i file **Word** mantengono stili, tabelle, intestazioni e piè di pagina.")
        with gr.Row():
            with gr.Column(scale=3):
                t_lingua = gr.Dropdown(list(T.LINGUE), value=lingua_pref, label="Lingua di destinazione",
                                       allow_custom_value=True,
                                       info="Se la lingua non c'è, scrivila (es. Catalano, Albanese...).")
                with gr.Tab("📄 File"):
                    t_file = gr.File(label="Documento da tradurre: manuale N43 (.md, oppure .docx/.pdf con il "
                                           "suo .md accanto), Word, testo o PDF",
                                     type="filepath", file_types=[".txt", ".md", ".docx", ".pdf", ".csv"])
                    t_formati = gr.CheckboxGroup(["Word", "PDF"], value=["Word", "PDF"],
                                                 label="Formati per i manuali N43")
                    t_via = gr.Button("🌍 Traduci il file", variant="primary")
                with gr.Tab("✍️ Testo incollato"):
                    t_testo = gr.Textbox(label="Testo da tradurre", lines=10, placeholder="Incolla qui il testo...")
                    t_via_testo = gr.Button("🌍 Traduci il testo", variant="primary")
                    t_risultato = gr.Textbox(label="Traduzione", lines=10, buttons=["copy"])
            with gr.Column(scale=2):
                t_log = gr.Markdown("*Avanzamento: qui vedrai i passi della traduzione.*")
                t_uscita = gr.File(label="File creati (clic per scaricare)", file_count="multiple",
                                   interactive=False)
                t_apri = gr.Button("📂 Apri la cartella delle traduzioni", size="sm")
                gr.Markdown("*I manuali tradotti vengono salvati accanto all'originale, con la sigla della "
                            "lingua nel nome (es. `_EN`). Gli altri file vanno in `lavoro\\traduzioni`. "
                            "Nessun file viene mai sovrascritto.*")

    uscite = [chat, casella, pannello_conferma, testo_conferma, btn_ferma, barra_chat]
    casella.submit(invia, casella, uscite)
    btn_si.click(conferma_si, None, uscite)
    btn_no.click(conferma_no, None, uscite)
    btn_ferma.click(ferma, None, uscite)
    btn_nuova.click(nuova_conversazione, None, uscite)
    btn_cartella.click(apri_cartella)
    # .input scatta solo quando e' l'utente a toccare il comando: i due non si rincorrono
    stile.input(cambia_stile, [stile, temperatura], temperatura, show_progress="hidden", api_name="cambia_stile")
    temperatura.input(cambia_temperatura, temperatura, stile, show_progress="hidden",
                      trigger_mode="always_last", api_name="cambia_temperatura")
    ricontrolla.click(stato_server, None, stato)
    pagina.load(stato_server, None, stato)   # a ogni apertura/ricarica della pagina mostra il modello attuale
    m_crea.click(crea_manuale_ui, [m_file, m_titolo, m_sotto, m_azienda, m_autore, m_versione, m_revisione,
                                   m_colore, m_formati], [m_log, m_uscita, m_crea])
    m_apri.click(apri_cartella_manuali)
    t_via.click(traduci_ui, [t_file, t_lingua, t_formati], [t_log, t_uscita, t_via])
    t_via_testo.click(traduci_incollato_ui, [t_testo, t_lingua], [t_risultato, t_uscita])
    t_apri.click(apri_cartella_traduzioni)

    campi_modo = [s_descr, s_battuta, s_lingua, s_secondi, s_formato, s_foto, s_rif, s_qualita, s_varianti,
                  s_tipo, s_testo, s_voce_canto, s_avviso, s_uso_foto, s_suoni]
    s_modo.change(studio_cambia_modo, s_modo, campi_modo)
    s_modo.change(lambda m: _uscite_studio("*Avanzamento: qui vedrai i passi della creazione.*", modo=m)[:4],
                  s_modo, [s_log, s_galleria, s_video, s_audio])
    s_modo.change(lambda m: False, s_modo, s_stessa)
    s_tipo.change(studio_cambia_tipo, s_tipo, [s_testo, s_voce_canto])
    s_battuta.change(studio_controlla_battuta, [s_battuta, s_secondi, s_modo], s_avviso)
    s_secondi.change(studio_controlla_battuta, [s_battuta, s_secondi, s_modo], s_avviso)
    s_via.click(studio_genera, [s_modo, s_descr, s_battuta, s_lingua, s_secondi, s_formato, s_foto, s_rif,
                                s_qualita, s_varianti, s_tipo, s_testo, s_voce_canto, s_stessa, s_prompt, s_uso_foto, s_suoni],
                [s_log, s_galleria, s_video, s_audio, s_prompt, s_via, s_ferma, s_barra], show_progress="hidden")
    s_ferma.click(studio_ferma, None, None)
    s_apri.click(studio_apri_cartella, s_modo, None)


if __name__ == "__main__":
    print(f"\n{A.NOME} N43 - apri http://127.0.0.1:{PORTA} nel browser\n")
    pagina.queue(default_concurrency_limit=4).launch(
        server_name="127.0.0.1", server_port=PORTA, inbrowser=not os.environ.get("N43_NO_BROWSER"),
        theme=gr.themes.Soft(), css=CSS, head=STR.HEAD, app_kwargs={"routes": STR.ROTTE},
        footer_links=[], allowed_paths=[A.CARTELLA_LAVORO])
