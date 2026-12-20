# -*- coding: utf-8 -*-
"""
N43 - strumenti a profilo ribassato in cima alla pagina: memoria delle schede video, carico CPU e RAM.

Stesso disegno del launcher, ma in SVG. La pagina chiede i valori a /strumenti ogni 2 secondi con un piccolo
script: non passa dalla coda di Gradio, quindi funziona anche mentre N43 sta rispondendo o generando.
"""

import html
import subprocess
import threading
import time

import psutil
from starlette.responses import JSONResponse
from starlette.routing import Route

W, H = 300, 68
X0, X1 = 36, W - 36                 # estremi della scala (0 e 100)
BANDA = ((0, 70, "#12a046"), (70, 85, "#f7dc1c"), (85, 100, "#e8391c"))
_blocco = threading.Lock()
_ultima = {"ora": 0.0, "dati": []}


# ---------------------------------------------------------------- misure
def _schede():
    """[(indice, nome, usata MB, totale MB)]; lista vuota se nvidia-smi non risponde."""
    try:
        testo = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        righe = [[c.strip() for c in r.split(",")] for r in testo.strip().splitlines()]
        return [(i, n.replace("NVIDIA GeForce ", ""), int(u), int(t)) for i, n, u, t in righe]
    except Exception:
        return []


def leggi() -> list:
    """[{nome, perc, testo}], una voce per strumento. Piu' schede del browser aperte usano la stessa lettura."""
    with _blocco:
        if time.time() - _ultima["ora"] > 1.5:
            dati = [{"nome": f"GPU {i} · {n}", "perc": 100 * u / t if t else 0,
                     "testo": f"{u / 1024:.1f} / {t / 1024:.0f} GB"} for i, n, u, t in _schede()]
            cpu, ram = psutil.cpu_percent(0.4), psutil.virtual_memory()
            usata = ram.total - ram.available
            dati += [{"nome": "CPU · Carico", "perc": cpu, "testo": f"{cpu:.0f} %"},
                     {"nome": "RAM · Memoria del PC", "perc": 100 * usata / ram.total,
                      "testo": f"{usata / 2**30:.1f} / {ram.total / 2**30:.0f} GB"}]
            _ultima.update(ora=time.time(), dati=dati)
        return _ultima["dati"]


def _rotta(_richiesta):              # funzione normale: Starlette la esegue in un thread a parte
    return JSONResponse(leggi(), headers={"Cache-Control": "no-store"})


ROTTE = [Route("/strumenti", _rotta)]


# ---------------------------------------------------------------- disegno
def _arco(x):
    """Curvatura del quadrante: al centro scende di 3 punti."""
    return 3 * (1 - (2 * x / W - 1) ** 2)


def _x(v):
    return X0 + (X1 - X0) * v / 100


def _linea(y, xa, xb):
    return [(xa + (xb - xa) * i / 24, y + _arco(xa + (xb - xa) * i / 24)) for i in range(25)]


def _punti(p):
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in p)


def _fascia(alto, basso, xa, xb, colore, extra=""):
    return f'<polygon points="{_punti(_linea(alto, xa, xb) + _linea(basso, xa, xb)[::-1])}" fill="{colore}" {extra}/>'


def _quadrante() -> str:
    s = [f'<rect width="{W}" height="{H}" rx="3" fill="#0b0b0d" stroke="#2e2e33"/>',
         _fascia(7, H - 9, 10, W - 10, "#1d1d20", 'stroke="#8b8b84" stroke-width=".8"'),
         '<path d="M18 9H74V20H18Z" fill="#2b3036"/><path d="M186 10H194V20H186Z" fill="#4a4a4c"/>',
         _fascia(17, H - 13, 16, W - 16, "#f6f6f4"), _fascia(17, 33, 22, W - 22, "#dfe3e4"),
         f'<polyline points="{_punti(_linea(33, 22, W - 22))}" fill="none" stroke="#8d9294"/>']
    s += [_fascia(H - 22, H - 15, _x(a), _x(b), c) for a, b, c in BANDA]
    for v in range(0, 101, 2):
        x, forte, media = _x(v), v % 20 == 0, v % 10 == 0
        s.append(f'<path d="M{x:.1f} {35 + _arco(x):.1f}V{(46 if media else 43) + _arco(x):.1f}" '
                 f'stroke="{"#1a1a1a" if media else "#8a8c8d"}" stroke-width="{1.4 if forte else .9 if media else .5}"/>')
    for v in range(0, 101, 20):
        s.append(f'<text x="{_x(v):.1f}" y="{29.5 + _arco(_x(v)):.1f}">{v}</text>')
    s.append(f'<text x="{_x(50):.1f}" y="{29.5 + _arco(_x(50)):.1f}" font-size="10">%</text>')
    return "".join(s)


