# N43 – dagli appunti al manuale, sul tuo PC

**Italiano** · [English](README.en.md)

N43 trasforma appunti disordinati in **manuali Word e PDF già impaginati**, e li traduce in
oltre 25 lingue. Usa un modello linguistico che gira sul tuo PC Windows con
[llama.cpp](https://github.com/ggml-org/llama.cpp): i documenti non vengono mandati a servizi online.

![A sinistra gli appunti di partenza, a destra il manuale creato da N43](immagini/prima_dopo.png)

Questo esempio è vero e non ritoccato: da un foglio di appunti a un manuale di 12 pagine in circa 35 secondi,
con Gemma 4 26B e due schede video (16 + 8 GB). Puoi confrontare i file:
[gli appunti](esempi/appunti_compressore.txt), [il PDF](esempi/manuale_compressore.pdf) e
[il Word](esempi/manuale_compressore.docx). L'azienda e il prodotto sono inventati.

## 📘 Manuali
![La scheda Crea manuale](immagini/crea_manuale.png)

1. Carica un file `.txt`, `.docx`, `.md` o `.pdf`.
2. Scrivi, se vuoi, titolo, azienda, autore e versione, e scegli il colore.
3. Premi **Crea il manuale**.

Ottieni copertina, registro delle revisioni, indice, legenda dei simboli, capitoli numerati con tabelle e
avvisi di sicurezza, e glossario. Il Word resta modificabile. N43 salva anche un file `.md`: lo correggi con
il Blocco note, lo ricarichi e rigenera Word e PDF senza riscrivere il testo.

**Rileggi sempre il risultato**, soprattutto dati tecnici e avvisi di sicurezza: un modello linguistico può
omettere o cambiare qualcosa.

## 🌍 Traduzioni
Traduce manuali, Word, PDF e testi. I manuali creati da N43 vengono tradotti per intero, compresi indice,
legenda e avvisi, e reimpaginati. I Word mantengono la formattazione.

## Cos'altro fa
- **💬 Chat con strumenti**: legge PDF (anche scansionati), Word, Excel, testi e foto, crea file, cerca sul
  web ed esegue codice Python dopo la tua conferma.
- **🎬 Studio creativo** (facoltativo, con ComfyUI): foto, modifica di foto, video anche parlati e musica.
- **🖐️ Modalità ibrida** (facoltativa): il modello locale ragiona e pianifica, Claude Code modifica i file ed
  esegue i comandi. In questo caso i dati usati passano da Anthropic.
- **🎛️ Strumenti analogici** in cima alla pagina: memoria di ogni scheda video NVIDIA, carico della CPU e RAM.
- **⏳ Barra di avanzamento** con il tempo rimanente per foto, video e musica. È una stima: migliora dopo le
  prime generazioni.
- **Stile delle risposte** regolabile, anche con la temperatura scelta a mano, e memoria delle conversazioni.

![N43 con gli strumenti in cima alla pagina](immagini/strumenti.png)

## ⚠️ Sicurezza: leggi prima di usarlo
N43 agisce sul tuo PC con i tuoi permessi.
- **Chiede conferma** per eseguire codice, sovrascrivere file, leggere o scrivere fuori dalla cartella
  `lavoro` (in lettura una volta per file in ogni conversazione), modificare il proprio codice e passare un incarico a Claude. Leggi sempre cosa stai approvando: il
  codice approvato non è isolato e può fare tutto quello che puoi fare tu.
- **Non chiede conferma** per leggere file dentro `lavoro` (allegati compresi) e creare lì file nuovi,
  cercare sul web e aprire pagine web. Nella modalità ibrida legge liberamente anche la cartella del
  progetto.
- Una pagina web o un documento possono contenere testo scritto per ingannare il modello. Non fargli
  leggere dati riservati nella stessa conversazione in cui apre pagine che non conosci.
- Nella modalità ibrida, dopo la tua conferma Claude Code può modificare file ed eseguire comandi nella
  cartella del progetto **senza altre conferme**. Istruzioni e file letti vengono inviati ad Anthropic.
- Conversazioni e memoria restano sul PC, in chiaro, nella cartella `memoria`.
- L'interfaccia è raggiungibile solo dal tuo PC.

## Cosa serve
- Windows 10 o 11.
- Python 3.10 o superiore (provato con 3.10).
- `llama-server` di llama.cpp con un modello che supporti le chiamate di strumenti (tool calling), per
  esempio Gemma 4 o Qwen3. Per leggere foto e scansioni serve anche il file `mmproj` del modello.
- Un contesto di 32768 token è consigliato.

## Installazione
1. Scarica il progetto (**Code → Download ZIP**) e decomprimilo.
2. Esegui `installa.bat`: crea la cartella `venv` e installa le dipendenze. Se hai più versioni di
   Python puoi indicarne una: `installa.bat "C:\Program Files\Python310\python.exe"`.

Se aggiorni una versione precedente, esegui di nuovo `installa.bat`: servono due librerie in più.

## Uso
1. Avvia `llama-server` sulla porta 8080. `avvia_llama.bat` è un esempio: aprilo con il Blocco note e
   scrivi i tuoi percorsi.
2. Avvia `avvia_N43.bat`: si apre http://127.0.0.1:7860.

`avvia_N43_console.bat` apre la versione a riga di comando. I file creati finiscono in `lavoro/`.

Puoi avviarlo anche da [Launcher AI locale](https://github.com/aczagagal-droid/launcher-ai-locale):
indica la cartella di N43 nelle impostazioni avanzate.

## Studio creativo con ComfyUI
ComfyUI deve essere acceso su http://127.0.0.1:8188. N43 cerca i modelli con **questi nomi esatti**; se
i tuoi sono diversi, cambiali all'inizio di `comfy.py`.

| Funzione | File |
|---|---|
| Foto (Z-Image Turbo) | `z_image_turbo_bf16`, `qwen_3_4b`, `ae` |
| Modifica foto (Qwen-Image-Edit 2511) | `qwen_image_edit_2511_int8_convrot`, `qwen_2.5_vl_7b_fp8_scaled`, `qwen_image_vae`, `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16` |
| Video (MiniMax H3) | `minimax_h3_fl2va_pruned_int8_convrot`, `qwen3vl_32b_minimax_h3_nvfp4_awq`, `minimax_h3_video_vae_fp16`, `minimax_h3_audio_vae_fp32`, `minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16` |
| Musica (MiniMax Music 3) | `minimax_music3_dit_fp16`, `minimax_music3_text_encoder_pruned_int8_convrot`, `minimax_music3_dav` |

Sono tutti file `.safetensors`. Servono molta memoria video e molto spazio su disco. Per mescolare i
suoni d'ambiente nei video parlati, e per i video più lunghi della battuta, serve anche `ffmpeg` nel PATH.

Non usare foto o voci di altre persone senza il loro consenso.

## Impostazioni (variabili d'ambiente)
| Variabile | A cosa serve | Predefinito |
|---|---|---|
| `N43_LLAMA_URL` | indirizzo di llama-server | `http://127.0.0.1:8080/v1` |
| `N43_PORTA` | porta dell'interfaccia | `7860` |
| `N43_LAVORO` | cartella di lavoro | `lavoro` |
| `N43_COMFY_URL` | indirizzo di ComfyUI | `http://127.0.0.1:8188` |
| `N43_COMFY_OUTPUT` | cartella output di ComfyUI: se indicata, N43 cancella da lì le copie dei file che ha già salvato | vuoto |
| `N43_MANI` | `claude` attiva la modalità ibrida (serve Claude Code installato) | vuoto |
| `N43_PROGETTO` | cartella in cui lavora Claude | cartella di lavoro |

## Licenza
Il codice di N43 è MIT, vedi [LICENSE](LICENSE). Le librerie e i modelli hanno le loro licenze: in
particolare PyMuPDF è AGPL (o commerciale), da tenere presente se vuoi ridistribuire N43 in un prodotto
chiuso.
