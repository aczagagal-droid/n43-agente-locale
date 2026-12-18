# -*- coding: utf-8 -*-
"""
N43 - Traduzione di manuali e testi con il modello locale (llama-server).

- Manuale N43 (.md, oppure il .docx/.pdf con accanto il suo .md): traduce capitoli, glossario e tutte le
  scritte dell'impaginazione (Indice, Legenda, Pagina X di Y...) e lo reimpagina in Word e PDF.
- Word (.docx): traduce paragrafo per paragrafo mantenendo stili, tabelle, intestazioni e pie' di pagina.
- Testo (.txt, .md) e PDF: traduce il testo e lo salva come .txt/.md e come Word.
"""

import os
import re
import json
import time
from datetime import datetime

import agente as A
import manuale as M

CARTELLA_TRADUZIONI = os.path.join(A.CARTELLA_LAVORO, "traduzioni")
MAX_CARATTERI_PEZZO = 3500       # testo tradotto in una sola richiesta
MAX_PARAGRAFI_GRUPPO = 40        # paragrafi Word tradotti insieme

LINGUE = {  # nome mostrato: (nome per il modello, sigla per i file)
    "Inglese": ("English", "EN"), "Francese": ("French", "FR"), "Tedesco": ("German", "DE"),
    "Spagnolo": ("Spanish", "ES"), "Portoghese": ("Portuguese", "PT"), "Olandese": ("Dutch", "NL"),
    "Polacco": ("Polish", "PL"), "Rumeno": ("Romanian", "RO"), "Ceco": ("Czech", "CS"),
    "Ungherese": ("Hungarian", "HU"), "Croato": ("Croatian", "HR"), "Sloveno": ("Slovenian", "SL"),
    "Greco": ("Greek", "EL"), "Svedese": ("Swedish", "SV"), "Danese": ("Danish", "DA"),
    "Norvegese": ("Norwegian", "NO"), "Finlandese": ("Finnish", "FI"), "Russo": ("Russian", "RU"),
    "Ucraino": ("Ukrainian", "UK"), "Turco": ("Turkish", "TR"), "Arabo": ("Arabic", "AR"),
    "Cinese (semplificato)": ("Simplified Chinese", "ZH"), "Giapponese": ("Japanese", "JA"),
    "Coreano": ("Korean", "KO"), "Hindi": ("Hindi", "HI"), "Italiano": ("Italian", "IT"),
}


def lingua_info(lingua: str):
    """(nome per il modello, sigla) anche per lingue scritte a mano non presenti nell'elenco."""
    for nome, (inglese, sigla) in LINGUE.items():
        if lingua.strip().lower() in (nome.lower(), inglese.lower(), sigla.lower()):
            return inglese, sigla
    sigla = re.sub(r"[^A-Za-z]", "", lingua)[:2].upper() or "TR"
    return lingua.strip(), sigla


def sistema_traduttore(lingua_modello: str) -> str:
    return (f"You are a professional technical translator. Translate the user's text into {lingua_modello}.\n"
            "Rules:\n"
            "- Translate faithfully and completely: do not summarize, do not add explanations or comments.\n"
            "- Keep exactly the Markdown formatting (#, **, lists, tables with |, line breaks).\n"
            "- Keep unchanged: lines like '> [!PERICOLO]' / '> [!NOTA]' (only the text after them is "
            "translated), numbers, units of measure, codes, model names, file names, URLs.\n"
            "- Use the correct technical terminology of the target language.\n"
            "- Reply with the translation only.")


def _pezzi(testo: str, limite: int = MAX_CARATTERI_PEZZO):
    """Divide il testo in pezzi di paragrafi interi (le tabelle Markdown restano unite)."""
    pezzi, corrente = [], ""
    for blocco in re.split(r"\n\s*\n", testo):
        if corrente and len(corrente) + len(blocco) > limite:
            pezzi.append(corrente)
            corrente = ""
        corrente = f"{corrente}\n\n{blocco}" if corrente else blocco
    if corrente.strip():
        pezzi.append(corrente)
    return pezzi


def traduci_testo(client, modello, testo: str, lingua_modello: str) -> str:
    if not testo.strip():
        return testo
    risultato = []
    for pezzo in _pezzi(testo):
        tradotto, motivo = M._chiedi(client, modello, sistema_traduttore(lingua_modello), pezzo,
                                     max_token=min(8000, len(pezzo) + 2000))
        tradotto = re.sub(r"^```(?:markdown|md)?\s*\n|\n```\s*$", "", tradotto.strip())
        risultato.append(tradotto)
    return "\n\n".join(risultato)


