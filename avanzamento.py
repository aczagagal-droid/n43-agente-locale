# -*- coding: utf-8 -*-
"""
N43 - avanzamento e tempo rimanente delle generazioni ComfyUI.

ComfyUI manda in diretta (websocket) il passaggio a cui e' arrivato. Una generazione ha tre parti:
  prima  = caricamento dei modelli e lettura del prompt
  passi  = i passaggi del campionatore (es. 8): qui il tempo si misura davvero
  dopo   = decodifica e salvataggio
I tempi delle ultime generazioni si salvano in memoria/tempi_comfy.json: la stima migliora con l'uso.
"""

import html
import json
import os
import threading
import time

FILE_TEMPI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memoria", "tempi_comfy.json")
CAMPIONATORI = ("KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced")
QUANTI = 5   # generazioni ricordate per ogni tipo
# prima volta, senza tempi salvati: (prima, un passaggio, dopo) in secondi, per unita' di lavoro
INIZIALI = {"immagine": (12, 1.0, 1.0), "video": (30, 0.165, 0.55), "musica": (30, 0.02, 0.1), "modifica": (25, 2.5, 2.0)}
_blocco = threading.Lock()
_ultima = {"modello": None}   # se il modello e' lo stesso di prima, il caricamento e' gia' fatto


