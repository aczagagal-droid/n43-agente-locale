# -*- coding: utf-8 -*-
"""
N43 - Creazione di manuali professionali da file .txt, .md, .docx o .pdf.

Fasi:
 1. il testo sorgente viene diviso in blocchi numerati;
 2. il modello (llama-server) propone titolo, capitoli e glossario, assegnando ogni blocco a un capitolo;
 3. il modello riscrive un capitolo alla volta in un Markdown semplice;
 4. il manuale viene impaginato in Word (.docx, modificabile) e PDF, e salvato anche come .md:
    il file .md si puo' ricaricare per rigenerare Word e PDF senza passare dal modello.
"""

import os
import re
import json
import time
from datetime import datetime

import agente as A

# =========================================================
# CONFIGURAZIONE
# =========================================================

CARTELLA_MANUALI = os.path.join(A.CARTELLA_LAVORO, "manuali")
MAX_CARATTERI_PIANO = 40000        # oltre, nel piano il modello vede solo l'inizio di ogni blocco
MAX_CARATTERI_CAPITOLO = 45000     # testo sorgente massimo passato per un capitolo
MAX_BLOCCHI = 350
TOKEN_CAPITOLO = 7000

TEMI = {  # nome: (colore principale, colore chiaro)
    "Blu": ("1F4E79", "DCE6F2"),
    "Verde": ("2E6B3F", "DDEEDD"),
    "Rosso": ("8B1E1E", "F5DEDE"),
    "Antracite": ("3A3F44", "E4E6E8"),
    "Arancio": ("B35900", "FBE7D3"),
}

AVVISI = {  # tipo: (simbolo, colore, sfondo, etichetta, significato)
    "PERICOLO": ("\u26D4", "C00000", "FBE3E3", "PERICOLO",
                 "Rischio di gravi lesioni alle persone: seguire scrupolosamente le istruzioni."),
    "ATTENZIONE": ("\u26A0", "B87800", "FFF4DB", "ATTENZIONE",
                   "Rischio di danni all'apparecchiatura, alle cose o di malfunzionamenti."),
    "NOTA": ("\u2139", "1F6FB2", "E2EEF9", "NOTA",
             "Informazioni utili, chiarimenti o riferimenti."),
    "SUGGERIMENTO": ("\u2714", "2E7D32", "E3F2E4", "SUGGERIMENTO",
                     "Consigli pratici per lavorare meglio o più velocemente."),
}

CONVENZIONI = [
    ("Grassetto", "Comandi, pulsanti, parti dell'apparecchiatura e valori importanti."),
    ("1.  2.  3.", "Passi di una procedura, da eseguire nell'ordine indicato."),
    ("\u2022", "Elenco di elementi o di informazioni, senza un ordine preciso."),
]

# Scritte fisse dell'impaginazione: in un manuale tradotto vengono sostituite da quelle della nuova lingua
# (salvate nel .md come «etichette»).
ETICHETTE_IT = {
    "manuale": "Manuale", "versione": "Versione", "data": "Data", "autore": "Autore", "azienda": "Azienda",
    "descrizione": "Descrizione", "info_doc": "Informazioni sul documento",
    "frase_info": "Il presente manuale **{titolo}** contiene le informazioni necessarie per un uso corretto e "
                  "sicuro. Leggerlo con attenzione e conservarlo per consultazioni future.",
    "registro": "Registro delle revisioni", "indice": "Indice", "glossario": "Glossario",
    "nota_indice": "Se i numeri di pagina non compaiono: clic destro sull'indice \u2192 Aggiorna campo "
                   "\u2192 Aggiorna intero sommario.",
    "legenda": "Legenda dei simboli",
    "frase_legenda": "Nel manuale sono usati i seguenti riquadri per segnalare informazioni importanti:",
    "convenzioni": "Convenzioni tipografiche", "pagina_di": "Pagina {n} di {tot}", "pagina": "Pagina {n}",
    "rev": "Rev.", "prima_emissione": "Prima emissione",
    "PERICOLO": AVVISI["PERICOLO"][3], "PERICOLO_desc": AVVISI["PERICOLO"][4],
    "ATTENZIONE": AVVISI["ATTENZIONE"][3], "ATTENZIONE_desc": AVVISI["ATTENZIONE"][4],
    "NOTA": AVVISI["NOTA"][3], "NOTA_desc": AVVISI["NOTA"][4],
    "SUGGERIMENTO": AVVISI["SUGGERIMENTO"][3], "SUGGERIMENTO_desc": AVVISI["SUGGERIMENTO"][4],
    "conv_grassetto": CONVENZIONI[0][0], "conv_grassetto_desc": CONVENZIONI[0][1],
    "conv_numeri_desc": CONVENZIONI[1][1], "conv_punti_desc": CONVENZIONI[2][1],
}


def etichette(meta) -> dict:
    E = dict(ETICHETTE_IT)
    try:
        E.update({k: str(v) for k, v in json.loads(meta.get("etichette") or "{}").items() if k in E})
    except Exception:
        pass
    return E


def avvisi_tradotti(E):
    """AVVISI con etichette e significati nella lingua del manuale."""
    return {t: (v[0], v[1], v[2], E[t], E[t + "_desc"]) for t, v in AVVISI.items()}


def convenzioni_tradotte(E):
    return [(E["conv_grassetto"], E["conv_grassetto_desc"]), (CONVENZIONI[1][0], E["conv_numeri_desc"]),
            (CONVENZIONI[2][0], E["conv_punti_desc"])]


FONT_SIMBOLI = "Segoe UI Symbol"
FONT_TESTO = "Calibri"

# =========================================================
# LETTURA DEL TESTO SORGENTE
# =========================================================

def _blocchi_da_testo(testo):
    testo = testo.replace("\r\n", "\n").replace("\r", "\n")
    parti = [p.strip() for p in re.split(r"\n\s*\n", testo) if p.strip()]
    if len(parti) <= 3 and testo.count("\n") > 10:   # testo senza righe vuote: una riga = un blocco
        parti = [r.strip() for r in testo.split("\n") if r.strip()]
    return parti


def _blocchi_da_docx(p):
    from docx import Document
    from docx.table import Table
    doc = Document(p)
    blocchi = []
    for el in doc.iter_inner_content():
        if isinstance(el, Table):
            righe = []
            for r in el.rows:
                celle = []
                for c in r.cells:
                    t = " ".join(c.text.split())
                    if not celle or celle[-1] != t:   # celle unite ripetute
                        celle.append(t)
                righe.append("| " + " | ".join(celle) + " |")
            if righe:
                blocchi.append("\n".join(righe))
            continue
        testo = el.text.strip()
        if not testo:
            continue
        stile = (el.style.name if el.style is not None else "").lower()
        m = re.search(r"(heading|titolo)\s*(\d)", stile)
        if m:
            testo = "#" * int(m.group(2)) + " " + testo
        elif stile.startswith("title") or stile == "titolo":
            testo = "# " + testo
        elif "list" in stile or "elenco" in stile:
            testo = "- " + testo
        blocchi.append(testo)
    return blocchi


def leggi_sorgente(path):
    est = os.path.splitext(path)[1].lower()
    if est == ".docx":
        blocchi = _blocchi_da_docx(path)
    elif est == ".pdf":
        blocchi = _blocchi_da_testo(re.sub(r"--- pagina \d+ ---", "", A.testo_pdf(path)[0]))
    else:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            blocchi = _blocchi_da_testo(f.read())
    # unisce i blocchi molto corti e limita il numero totale
    uniti = []
    for b in blocchi:
        if uniti and len(uniti[-1]) < 80 and not uniti[-1].startswith("#") and not b.startswith("#"):
            uniti[-1] += "\n" + b
        else:
            uniti.append(b)
    while len(uniti) > MAX_BLOCCHI:
        uniti = [uniti[i] + ("\n\n" + uniti[i + 1] if i + 1 < len(uniti) else "")
                 for i in range(0, len(uniti), 2)]
    return uniti

# =========================================================
# CHIAMATE AL MODELLO
# =========================================================

def _client():
    client = A.OpenAI(base_url=A.LLAMA_URL, api_key="llama", timeout=1800)
    modelli = client.models.list().data
    return client, (modelli[0].id if modelli else "local")


SCHEMA_PIANO = {
    "type": "object",
    "properties": {
        "titolo": {"type": "string"},
        "sottotitolo": {"type": "string"},
        "capitoli": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "properties": {"titolo": {"type": "string"}, "descrizione": {"type": "string"},
                           "blocchi": {"type": "array", "items": {"type": "integer"}}},
            "required": ["titolo", "descrizione", "blocchi"]}},
        "glossario": {"type": "array", "items": {
            "type": "object",
            "properties": {"termine": {"type": "string"}, "definizione": {"type": "string"}},
            "required": ["termine", "definizione"]}},
    },
    "required": ["titolo", "sottotitolo", "capitoli", "glossario"],
}