def traduci_lista(client, modello, testi, lingua_modello: str):
    """Traduce una lista di frasi brevi mantenendo l'ordine (risposta JSON vincolata)."""
    if not testi:
        return []
    schema = {"type": "object", "required": ["traduzioni"], "properties": {
        "traduzioni": {"type": "array", "minItems": len(testi), "maxItems": len(testi),
                       "items": {"type": "string"}}}}
    utente = ("Translate each item of this JSON list. Return {\"traduzioni\": [...]} with the same number of "
              "items, in the same order. Keep {placeholders} like {titolo}, {n}, {tot} unchanged and keep "
              "**bold** markers.\n\n" + json.dumps(testi, ensure_ascii=False))
    testo, _ = M._chiedi(client, modello, sistema_traduttore(lingua_modello), utente,
                         max_token=min(8000, sum(len(t) for t in testi) * 2 + 500), schema=schema)
    try:
        out = M._estrai_json(testo).get("traduzioni") or []
    except Exception:
        out = []
    if len(out) != len(testi):  # se il modello sbaglia il conto traduco uno per uno
        out = [traduci_testo(client, modello, t, lingua_modello) for t in testi]
    return [str(x) for x in out]


def _nome_uscita(cartella, base, sigla, estensione):
    p = os.path.join(cartella, f"{base}_{sigla}{estensione}")
    if os.path.exists(p):
        p = os.path.join(cartella, f"{base}_{sigla}_{datetime.now():%Y%m%d_%H%M%S}{estensione}")
    return p


def _md_accanto(path):
    """Per un .docx/.pdf creato da N43 restituisce il suo .md, se c'e'."""
    md = os.path.splitext(path)[0] + ".md"
    return md if os.path.isfile(md) and M.carica_md(md) else None


# ---------------------------------------------------------------- manuale N43
def traduci_manuale(client, modello, path_md, lingua, formati):
    lingua_modello, sigla = lingua_info(lingua)
    man = M.carica_md(path_md)
    meta = dict(man["meta"])
    yield f"📘 Manuale N43: {len(man['capitoli'])} capitoli da tradurre in {lingua}."

    # scritte dell'impaginazione + intestazione
    E = M.etichette(meta)
    chiavi = list(E)
    voci = M.storico_revisioni(meta)
    fissi = [E[k] for k in chiavi] + [meta.get("titolo", ""), meta.get("sottotitolo", "")] + [v[2] for v in voci]
    yield "🔤 Traduco titolo, scritte fisse (indice, legenda, avvisi...) e registro revisioni..."
    tradotti = traduci_lista(client, modello, fissi, lingua_modello)
    nuove = dict(zip(chiavi, tradotti[:len(chiavi)]))
    for k in ("pagina_di", "pagina"):  # i segnaposto servono per i numeri di pagina
        if "{n}" not in nuove.get(k, "") or (k == "pagina_di" and "{tot}" not in nuove[k]):
            nuove[k] = E[k]
    if "{titolo}" not in nuove.get("frase_info", ""):
        nuove["frase_info"] = E["frase_info"]
    meta["titolo"], meta["sottotitolo"] = tradotti[len(chiavi)], tradotti[len(chiavi) + 1]
    for v, descr in zip(voci, tradotti[len(chiavi) + 2:]):
        v[2] = descr
    meta["storico"] = M._storico_testo(voci)
    meta["etichette"] = json.dumps(nuove, ensure_ascii=False)
    meta["lingua"] = lingua

    capitoli = []
    for i, c in enumerate(man["capitoli"], 1):
        yield f"🌍 Capitolo {i}/{len(man['capitoli'])}: {c['titolo']}"
        testo = traduci_testo(client, modello, f"# {c['titolo']}\n\n{c['md']}", lingua_modello)
        titolo, _, corpo = testo.lstrip().partition("\n")
        capitoli.append({"titolo": titolo.lstrip("# ").strip() or c["titolo"], "md": corpo.strip()})
    glossario = []
    if man["glossario"]:
        yield "📖 Traduco il glossario..."
        righe = traduci_lista(client, modello, [f"**{g['termine']}**: {g['definizione']}"
                                                for g in man["glossario"]], lingua_modello)
        for r, g in zip(righe, man["glossario"]):
            m = re.match(r"\s*\*\*(.+?)\*\*\s*:\s*(.+)", r, re.S)
            glossario.append({"termine": m.group(1).strip(), "definizione": m.group(2).strip()} if m else g)
    tradotto = {"meta": meta, "capitoli": capitoli, "glossario": glossario}

    cartella = os.path.dirname(path_md)
    base = os.path.splitext(os.path.basename(path_md))[0]
    file_creati = []
    p_md = _nome_uscita(cartella, base, sigla, ".md")
    M.salva_md(tradotto, p_md)
    file_creati.append(p_md)
    stem = os.path.splitext(p_md)[0]
    if "Word" in formati:
        yield "📝 Impagino il file Word..."
        M.crea_docx(tradotto, stem + ".docx")
        file_creati.append(stem + ".docx")
    if "PDF" in formati:
        yield "📕 Impagino il PDF..."
        M.crea_pdf(tradotto, stem + ".pdf")
        file_creati.append(stem + ".pdf")
    yield {"cartella": cartella, "file": file_creati}


