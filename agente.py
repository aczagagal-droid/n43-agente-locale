# -*- coding: utf-8 -*-
"""
ARCHITECT v11 (N43) - cuore dell'agente.
Usato sia dall'interfaccia nel browser (interfaccia.py) sia dalla riga di comando (n43.py).

L'agente parla con llama-server (llama.cpp) tramite le API compatibili OpenAI,
usa le chiamate a strumenti native e accetta allegati (PDF, Word, Excel, testo, foto).
"""

import os
import io
import sys
import json
import time
import base64
import shutil
import threading
import subprocess
from datetime import datetime

import requests
from bs4 import BeautifulSoup
from openai import OpenAI

# =========================================================
# CONFIGURAZIONE
# =========================================================

NOME = "Architect"     # nome dell'agente: cambialo qui

LLAMA_URL = os.environ.get("N43_LLAMA_URL", "http://127.0.0.1:8080/v1")

CARTELLA_PROGETTO = os.path.dirname(os.path.abspath(__file__))
CARTELLA_LAVORO = os.environ.get("N43_LAVORO", os.path.join(CARTELLA_PROGETTO, "lavoro"))
CARTELLA_ALLEGATI = os.path.join(CARTELLA_LAVORO, "allegati")
CARTELLA_MEMORIA = os.path.join(CARTELLA_PROGETTO, "memoria")

MAX_PASSI = 15                    # strumenti consecutivi massimi per una richiesta
MAX_TOKEN_RISPOSTA = 4096         # Gemma ragiona prima di rispondere: serve margine
MAX_CARATTERI_STRUMENTO = 8000    # testo massimo di uno strumento passato al modello
MAX_CARATTERI_ALLEGATO = 20000    # testo massimo di un allegato inserito nel messaggio
MAX_MESSAGGI_STORIA = 30          # messaggi tenuti nella conversazione (contesto da 32k)
TURNI_CON_IMMAGINI = 2            # le foto restano visibili al modello per gli ultimi N messaggi utente
LATO_MAX_IMMAGINE = 1536          # le foto piu' grandi vengono ridotte
MAX_PAGINE_SCANSIONE = 6          # pagine di un PDF scansionato mostrate come immagini

# Temperatura: quanto il modello "rischia" e varia le parole. Bassa = risposte rigorose e ripetibili,
# alta = piu' fantasia. "Automatico" la sceglie in base alla domanda.
STILI = {
    "Automatico": None,
    "Preciso": 0.1,       # calcoli, codice, dati, diagnosi guasti
    "Equilibrato": 0.4,   # spiegazioni, consigli, domande generali
    "Creativo": 0.8,      # testi pubblicitari, idee, storie
}
STILE_PREDEFINITO = "Automatico"
STILE_MANUALE = "Manuale"         # temperatura scelta con lo slider: lo stile e' direttamente un numero
TEMPERATURA_MAX = 1.2             # oltre il modello locale comincia a perdere il filo
PAROLE_CREATIVE = ("storia", "racconto", "poesia", "slogan", "pubblicit", "inventa", "idee", "brainstorm",
                   "fantasia", "creativ", "nome per", "nomi per", "post per", "frase ad effetto", "battuta",
                   "canzone", "jingle", "testo per", "ritornello")
PAROLE_DISCORSIVE = ("spiega", "spiegami", "cos'e", "cosa e'", "che cos", "perche", "perché", "consiglio",
                     "consigli", "differenza", "riassum", "parlami", "come funziona", "opinione", "secondo te")


def temperatura_per(richiesta: str, stile: str = STILE_PREDEFINITO) -> float:
    """Temperatura da usare per questa richiesta secondo lo stile scelto (nome di STILI o numero)."""
    if isinstance(stile, (int, float)):
        return max(0.0, min(TEMPERATURA_MAX, float(stile)))
    fissa = STILI.get(stile)
    if fissa is not None:
        return fissa
    t = richiesta.lower()
    if any(p in t for p in PAROLE_CREATIVE):
        return STILI["Creativo"]
    if any(p in t for p in PAROLE_DISCORSIVE):
        return STILI["Equilibrato"]
    return STILI["Preciso"]          # tecnico o con strumenti: massimo rigore

DOCKER_IMAGE = "python:3.11-slim"

# Modalita' ibrida: il modello locale e' il cervello (ragiona, pianifica, controlla),
# Claude Code con il Claude vero e' le mani (modifica file, esegue comandi).
MANI_CLAUDE = os.environ.get("N43_MANI", "").strip().lower() == "claude"
CARTELLA_MANI = os.environ.get("N43_PROGETTO", "").strip()   # cartella in cui lavora Claude
TIMEOUT_CLAUDE = 30 * 60                                     # secondi massimi per un incarico
STRUMENTI_CLAUDE = "Read,Edit,Write,MultiEdit,Glob,Grep,Bash,PowerShell,TodoWrite"
ISTRUZIONI_MANI = """Stai lavorando come "mani" di un altro assistente: un modello locale fa da cervello,
ha gia' deciso cosa fare e ti passa le istruzioni. Eseguile fedelmente nella cartella corrente.
- Non allargare il compito e non cambiare le scelte di progetto. Se un'istruzione e' ambigua, impossibile
  o pericolosa, fermati e spiegalo nel resoconto invece di improvvisare.
- Verifica il lavoro quando e' possibile (es. compila o esegui i test indicati).
- Alla fine scrivi un resoconto breve in italiano: cosa hai fatto, file creati o modificati,
  comandi eseguiti con il loro esito, problemi rimasti."""

ESTENSIONI_IMMAGINE = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

os.makedirs(CARTELLA_LAVORO, exist_ok=True)

# =========================================================
# CONFERMA DELLE AZIONI
# Ogni interfaccia imposta la propria funzione di conferma per il thread che esegue l'agente.
# =========================================================

_locale = threading.local()


def conferma_da_console(domanda: str, dettaglio: str = "") -> bool:
    if dettaglio:
        print("\n" + dettaglio)
    return input(f"\n[CONFERMA] {domanda} (s/n): ").strip().lower() in ("s", "si", "sì", "y", "yes")


def conferma(domanda: str, dettaglio: str = "") -> bool:
    funzione = getattr(_locale, "conferma", None) or conferma_da_console
    return funzione(domanda, dettaglio)

# =========================================================
# UTILITA'
# =========================================================

def percorso(path: str) -> str:
    """Percorso assoluto: se relativo, parte dalla cartella di lavoro."""
    p = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    if not os.path.isabs(p):
        p = os.path.join(CARTELLA_LAVORO, p)
    return os.path.normpath(p)


def dentro_lavoro(p: str) -> bool:
    base = os.path.normcase(os.path.abspath(CARTELLA_LAVORO))
    q = os.path.normcase(os.path.abspath(p))
    return q == base or q.startswith(base + os.sep)