def _chiedi(client, modello, sistema, utente, max_token, schema=None):
    extra = {"chat_template_kwargs": {"enable_thinking": False}}
    argomenti = dict(model=modello, temperature=0.2, max_tokens=max_token, extra_body=extra,
                     messages=[{"role": "system", "content": sistema}, {"role": "user", "content": utente}])
    if schema:
        # llama-server trasforma lo schema in una grammatica: il modello puo' scrivere solo JSON valido
        argomenti["response_format"] = {"type": "json_schema",
                                        "json_schema": {"name": "risposta", "schema": schema}}
    r = client.chat.completions.create(**argomenti)
    return (r.choices[0].message.content or "").strip(), r.choices[0].finish_reason


def _estrai_json(testo):
    testo = re.sub(r"^```(?:json)?|```$", "", testo.strip(), flags=re.M).strip()
    try:
        return json.loads(testo)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", testo, re.S)
        if m:
            return json.loads(m.group(0))
        raise


SISTEMA_REDATTORE = (
    "Sei un redattore tecnico esperto nella stesura di manuali professionali in italiano. "
    "Riorganizzi e riscrivi testi grezzi in documentazione chiara, ordinata e precisa, "
    "senza mai inventare dati tecnici, valori, codici o procedure che non siano nel testo.")


def _testo_blocchi(blocchi, indici, max_car=None):
    righe = []
    for i in indici:
        b = blocchi[i - 1]
        if max_car and len(b) > max_car:
            b = b[:max_car] + " [...]"
        righe.append(f"[B{i}] {b}")
    return "\n\n".join(righe)