def pannello() -> str:
    """HTML del pannello; gli strumenti dipendono dalle schede video trovate all'avvio."""
    fondo, pezzi = _quadrante(), []
    for d in leggi():
        nome = html.escape(d["nome"])
        pezzi.append(
            f'<div class="n43-str" role="meter" aria-label="{nome}" aria-valuemin="0" aria-valuemax="100">'
            f'<div class="n43-str-testi"><span>{nome}</span><b>{html.escape(d["testo"])}</b></div>'
            f'<svg viewBox="0 0 {W} {H}" aria-hidden="true">{fondo}'
            f'<g class="n43-lancetta" style="transform:translate({X0}px,0)">'
            '<path d="M2 18V40" stroke="#000" stroke-opacity=".3" stroke-width="2"/>'
            '<path d="M0 10V40" stroke="#d0182f" stroke-width="2.2"/></g>'
            '<path d="M10 8H186L150 22L10 30Z" fill="#fff" fill-opacity=".09"/></svg></div>')
    return f'<div class="n43-strumenti">{"".join(pezzi)}</div>'


CSS = """
.n43-strumenti { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 8px 16px;
                 padding: 8px 14px 12px; border-radius: 8px; border: 1px solid #c9a24d;
                 background: linear-gradient(#3a3940, #1f1e23); }
.n43-str-testi { display: flex; justify-content: space-between; gap: 8px; padding: 0 2px 3px; white-space: nowrap;
                 font: 13px Bahnschrift, 'Segoe UI', sans-serif; }
.n43-strumenti .n43-str-testi span { color: #f0eeea; overflow: hidden; text-overflow: ellipsis; }
.n43-strumenti .n43-str-testi b { color: #f2a93b; font-variant-numeric: tabular-nums; }
.n43-str svg { display: block; width: 100%; height: auto; }
.n43-str svg text { font: 600 12px Bahnschrift, 'Segoe UI', sans-serif; fill: #2a2c2d; text-anchor: middle; }
.n43-lancetta { transition: transform 1.1s cubic-bezier(.3, 1.25, .5, 1); }
@media (prefers-reduced-motion: reduce) { .n43-lancetta { transition: none; } }
"""

# la lancetta segue la curva del quadrante; con la pagina nascosta non si chiede nulla
HEAD = """<script>
(() => {
  const W = %d, X0 = %d, X1 = %d;
  async function aggiorna() {
    try {
      const str = document.querySelectorAll('.n43-str');
      if (!document.hidden && str.length) {
        const dati = await (await fetch('strumenti')).json();
        const perNome = Object.fromEntries(dati.map(d => [d.nome, d]));
        str.forEach(e => {
          const d = perNome[e.getAttribute('aria-label')];
          if (!d) { e.querySelector('b').textContent = '—'; return; }
          const p = Math.max(0, Math.min(100, d.perc)), x = X0 + (X1 - X0) * p / 100;
          const y = 3 * (1 - (2 * x / W - 1) ** 2);
          e.querySelector('.n43-lancetta').style.transform = `translate(${x}px, ${y}px)`;
          e.querySelector('b').textContent = d.testo;
          e.setAttribute('aria-valuenow', Math.round(p));
          e.setAttribute('aria-valuetext', d.testo);
        });
      }
    } catch (err) { /* N43 spento o occupato: si riprova */ }
    setTimeout(aggiorna, 2000);
  }
  aggiorna();
})();
</script>""" % (W, X0, X1)