# Parametri degli strumenti che fanno LEGGERE un file o una cartella: fuori dalla cartella di lavoro
# serve la conferma dell'utente, perche' una pagina web o un documento potrebbero ingannare il modello.
PERCORSI_LETTI = {
    "read_file": ("path",), "list_dir": ("path",), "crea_manuale": ("path",), "traduci": ("path",),
    "genera_video": ("foto_partenza",), "modifica_foto": ("foto", "riferimento1", "riferimento2"),
}


def lettura_libera(p: str) -> bool:
    """True se il percorso si puo' leggere senza chiedere: cartella di lavoro e, in modalita' ibrida, progetto."""
    for base in (CARTELLA_LAVORO, CARTELLA_MANI if MANI_CLAUDE else ""):
        if not base:
            continue
        # prima il percorso scritto (non tocca dischi di rete), poi quello reale (collegamenti che portano fuori)
        for risolvi in (os.path.abspath, os.path.realpath):
            b, q = os.path.normcase(risolvi(base)), os.path.normcase(risolvi(p))
            if q != b and not q.startswith(b.rstrip(os.sep) + os.sep):
                break
        else:
            return True
    return False


def taglia(testo, limite: int = MAX_CARATTERI_STRUMENTO) -> str:
    testo = str(testo)
    if len(testo) <= limite:
        return testo
    return testo[:limite] + f"\n\n[... tagliato: altri {len(testo) - limite} caratteri ...]"

# =========================================================
# LETTURA DOCUMENTI
# =========================================================

def testo_pdf(p: str):
    """Restituisce (testo, numero_pagine)."""
    import pymupdf
    with pymupdf.open(p) as doc:
        pagine = [f"--- pagina {i + 1} ---\n{pg.get_text()}" for i, pg in enumerate(doc)]
        return "\n".join(pagine), len(doc)


def immagini_pdf(p: str, max_pagine: int = MAX_PAGINE_SCANSIONE):
    """Pagine del PDF trasformate in immagini PNG (per i PDF scansionati)."""
    import pymupdf
    risultato = []
    with pymupdf.open(p) as doc:
        for i, pg in enumerate(doc):
            if i >= max_pagine:
                break
            risultato.append(pg.get_pixmap(dpi=130).tobytes("png"))
    return risultato