def pianifica(client, modello, blocchi, titolo=""):
    totale = sum(len(b) for b in blocchi)
    vista = _testo_blocchi(blocchi, range(1, len(blocchi) + 1),
                           max_car=None if totale <= MAX_CARATTERI_PIANO else
                           max(120, MAX_CARATTERI_PIANO // len(blocchi)))
    richiesta = f"""Devo trasformare il testo seguente in un manuale professionale.
Il testo e' diviso in {len(blocchi)} blocchi numerati da B1 a B{len(blocchi)}.

{vista}

Progetta la struttura del manuale e rispondi SOLO con un oggetto JSON con questa forma:
{{
  "titolo": "titolo del manuale",
  "sottotitolo": "breve sottotitolo descrittivo",
  "capitoli": [
    {{"titolo": "Titolo capitolo", "descrizione": "cosa deve trattare il capitolo", "blocchi": [1, 2, 3]}}
  ],
  "glossario": [{{"termine": "termine", "definizione": "definizione breve"}}]
}}
Regole:
- Da 3 a 12 capitoli in ordine logico (per esempio: introduzione, sicurezza, descrizione, installazione,
  uso, manutenzione, risoluzione problemi, dati tecnici), adattati al contenuto reale del testo.
- OGNI blocco da 1 a {len(blocchi)} deve comparire in almeno un capitolo.
- Titoli di capitolo brevi, senza numerazione.
- Glossario: da 5 a 25 termini tecnici o sigle presenti nel testo, con definizioni brevi e corrette.
{"- Titolo del manuale scelto dall'utente: " + titolo if titolo else ""}"""
    ultimo_errore = None
    for _ in range(2):
        testo, _motivo = _chiedi(client, modello, SISTEMA_REDATTORE, richiesta, 4000, schema=SCHEMA_PIANO)
        try:
            piano = _estrai_json(testo)
            if isinstance(piano, dict) and any(str(k).lower() in ("capitoli", "chapters") and v
                                               for k, v in piano.items()):
                break
        except Exception as e:
            ultimo_errore = e
    else:
        raise RuntimeError(f"Il modello non ha prodotto una struttura valida ({ultimo_errore})")

    # pulizia e verifica che ogni blocco sia usato
    def numero(x):
        m = re.search(r"\d+", str(x))
        return int(m.group(0)) if m else None

    def campo(d, *nomi):
        """Valore della prima chiave trovata, senza badare a maiuscole o lingua."""
        minuscole = {str(k).lower(): v for k, v in d.items()}
        for n in nomi:
            if minuscole.get(n) not in (None, ""):
                return minuscole[n]
        return ""

    piano = {str(k).lower(): v for k, v in piano.items()}
    capitoli = []
    for c in campo(piano, "capitoli", "chapters", "capitolo") or []:
        if isinstance(c, str):
            c = {"titolo": c}
        if not isinstance(c, dict):
            continue
        lista = campo(c, "blocchi", "blocks", "blocco", "block")
        lista = lista if isinstance(lista, list) else [lista]
        indici = sorted({n for n in map(numero, lista) if n and 1 <= n <= len(blocchi)})
        titolo_cap = str(campo(c, "titolo", "title", "nome", "name", "titolo_capitolo")).strip()
        titolo_cap = re.sub(r"^\s*(cap(itolo)?\.?\s*)?\d+[.)]?\s+", "", titolo_cap, flags=re.I)
        capitoli.append({"titolo": titolo_cap or f"Capitolo {len(capitoli) + 1}",
                         "descrizione": str(campo(c, "descrizione", "description", "scopo")),
                         "blocchi": indici})
    usati = {i for c in capitoli for i in c["blocchi"]}
    mancanti = [i for i in range(1, len(blocchi) + 1) if i not in usati]
    for i in mancanti:  # va nel capitolo che contiene il blocco precedente piu' vicino
        migliore, dest = 0, capitoli[0] if capitoli else None
        for c in capitoli:
            precedenti = [j for j in c["blocchi"] if j < i]
            if precedenti and max(precedenti) > migliore:
                migliore, dest = max(precedenti), c
        if dest is not None:
            dest["blocchi"] = sorted(set(dest["blocchi"]) | {i})
    capitoli = [c for c in capitoli if c["blocchi"]] or [
        {"titolo": "Contenuto", "descrizione": "", "blocchi": list(range(1, len(blocchi) + 1))}]
    glossario = []
    for g in campo(piano, "glossario", "glossary") or []:
        if isinstance(g, dict) and campo(g, "termine", "term", "voce"):
            glossario.append({"termine": str(campo(g, "termine", "term", "voce")).strip(),
                              "definizione": str(campo(g, "definizione", "definition", "descrizione")).strip()})
    return {"titolo": titolo or str(campo(piano, "titolo", "title")).strip() or "Manuale",
            "sottotitolo": str(campo(piano, "sottotitolo", "subtitle")).strip(),
            "capitoli": capitoli, "glossario": glossario, "mancanti_riassegnati": len(mancanti)}


def scrivi_capitolo(client, modello, blocchi, piano, n):
    cap = piano["capitoli"][n - 1]
    indice = "\n".join(f"{i}. {c['titolo']} — {c['descrizione']}" for i, c in enumerate(piano["capitoli"], 1))
    sorgente = _testo_blocchi(blocchi, cap["blocchi"])
    if len(sorgente) > MAX_CARATTERI_CAPITOLO:
        sorgente = sorgente[:MAX_CARATTERI_CAPITOLO] + "\n[... testo sorgente troncato ...]"
    richiesta = f"""Manuale: "{piano['titolo']}"
Indice completo del manuale:
{indice}

Scrivi ora SOLO il contenuto del capitolo {n}: "{cap['titolo']}".
Scopo del capitolo: {cap['descrizione']}

Testo sorgente da usare per questo capitolo:
{sorgente}

FORMATO (Markdown semplice, non ripetere il titolo del capitolo):
## Titolo di sezione
### Titolo di sottosezione
Paragrafi normali separati da una riga vuota.
- elenco puntato
1. passo di una procedura
| Colonna | Colonna |
|---|---|
| dato | dato |
> [!PERICOLO] testo dell'avviso
> [!ATTENZIONE] testo dell'avviso
> [!NOTA] testo
> [!SUGGERIMENTO] testo
Usa il **grassetto** con moderazione: solo per nomi di comandi o pulsanti e per i valori davvero
importanti, al massimo poche parole per paragrafo. Nelle tabelle non usare il grassetto.

REGOLE:
- Usa tutte le informazioni del testo sorgente che riguardano lo scopo di QUESTO capitolo: non
  tralasciare dati, valori, avvertenze o passaggi pertinenti.
- Lo stesso testo sorgente puo' servire anche ad altri capitoli: NON trattare argomenti che
  nell'indice appartengono a un altro capitolo (al massimo rimanda: "vedere il capitolo N").
- NON inventare valori, misure, codici, tempi o procedure assenti nel testo sorgente.
- Italiano professionale, chiaro e impersonale (es. "Collegare...", "Verificare che...").
- Le procedure diventano passi numerati; dati tecnici e confronti diventano tabelle.
- Usa gli avvisi solo dove il testo indica rischi, precauzioni, note o consigli
  (PERICOLO = rischio per le persone, ATTENZIONE = rischio per apparecchiatura/cose).
- Organizza il capitolo in sezioni (##) con titoli brevi e senza numeri; la prima sezione NON
  deve avere lo stesso titolo del capitolo. Non creare sezioni vuote.
- Nelle tabelle ogni cella deve essere compilata: niente celle vuote per "continuare" la riga sopra.
- Rispondi solo con il contenuto del capitolo, senza commenti o frasi introduttive tue."""
    testo, motivo = _chiedi(client, modello, SISTEMA_REDATTORE, richiesta, TOKEN_CAPITOLO)
    testo = re.sub(r"^```(?:markdown|md)?\s*\n|\n```\s*$", "", testo.strip())
    righe = []
    for r in testo.split("\n"):
        if re.match(r"^#\s", r):          # titolo di capitolo ripetuto: lo trasformo in sezione
            if r[2:].strip().lower().lstrip("0123456789. ") == cap["titolo"].lower():
                continue
            r = "#" + r
        righe.append(re.sub(r"^(#{2,4})\s*\d+(\.\d+)*\.?\s+", r"\1 ", r))   # tolgo numerazioni del modello
    return pulisci_capitolo("\n".join(righe), cap["titolo"]), motivo == "length"


def _norm(t):
    return re.sub(r"[^\w]+", " ", t.lower()).strip()


def pulisci_capitolo(testo, titolo_capitolo):
    """Toglie la prima sezione se ripete il titolo del capitolo e i titoli senza contenuto."""
    righe = testo.strip().split("\n")
    prima = next((i for i, r in enumerate(righe) if r.strip()), None)
    if prima is not None and re.match(r"^##\s", righe[prima]) and \
            _norm(righe[prima][3:]) == _norm(titolo_capitolo):
        del righe[prima]
        if not any(re.match(r"^##\s", r) for r in righe):      # le sottosezioni salgono di livello
            righe = [r[1:] if re.match(r"^###\s", r) else r for r in righe]
    # titolo seguito subito da un altro titolo dello stesso livello o superiore = sezione vuota
    livello = lambda r: len(re.match(r"^(#+)\s", r).group(1)) if re.match(r"^#+\s", r) else 0
    pulite = []
    for i, r in enumerate(righe):
        if livello(r):
            succ = next((x for x in righe[i + 1:] if x.strip()), "")
            if not succ or (livello(succ) and livello(succ) <= livello(r)):
                continue
        pulite.append(r)
    return "\n".join(pulite).strip()

# =========================================================
# FORMATO MARKDOWN DEL MANUALE
# =========================================================

def analizza_md(testo):
    """Trasforma il Markdown del capitolo in una lista di blocchi."""
    blocchi, para = [], []
    righe = testo.replace("\r\n", "\n").split("\n")

    def chiudi_para():
        if para:
            blocchi.append({"t": "par", "testo": " ".join(x.strip() for x in para)})
            para.clear()

    i = 0
    while i < len(righe):
        r = righe[i].rstrip()
        s = r.strip()
        if not s:
            chiudi_para()
            i += 1
            continue
        m = re.match(r"^(#{2,6})\s+(.*)$", s)
        if m:
            chiudi_para()
            blocchi.append({"t": "h2" if len(m.group(1)) == 2 else "h3", "testo": m.group(2).strip()})
            i += 1
            continue
        m = re.match(r"^>\s*\[!(\w+)\]\s*(.*)$", s)
        if m:
            chiudi_para()
            tipo = m.group(1).upper()
            tipo = {"AVVERTENZA": "ATTENZIONE", "WARNING": "ATTENZIONE", "CAUTION": "ATTENZIONE",
                    "DANGER": "PERICOLO", "NOTE": "NOTA", "INFO": "NOTA", "TIP": "SUGGERIMENTO",
                    "CONSIGLIO": "SUGGERIMENTO", "IMPORTANT": "ATTENZIONE", "IMPORTANTE": "ATTENZIONE"}.get(tipo, tipo)
            if tipo not in AVVISI:
                tipo = "NOTA"
            testo_av = [m.group(2)]
            i += 1
            while i < len(righe) and righe[i].strip().startswith(">"):
                testo_av.append(righe[i].strip().lstrip(">").strip())
                i += 1
            blocchi.append({"t": "avviso", "tipo": tipo, "testo": " ".join(x for x in testo_av if x)})
            continue
        if s.startswith(">"):
            chiudi_para()
            testo_av = []
            while i < len(righe) and righe[i].strip().startswith(">"):
                testo_av.append(righe[i].strip().lstrip(">").strip())
                i += 1
            blocchi.append({"t": "avviso", "tipo": "NOTA", "testo": " ".join(x for x in testo_av if x)})
            continue
        if s.startswith("|"):
            chiudi_para()
            tab = []
            while i < len(righe) and righe[i].strip().startswith("|"):
                riga = righe[i].strip().strip("|")
                if not re.fullmatch(r"[\s:\-|]+", riga):
                    tab.append([c.strip() for c in riga.split("|")])
                i += 1
            if tab:
                n = max(len(x) for x in tab)
                blocchi.append({"t": "tabella", "righe": [x + [""] * (n - len(x)) for x in tab]})
            continue
        m_p = re.match(r"^[-*\u2022]\s+(.*)$", s)
        m_n = re.match(r"^\d+[.)]\s+(.*)$", s)
        if m_p or m_n:
            chiudi_para()
            numerato = bool(m_n)
            voci = []
            while i < len(righe):
                s2 = righe[i].strip()
                m2 = re.match(r"^\d+[.)]\s+(.*)$", s2) if numerato else re.match(r"^[-*\u2022]\s+(.*)$", s2)
                if m2:
                    voci.append(m2.group(1))
                elif s2 and righe[i].startswith((" ", "\t")) and voci:
                    voci[-1] += " " + re.sub(r"^([-*\u2022]|\d+[.)])\s+", "", s2)
                else:
                    break
                i += 1
            blocchi.append({"t": "elenco", "numerato": numerato, "voci": voci})
            continue
        para.append(s)
        i += 1
    chiudi_para()
    return blocchi


def segmenti(testo):
    """Divide il testo in pezzi (testo, grassetto, corsivo, codice)."""
    out = []
    for m in re.finditer(r"\*\*(.+?)\*\*|__(.+?)__|`(.+?)`|\*(?!\s)(.+?)(?<!\s)\*|([^*`_]+|[*`_])", testo):
        if m.group(1) or m.group(2):
            out.append((m.group(1) or m.group(2), True, False, False))
        elif m.group(3):
            out.append((m.group(3), False, False, True))
        elif m.group(4):
            out.append((m.group(4), False, True, False))
        else:
            out.append((m.group(5), False, False, False))
    return out


INTESTAZIONE_MD = ("titolo", "sottotitolo", "azienda", "autore", "versione", "data", "colore", "revisione",
                   "lingua", "etichette")


def storico_revisioni(meta):
    """Registro delle revisioni come lista di [versione, data, descrizione, autore]."""
    voci = []
    for v in (meta.get("storico") or "").split(";;"):
        campi = [x.strip() for x in v.split("|")]
        if campi and campi[0]:
            voci.append((campi + ["", "", "", ""])[:4])
    if not voci:
        voci = [[meta.get("versione", "1.0"), meta.get("data", ""),
                 meta.get("revisione") or etichette(meta)["prima_emissione"], meta.get("autore", "")]]
    return voci


def _storico_testo(voci):
    return " ;; ".join(" | ".join(x.replace("|", "/").replace(";;", ";") for x in v) for v in voci)


def salva_md(manuale, path):
    m = manuale["meta"]
    righe = (["---", "manuale_n43: 1"] + [f"{k}: {m.get(k, '')}" for k in INTESTAZIONE_MD]
             + [f"storico: {_storico_testo(storico_revisioni(m))}", "---", ""])
    for c in manuale["capitoli"]:
        righe += [f"# {c['titolo']}", "", c["md"].strip(), ""]
    if manuale["glossario"]:
        righe += [f"# {etichette(m)['glossario']}", ""]
        righe += [f"- **{g['termine']}**: {g['definizione']}" for g in manuale["glossario"]]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(righe) + "\n")


def carica_md(path):
    with open(path, "r", encoding="utf-8") as f:
        testo = f.read()
    m = re.match(r"^---\n(.*?)\n---\n", testo.replace("\r\n", "\n"), re.S)
    if not m or "manuale_n43:" not in m.group(1):
        return None
    meta = {}
    for r in m.group(1).split("\n"):
        if ":" in r:
            k, v = r.split(":", 1)
            meta[k.strip()] = v.strip()
    corpo = testo.replace("\r\n", "\n")[m.end():]
    capitoli, glossario = [], []
    for parte in re.split(r"(?m)^# ", corpo)[1:]:
        titolo, _, contenuto = parte.partition("\n")
        if titolo.strip().lower() in ("glossario", etichette(meta)["glossario"].lower()):
            for g in re.findall(r"(?m)^-\s+\*\*(.+?)\*\*\s*:\s*(.+)$", contenuto):
                glossario.append({"termine": g[0].strip(), "definizione": g[1].strip()})
        else:
            capitoli.append({"titolo": titolo.strip(), "md": contenuto.strip()})
    return {"meta": meta, "capitoli": capitoli, "glossario": glossario}

# =========================================================
# WORD (.docx)
# =========================================================

def crea_docx(manuale, path):
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_BREAK
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    meta = manuale["meta"]
    E = etichette(meta)
    AVV = avvisi_tradotti(E)
    primario, chiaro = TEMI.get(meta.get("colore"), TEMI["Blu"])
    rgb = lambda h: RGBColor.from_string(h)
    LARGHEZZA = 16.7  # cm utili

    # ---------- utilita' XML
    def imposta_font(run_o_stile, nome):
        el = run_o_stile.element if hasattr(run_o_stile, "element") and not hasattr(run_o_stile, "_r") else run_o_stile._r
        rpr = el.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.insert(0, rfonts)
        for att in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if rfonts.get(qn(att)) is not None:
                del rfonts.attrib[qn(att)]
        for att in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rfonts.set(qn(att), nome)

    def ombreggia(cella, colore):
        tcpr = cella._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), colore)
        tcpr.insert_element_before(shd, "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText",
                                   "w:vAlign", "w:hideMark")

    def margini_cella(cella, alto=80, basso=80, sx=120, dx=120):
        tcpr = cella._tc.get_or_add_tcPr()
        mar = OxmlElement("w:tcMar")
        for lato, v in (("top", alto), ("left", sx), ("bottom", basso), ("right", dx)):
            e = OxmlElement(f"w:{lato}")
            e.set(qn("w:w"), str(v))
            e.set(qn("w:type"), "dxa")
            mar.append(e)
        tcpr.insert_element_before(mar, "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")

    def bordi_tabella(tabella, colore=None, spessore=4):
        tblpr = tabella._tbl.tblPr
        vecchio = tblpr.find(qn("w:tblBorders"))
        if vecchio is not None:
            tblpr.remove(vecchio)
        b = OxmlElement("w:tblBorders")
        for lato in ("top", "left", "bottom", "right", "insideH", "insideV"):
            e = OxmlElement(f"w:{lato}")
            if colore:
                e.set(qn("w:val"), "single")
                e.set(qn("w:sz"), str(spessore))
                e.set(qn("w:color"), colore)
            else:
                e.set(qn("w:val"), "nil")
            b.append(e)
        tblpr.insert_element_before(b, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
                                    "w:tblCaption", "w:tblDescription")

    def larghezze(tabella, cm_list):
        tabella.autofit = False
        for riga in tabella.rows:
            for cella, w in zip(riga.cells, cm_list):
                cella.width = Cm(w)

    def ripeti_intestazione(riga):
        trpr = riga._tr.get_or_add_trPr()
        e = OxmlElement("w:tblHeader")
        e.set(qn("w:val"), "true")
        trpr.append(e)

    def bordo_paragrafo(ppr, lato, colore, spessore=12, spazio=4):
        pbdr = ppr.find(qn("w:pBdr"))
        if pbdr is None:
            pbdr = OxmlElement("w:pBdr")
            ppr.insert_element_before(pbdr, "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku",
                                      "w:wordWrap", "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE",
                                      "w:autoSpaceDN", "w:bidi", "w:adjustRightInd", "w:snapToGrid",
                                      "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
                                      "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
                                      "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle",
                                      "w:rPr", "w:sectPr", "w:pPrChange")
        e = OxmlElement(f"w:{lato}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), str(spessore))
        e.set(qn("w:space"), str(spazio))
        e.set(qn("w:color"), colore)
        pbdr.append(e)

    def campo(par, istruzione, testo_provvisorio, dimensione=None, colore=None):
        def run_xml(figlio):
            r = par.add_run()
            r._r.append(figlio)
            return r
        inizio = OxmlElement("w:fldChar"); inizio.set(qn("w:fldCharType"), "begin")
        istr = OxmlElement("w:instrText"); istr.set(qn("xml:space"), "preserve"); istr.text = f" {istruzione} "
        sep = OxmlElement("w:fldChar"); sep.set(qn("w:fldCharType"), "separate")
        fine = OxmlElement("w:fldChar"); fine.set(qn("w:fldCharType"), "end")
        runs = [run_xml(inizio), run_xml(istr), run_xml(sep), par.add_run(testo_provvisorio), run_xml(fine)]
        for r in runs:
            if dimensione:
                r.font.size = Pt(dimensione)
            if colore:
                r.font.color.rgb = rgb(colore)

    def aggiungi_testo(par, testo, dimensione=None, colore=None, grassetto=False):
        for pezzo, b, it, codice in segmenti(testo):
            r = par.add_run(pezzo)
            r.bold = b or grassetto or None
            r.italic = it or None
            if codice:
                imposta_font(r, "Consolas")
                r.font.size = Pt(dimensione - 1 if dimensione else 10)
            elif dimensione:
                r.font.size = Pt(dimensione)
            if colore:
                r.font.color.rgb = rgb(colore)

    # ---------- documento e stili
    doc = Document()
    sez = doc.sections[0]
    sez.page_width, sez.page_height = Cm(21), Cm(29.7)
    sez.top_margin, sez.bottom_margin = Cm(2.6), Cm(2.2)
    sez.left_margin, sez.right_margin = Cm(2.3), Cm(2.0)
    sez.header_distance, sez.footer_distance = Cm(1.1), Cm(1.0)
    sez.different_first_page_header_footer = True

    stili = doc.styles
    normale = stili["Normal"]
    imposta_font(normale, FONT_TESTO)
    normale.font.size = Pt(11)
    normale.font.color.rgb = rgb("2B2B2B")
    normale.paragraph_format.space_after = Pt(6)
    normale.paragraph_format.line_spacing = 1.15

    for nome, dim, colore, prima, dopo in (("Heading 1", 20, primario, 0, 14),
                                           ("Heading 2", 14, primario, 16, 6),
                                           ("Heading 3", 12, "404040", 12, 4)):
        st = stili[nome]
        imposta_font(st, FONT_TESTO)
        st.font.size = Pt(dim)
        st.font.bold = True
        st.font.italic = False
        st.font.color.rgb = rgb(colore)
        st.paragraph_format.space_before = Pt(prima)
        st.paragraph_format.space_after = Pt(dopo)
        st.paragraph_format.keep_with_next = True
        if nome == "Heading 1":
            st.paragraph_format.page_break_before = True
            bordo_paragrafo(st.element.get_or_add_pPr(), "bottom", primario, 12, 6)

    def titolo_pagina(testo):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(14)
        bordo_paragrafo(p._p.get_or_add_pPr(), "bottom", primario, 12, 6)
        r = p.add_run(testo)
        r.bold = True
        r.font.size = Pt(20)
        r.font.color.rgb = rgb(primario)
        return p

    # ---------- copertina
    for _ in range(2):
        doc.add_paragraph()
    banda = doc.add_table(rows=1, cols=1)
    banda.alignment = WD_TABLE_ALIGNMENT.CENTER
    bordi_tabella(banda)
    cella = banda.cell(0, 0)
    ombreggia(cella, primario)
    margini_cella(cella, 500, 500, 500, 500)
    banda.rows[0].height = Cm(10)
    banda.rows[0].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    cella.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    larghezze(banda, [LARGHEZZA])
    p = cella.paragraphs[0]
    if meta.get("azienda"):
        r = p.add_run(meta["azienda"].upper())
        r.font.size, r.bold = Pt(12), True
        r.font.color.rgb = rgb(chiaro)
        p.paragraph_format.space_after = Pt(30)
        p = cella.add_paragraph()
    r = p.add_run(meta.get("titolo", E["manuale"]))
    r.font.size, r.bold = Pt(32), True
    r.font.color.rgb = rgb("FFFFFF")
    p.paragraph_format.line_spacing = 1.0
    p.paragraph_format.space_after = Pt(12)
    if meta.get("sottotitolo"):
        p = cella.add_paragraph()
        r = p.add_run(meta["sottotitolo"])
        r.font.size = Pt(15)
        r.font.color.rgb = rgb(chiaro)
    for _ in range(4):
        doc.add_paragraph()
    info = [(E["versione"], meta.get("versione", "")), (E["data"], meta.get("data", "")),
            (E["autore"], meta.get("autore", "")), (E["azienda"], meta.get("azienda", ""))]
    info = [x for x in info if x[1]]
    tinfo = doc.add_table(rows=len(info), cols=2)
    bordi_tabella(tinfo)
    for (k, v), riga in zip(info, tinfo.rows):
        a, b = riga.cells
        pa = a.paragraphs[0]
        ra = pa.add_run(k.upper())
        ra.font.size, ra.bold = Pt(9), True
        ra.font.color.rgb = rgb(primario)
        rb = b.paragraphs[0].add_run(v)
        rb.font.size = Pt(11)
        bordo_paragrafo(a.paragraphs[0]._p.get_or_add_pPr(), "left", primario, 18, 8)
    larghezze(tinfo, [3.5, 13.2])
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ---------- informazioni sul documento e revisioni
    titolo_pagina(E["info_doc"])
    p = doc.add_paragraph()
    aggiungi_testo(p, E["frase_info"].replace("{titolo}", meta.get("titolo", "")))
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14)
    r = p.add_run(E["registro"])
    r.bold, r.font.size = True, Pt(13)
    r.font.color.rgb = rgb(primario)
    voci_rev = storico_revisioni(meta)
    rev = doc.add_table(rows=len(voci_rev) + 2, cols=4)
    bordi_tabella(rev, "BFBFBF")
    for c, t in zip(rev.rows[0].cells, (E["versione"], E["data"], E["descrizione"], E["autore"])):
        ombreggia(c, primario)
        rr = c.paragraphs[0].add_run(t)
        rr.bold, rr.font.size = True, Pt(10)
        rr.font.color.rgb = rgb("FFFFFF")
    ripeti_intestazione(rev.rows[0])
    for riga, valori in zip(rev.rows[1:], voci_rev):
        for c, t in zip(riga.cells, valori):
            c.paragraphs[0].add_run(t).font.size = Pt(10)
    larghezze(rev, [2.2, 2.8, 8.2, 3.5])
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ---------- indice (campo TOC, aggiornato da Word all'apertura)
    titolo_pagina(E["indice"])
    p = doc.add_paragraph()
    istr = 'TOC \\o "1-3" \\h \\z \\u'
    inizio = OxmlElement("w:fldChar"); inizio.set(qn("w:fldCharType"), "begin")
    istr_el = OxmlElement("w:instrText"); istr_el.set(qn("xml:space"), "preserve"); istr_el.text = f" {istr} "
    sep = OxmlElement("w:fldChar"); sep.set(qn("w:fldCharType"), "separate")
    for el in (inizio, istr_el, sep):
        p.add_run()._r.append(el)
    voci = []
    for i, c in enumerate(manuale["capitoli"], 1):
        voci.append((0, f"{i}. {c['titolo']}"))
        j = 0
        for b in analizza_md(c["md"]):
            if b["t"] == "h2":
                j += 1
                voci.append((1, f"{i}.{j} {b['testo']}"))
    if manuale["glossario"]:
        voci.append((0, E["glossario"]))
    for k, (livello, testo) in enumerate(voci):
        par = p if k == 0 else doc.add_paragraph()
        par.paragraph_format.left_indent = Cm(0.6 * livello)
        par.paragraph_format.space_after = Pt(2 if livello else 4)
        rr = par.add_run(testo)
        rr.bold = livello == 0
    fine = OxmlElement("w:fldChar"); fine.set(qn("w:fldCharType"), "end")
    (doc.paragraphs[-1] if voci else p).add_run()._r.append(fine)
    nota = doc.add_paragraph()
    nota.paragraph_format.space_before = Pt(12)
    rn = nota.add_run(E["nota_indice"])
    rn.italic, rn.font.size = True, Pt(8.5)
    rn.font.color.rgb = rgb("808080")
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ---------- legenda
    titolo_pagina(E["legenda"])
    p = doc.add_paragraph()
    aggiungi_testo(p, E["frase_legenda"])
    leg = doc.add_table(rows=len(AVVISI), cols=3)
    bordi_tabella(leg)
    for riga, (tipo, (simb, col, sfondo, etich, signif)) in zip(leg.rows, AVV.items()):
        a, b, c = riga.cells
        ombreggia(a, col)
        ombreggia(b, sfondo)
        ombreggia(c, sfondo)
        a.vertical_alignment = b.vertical_alignment = c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        pa = a.paragraphs[0]
        pa.alignment = WD_ALIGN_PARAGRAPH.CENTER
        ra = pa.add_run(simb)
        imposta_font(ra, FONT_SIMBOLI)
        ra.font.size = Pt(16)
        ra.font.color.rgb = rgb("FFFFFF")
        rb = b.paragraphs[0].add_run(etich)
        rb.bold, rb.font.size = True, Pt(10.5)
        rb.font.color.rgb = rgb(col)
        c.paragraphs[0].add_run(signif).font.size = Pt(10.5)
        for x in (a, b, c):
            x.paragraphs[0].paragraph_format.space_after = Pt(0)
            margini_cella(x, 120, 120, 140, 140)
    larghezze(leg, [1.4, 3.3, 12.0])
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(18)
    r = p.add_run(E["convenzioni"])
    r.bold, r.font.size = True, Pt(13)
    r.font.color.rgb = rgb(primario)
    conv = doc.add_table(rows=len(convenzioni_tradotte(E)), cols=2)
    bordi_tabella(conv, "D9D9D9")
    for riga, (k, v) in zip(conv.rows, convenzioni_tradotte(E)):
        ra = riga.cells[0].paragraphs[0].add_run(k)
        ra.bold = True
        ra.font.color.rgb = rgb(primario)
        riga.cells[1].paragraphs[0].add_run(v)
        for x in riga.cells:
            x.paragraphs[0].paragraph_format.space_after = Pt(0)
            margini_cella(x, 80, 80, 140, 140)
    larghezze(conv, [3.0, 13.7])

    # ---------- capitoli
    def tabella_dati(righe):
        n = len(righe[0])
        t = doc.add_table(rows=len(righe), cols=n)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        bordi_tabella(t, "BFBFBF")
        lung = [max(len(r[c]) for r in righe) for c in range(n)]
        tot = sum(max(6, x) for x in lung)
        cm_col = [max(2.0, LARGHEZZA * max(6, x) / tot) for x in lung]
        fattore = LARGHEZZA / sum(cm_col)
        for ri, (riga, dati) in enumerate(zip(t.rows, righe)):
            for ci, (c, testo) in enumerate(zip(riga.cells, dati)):
                par = c.paragraphs[0]
                par.paragraph_format.space_after = Pt(0)
                par.paragraph_format.line_spacing = 1.0
                margini_cella(c, 60, 60, 100, 100)
                if ri == 0:
                    ombreggia(c, primario)
                    aggiungi_testo(par, testo, 10, "FFFFFF", grassetto=True)
                else:
                    if ri % 2 == 0:
                        ombreggia(c, "F3F5F8")
                    aggiungi_testo(par, testo, 10)
        ripeti_intestazione(t.rows[0])
        larghezze(t, [w * fattore for w in cm_col])
        doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def riquadro(tipo, testo):
        simb, col, sfondo, etich, _ = AVV[tipo]
        t = doc.add_table(rows=1, cols=2)
        bordi_tabella(t)
        a, b = t.rows[0].cells
        ombreggia(a, col)
        ombreggia(b, sfondo)
        a.vertical_alignment = b.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        margini_cella(a, 100, 100, 80, 80)
        margini_cella(b, 120, 120, 180, 160)
        pa = a.paragraphs[0]
        pa.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pa.paragraph_format.space_after = Pt(0)
        ra = pa.add_run(simb)
        imposta_font(ra, FONT_SIMBOLI)
        ra.font.size = Pt(18)
        ra.font.color.rgb = rgb("FFFFFF")
        pb = b.paragraphs[0]
        pb.paragraph_format.space_after = Pt(2)
        rb = pb.add_run(etich)
        rb.bold, rb.font.size = True, Pt(10)
        rb.font.color.rgb = rgb(col)
        pt = b.add_paragraph()
        pt.paragraph_format.space_after = Pt(0)
        aggiungi_testo(pt, testo, 10.5)
        larghezze(t, [1.3, LARGHEZZA - 1.3])
        doc.add_paragraph().paragraph_format.space_after = Pt(2)

    for i, cap in enumerate(manuale["capitoli"], 1):
        doc.add_heading(f"{i}. {cap['titolo']}", level=1)
        j = k = 0
        for b in analizza_md(cap["md"]):
            if b["t"] == "h2":
                j += 1
                k = 0
                doc.add_heading(f"{i}.{j} {b['testo']}", level=2)
            elif b["t"] == "h3":
                k += 1
                doc.add_heading(f"{i}.{j}.{k} {b['testo']}" if j else b["testo"], level=3)
            elif b["t"] == "par":
                aggiungi_testo(doc.add_paragraph(), b["testo"])
            elif b["t"] == "elenco":
                for n, voce in enumerate(b["voci"], 1):
                    if b["numerato"]:
                        par = doc.add_paragraph()
                        pf = par.paragraph_format
                        pf.left_indent, pf.first_line_indent = Cm(1.0), Cm(-0.7)
                        pf.tab_stops.add_tab_stop(Cm(1.0))
                        pf.space_after = Pt(4)
                        rn = par.add_run(f"{n}.\t")
                        rn.bold = True
                        rn.font.color.rgb = rgb(primario)
                    else:
                        par = doc.add_paragraph(style="List Bullet")
                        par.paragraph_format.space_after = Pt(3)
                    aggiungi_testo(par, voce)
            elif b["t"] == "tabella":
                tabella_dati(b["righe"])
            elif b["t"] == "avviso":
                riquadro(b["tipo"], b["testo"])

    if manuale["glossario"]:
        doc.add_heading(E["glossario"], level=1)
        voci_g = sorted(manuale["glossario"], key=lambda g: g["termine"].lower())
        tg = doc.add_table(rows=len(voci_g), cols=2)
        bordi_tabella(tg, "D9D9D9")
        for ri, (riga, g) in enumerate(zip(tg.rows, voci_g)):
            a, b = riga.cells
            if ri % 2 == 0:
                ombreggia(a, chiaro)
                ombreggia(b, chiaro)
            ra = a.paragraphs[0].add_run(g["termine"])
            ra.bold = True
            ra.font.color.rgb = rgb(primario)
            aggiungi_testo(b.paragraphs[0], g["definizione"], 10.5)
            for x in (a, b):
                x.paragraphs[0].paragraph_format.space_after = Pt(0)
                margini_cella(x, 70, 70, 120, 120)
        larghezze(tg, [4.2, LARGHEZZA - 4.2])

    # ---------- intestazione e pie' di pagina (dalla seconda pagina)
    ph = sez.header.paragraphs[0]
    ph.paragraph_format.tab_stops.add_tab_stop(Cm(LARGHEZZA), WD_TAB_ALIGNMENT.RIGHT)
    r = ph.add_run(meta.get("titolo", ""))
    r.font.size = Pt(9)
    r.font.color.rgb = rgb("606060")
    r = ph.add_run(f"\tRev. {meta.get('versione', '')}" if meta.get("versione") else "\t")
    r.font.size = Pt(9)
    r.font.color.rgb = rgb(primario)
    bordo_paragrafo(ph._p.get_or_add_pPr(), "bottom", primario, 8, 4)

    pf_ = sez.footer.paragraphs[0]
    pf_.paragraph_format.tab_stops.add_tab_stop(Cm(LARGHEZZA), WD_TAB_ALIGNMENT.RIGHT)
    bordo_paragrafo(pf_._p.get_or_add_pPr(), "top", "BFBFBF", 6, 4)
    r = pf_.add_run(meta.get("azienda", "") + "\tPagina ")
    r.font.size = Pt(9)
    r.font.color.rgb = rgb("606060")
    campo(pf_, "PAGE", "1", 9, "606060")
    r = pf_.add_run(" di ")
    r.font.size = Pt(9)
    r.font.color.rgb = rgb("606060")
    campo(pf_, "NUMPAGES", "1", 9, "606060")

    # proprieta' e aggiornamento dei campi all'apertura
    doc.core_properties.title = meta.get("titolo", "")
    doc.core_properties.subject = meta.get("sottotitolo", "")
    doc.core_properties.author = meta.get("autore", "") or meta.get("azienda", "")
    doc.core_properties.comments = "Creato con N43"
    agg = OxmlElement("w:updateFields")
    agg.set(qn("w:val"), "true")
    doc.settings.element.insert_element_before(
        agg, "w:hdrShapeDefaults", "w:footnotePr", "w:endnotePr", "w:compat", "w:docVars", "w:rsids",
        "w:attachedSchema", "w:themeFontLang", "w:clrSchemeMapping", "w:doNotIncludeSubdocsInStats",
        "w:doNotAutoCompressPictures", "w:forceUpgrade", "w:captions", "w:readModeInkLockDown",
        "w:smartTagType", "w:shapeDefaults", "w:doNotEmbedSmartTags", "w:decimalSymbol", "w:listSeparator")
    doc.save(path)

# =========================================================
# PDF
# =========================================================

def crea_pdf(manuale, path):
    from xml.sax.saxutils import escape
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_JUSTIFY, TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, Table,
                                    TableStyle, PageBreak, NextPageTemplate, KeepTogether)
    from reportlab.platypus.flowables import HRFlowable
    from reportlab.platypus.tableofcontents import TableOfContents

    meta = manuale["meta"]
    E = etichette(meta)
    AVV = avvisi_tradotti(E)
    primario_h, chiaro_h = TEMI.get(meta.get("colore"), TEMI["Blu"])
    col = lambda h: colors.HexColor("#" + h)
    PRIMARIO, CHIARO, TESTO, GRIGIO = col(primario_h), col(chiaro_h), col("2B2B2B"), col("707070")

    # ---------- font
    cartella_font = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
    try:
        for nome, file in (("N43", "calibri.ttf"), ("N43-B", "calibrib.ttf"), ("N43-I", "calibrii.ttf"),
                           ("N43-BI", "calibriz.ttf"), ("N43-Sym", "seguisym.ttf"), ("N43-Mono", "consola.ttf")):
            if nome not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(nome, os.path.join(cartella_font, file)))
        pdfmetrics.registerFontFamily("N43", normal="N43", bold="N43-B", italic="N43-I", boldItalic="N43-BI")
        F, FB, FSYM, FMONO = "N43", "N43-B", "N43-Sym", "N43-Mono"
    except Exception:
        F, FB, FSYM, FMONO = "Helvetica", "Helvetica-Bold", "Helvetica", "Courier"

    # ---------- stili
    corpo = ParagraphStyle("corpo", fontName=F, fontSize=10.5, leading=15, textColor=TESTO,
                           alignment=TA_JUSTIFY, spaceAfter=6)
    s_h1 = ParagraphStyle("h1", fontName=FB, fontSize=20, leading=24, textColor=PRIMARIO, spaceAfter=4)
    s_h2 = ParagraphStyle("h2", fontName=FB, fontSize=14, leading=18, textColor=PRIMARIO,
                          spaceBefore=14, spaceAfter=6, keepWithNext=1)
    s_h3 = ParagraphStyle("h3", fontName=FB, fontSize=12, leading=15, textColor=col("404040"),
                          spaceBefore=10, spaceAfter=4, keepWithNext=1)
    s_cella = ParagraphStyle("cella", fontName=F, fontSize=9.5, leading=12, textColor=TESTO)
    s_cella_int = ParagraphStyle("cella_int", parent=s_cella, fontName=FB, textColor=colors.white)
    s_elenco = ParagraphStyle("elenco", parent=corpo, alignment=0, leftIndent=18, bulletIndent=5,
                              spaceAfter=3, bulletFontName=FB, bulletColor=PRIMARIO)
    s_numerato = ParagraphStyle("numerato", parent=s_elenco, leftIndent=22, bulletIndent=2, spaceAfter=4)

    def md(testo):
        out = []
        for pezzo, b, it, codice in segmenti(testo):
            t = escape(pezzo)
            if codice:
                t = f'<font face="{FMONO}" size="9">{t}</font>'
            if b:
                t = f"<b>{t}</b>"
            if it:
                t = f"<i>{t}</i>"
            out.append(t)
        return "".join(out)

    # ---------- documento con indice, segnalibri e "Pagina X di Y"
    class Documento(BaseDocTemplate):
        def __init__(self, nome_file):
            super().__init__(nome_file, pagesize=A4, leftMargin=2.3 * cm, rightMargin=2.0 * cm,
                             topMargin=2.6 * cm, bottomMargin=2.2 * cm, title=meta.get("titolo", ""),
                             author=meta.get("autore", "") or meta.get("azienda", ""),
                             subject=meta.get("sottotitolo", ""), creator="N43")
            cornice = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="corpo")
            self.addPageTemplates([PageTemplate("copertina", [cornice], onPage=disegna_copertina),
                                   PageTemplate("normale", [cornice], onPage=disegna_testata)])

        def afterFlowable(self, f):
            livello = getattr(f, "_livello_indice", None)
            if livello is not None:
                testo = f.getPlainText()
                chiave = f._chiave
                self.canv.bookmarkPage(chiave)
                self.canv.addOutlineEntry(testo, chiave, level=livello, closed=livello > 0)
                self.notify("TOCEntry", (livello, testo, self.page, chiave))

    larghezza_utile = A4[0] - 4.3 * cm

    def disegna_copertina(c, d):
        W, H = A4
        c.saveState()
        c.setFillColor(PRIMARIO)
        c.rect(0, H * 0.42, W, H * 0.58, stroke=0, fill=1)
        c.setFillColor(CHIARO)
        c.rect(0, H * 0.42 - 0.35 * cm, W, 0.35 * cm, stroke=0, fill=1)
        x = 2.3 * cm
        y = H - 3.2 * cm
        if meta.get("azienda"):
            c.setFillColor(CHIARO)
            c.setFont(FB, 12)
            c.drawString(x, y, meta["azienda"].upper())
        st_t = ParagraphStyle("ct", fontName=FB, fontSize=34, leading=40, textColor=colors.white)
        st_s = ParagraphStyle("cs", fontName=F, fontSize=16, leading=21, textColor=CHIARO)
        p_t = Paragraph(escape(meta.get("titolo", E["manuale"])), st_t)
        w, h_t = p_t.wrap(larghezza_utile, H)
        p_t.drawOn(c, x, H * 0.42 + 6.5 * cm)
        if meta.get("sottotitolo"):
            p_s = Paragraph(escape(meta["sottotitolo"]), st_s)
            p_s.wrap(larghezza_utile, H)
            p_s.drawOn(c, x, H * 0.42 + 6.5 * cm - p_s.height - 0.6 * cm)
        # dati del documento
        y = H * 0.42 - 3 * cm
        for k, v in ((E["versione"].upper(), meta.get("versione")), (E["data"].upper(), meta.get("data")),
                     (E["autore"].upper(), meta.get("autore")), (E["azienda"].upper(), meta.get("azienda"))):
            if not v:
                continue
            c.setFillColor(PRIMARIO)
            c.rect(x, y - 0.15 * cm, 0.12 * cm, 0.75 * cm, stroke=0, fill=1)
            c.setFont(FB, 9)
            c.drawString(x + 0.45 * cm, y + 0.25 * cm, k)
            c.setFillColor(TESTO)
            c.setFont(F, 12)
            c.drawString(x + 3.6 * cm, y + 0.22 * cm, str(v))
            y -= 1.2 * cm
        c.restoreState()

    totale_pagine = [None]
    ultima_pagina = [0]

    def disegna_testata(c, d):
        W, H = A4
        numero = c.getPageNumber()
        ultima_pagina[0] = max(ultima_pagina[0], numero)
        c.saveState()
        # pie' di pagina: "Pagina X di Y" (Y e' noto dalla prima impaginazione)
        c.setStrokeColor(col("BFBFBF"))
        c.setLineWidth(0.5)
        c.line(2.3 * cm, 1.55 * cm, W - 2.0 * cm, 1.55 * cm)
        c.setFont(F, 9)
        c.setFillColor(GRIGIO)
        c.drawString(2.3 * cm, 1.05 * cm, meta.get("azienda", ""))
        c.drawRightString(W - 2.0 * cm, 1.05 * cm,
                          E["pagina_di"].format(n=numero, tot=totale_pagine[0]) if totale_pagine[0] else E["pagina"].format(n=numero))
        # intestazione
        c.setFont(F, 9)
        c.setFillColor(GRIGIO)
        c.drawString(2.3 * cm, H - 1.55 * cm, meta.get("titolo", "")[:110])
        if meta.get("versione"):
            c.setFillColor(PRIMARIO)
            c.drawRightString(W - 2.0 * cm, H - 1.55 * cm, f"{E['rev']} {meta['versione']}")
        c.setStrokeColor(PRIMARIO)
        c.setLineWidth(0.8)
        c.line(2.3 * cm, H - 1.75 * cm, W - 2.0 * cm, H - 1.75 * cm)
        c.restoreState()

    # ---------- contenuto (ricostruito a ogni impaginazione)
    def costruisci_storia():
        storia = [Spacer(1, 1), NextPageTemplate("normale"), PageBreak()]
        contatore = [0]

        def titolo_h1(testo, nell_indice=True):
            p = Paragraph(escape(testo), s_h1)
            if nell_indice:
                contatore[0] += 1
                p._livello_indice, p._chiave = 0, f"h{contatore[0]}"
            return [p, HRFlowable(width="100%", thickness=1.5, color=PRIMARIO, spaceBefore=2, spaceAfter=14)]

        def tabella_semplice(righe, larghezze_col, stile_extra=(), intestazione=True):
            t = Table(righe, colWidths=larghezze_col, repeatRows=1 if intestazione else 0)
            base = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]
            t.setStyle(TableStyle(base + list(stile_extra)))
            return t

        # informazioni sul documento
        storia += titolo_h1(E["info_doc"], False)
        storia.append(Paragraph(md(E["frase_info"].replace("{titolo}", meta.get("titolo", ""))), corpo))
        storia.append(Spacer(1, 10))
        storia.append(Paragraph(E["registro"], s_h2))
        righe = ([[Paragraph(x, s_cella_int) for x in (E["versione"], E["data"], E["descrizione"], E["autore"])]]
                 + [[Paragraph(escape(x), s_cella) for x in v] for v in storico_revisioni(meta)]
                 + [[Paragraph("", s_cella) for _ in range(4)]])
        storia.append(tabella_semplice(righe, [2.2 * cm, 2.8 * cm, larghezza_utile - 8.5 * cm, 3.5 * cm], [
            ("BACKGROUND", (0, 0), (-1, 0), PRIMARIO), ("GRID", (0, 0), (-1, -1), 0.5, col("BFBFBF"))]))
        storia.append(PageBreak())

        # indice
        storia += titolo_h1(E["indice"], False)
        indice = TableOfContents(dotsMinLevel=0)
        indice.levelStyles = [
            ParagraphStyle("i0", fontName=FB, fontSize=11, leading=16, textColor=TESTO, leftIndent=0,
                           firstLineIndent=0, spaceBefore=5),
            ParagraphStyle("i1", fontName=F, fontSize=10, leading=14, textColor=col("404040"), leftIndent=16,
                           firstLineIndent=0),
        ]
        storia += [indice, PageBreak()]

        # legenda
        storia += titolo_h1(E["legenda"], False)
        storia.append(Paragraph(E["frase_legenda"], corpo))
        storia.append(Spacer(1, 4))
        s_simb = ParagraphStyle("simb", fontName=FSYM, fontSize=16, leading=19, alignment=TA_CENTER,
                                textColor=colors.white)
        righe, stile = [], [("LINEBELOW", (0, 0), (-1, -2), 3, colors.white)]
        for r, (tipo, (simb, c_h, sf_h, etich, signif)) in enumerate(AVV.items()):
            righe.append([Paragraph(simb, s_simb),
                          Paragraph(f'<font color="#{c_h}"><b>{etich}</b></font>', s_cella),
                          Paragraph(escape(signif), s_cella)])
            stile += [("BACKGROUND", (0, r), (0, r), col(c_h)), ("BACKGROUND", (1, r), (-1, r), col(sf_h))]
        storia.append(tabella_semplice(righe, [1.4 * cm, 3.3 * cm, larghezza_utile - 4.7 * cm], stile, False))
        storia.append(Spacer(1, 16))
        storia.append(Paragraph(E["convenzioni"], s_h2))
        righe = [[Paragraph(f'<font color="#{primario_h}"><b>{escape(k)}</b></font>', s_cella),
                  Paragraph(escape(v), s_cella)] for k, v in convenzioni_tradotte(E)]
        storia.append(tabella_semplice(righe, [3 * cm, larghezza_utile - 3 * cm],
                                       [("LINEBELOW", (0, 0), (-1, -1), 0.5, col("D9D9D9"))], False))

        # capitoli
        def riquadro(tipo, testo):
            simb, c_h, sf_h, etich, _ = AVV[tipo]
            contenuto = Paragraph(f'<font color="#{c_h}"><b>{etich}</b></font><br/>{md(testo)}',
                                  ParagraphStyle("av", parent=s_cella, fontSize=10, leading=13.5))
            t = Table([[Paragraph(simb, ParagraphStyle("avs", parent=s_simb, fontSize=18, leading=22)), contenuto]],
                      colWidths=[1.3 * cm, larghezza_utile - 1.3 * cm])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), col(c_h)), ("BACKGROUND", (1, 0), (1, 0), col(sf_h)),
                                   ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                   ("LEFTPADDING", (1, 0), (1, 0), 10), ("RIGHTPADDING", (1, 0), (1, 0), 10),
                                   ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
            return [Spacer(1, 4), t, Spacer(1, 8)]

        def tabella_dati(righe):
            n = len(righe[0])
            lung = [max(len(r[c]) for r in righe) for c in range(n)]
            tot = sum(max(6, x) for x in lung)
            larg = [max(2.0 * cm, larghezza_utile * max(6, x) / tot) for x in lung]
            f = larghezza_utile / sum(larg)
            dati = [[Paragraph(md(x), s_cella_int if ri == 0 else s_cella) for x in r] for ri, r in enumerate(righe)]
            stile = [("BACKGROUND", (0, 0), (-1, 0), PRIMARIO), ("GRID", (0, 0), (-1, -1), 0.5, col("BFBFBF")),
                     ("VALIGN", (0, 0), (-1, -1), "TOP")]
            stile += [("BACKGROUND", (0, r), (-1, r), col("F3F5F8")) for r in range(2, len(righe), 2)]
            return [Spacer(1, 2), tabella_semplice(dati, [w * f for w in larg], stile), Spacer(1, 10)]

        for i, cap in enumerate(manuale["capitoli"], 1):
            storia.append(PageBreak())
            storia += titolo_h1(f"{i}. {cap['titolo']}")
            j = k = 0
            for b in analizza_md(cap["md"]):
                if b["t"] == "h2":
                    j += 1
                    k = 0
                    p = Paragraph(escape(f"{i}.{j} {b['testo']}"), s_h2)
                    contatore[0] += 1
                    p._livello_indice, p._chiave = 1, f"h{contatore[0]}"
                    storia.append(p)
                elif b["t"] == "h3":
                    k += 1
                    storia.append(Paragraph(escape(f"{i}.{j}.{k} {b['testo']}" if j else b["testo"]), s_h3))
                elif b["t"] == "par":
                    storia.append(Paragraph(md(b["testo"]), corpo))
                elif b["t"] == "elenco":
                    voci = []
                    for n, v in enumerate(b["voci"], 1):
                        if b["numerato"]:
                            voci.append(Paragraph(md(v), s_numerato, bulletText=f"{n}."))
                        else:
                            voci.append(Paragraph(md(v), s_elenco, bulletText="\u2022"))
                    storia += voci + [Spacer(1, 4)]
                elif b["t"] == "tabella":
                    storia += tabella_dati(b["righe"])
                elif b["t"] == "avviso":
                    storia.append(KeepTogether(riquadro(b["tipo"], b["testo"])))

        if manuale["glossario"]:
            storia.append(PageBreak())
            storia += titolo_h1(E["glossario"])
            voci_g = sorted(manuale["glossario"], key=lambda g: g["termine"].lower())
            righe = [[Paragraph(f'<font color="#{primario_h}"><b>{escape(g["termine"])}</b></font>', s_cella),
                      Paragraph(md(g["definizione"]), s_cella)] for g in voci_g]
            stile = [("LINEBELOW", (0, 0), (-1, -1), 0.5, col("D9D9D9")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
            stile += [("BACKGROUND", (0, r), (-1, r), CHIARO) for r in range(0, len(righe), 2)]
            storia.append(tabella_semplice(righe, [4.2 * cm, larghezza_utile - 4.2 * cm], stile, False))

        return storia

    # 1a impaginazione: conta le pagine; 2a: scrive "Pagina X di Y"
    Documento(path).multiBuild(costruisci_storia())
    totale_pagine[0] = ultima_pagina[0]
    Documento(path).multiBuild(costruisci_storia())

# =========================================================
# PROCEDURA COMPLETA
# =========================================================

def crea_manuale(path_sorgente, titolo="", sottotitolo="", azienda="", autore="", versione="1.0",
                 colore="Blu", formati=("Word", "PDF"), revisione=""):
    """
    Generatore: produce messaggi di avanzamento (stringhe) e alla fine un dizionario
    {"cartella":..., "file": [...], "avvisi": [...]}.
    """
    inizio = time.time()
    avvisi = []
    path_sorgente = A.percorso(path_sorgente)
    if not os.path.isfile(path_sorgente):
        raise FileNotFoundError(f"File non trovato: {path_sorgente}")
    nome = os.path.basename(path_sorgente)

    esistente = carica_md(path_sorgente) if path_sorgente.lower().endswith(".md") else None
    if esistente:
        yield f"📄 {nome} e' un manuale N43: rigenero Word e PDF senza riscriverlo."
        manuale = esistente
        m = manuale["meta"]
        voci = storico_revisioni(m)
        for k, v in (("titolo", titolo), ("sottotitolo", sottotitolo), ("azienda", azienda),
                     ("autore", autore), ("versione", versione), ("colore", colore)):
            if v:
                m[k] = v
        oggi = datetime.now().strftime("%d/%m/%Y")
        m["data"] = oggi
        esiste = [v for v in voci if v[0] == m.get("versione")]
        if esiste:                                 # stessa versione: aggiorno la riga esistente
            esiste[0][1] = oggi
            if revisione:
                esiste[0][2] = revisione
        else:                                      # nuova versione: nuova riga nel registro
            voci.append([m.get("versione", ""), oggi, revisione or "Aggiornamento",
                         autore or m.get("autore", "")])
        m["revisione"] = revisione or (esiste[0][2] if esiste else "Aggiornamento")
        m["storico"] = _storico_testo(voci)
        yield f"🗂️ Versione {m.get('versione')}: il registro delle revisioni ha {len(voci)} voci."
    else:
        blocchi = leggi_sorgente(path_sorgente)
        if not blocchi:
            raise ValueError("Il file non contiene testo.")
        caratteri = sum(len(b) for b in blocchi)
        yield f"📄 Letto {nome}: {caratteri:,} caratteri in {len(blocchi)} blocchi.".replace(",", ".")
        client, modello = _client()
        yield f"🧠 Progetto la struttura del manuale con {os.path.basename(modello)}..."
        piano = pianifica(client, modello, blocchi, titolo)
        if piano["mancanti_riassegnati"]:
            avvisi.append(f"{piano['mancanti_riassegnati']} blocchi non assegnati dal modello sono stati "
                          "aggiunti automaticamente al capitolo piu' vicino.")
        elenco = "\n".join(f"   {i}. {c['titolo']}" for i, c in enumerate(piano["capitoli"], 1))
        yield f"📑 Titolo: **{piano['titolo']}** — {len(piano['capitoli'])} capitoli:\n{elenco}"
        capitoli = []
        for n, cap in enumerate(piano["capitoli"], 1):
            yield f"✍️ Scrivo il capitolo {n}/{len(piano['capitoli'])}: {cap['titolo']}..."
            testo_md, troncato = scrivi_capitolo(client, modello, blocchi, piano, n)
            if troncato:
                avvisi.append(f"Il capitolo {n} ({cap['titolo']}) potrebbe essere incompleto "
                              "(raggiunto il limite di lunghezza): controllalo nel Word.")
            capitoli.append({"titolo": cap["titolo"], "md": testo_md})
        manuale = {"meta": {"titolo": piano["titolo"], "sottotitolo": sottotitolo or piano["sottotitolo"],
                            "azienda": azienda, "autore": autore, "versione": versione or "1.0",
                            "data": datetime.now().strftime("%d/%m/%Y"), "colore": colore,
                            "revisione": revisione},
                   "capitoli": capitoli, "glossario": piano["glossario"]}

    # una cartella per manuale; i file portano la versione nel nome e non si sovrascrivono mai
    titolo_file = re.sub(r"[^\w\-]+", "_", manuale["meta"]["titolo"], flags=re.U).strip("_")[:60] or "manuale"
    cartella = os.path.join(CARTELLA_MANUALI, titolo_file)
    os.makedirs(cartella, exist_ok=True)
    versione_file = re.sub(r"[^\w.\-]+", "_", manuale["meta"].get("versione") or "1.0")
    base = f"{titolo_file}_v{versione_file}"
    if any(os.path.exists(os.path.join(cartella, base + e)) for e in (".md", ".docx", ".pdf")):
        base += f"_{datetime.now():%Y%m%d_%H%M%S}"
        avvisi.append(f"Esisteva gia' la versione {manuale['meta'].get('versione')}: i nuovi file hanno "
                      "data e ora nel nome, quelli precedenti non sono stati toccati.")
    file_creati = []
    p_md = os.path.join(cartella, base + ".md")
    salva_md(manuale, p_md)
    file_creati.append(p_md)
    if "Word" in formati:
        yield "📝 Impagino il file Word..."
        p = os.path.join(cartella, base + ".docx")
        crea_docx(manuale, p)
        file_creati.append(p)
    if "PDF" in formati:
        yield "📕 Impagino il PDF..."
        p = os.path.join(cartella, base + ".pdf")
        crea_pdf(manuale, p)
        file_creati.append(p)
    yield {"cartella": cartella, "file": file_creati, "avvisi": avvisi,
           "secondi": int(time.time() - inizio)}


FILE_PREFERENZE = os.path.join(A.CARTELLA_PROGETTO, "preferenze_manuale.json")


def leggi_preferenze():
    try:
        with open(FILE_PREFERENZE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def salva_preferenze(**valori):
    pref = leggi_preferenze()
    pref.update({k: v for k, v in valori.items() if v is not None})
    try:
        with open(FILE_PREFERENZE, "w", encoding="utf-8") as f:
            json.dump(pref, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def crea_manuale_strumento(path: str, titolo: str = "", azienda: str = "", versione: str = "1.0") -> str:
    """Versione per la chat: esegue tutto e restituisce un riepilogo."""
    pref = leggi_preferenze()
    risultato, passi = None, []
    for ev in crea_manuale(path, titolo=titolo, azienda=azienda or pref.get("azienda", ""),
                           autore=pref.get("autore", ""), versione=versione or "1.0",
                           colore=pref.get("colore", "Blu")):
        if isinstance(ev, dict):
            risultato = ev
        else:
            print(ev)
            passi.append(ev)
    righe = [f"OK manuale creato in {risultato['secondi']} s nella cartella {risultato['cartella']}:"]
    righe += [f"- {f}" for f in risultato["file"]]
    righe += [f"Avviso: {a}" for a in risultato["avvisi"]]
    return "\n".join(righe)