# ---------------------------------------------------------------- Word
def _paragrafi_docx(doc):
    """Tutti i paragrafi del documento: corpo, tabelle (anche annidate), intestazioni e pie' di pagina."""
    visti = set()

    def da(contenitore):
        for p in contenitore.paragraphs:
            yield p
        for t in getattr(contenitore, "tables", []):
            for riga in t.rows:
                for cella in riga.cells:
                    if id(cella._tc) in visti:  # celle unite: compaiono piu' volte
                        continue
                    visti.add(id(cella._tc))
                    yield from da(cella)

    yield from da(doc)
    for sez in doc.sections:
        for parte in (sez.header, sez.footer, sez.first_page_header, sez.first_page_footer):
            try:
                if not parte.is_linked_to_previous:
                    yield from da(parte)
            except Exception:
                continue


def _grassetto_misto(p) -> bool:
    runs = [r for r in p.runs if r.text.strip()]
    return len({bool(r.bold) for r in runs}) > 1


def _testo_da_tradurre(p) -> str:
    """Testo del paragrafo; se solo una parte e' in grassetto la segno con ** per non perderla."""
    if not _grassetto_misto(p):
        return p.text
    return "".join(f"**{r.text}**" if r.bold and r.text.strip() else r.text for r in p.runs)


def _sostituisci_testo(p, nuovo):
    """Mette il testo tradotto nel paragrafo mantenendo lo stile (e il grassetto parziale, se c'era)."""
    runs = [r for r in p.runs if r.text]
    if not runs:
        return
    if _grassetto_misto(p) and "**" in nuovo:
        modello = next(r for r in runs if not r.bold)
        for r in runs:
            r.text = ""
        pezzi = re.split(r"\*\*", nuovo)
        ultimo = modello
        for i, testo in enumerate(pezzi):
            if not testo:
                continue
            nuovo_run = p.add_run(testo)
            nuovo_run._r.get_or_add_rPr()
            if modello._r.rPr is not None:  # copio carattere, dimensione e colore del testo normale
                nuovo_run._r.remove(nuovo_run._r.rPr)
                nuovo_run._r.insert(0, __import__("copy").deepcopy(modello._r.rPr))
            nuovo_run.bold = bool(i % 2)
            ultimo._r.addnext(nuovo_run._r)
            ultimo = nuovo_run
        return
    runs[0].text = nuovo.replace("**", "") if "**" not in p.text else nuovo
    for r in runs[1:]:
        r.text = ""


def traduci_docx(client, modello, path, lingua, cartella_uscita):
    from docx import Document
    lingua_modello, sigla = lingua_info(lingua)
    doc = Document(path)
    paragrafi = [p for p in _paragrafi_docx(doc) if p.text.strip() and re.search(r"[^\W\d_]", p.text)]
    yield f"📝 Documento Word: {len(paragrafi)} paragrafi da tradurre in {lingua}."
    gruppi, gruppo, car = [], [], 0
    for p in paragrafi:
        if gruppo and (len(gruppo) >= MAX_PARAGRAFI_GRUPPO or car + len(p.text) > MAX_CARATTERI_PEZZO):
            gruppi.append(gruppo)
            gruppo, car = [], 0
        gruppo.append(p)
        car += len(p.text)
    if gruppo:
        gruppi.append(gruppo)
    for i, g in enumerate(gruppi, 1):
        yield f"🌍 Parte {i}/{len(gruppi)}..."
        for p, t in zip(g, traduci_lista(client, modello, [_testo_da_tradurre(p) for p in g], lingua_modello)):
            _sostituisci_testo(p, t)
    base = os.path.splitext(os.path.basename(path))[0]
    uscita = _nome_uscita(cartella_uscita, base, sigla, ".docx")
    doc.core_properties.language = sigla.lower()
    doc.save(uscita)
    yield {"cartella": cartella_uscita, "file": [uscita]}