def read_file(path: str) -> str:
    """Legge testo, .docx, .pdf, .xlsx e .csv."""
    p = percorso(path)
    if not os.path.isfile(p):
        return f"ERRORE: il file non esiste: {p}"
    est = os.path.splitext(p)[1].lower()
    try:
        if est in ESTENSIONI_IMMAGINE:
            return ("Questo file e' un'immagine: non posso leggerla come testo. "
                    "L'utente puo' allegarla nella chat per fartela vedere.")
        if est == ".docx":
            from docx import Document
            doc = Document(p)
            testo = "\n".join(par.text for par in doc.paragraphs)
            for t in doc.tables:
                testo += "\n\n[tabella]"
                for r in t.rows:
                    testo += "\n" + " | ".join(c.text.strip() for c in r.cells)
            return testo
        if est == ".pdf":
            testo, pagine = testo_pdf(p)
            if len(testo.strip()) < 30 * pagine:
                testo += "\n\n[Il PDF sembra una scansione: contiene poco testo. Allegalo nella chat per vederne le pagine.]"
            return testo
        if est in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(p, read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets:
                out.append(f"--- foglio {ws.title} ---")
                for i, row in enumerate(ws.iter_rows(values_only=True)):
                    if i >= 500:
                        out.append("[... altre righe ...]")
                        break
                    out.append(" | ".join("" if v is None else str(v) for v in row))
            wb.close()
            return "\n".join(out)
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception as e:
        return f"ERRORE lettura {p}: {e}"


def immagine_data_uri(dati: bytes) -> str:
    """Riduce l'immagine se troppo grande e la restituisce come data URI."""
    from PIL import Image
    img = Image.open(io.BytesIO(dati))
    img.load()
    if img.mode not in ("RGB", "L"):
        sfondo = Image.new("RGB", img.size, "white")
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            sfondo.paste(img, mask=img.split()[-1])
        else:
            sfondo.paste(img.convert("RGB"))
        img = sfondo
    img.thumbnail((LATO_MAX_IMMAGINE, LATO_MAX_IMMAGINE))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def copia_allegato(origine: str) -> str:
    """Copia il file caricato nella cartella allegati, senza sovrascrivere."""
    os.makedirs(CARTELLA_ALLEGATI, exist_ok=True)
    nome = os.path.basename(origine)
    dest = os.path.join(CARTELLA_ALLEGATI, nome)
    if os.path.exists(dest):
        base, est = os.path.splitext(nome)
        dest = os.path.join(CARTELLA_ALLEGATI, f"{base}_{datetime.now():%Y%m%d_%H%M%S}{est}")
    shutil.copy2(origine, dest)
    return dest


def prepara_messaggio(testo: str, file_allegati=()):
    """
    Costruisce il contenuto del messaggio utente per il modello.
    Restituisce (contenuto, elenco_note) dove contenuto e' una stringa o una lista di parti
    (testo + immagini) nel formato OpenAI.
    """
    blocchi_testo = []
    immagini = []
    note = []
    for origine in file_allegati:
        try:
            p = copia_allegato(origine)
        except Exception as e:
            note.append(f"Impossibile copiare {origine}: {e}")
            continue
        nome = os.path.basename(p)
        est = os.path.splitext(p)[1].lower()
        try:
            if est in ESTENSIONI_IMMAGINE:
                with open(p, "rb") as f:
                    immagini.append(immagine_data_uri(f.read()))
                blocchi_testo.append(f"[Immagine allegata: {nome}, salvata in {p}]")
                note.append(f"foto {nome}")
            elif est == ".pdf":
                testo_doc, pagine = testo_pdf(p)
                if len(testo_doc.strip()) < 30 * pagine:
                    pagine_img = immagini_pdf(p)
                    immagini.extend(immagine_data_uri(x) for x in pagine_img)
                    blocchi_testo.append(
                        f"[PDF scansionato allegato: {nome} ({pagine} pagine), salvato in {p}. "
                        f"Ti mostro come immagini le prime {len(pagine_img)} pagine.]")
                    note.append(f"PDF scansionato {nome}: {len(pagine_img)} pagine come immagini")
                else:
                    blocchi_testo.append(f"[PDF allegato: {nome} ({pagine} pagine), salvato in {p}]\n"
                                         + taglia(testo_doc, MAX_CARATTERI_ALLEGATO))
                    note.append(f"PDF {nome}: {pagine} pagine di testo")
            else:
                contenuto = read_file(p)
                blocchi_testo.append(f"[File allegato: {nome}, salvato in {p}]\n"
                                     + taglia(contenuto, MAX_CARATTERI_ALLEGATO))
                note.append(f"file {nome}")
        except Exception as e:
            blocchi_testo.append(f"[Allegato {nome} non leggibile: {e}]")
            note.append(f"ERRORE su {nome}: {e}")

    testo = (testo or "").strip()
    if not testo and file_allegati:
        testo = "Guarda gli allegati e dimmi cosa contengono."
    testo_completo = "\n\n".join(blocchi_testo + [testo]) if blocchi_testo else testo

    if not immagini:
        return testo_completo, note
    parti = [{"type": "text", "text": testo_completo}]
    parti += [{"type": "image_url", "image_url": {"url": u}} for u in immagini]
    return parti, note

# =========================================================
# STRUMENTI
# =========================================================

def list_dir(path: str = ".") -> str:
    p = percorso(path)
    if not os.path.isdir(p):
        return f"ERRORE: la cartella non esiste: {p}"
    righe = []
    for nome in sorted(os.listdir(p))[:300]:
        completo = os.path.join(p, nome)
        if os.path.isdir(completo):
            righe.append(f"[DIR]  {nome}")
        else:
            righe.append(f"       {nome}  ({os.path.getsize(completo)} byte)")
    return f"{p}\n" + ("\n".join(righe) if righe else "(vuota)")


def write_file(path: str, content: str) -> str:
    p = percorso(path)
    if not dentro_lavoro(p) and not conferma("Scrivere un file FUORI dalla cartella di lavoro?", p):
        return "ANNULLATO dall'utente"
    if os.path.exists(p) and not conferma("Il file esiste gia': lo sovrascrivo?", p):
        return "ANNULLATO dall'utente"
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        return f"OK file salvato: {p}"
    except Exception as e:
        return f"ERRORE scrittura {p}: {e}"


def execute_python(code: str) -> str:
    if not conferma("Eseguo questo codice Python sul PC?", code):
        return "ANNULLATO dall'utente: il codice non e' stato eseguito"
    cartella = os.path.join(CARTELLA_LAVORO, "temp")
    os.makedirs(cartella, exist_ok=True)
    file_temp = os.path.join(cartella, "temp_exec.py")
    with open(file_temp, "w", encoding="utf-8") as f:
        f.write(code)
    try:
        r = subprocess.run([sys.executable, file_temp], capture_output=True, text=True,
                           timeout=120, cwd=CARTELLA_LAVORO, encoding="utf-8", errors="replace",
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        return f"CODICE USCITA: {r.returncode}\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}"
    except subprocess.TimeoutExpired:
        return "ERRORE: tempo scaduto (120 s)"


def docker_python(code: str) -> str:
    if not shutil.which("docker"):
        return "ERRORE: Docker non e' installato o non e' nel PATH. Usa execute_python."
    if not conferma("Eseguo questo codice in Docker?", code):
        return "ANNULLATO dall'utente"
    cartella = os.path.join(CARTELLA_LAVORO, "docker")
    os.makedirs(cartella, exist_ok=True)
    with open(os.path.join(cartella, "script.py"), "w", encoding="utf-8") as f:
        f.write(code)
    try:
        r = subprocess.run(["docker", "run", "--rm", "-v", f"{cartella}:/data", "-w", "/data",
                            DOCKER_IMAGE, "python", "script.py"],
                           capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
        return f"CODICE USCITA: {r.returncode}\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}"
    except subprocess.TimeoutExpired:
        return "ERRORE: tempo scaduto (300 s)"


def web_search(query: str) -> str:
    try:
        from ddgs import DDGS
        risultati = DDGS().text(query, max_results=6)
        if not risultati:
            return "Nessun risultato."
        return "\n\n".join(f"TITOLO: {r.get('title')}\nURL: {r.get('href')}\n{r.get('body')}"
                           for r in risultati)
    except Exception as e:
        return f"ERRORE ricerca web: {e}"


def fetch_web_page(url: str) -> str:
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for s in soup(["script", "style", "nav", "footer", "header"]):
            s.decompose()
        righe = [x.strip() for x in soup.get_text("\n").splitlines()]
        return "\n".join(x for x in righe if x)
    except Exception as e:
        return f"ERRORE pagina web: {e}"


def self_evolve(new_code: str, file: str = "agente.py") -> str:
    """Sostituisce un file dell'agente, con copia di sicurezza e controllo sintassi."""
    nome = os.path.basename(file)
    if nome not in ("agente.py", "interfaccia.py", "n43.py"):
        return "ERRORE: posso modificare solo agente.py, interfaccia.py o n43.py"
    try:
        compile(new_code, nome, "exec")
    except SyntaxError as e:
        return f"ERRORE: il nuovo codice ha errori di sintassi: {e}"
    destinazione = os.path.join(CARTELLA_PROGETTO, nome)
    proposta = os.path.join(CARTELLA_PROGETTO, f"proposta_{nome}")
    with open(proposta, "w", encoding="utf-8") as f:
        f.write(new_code)
    if not conferma(f"Sostituisco {nome} con la nuova versione proposta? (vale dal prossimo avvio)",
                    f"Proposta salvata in: {proposta}"):
        return f"ANNULLATO dall'utente. La proposta resta in {proposta}"
    backup = os.path.join(CARTELLA_PROGETTO, "backup", f"{nome[:-3]}_{datetime.now():%Y%m%d_%H%M%S}.py")
    os.makedirs(os.path.dirname(backup), exist_ok=True)
    shutil.copy2(destinazione, backup)
    shutil.move(proposta, destinazione)
    return f"OK {nome} aggiornato. Copia della versione precedente: {backup}. Riavviare per usarlo."


def avanza(testo: str):
    """Mostra nell'interfaccia un aggiornamento dello strumento in corso (se l'interfaccia lo supporta)."""
    ag = getattr(_locale, "agente", None)
    if ag is not None and ag.avanzamento_fn:
        try:
            ag.avanzamento_fn(ag.id_strumento, testo)
        except Exception:
            pass


def progresso(stato):
    """Avanzamento di una generazione ComfyUI (per la barra dell'interfaccia)."""
    ag = getattr(_locale, "agente", None)
    if ag is not None and ag.progresso_fn:
        try:
            ag.progresso_fn(stato)
        except Exception:
            pass


def _riassunto_azione(nome: str, dati: dict) -> str:
    if nome in ("Bash", "PowerShell"):
        return f"💻 {str(dati.get('command', ''))[:160]}"
    if nome in ("Edit", "MultiEdit", "Write", "Read"):
        icona = {"Read": "📖", "Write": "📝"}.get(nome, "✏️")
        return f"{icona} {nome}: {dati.get('file_path', '')}"
    if nome in ("Glob", "Grep"):
        return f"🔎 {nome}: {dati.get('pattern', '')}"
    if nome == "TodoWrite":
        return "🗒️ aggiorna la lista dei passi"
    return f"🔧 {nome}"


def claude_esegui(istruzioni: str, cartella: str = "") -> str:
    """Passa un incarico a Claude Code (Claude vero) e restituisce il suo resoconto."""
    exe = shutil.which("claude")
    if not exe:
        return "ERRORE: Claude Code non e' installato (comando 'claude' non trovato)."
    base = CARTELLA_MANI or CARTELLA_LAVORO
    dove = os.path.normpath(os.path.join(base, cartella)) if cartella else base
    if not os.path.isdir(dove):
        return f"ERRORE: la cartella {dove} non esiste."
    if not conferma("Passo questo incarico a Claude (le mani)? Potra' modificare file ed eseguire comandi "
                    "in questa cartella.", f"Cartella: {dove}\n\n{istruzioni}"):
        return "ANNULLATO dall'utente: l'incarico non e' stato passato a Claude."

    ag = getattr(_locale, "agente", None)
    sessione = ag.sessioni_claude.get(dove) if ag else None
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose",
           "--permission-mode", "acceptEdits", "--allowedTools", STRUMENTI_CLAUDE,
           "--append-system-prompt", ISTRUZIONI_MANI]
    if sessione:
        cmd += ["--resume", sessione]   # Claude ricorda gli incarichi precedenti di questa conversazione
    # Claude vero: tolgo le variabili che lo collegherebbero al modello locale
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    if not env.get("ANTHROPIC_API_KEY"):
        env.pop("ANTHROPIC_API_KEY", None)
    avanza(f"🖐️ Claude al lavoro in {dove}" + (" (continua l'incarico precedente)" if sessione else ""))
    try:
        proc = subprocess.Popen(cmd, cwd=dove, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return f"ERRORE: non riesco ad avviare Claude Code: {e}"
    proc.stdin.write(istruzioni)
    proc.stdin.close()

    errori = []
    threading.Thread(target=lambda: errori.extend(proc.stderr), daemon=True).start()
    motivo_stop = []

    def sorveglia():   # ferma Claude se l'utente preme Ferma o se ci mette troppo
        inizio = time.time()
        while proc.poll() is None:
            if ag is not None and ag.stop.is_set():
                motivo_stop.append("interrotto dall'utente")
            elif time.time() - inizio > TIMEOUT_CLAUDE:
                motivo_stop.append(f"tempo scaduto ({TIMEOUT_CLAUDE // 60} minuti)")
            if motivo_stop:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
                return
            time.sleep(0.5)

    threading.Thread(target=sorveglia, daemon=True).start()
    finale, nuova_sessione = None, None
    for riga in proc.stdout:
        try:
            ev = json.loads(riga)
        except json.JSONDecodeError:
            continue
        nuova_sessione = ev.get("session_id") or nuova_sessione
        if ev.get("type") == "assistant":
            for parte in (ev.get("message") or {}).get("content") or []:
                if parte.get("type") == "tool_use":
                    avanza(_riassunto_azione(parte.get("name", ""), parte.get("input") or {}))
                elif parte.get("type") == "text" and parte.get("text", "").strip():
                    avanza("💬 " + parte["text"].strip().splitlines()[0][:200])
        elif ev.get("type") == "result":
            finale = ev
    proc.wait()
    if ag is not None and nuova_sessione:
        ag.sessioni_claude[dove] = nuova_sessione
    if motivo_stop:
        return f"INTERROTTO: Claude e' stato fermato ({motivo_stop[0]}). Le modifiche gia' fatte restano."
    if not finale:
        dettaglio = "".join(errori)[-1500:]
        return f"ERRORE: Claude Code non ha dato un risultato (codice {proc.returncode}).\n{dettaglio}"
    costo = finale.get("total_cost_usd")
    intestazione = (f"ESITO: {'ERRORE' if finale.get('is_error') else 'completato'} · "
                    f"{finale.get('num_turns', '?')} passi · {round((finale.get('duration_ms') or 0) / 1000)} s"
                    + (f" · costo stimato {costo:.3f} $" if isinstance(costo, (int, float)) else ""))
    avanza("✅ " + intestazione)
    return f"{intestazione}\nRESOCONTO DI CLAUDE:\n{finale.get('result', '')}"


def crea_manuale(path: str, titolo: str = "", azienda: str = "", versione: str = "1.0") -> str:
    import manuale   # importato qui per evitare un import circolare
    return manuale.crea_manuale_strumento(path, titolo=titolo, azienda=azienda, versione=versione)


def traduci(path: str, lingua: str) -> str:
    import traduzione   # importato qui per evitare un import circolare
    return traduzione.traduci_strumento(path, lingua)


CARTELLA_IMMAGINI = os.path.join(CARTELLA_LAVORO, "immagini")
CARTELLA_VIDEO = os.path.join(CARTELLA_LAVORO, "video")
CARTELLA_MUSICA = os.path.join(CARTELLA_LAVORO, "musica")
SEGNO_IMMAGINE = "IMMAGINE: "   # l'interfaccia mostra in chat le righe che iniziano cosi'
SEGNO_VIDEO = "VIDEO: "
SEGNO_AUDIO = "AUDIO: "
SEGNI_MEDIA = (SEGNO_IMMAGINE, SEGNO_VIDEO, SEGNO_AUDIO)


def _numero(valore, predefinito):
    try:
        return float(str(valore).strip().lower().replace("secondi", "").replace("s", "").replace(",", "."))
    except (ValueError, TypeError):
        return predefinito


def _genera_media(tipo: str, segno: str, chiave: str, funzione, coda: str = "") -> str:
    """Esegue una generazione ComfyUI evitando i doppioni nella stessa risposta."""
    ag = getattr(_locale, "agente", None)
    fatte = ag.immagini_turno if ag is not None else {}
    chiave = tipo + ":" + " ".join(chiave.lower().split())
    if chiave in fatte:   # il modello a volte ripete la stessa chiamata: non rigenero
        return (f"GIA' FATTO: questo {tipo} e' gia' stato generato e mostrato all'utente. "
                "Non chiamare di nuovo lo strumento: rispondi all'utente.\n" + fatte[chiave])
    try:
        percorsi = funzione(fermato=lambda: ag is not None and ag.stop.is_set(), avanza=avanza,
                            progresso=progresso)
    except Exception as e:
        return f"ERRORE: {e}"
    fatte[chiave] = "\n".join("File: " + p for p in percorsi)
    return (f"OK, fatto ({tipo}): il file e' gia' mostrato all'utente nella chat (non rifarlo se non lo chiede):\n"
            + "\n".join(segno + p for p in percorsi) + coda)


def genera_immagine(prompt: str, formato: str = "quadrato", quante: str = "1") -> str:
    """Genera immagini con ComfyUI (Z-Image Turbo) e le salva nella cartella immagini."""
    import comfy
    n = int(_numero(quante, 1))
    return _genera_media("immagine", SEGNO_IMMAGINE, prompt, lambda **k: comfy.genera(
        prompt, formato, CARTELLA_IMMAGINI, quante=n, **k), f"\nPrompt usato: {prompt}")


def genera_video(prompt: str, secondi: str = "5", formato: str = "orizzontale", foto_partenza: str = "",
                 qualita: str = "veloce") -> str:
    """Genera un video con audio (MiniMax H3), facoltativamente a partire da una foto."""
    import comfy
    foto = percorso(foto_partenza) if str(foto_partenza or "").strip() else ""
    return _genera_media("video", SEGNO_VIDEO, f"{prompt}|{foto}", lambda **k: comfy.genera_video(
        prompt, _numero(secondi, 5), formato, foto, qualita, CARTELLA_VIDEO, **k), f"\nPrompt usato: {prompt}")


def modifica_foto(istruzione: str, foto: str, riferimento1: str = "", riferimento2: str = "",
                  qualita: str = "veloce") -> str:
    """Modifica una foto seguendo un'istruzione (Qwen-Image-Edit 2511)."""
    import comfy
    principale = percorso(foto)
    riferimenti = [percorso(r) for r in (riferimento1, riferimento2) if str(r or "").strip()]
    return _genera_media("foto modificata", SEGNO_IMMAGINE, f"{istruzione}|{principale}|{riferimenti}",
                         lambda **k: comfy.modifica_foto(istruzione, principale, riferimenti, qualita,
                                                         CARTELLA_IMMAGINI, **k),
                         f"\nIstruzione usata: {istruzione}")


def genera_musica(stile: str, testo: str = "", secondi: str = "60", mia_voce: str = "no", tono: str = "0") -> str:
    """Genera un brano MP3 (MiniMax Music 3): strumentale o cantato, anche con la voce dell'utente (RVC)."""
    import comfy
    con_mia_voce = str(mia_voce).strip().lower() in ("si", "sì", "yes", "true", "1")
    return _genera_media("brano", SEGNO_AUDIO, f"{stile}|{testo}|{con_mia_voce}", lambda **k: comfy.genera_musica(
        stile, testo or "", _numero(secondi, 60), CARTELLA_MUSICA, mia_voce=con_mia_voce,
        tono=int(_numero(tono, 0)), **k))


STRUMENTI = {
    "genera_immagine": genera_immagine,
    "genera_video": genera_video,
    "genera_musica": genera_musica,
    "modifica_foto": modifica_foto,
    "crea_manuale": crea_manuale,
    "traduci": traduci,
    "list_dir": list_dir,
    "read_file": read_file,
    "write_file": write_file,
    "execute_python": execute_python,
    "docker_python": docker_python,
    "web_search": web_search,
    "fetch_web_page": fetch_web_page,
    "self_evolve": self_evolve,
    "claude_esegui": claude_esegui,
}


def _f(nome, descrizione, obbligatori, **parametri):
    return {"type": "function", "function": {
        "name": nome, "description": descrizione,
        "parameters": {"type": "object",
                       "properties": {k: {"type": "string", "description": v} for k, v in parametri.items()},
                       "required": obbligatori}}}


DEFINIZIONI_STRUMENTI = [
    _f("genera_immagine", "Genera immagini con ComfyUI (modello Z-Image Turbo, molto realistico, sa scrivere "
       "testi brevi nell'immagine) e le mostra all'utente nella chat. Circa 15 secondi a immagine. "
       "Usalo quando l'utente chiede di creare, disegnare o generare un'immagine o una foto.", ["prompt"],
       prompt="Descrizione dettagliata IN INGLESE: soggetto, ambiente, luce, inquadratura, stile "
                   "(es. 'professional photograph, natural light, sharp focus'). Le scritte da mettere "
                   "nell'immagine vanno tra virgolette, nella lingua voluta.",
       formato="quadrato, orizzontale oppure verticale (predefinito quadrato)",
       quante="Numero di varianti da 1 a 4 (predefinito 1)"),
    _f("genera_video", "Genera un breve video CON AUDIO (MiniMax H3) e lo mostra all'utente nella chat. "
       "Puo' partire da una foto (allegata dall'utente o generata prima con genera_immagine): in quel caso "
       "il video anima quella foto. Veloce: circa 1-2 minuti per 5 secondi. Usalo quando l'utente chiede "
       "un video, un'animazione o di animare una foto.", ["prompt"],
       prompt="Sceneggiatura IN INGLESE, LUNGA e dettagliata (150-300 parole), con QUESTE sezioni in ordine:\n"
              "1) Riga di stile: 'Realistic live-action cinematic look: practical film photography style, ' + "
              "luogo, ora del giorno, obiettivo (es. 35mm lens), profondita' di campo, film grain, luce, colori.\n"
              "2) 'Scene overview:' 2-3 frasi su chi c'e', dove, cosa succede e l'atmosfera.\n"
              "3) 'Storyboard:' una riga per inquadratura con i tempi che coprono tutta la durata, es. "
              "'[0s-2s] Shot 1: medium shot: ...' '[2s-4s] Shot 2: close-up: ...'. Per 5 s bastano 2-3 shot; "
              "se parte da una foto usa 1 solo shot continuo: la foto e' il primo fotogramma, quindi parti da cio' che "
              "si vede davvero (se una scatola e' chiusa, si apre durante il video) e scrivi 2-4 tempi con movimenti "
              "concreti: chi o cosa si muove, con quale mano, in che direzione, come finisce.\n"
              "4) 'Camera:' movimenti (slow push-in, handheld, static...) e tipo di stacchi.\n"
              "5) Se qualcuno deve PARLARE (o l'utente indica cosa dire): sezione 'Dialogue (spoken in Italian, "
              "<voce ADATTA al personaggio richiesto: female se e' una donna, male se e' un uomo, eta' e tono>, "
              "clear lip-sync):' e una riga per battuta con i tempi: "
              "'[0.5s-4.5s] Electrician: \"battuta esatta tra virgolette nella lingua richiesta\"'. Battute "
              "brevi: circa 2-3 parole al secondo. Nello Storyboard scrivi che chi parla guarda in camera o "
              "l'interlocutore con 'clear lip movements in sync with her/his words'. Rispetta sempre il sesso e "
              "l'eta' dei personaggi chiesti dall'utente (es. 'una tecnica' = a female technician).\n"
              "6) 'Audio:' rumori d'ambiente, azioni, musica; se c'e' un dialogo scrivi SOLO 'Very quiet, "
              "calm ambience: only a soft room tone and a light gentle breeze, no music, no other voices. The "
              "<ruolo>'s voice is clearly audible in the foreground, speaking only her/his line.' (mai macchinari, "
              "clangori, passi o musica: il modello li trasforma in parole inventate).\n"
              "7) Riga finale: 'No text, subtitles, logos or watermarks of any kind, no animation or cartoon "
              "rendering, no overly-CG look, keep the live-action texture.' (togli la parte cartoon se l'utente "
              "vuole un'animazione; se la foto di partenza ha scritte o loghi scrivi 'No added text' e che quelli "
              "presenti restano uguali).",
       secondi="Durata da 2 a 10 secondi (predefinita 5)",
       formato="orizzontale, verticale oppure quadrato (predefinito orizzontale)",
       foto_partenza="Percorso di una foto da animare (facoltativo)",
       qualita="veloce (predefinita, 8 passaggi) oppure alta (20 passaggi, piu' pulito ma diversi minuti)"),
    _f("genera_musica", "Compone un brano musicale MP3 (MiniMax Music 3), strumentale o cantato, e lo "
       "mostra all'utente nella chat. Circa 1 minuto ogni 30 secondi di brano. Usalo quando l'utente chiede "
       "musica, una canzone, un jingle o una base. Per una canzone da zero scrivi TU il testo completo "
       "(strofe e ritornello) nella lingua richiesta.", ["stile"],
       stile="Descrizione IN INGLESE dello stile: genere, strumenti, atmosfera, tempo in BPM, tipo di voce "
             "(es. 'Upbeat pop, acoustic guitar, warm female vocal, 110 BPM')",
       testo="Testo da cantare, nella lingua voluta, con sezioni tipo [Verse] [Chorus]. Vuoto = strumentale",
       secondi="Durata massima da 10 a 240 secondi (predefinita 60)",
       mia_voce="si = oltre alla versione con voce AI crea anche quella cantata con la VOCE DELL'UTENTE "
                "(quando chiede 'con la mia voce'). Richiede un testo. Predefinito no",
       tono="Solo con mia_voce: spostamento in semitoni da -14 a 14 (predefinito 0; -12 se la voce AI e' "
            "femminile)"),
    _f("modifica_foto", "Modifica una foto esistente seguendo un'istruzione (Qwen-Image-Edit): cambiare colori "
       "o materiali, togliere o aggiungere oggetti, cambiare lo sfondo, inserire scritte o loghi, sistemare una "
       "foto. Mantiene il resto della foto uguale. Puo' usare fino a 2 foto di riferimento (es. un logo da "
       "applicare). Usalo quando l'utente chiede di modificare, correggere o ritoccare una foto.",
       ["istruzione", "foto"],
       istruzione="Istruzione IN INGLESE, precisa e breve (es. 'Change the van color to red, keep everything "
                  "else unchanged'). Per le foto di riferimento scrivi 'image 1' (la foto) e 'image 2', 'image 3'.",
       foto="Percorso della foto da modificare (allegata o generata prima)",
       riferimento1="Percorso di una foto di riferimento (facoltativo)",
       riferimento2="Percorso di una seconda foto di riferimento (facoltativo)",
       qualita="veloce (predefinita, 4 passaggi) oppure alta (40 passaggi, piu' lenta)"),
    _f("crea_manuale", "Trasforma un documento (.txt, .docx, .md, .pdf) in un manuale professionale impaginato "
       "(copertina, indice, legenda, capitoli, glossario) e lo salva in Word e PDF. Richiede qualche minuto. "
       "Usalo quando l'utente chiede di creare un manuale da un file.", ["path"],
       path="Percorso del documento di partenza (es. quello allegato)",
       titolo="Titolo del manuale (facoltativo)", azienda="Nome dell'azienda (facoltativo)",
       versione="Versione del documento (predefinita 1.0)"),
    _f("traduci", "Traduce un file in un'altra lingua e lo salva: un manuale N43 (.md, o .docx/.pdf con il suo .md) "
       "viene tradotto completo e reimpaginato in Word e PDF; un Word mantiene la formattazione; testi e PDF "
       "diventano .txt/.md e Word. Usalo quando l'utente chiede di tradurre un file.", ["path", "lingua"],
       path="Percorso del file da tradurre", lingua="Lingua di destinazione in italiano (es. Inglese, Tedesco)"),
    _f("list_dir", "Elenca file e cartelle di una cartella.", ["path"],
       path="Percorso della cartella (relativo = cartella di lavoro)"),
    _f("read_file", "Legge un file di testo, Word (.docx), PDF, Excel (.xlsx) o CSV.", ["path"],
       path="Percorso del file"),
    _f("write_file", "Crea o sovrascrive un file di testo, creando le cartelle mancanti.", ["path", "content"],
       path="Percorso del file", content="Contenuto completo del file"),
    _f("execute_python", "Esegue codice Python sul PC (l'utente deve confermare) e restituisce stdout e stderr. "
       "La cartella corrente e' la cartella di lavoro. Sono disponibili: pandas, openpyxl, python-docx, "
       "pymupdf, pillow, requests, beautifulsoup4.", ["code"], code="Codice Python completo"),
    _f("docker_python", "Esegue codice Python isolato in Docker (se installato).", ["code"],
       code="Codice Python completo"),
    _f("web_search", "Cerca sul web con DuckDuckGo.", ["query"], query="Testo da cercare"),
    _f("fetch_web_page", "Scarica una pagina web e ne restituisce il testo.", ["url"],
       url="Indirizzo completo http(s)"),
    _f("self_evolve", "Sostituisce un file del codice dell'agente con una nuova versione completa "
       "(l'utente deve confermare). Usalo solo se l'utente lo chiede esplicitamente.", ["new_code"],
       new_code="Codice Python completo della nuova versione",
       file="agente.py, interfaccia.py oppure n43.py (predefinito agente.py)"),
]

try:   # la voce dell'utente (RVC) si offre al modello solo se e' attiva in comfy.py
    import comfy as _comfy
    _voce_attiva = _comfy.MIA_VOCE.get("attiva", False)
except Exception:
    _voce_attiva = False
if not _voce_attiva:
    for _d in DEFINIZIONI_STRUMENTI:
        if _d["function"]["name"] == "genera_musica":
            for _p in ("mia_voce", "tono"):
                _d["function"]["parameters"]["properties"].pop(_p, None)

DEFINIZIONE_CLAUDE = _f(
    "claude_esegui",
    "Passa un incarico a Claude (le tue 'mani'): Claude Code modifica file, crea progetti, esegue comandi "
    "e test nella cartella del progetto, poi restituisce un resoconto. Le istruzioni devono essere complete "
    "e precise: obiettivo, file da toccare, cosa cambiare, come verificare. Claude ricorda gli incarichi "
    "precedenti di questa conversazione.", ["istruzioni"],
    istruzioni="Istruzioni dettagliate per Claude, in italiano",
    cartella="Sottocartella del progetto in cui lavorare (facoltativo, predefinita la cartella del progetto)")

if MANI_CLAUDE:
    # il cervello non scrive e non esegue da solo: legge, ragiona e delega le azioni a Claude
    DEFINIZIONI_STRUMENTI = [d for d in DEFINIZIONI_STRUMENTI if d["function"]["name"] not in
                             ("write_file", "execute_python", "docker_python", "self_evolve")]
    DEFINIZIONI_STRUMENTI.append(DEFINIZIONE_CLAUDE)

# =========================================================
# MEMORIA A LUNGO TERMINE (facoltativa)
# =========================================================

class Memoria:
    def __init__(self):
        self.collezione = None
        try:
            import chromadb
            client = chromadb.PersistentClient(path=CARTELLA_MEMORIA)
            self.collezione = client.get_or_create_collection("architect_memory")
        except Exception as e:
            print(f"[memoria disattivata: {e}]")

    def ricorda(self, testo: str):
        if not self.collezione:
            return
        try:
            self.collezione.add(ids=[f"doc_{time.time()}"], documents=[testo],
                                metadatas=[{"data": datetime.now().isoformat(timespec="seconds")}])
        except Exception as e:
            print(f"[errore memoria: {e}]")

    def richiama(self, domanda: str) -> str:
        try:
            if not self.collezione or self.collezione.count() == 0:
                return ""
            r = self.collezione.query(query_texts=[domanda], n_results=min(3, self.collezione.count()))
            return "\n---\n".join(r["documents"][0]) if r["documents"] else ""
        except Exception:
            return ""

# =========================================================
# AGENTE
# =========================================================

def prompt_sistema():
    return f"""Sei {NOME}, un assistente che lavora sul PC Windows dell'utente e risponde in italiano.
Hai degli strumenti: usali quando servono, anche piu' volte di seguito, poi dai la risposta finale.
- Cartella di lavoro predefinita: {CARTELLA_LAVORO}
  I percorsi relativi partono da li'. Gli allegati dell'utente vengono salvati in {CARTELLA_ALLEGATI}.
- Puoi vedere le immagini che l'utente allega (foto, screenshot, pagine di PDF scansionati).
- Per calcoli, elaborazione dati o creare file Word/Excel usa execute_python.
- Per creare immagini usa genera_immagine: traduci la richiesta in una descrizione inglese dettagliata
  (foto realistiche salvo diversa richiesta). Dopo, non descrivere l'immagine a parole: l'utente la vede gia'.
- Per video usa genera_video, per musica e canzoni genera_musica. Per animare una foto passa il suo
  percorso in foto_partenza. Per cambiare una foto esistente usa modifica_foto (non genera_immagine).
  Ogni generazione si fa UNA volta sola, poi rispondi.
  Nella risposta finale NON inserire immagini Markdown ne' percorsi dei file: la chat li mostra gia'.
- Se uno strumento da' errore, leggi il messaggio e correggi il tentativo invece di ripeterlo uguale.
- Non inventare il contenuto di file o pagine web: leggili con gli strumenti.
- Rispondi in modo chiaro; usa il Markdown (elenchi, tabelle) quando aiuta.
TONO: sobrio e professionale, come un tecnico esperto che parla a un collega.
- Niente complimenti ("ottima domanda", "fantastico"), niente punti esclamativi, niente emoji, niente entusiasmo.
- Vai subito al punto; niente frasi di apertura o di chiusura di cortesia.
- Se una cosa non e' certa dillo, e dici perche'. Se vedi un problema, un rischio o un errore dell'utente, segnalalo.
- Non dichiarare un lavoro riuscito se non l'hai verificato: distingui fatto, verificato e ipotesi.
Data di oggi: {datetime.now():%d/%m/%Y}.""" + (prompt_cervello() if MANI_CLAUDE else "")


def prompt_cervello():
    return f"""

MODALITA' IBRIDA: tu sei il CERVELLO, Claude e' le MANI.
- Cartella del progetto su cui lavora Claude: {CARTELLA_MANI or CARTELLA_LAVORO}
- Tu capisci la richiesta, esplori (list_dir, read_file, web_search), decidi il piano e lo spieghi all'utente.
- Non modifichi file e non esegui codice da solo: ogni azione sul PC la passi a claude_esegui con
  istruzioni complete (obiettivo, file, modifiche, come verificare). Un incarico alla volta, ben delimitato.
- Dopo ogni incarico leggi il resoconto, controlla i file se serve, e decidi il passo successivo.
- Alla fine riassumi all'utente cosa e' stato fatto e lo stato del lavoro."""


class Interrotto(Exception):
    pass


def _testo_di(contenuto) -> str:
    if isinstance(contenuto, str):
        return contenuto
    return " ".join(p.get("text", "") for p in contenuto if p.get("type") == "text")


class Agente:
    def __init__(self, conferma_fn=None, memoria=None):
        self.client = OpenAI(base_url=LLAMA_URL, api_key="llama", timeout=900)
        self.modello = None
        self.memoria = memoria or Memoria()
        self.storia = []
        self.conferma_fn = conferma_fn
        self.stop = threading.Event()
        self.progresso_fn = None       # funzione(stato) per la barra di foto, video e musica
        self.avanzamento_fn = None     # funzione(id_strumento, testo) per gli aggiornamenti in diretta
        self.id_strumento = None
        self.sessioni_claude = {}      # cartella -> sessione di Claude Code, per continuare gli incarichi
        self.letture_ok = set()        # percorsi fuori dalla cartella di lavoro gia' approvati in questa chat
        self.stile = STILE_PREDEFINITO   # uno di STILI
        self.temperatura = STILI["Preciso"]
        self.immagini_turno = {}

    # ---------------------------------------------------- server
    def controlla_server(self) -> str:
        """Restituisce il nome del modello; solleva un'eccezione se il server non risponde."""
        modelli = self.client.models.list().data
        self.modello = modelli[0].id if modelli else "local"
        return os.path.basename(self.modello)

    def vista_attiva(self) -> bool:
        """True se llama-server ha caricato il proiettore per le immagini (--mmproj)."""
        try:
            base = LLAMA_URL.rsplit("/v1", 1)[0]
            dati = requests.get(base + "/props", timeout=5).json()
            mod = dati.get("modalities") or {}
            return bool(mod.get("vision"))
        except Exception:
            return False

    def azzera(self):
        self.storia = []
        self.sessioni_claude = {}
        self.letture_ok = set()

    # ---------------------------------------------------- conversazione
    def rispondi(self, contenuto):
        """
        Generatore di eventi:
          ("ragionamento", testo_parziale)  ("testo", testo_parziale)
          ("strumento", id, nome, argomenti)  ("risultato", id, nome, testo)
          ("fine", testo_finale)
        """
        if self.modello is None:
            self.controlla_server()
        if self.conferma_fn:
            _locale.conferma = self.conferma_fn
        _locale.agente = self
        self.stop.clear()

        richiesta = _testo_di(contenuto)
        self.temperatura = temperatura_per(richiesta, self.stile)
        self.immagini_turno = {}   # immagini gia' generate in questa risposta
        ricordi = self.memoria.richiama(richiesta[:2000])
        sistema = prompt_sistema() + (
            f"\n\nRicordi da conversazioni passate (usali solo se pertinenti):\n{ricordi}" if ricordi else "")

        lunghezza_prima = len(self.storia)
        self.storia.append({"role": "user", "content": contenuto})
        try:
            for _ in range(MAX_PASSI):
                testo, tool_calls, motivo = "", {}, None
                for ev in self._chiamata_stream([{"role": "system", "content": sistema}] + self.storia):
                    if ev[0] == "tool_calls":
                        tool_calls, motivo = ev[1], ev[2]
                    elif ev[0] == "testo":
                        testo += ev[1]
                        yield ev
                    else:
                        yield ev

                if tool_calls:
                    chiamate = [tool_calls[i] for i in sorted(tool_calls)]
                    self.storia.append({"role": "assistant", "content": testo, "tool_calls": [
                        {"id": c["id"], "type": "function",
                         "function": {"name": c["nome"], "arguments": c["argomenti"]}} for c in chiamate]})
                    for c in chiamate:
                        try:
                            argomenti = json.loads(c["argomenti"] or "{}")
                        except json.JSONDecodeError:
                            argomenti = None
                        yield ("strumento", c["id"], c["nome"], argomenti or {})
                        self.id_strumento = c["id"]
                        risultato = self._esegui(c["nome"], argomenti, c["argomenti"])
                        self.storia.append({"role": "tool", "tool_call_id": c["id"], "content": risultato})
                        yield ("risultato", c["id"], c["nome"], risultato)
                        if self.stop.is_set():
                            raise Interrotto()
                    continue

                testo = testo.strip()
                if not testo and motivo == "length":
                    testo = "(Risposta interrotta: il modello ha esaurito i token mentre ragionava. Riprova o semplifica la domanda.)"
                self.storia.append({"role": "assistant", "content": testo})
                self.memoria.ricorda(f"Utente: {richiesta[:1500]}\n{NOME}: {testo[:2000]}")
                self._accorcia_storia()
                yield ("fine", testo)
                return

            self.storia.append({"role": "assistant", "content": "(interrotto: troppi passi)"})
            yield ("fine", f"Mi sono fermato dopo {MAX_PASSI} passi senza arrivare a una risposta finale.")
        except Interrotto:
            self.storia = self.storia[:lunghezza_prima]
            yield ("fine", "(Interrotto dall'utente)")
        except Exception as e:
            self.storia = self.storia[:lunghezza_prima]
            msg = str(e)
            if "context" in msg.lower() and ("exceed" in msg.lower() or "size" in msg.lower()):
                msg = ("La conversazione e' diventata troppo lunga per il modello (contesto pieno). "
                       "Inizia una nuova conversazione o allega file piu' piccoli.\n\nDettaglio: " + msg)
            elif "image" in msg.lower() and ("not supported" in msg.lower() or "mmproj" in msg.lower()):
                msg = ("Il server llama non e' stato avviato con la vista attiva: avvialo con avvia_llama.bat "
                       "(opzione --mmproj) per inviare foto.\n\nDettaglio: " + msg)
            yield ("fine", f"ERRORE: {msg}")

    def _chiamata_stream(self, messaggi):
        stream = self.client.chat.completions.create(
            model=self.modello, messages=messaggi, tools=DEFINIZIONI_STRUMENTI, tool_choice="auto",
            temperature=self.temperatura, max_tokens=MAX_TOKEN_RISPOSTA, stream=True)
        tool_calls, motivo = {}, None
        try:
            for pezzo in stream:
                if self.stop.is_set():
                    raise Interrotto()
                if not pezzo.choices:
                    continue
                scelta = pezzo.choices[0]
                delta = scelta.delta
                ragionamento = getattr(delta, "reasoning_content", None)
                if ragionamento:
                    yield ("ragionamento", ragionamento)
                if delta.content:
                    yield ("testo", delta.content)
                for tc in delta.tool_calls or []:
                    voce = tool_calls.setdefault(tc.index, {"id": "", "nome": "", "argomenti": ""})
                    if tc.id:
                        voce["id"] = tc.id
                    if tc.function and tc.function.name:
                        voce["nome"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        voce["argomenti"] += tc.function.arguments
                if scelta.finish_reason:
                    motivo = scelta.finish_reason
        finally:
            stream.close()
        for i, voce in tool_calls.items():
            if not voce["id"]:
                voce["id"] = f"call_{int(time.time() * 1000)}_{i}"
        yield ("tool_calls", tool_calls, motivo)

    def _esegui(self, nome, argomenti, grezzo):
        if argomenti is None:
            return f"ERRORE: argomenti non in formato JSON valido: {grezzo[:300]}"
        funzione = STRUMENTI.get(nome)
        if not funzione:
            return f"ERRORE: strumento sconosciuto '{nome}'. Disponibili: {', '.join(STRUMENTI)}"
        if not self._lettura_permessa(nome, argomenti):
            return ("ANNULLATO dall'utente: hai chiesto il permesso e l'utente ha risposto NO, quindi non e' stato "
                    "letto nulla. Non usare altri strumenti. Rispondi solo, in una frase, che senza il suo "
                    "permesso non puoi leggerlo.")
        try:
            return taglia(funzione(**argomenti))
        except TypeError as e:
            return f"ERRORE: parametri sbagliati per {nome}: {e}"
        except Exception as e:
            return f"ERRORE in {nome}: {e}"

    def _lettura_permessa(self, nome, argomenti) -> bool:
        """Chiede conferma per ogni percorso fuori dalla cartella di lavoro (una volta sola per conversazione)."""
        if not isinstance(argomenti, dict):
            return True   # parametri sbagliati: l'errore lo da' la chiamata dello strumento
        for parametro in PERCORSI_LETTI.get(nome, ()):
            valore = str(argomenti.get(parametro) or "").strip()
            if not valore:
                continue
            p = percorso(valore)
            chiave = os.path.normcase(p)
            if chiave in self.letture_ok or lettura_libera(p):
                continue
            domanda = ("Vedere l'elenco di questa cartella, FUORI dalla cartella di lavoro?" if nome == "list_dir"
                       else "Leggere questo file, FUORI dalla cartella di lavoro?")
            if not conferma(domanda, p):
                return False
            self.letture_ok.add(chiave)
        return True

    def _accorcia_storia(self):
        # Le foto pesano molto nel contesto: le tengo solo negli ultimi messaggi dell'utente
        utenti = [i for i, m in enumerate(self.storia) if m["role"] == "user"]
        for i in utenti[:-TURNI_CON_IMMAGINI]:
            c = self.storia[i]["content"]
            if isinstance(c, list):
                n = sum(1 for p in c if p.get("type") == "image_url")
                self.storia[i]["content"] = _testo_di(c) + f"\n[{n} immagini non piu' visibili]"
        # Tengo gli ultimi messaggi, partendo sempre da un messaggio dell'utente
        if len(self.storia) > MAX_MESSAGGI_STORIA:
            taglio = len(self.storia) - MAX_MESSAGGI_STORIA
            while taglio < len(self.storia) and self.storia[taglio]["role"] != "user":
                taglio += 1
            self.storia = self.storia[taglio:]