def _leggi():
    try:
        with open(FILE_TEMPI, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _misure(workflow):
    """(chiave dei tempi, passaggi, unita' di lavoro, id del campionatore) ricavati dal workflow."""
    modello, passi, unita, campionatore = "?", 1, 1.0, None
    for id_, nodo in workflow.items():
        tipo, dati = nodo["class_type"], nodo["inputs"]
        if tipo == "UNETLoader":
            modello = dati["unet_name"]
        if tipo in CAMPIONATORI:
            campionatore = id_
        if isinstance(dati.get("steps"), int):
            passi = dati["steps"]
        if "width" in dati and ("length" in dati or "batch_size" in dati):   # milioni di pixel in tutto
            unita = dati["width"] * dati["height"] * dati.get("length", dati.get("batch_size", 1)) / 1e6
        elif isinstance(dati.get("seconds"), (int, float)):
            unita = float(dati["seconds"])
    return f"{modello}|{passi}", passi, max(unita, 0.01), campionatore


def _tempi(chiave, tipo, unita):
    """Secondi previsti (prima, un passaggio, dopo)."""
    voci = _leggi().get(chiave) or []
    if not voci:
        p, s, d = INIZIALI.get(tipo, INIZIALI["immagine"])
        return p, s * unita, d * unita
    # col modello gia' in memoria il caricamento quasi sparisce: i due casi si ricordano separati
    caldo = _ultima["modello"] == chiave
    simili = [v["prima"] for v in voci if v.get("caldo", False) == caldo]
    tutti = [v["prima"] for v in voci]
    p = sum(simili) / len(simili) if simili else (max(tutti) * 0.15 if caldo else max(tutti))
    vicina = sorted(voci, key=lambda v: abs(v["unita"] - unita))[:3]   # quelle di misura piu' simile
    r = [unita / v["unita"] for v in vicina]
    return (p, sum(v["passo"] * k for v, k in zip(vicina, r)) / len(r),
            sum(v["dopo"] * k for v, k in zip(vicina, r)) / len(r))


def stima(workflow, tipo) -> float:
    """Durata prevista di una generazione, in secondi."""
    chiave, passi, unita, _ = _misure(workflow)
    p, s, d = _tempi(chiave, tipo, unita)
    return p + s * passi + d


class Cronometro:
    """Segue una generazione: riceve i messaggi di ComfyUI e dice quanto manca."""

    def __init__(self, workflow, tipo):
        self.chiave, self.passi, self.unita, self.campionatore = _misure(workflow)
        self.prev = _tempi(self.chiave, tipo, self.unita)
        self.inizio = None            # quando ComfyUI comincia davvero (prima puo' essere in coda)
        self.fatti, self.t_primo, self.t_ultimo, self.n_primo = 0, None, None, 0
        self.id_lavoro = None
        self._ws = None

    # ---- messaggi di ComfyUI
    def collega(self, url, client_id):
        """Apre il canale dei messaggi. Se non riesce si va avanti con la sola stima a tempo."""
        try:
            import websocket
            self._ws = websocket.create_connection(
                url.replace("http", "ws", 1) + f"/ws?clientId={client_id}", timeout=5)
            self._ws.settimeout(None)
            threading.Thread(target=self._ascolta, args=(self._ws,), daemon=True).start()
        except Exception:
            self._ws = None
        return self._ws is not None

    def _ascolta(self, ws):
        while True:
            try:
                m = ws.recv()
            except Exception:
                return
            if not m:
                return
            if isinstance(m, str):   # i messaggi binari sono le anteprime
                try:
                    d = json.loads(m)
                    self.messaggio(d.get("type"), d.get("data") or {})
                except (ValueError, TypeError, AttributeError):
                    pass

    def messaggio(self, tipo, d, ora=None):
        ora = ora or time.time()
        if self.id_lavoro and d.get("prompt_id") not in (None, self.id_lavoro):
            return   # generazioni lanciate da altri (es. dalla pagina di ComfyUI)
        if tipo == "execution_start":
            self.inizio = self.inizio or ora
        elif tipo == "progress" and str(d.get("node")) == self.campionatore:
            self.inizio = self.inizio or ora
            n, tot = int(d.get("value") or 0), int(d.get("max") or 0)
            if tot > 0:
                self.passi = tot
            if n > self.fatti:
                if self.t_primo is None:
                    self.t_primo, self.n_primo = ora, n
                self.fatti, self.t_ultimo = n, ora

    def chiudi(self):
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass

    # ---- calcolo
    def _passo(self):
        """Secondi per passaggio misurati finora; la previsione pesa come una misura, cosi' non ci sono salti."""
        n = self.fatti - self.n_primo
        return (self.t_ultimo - self.t_primo + self.prev[1]) / (n + 1) if n > 0 else self.prev[1]

    def stato(self, ora=None) -> dict:
        ora = ora or time.time()
        prima, _, dopo = self.prev
        passo = self._passo()
        if self.inizio is None:
            return {"fase": "In attesa di ComfyUI", "trascorsi": 0.0, "restano": prima + passo * self.passi + dopo}
        trascorsi = ora - self.inizio
        if not self.fatti:
            fase, restano = "Preparo il modello", max(prima + passo - trascorsi, passo) + passo * (self.passi - 1) + dopo
        elif self.fatti < self.passi:
            mancano = self.passi - self.fatti
            restano = max(mancano * passo - (ora - self.t_ultimo), (mancano - 1) * passo) + dopo
            fase = f"Passaggio {self.fatti + 1} di {self.passi}"
        else:
            fase, restano = "Rifinisco e salvo", max(dopo - (ora - self.t_ultimo), 1.0)
        return {"fase": fase, "trascorsi": trascorsi, "restano": restano}

    def salva(self, ora=None):
        """A generazione riuscita ricorda i tempi veri."""
        ora = ora or time.time()
        caldo, _ultima["modello"] = _ultima["modello"] == self.chiave, self.chiave
        if self.inizio is None or self.fatti <= self.n_primo:   # risultato gia' pronto o messaggi persi
            return
        passo = (self.t_ultimo - self.t_primo) / (self.fatti - self.n_primo)
        voce = {"unita": round(self.unita, 3), "passo": round(passo, 3),
                "prima": round(max(0.0, self.t_primo - self.inizio - passo * self.n_primo), 1),
                "dopo": round(max(0.0, ora - self.t_ultimo), 1), "caldo": caldo}
        with _blocco:
            tutti = _leggi()
            tutti[self.chiave] = (tutti.get(self.chiave) or [])[-(QUANTI - 1):] + [voce]
            try:
                os.makedirs(os.path.dirname(FILE_TEMPI), exist_ok=True)
                with open(FILE_TEMPI + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(tutti, f, ensure_ascii=False, indent=1)
                os.replace(FILE_TEMPI + ".tmp", FILE_TEMPI)
            except OSError:
                pass


class Percorso:
    """Unisce una o piu' generazioni in una sola barra che non torna mai indietro."""

    def __init__(self):
        self.inizio = time.time()
        self.future = []        # durate previste delle generazioni che mancano, compresa la prossima
        self.totale, self.corrente = 0, 0
        self.ultimo = None      # (ora, stato della generazione in corso)
        self.massimo = 0.0

    def pianifica(self, durate):
        self.future = list(durate)
        self.totale = self.corrente + len(self.future)

    def progresso(self, stato):
        """Chiamata da comfy.py: None quando comincia una generazione, {} quando finisce, altrimenti lo stato."""
        if stato is None:
            if self.future:
                self.future.pop(0)
            self.corrente += 1
            self.totale = max(self.totale, self.corrente)
        self.ultimo = (time.time(), stato) if stato else None

    def vista(self, fase="") -> dict:
        """Dati per la barra: percentuale, secondi rimasti (None = non ancora noti), fase."""
        ora = time.time()
        restano = sum(self.future) if self.future else None
        if self.ultimo:
            t, s = self.ultimo
            restano = max(1.0, s["restano"] - (ora - t)) + sum(self.future)
            fase = s["fase"]
        trascorsi = ora - self.inizio
        if restano is not None:
            self.massimo = max(self.massimo, min(0.99, trascorsi / (trascorsi + restano)))
        return {"perc": self.massimo, "restano": restano, "trascorsi": trascorsi, "fase": fase,
                "parte": (self.corrente, self.totale) if self.totale > 1 and self.corrente else None}


# ---------------------------------------------------------------- barra per la pagina
def tempo(s) -> str:
    s = max(0, int(round(s)))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def barra(v: dict, finita: str = "") -> str:
    """HTML della barra. finita = testo finale (es. «Fatto in 40 s»)."""
    perc = 100 if finita else int(v["perc"] * 100)
    if finita:
        sinistra, destra = finita, ""
    else:
        parte = f"Parte {v['parte'][0]} di {v['parte'][1]} · " if v.get("parte") else ""
        sinistra = parte + (v["fase"] or "Al lavoro")
        destra = f"mancano circa {tempo(v['restano'])}" if v["restano"] is not None else "calcolo il tempo…"
    sotto = "" if finita else f'<div class="n43-sotto">trascorsi {tempo(v["trascorsi"])}</div>'
    return (f'<div class="n43-barra" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{perc}">'
            f'<div class="n43-testi"><span>{html.escape(sinistra)}</span><b>{html.escape(destra)}</b></div>'
            f'<div class="n43-pista"><div class="n43-pieno" style="width:{perc}%"></div>'
            f'<span class="n43-perc">{perc}%</span></div>{sotto}</div>')


CSS = """
.n43-barra { padding: 10px 14px; border-radius: 10px; background: #1d1c20; color: #f0eeea; }
.n43-testi { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; font-size: 14px; }
.n43-testi span { color: #f0eeea; } .n43-testi b { color: #f2a93b; font-variant-numeric: tabular-nums; }
.n43-pista { position: relative; height: 22px; margin-top: 8px; border-radius: 4px; background: #0c0b0e; overflow: hidden; }
.n43-pieno { height: 100%; background: repeating-linear-gradient(90deg, #f2a93b 0 8px, #0c0b0e 8px 10px); }
.n43-perc { position: absolute; inset: 0; display: grid; place-items: center; font-size: 13px; font-weight: 700;
            color: #fff; text-shadow: 0 0 4px #000, 0 0 4px #000, 0 0 2px #000; }
.n43-sotto { margin-top: 6px; font-size: 12px; color: #b3b0b5; font-variant-numeric: tabular-nums; }
"""