# ---------------------------------------------------------------- testo e PDF
def _salva_docx_da_testo(testo, path):
    from docx import Document
    doc = Document()
    for blocco in re.split(r"\n\s*\n", testo):
        m = re.match(r"^(#{1,3})\s+(.*)", blocco.strip())
        if m:
            doc.add_heading(m.group(2).strip(), level=len(m.group(1)))
        elif blocco.strip():
            doc.add_paragraph(blocco.strip())
    doc.save(path)


def traduci_file_testo(client, modello, path, lingua, cartella_uscita):
    lingua_modello, sigla = lingua_info(lingua)
    est = os.path.splitext(path)[1].lower()
    if est == ".pdf":
        testo, _ = A.testo_pdf(path)
        if len(testo.strip()) < 50:
            raise ValueError("Il PDF non contiene testo (e' una scansione): non posso tradurlo direttamente.")
    else:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            testo = f.read()
    pezzi = _pezzi(testo)
    yield f"📄 {len(testo):,} caratteri in {len(pezzi)} parti da tradurre in {lingua}.".replace(",", ".")
    tradotti = []
    for i, pezzo in enumerate(pezzi, 1):
        yield f"🌍 Parte {i}/{len(pezzi)}..."
        tradotti.append(traduci_testo(client, modello, pezzo, lingua_modello))
    risultato = "\n\n".join(tradotti)
    base = os.path.splitext(os.path.basename(path))[0]
    p_txt = _nome_uscita(cartella_uscita, base, sigla, ".md" if est == ".md" else ".txt")
    with open(p_txt, "w", encoding="utf-8") as f:
        f.write(risultato)
    p_docx = os.path.splitext(p_txt)[0] + ".docx"
    _salva_docx_da_testo(risultato, p_docx)
    yield {"cartella": cartella_uscita, "file": [p_txt, p_docx], "testo": risultato}


# ---------------------------------------------------------------- ingresso unico
def traduci(path, lingua, formati=("Word", "PDF")):
    """
    Generatore: messaggi di avanzamento (stringhe) e alla fine
    {"cartella":..., "file": [...], "secondi": n, "tipo": ...}.
    """
    inizio = time.time()
    path = A.percorso(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File non trovato: {path}")
    if not lingua or not lingua.strip():
        raise ValueError("Scegli la lingua di destinazione.")
    client, modello = M._client()
    est = os.path.splitext(path)[1].lower()
    md = path if est == ".md" and M.carica_md(path) else (_md_accanto(path) if est in (".docx", ".pdf") else None)
    os.makedirs(CARTELLA_TRADUZIONI, exist_ok=True)
    if md:
        if md != path:
            yield f"📘 {os.path.basename(path)} e' un manuale N43: traduco il suo .md e reimpagino."
        gen, tipo = traduci_manuale(client, modello, md, lingua, formati), "manuale"
    elif est == ".docx":
        gen, tipo = traduci_docx(client, modello, path, lingua, CARTELLA_TRADUZIONI), "word"
    elif est in (".txt", ".md", ".pdf", ".csv"):
        gen, tipo = traduci_file_testo(client, modello, path, lingua, CARTELLA_TRADUZIONI), "testo"
    else:
        raise ValueError(f"Formato non supportato: {est} (usa .txt, .md, .docx o .pdf)")
    for ev in gen:
        if isinstance(ev, dict):
            ev.update(secondi=int(time.time() - inizio), tipo=tipo)
        yield ev


def traduci_incollato(testo, lingua):
    """Traduce un testo incollato; restituisce (traduzione, file .docx salvato)."""
    lingua_modello, sigla = lingua_info(lingua)
    client, modello = M._client()
    risultato = traduci_testo(client, modello, testo, lingua_modello)
    os.makedirs(CARTELLA_TRADUZIONI, exist_ok=True)
    p = os.path.join(CARTELLA_TRADUZIONI, f"testo_{datetime.now():%Y%m%d_%H%M%S}_{sigla}.docx")
    _salva_docx_da_testo(risultato, p)
    return risultato, p


def traduci_strumento(path: str, lingua: str) -> str:
    """Versione per la chat."""
    risultato = None
    for ev in traduci(path, lingua):
        if isinstance(ev, dict):
            risultato = ev
        else:
            print(ev)
    righe = [f"OK tradotto in {lingua} in {risultato['secondi']} s. File creati:"]
    righe += [f"- {f}" for f in risultato["file"]]
    return "\n".join(righe)
