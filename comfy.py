# -*- coding: utf-8 -*-
"""
N43 - generazione con ComfyUI (API su http://127.0.0.1:8188): immagini, video e musica.

- Immagini: Z-Image Turbo (foto realistiche, 8 passaggi, sa scrivere testi nelle immagini).
- Video:    MiniMax H3 int8 + VAE fp16 + LoRA turbo 8 passaggi (video con audio), anche da una foto di partenza.
- Musica:   MiniMax Music 3 (stile + testo cantato oppure strumentale).
ComfyUI deve essere acceso e avere i modelli elencati qui sotto.
"""

import os
import re
import time
import uuid
import random
from datetime import datetime

import requests

import avanzamento

COMFY_URL = os.environ.get("N43_COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
# cartella output di ComfyUI (facoltativa): se indicata, le copie di N43 vengono cancellate dopo il salvataggio in lavoro\
CARTELLA_OUTPUT_COMFY = os.environ.get("N43_COMFY_OUTPUT", "")

# ---------------------------------------------------------------- impostazioni dei modelli
FORMATI_IMMAGINE = {"quadrato": (1024, 1024), "orizzontale": (1344, 768), "verticale": (768, 1344)}
FORMATI = FORMATI_IMMAGINE   # nome usato dalle versioni precedenti
FORMATI_VIDEO = {"orizzontale": (832, 480), "verticale": (480, 832), "quadrato": (640, 640)}  # ~0.4 MP

IMMAGINE = {"unet": "z_image_turbo_bf16.safetensors", "clip": "qwen_3_4b.safetensors",
            "vae": "ae.safetensors", "passi": 8}
VIDEO = {"unet": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",   # la versione nvfp4 dava video pessimi
         "clip": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
         "vae": "minimax_h3_video_vae_fp16.safetensors",
         "vae_audio": "minimax_h3_audio_vae_fp32.safetensors",
         "lora": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "passi": 8, "passi_alta": 20, "fps": 24}
MUSICA = {"unet": "minimax_music3_dit_fp16.safetensors",
          "clip": "minimax_music3_text_encoder_pruned_int8_convrot.safetensors",
          "vae": "minimax_music3_dav.safetensors", "passi": 30, "cfg": 1.7}
# Voce dell'utente (RVC), facoltativa: serve un modello RVC addestrato sulla PROPRIA voce e adatto al canto.
# Per usarla metti "attiva": True e scrivi i nomi dei tuoi file. Usa solo la tua voce o quella di chi ha dato il consenso.
MIA_VOCE = {"attiva": False,
            "modello": "local:mia_voce.pth", "indice": "local:mia_voce.index",
            "separatore": "MELBAND/MelBandRoformer_fp16.safetensors",
            "index_ratio": 0.72, "consonanti": 0.41, "inviluppo": 0.49}

MODIFICA = {"unet": "qwen_image_edit_2511_int8_convrot.safetensors",
            "clip": ["qwen_2.5_vl_7b_fp8_scaled.safetensors", "qwen_2.5_vl_7b.safetensors"],  # il primo presente
            "vae": "qwen_image_vae.safetensors",
            "lora": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
            "passi": 4, "cfg": 1.0, "passi_alta": 40, "cfg_alta": 4.0}

TIMEOUT = {"immagine": 10 * 60, "video": 40 * 60, "musica": 30 * 60, "modifica": 20 * 60}   # secondi massimi


def _seme(seme):
    return int(seme) if seme not in (None, "") else random.randint(0, 2**31 - 1)


def _fotogrammi(secondi: float) -> int:
    """Numero di fotogrammi a 24 fps sulla griglia del modello (17k+5), come nel workflow originale."""
    n = max(5, round(secondi * 24))
    return n + (5 - n % 17) % 17


# ---------------------------------------------------------------- workflow (formato API)
def _wf_immagine(prompt, larghezza, altezza, seme, quante):
    m = IMMAGINE
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": "lumina2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": larghezza, "height": altezza, "batch_size": quante}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                         "seed": seme, "steps": m["passi"], "cfg": 1.0,
                         "sampler_name": "res_multistep", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "N43/immagine"}},
    }


def _wf_video(prompt, larghezza, altezza, fotogrammi, seme, immagine_comfy=None, alta=False):
    m = VIDEO
    modello = ["3", 0] if alta else ["5", 0]          # qualita' alta: senza LoRA turbo, 20 passaggi
    passi = m["passi_alta"] if alta else m["passi"]
    condiz = {"prompt": prompt, "width": larghezza, "height": altezza, "length": fotogrammi,
              "clip": ["4", 0], "vae": ["1", 0]}
    wf = {
        "1": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "2": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae_audio"]}},
        "3": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "4": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": "minimax", "device": "default"}},
        "5": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"lora_name": m["lora"], "strength_model": 1.0, "model": ["3", 0]}},
        "6": {"class_type": "MiniMaxH3ImageToVideo", "inputs": condiz},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "8": {"class_type": "BasicScheduler",
              "inputs": {"scheduler": "simple", "steps": passi, "denoise": 1.0, "model": modello}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seme}},
        "10": {"class_type": "BasicGuider", "inputs": {"model": modello, "conditioning": ["6", 0]}},
        "11": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["9", 0], "guider": ["10", 0], "sampler": ["7", 0], "sigmas": ["8", 0],
                          "latent_image": ["6", 1]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["1", 0]}},
        "13": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["11", 0], "vae": ["2", 0]}},
        "14": {"class_type": "CreateVideo",
               "inputs": {"fps": m["fps"], "bit_depth": 8, "color_space": "sRGB", "codec": "none",
                          "images": ["12", 0], "audio": ["13", 0]}},
        "15": {"class_type": "SaveVideo",
               "inputs": {"filename_prefix": "N43/video", "format": "auto", "format.codec": "auto",
                          "codec": "auto", "video": ["14", 0]}},
    }
    if immagine_comfy:   # foto di partenza: la porto alla misura esatta del video
        wf["20"] = {"class_type": "LoadImage", "inputs": {"image": immagine_comfy}}
        wf["21"] = {"class_type": "ImageScale",
                    "inputs": {"image": ["20", 0], "upscale_method": "lanczos", "width": larghezza,
                               "height": altezza, "crop": "center"}}
        condiz["first_frame"] = ["21", 0]
    return wf


def _wf_musica(stile, testo, secondi, seme, mia_voce=False, tono=0):
    m = MUSICA
    wf = {
        "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": "minimax", "device": "default"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "4": {"class_type": "MiniMaxMusic3TextEncode",
              "inputs": {"clip": ["1", 0], "caption": stile, "lyrics": testo, "seed": seme,
                         "max_duration": float(secondi), "cfg_scale": m["cfg"], "top_k": 50}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "EmptyMiniMaxMusic3LatentAudio", "inputs": {"seconds": float(secondi), "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
                         "seed": seme, "steps": m["passi"], "cfg": m["cfg"],
                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "8": {"class_type": "VAEDecodeAudioTiled",
              "inputs": {"samples": ["7", 0], "vae": ["3", 0], "tile_size": 1536, "overlap": 64}},
        "9": {"class_type": "SaveAudioMP3",
              "inputs": {"audio": ["8", 0], "filename_prefix": "N43/musica_voce_ai" if mia_voce else "N43/musica",
                         "quality": "V0"}},
    }
    if mia_voce:   # separo la voce, la converto nella voce dell'utente (RVC) e la rimetto sulla base
        v = MIA_VOCE
        wf.update({
            "20": {"class_type": "VocalRemovalNode",
                   "inputs": {"audio": ["8", 0], "model": v["separatore"], "use_cache": True,
                              "aggressiveness": 10, "format": "flac"}},
            "21": {"class_type": "RVCEngineNode",
                   "inputs": {"pitch": int(tono), "index_ratio": v["index_ratio"],
                              "consonant_protection": v["consonanti"], "volume_envelope": v["inviluppo"],
                              "hubert_model": "auto: Automatically select best available model",
                              "output_sample_rate": 0, "enable_custom_chunking": False, "device": "auto"}},
            "22": {"class_type": "LoadRVCModelNode",
                   "inputs": {"model": v["modello"], "index_mode": "custom", "index_file": v["indice"],
                              "auto_download": False}},
            "23": {"class_type": "UnifiedVoiceChangerNode",
                   "inputs": {"TTS_engine": ["21", 0], "source_audio": ["20", 0], "narrator_target": ["22", 0],
                              "refinement_passes": 1, "max_chunk_duration": 30, "chunk_method": "smart"}},
            "26": {"class_type": "JoinAudioChannels",   # la voce RVC e' mono: la rendo stereo
                   "inputs": {"audio_left": ["23", 0], "audio_right": ["23", 0]}},
            "24": {"class_type": "AudioMerge",   # base stereo + voce: somma, come nella canzone originale
                   "inputs": {"audio1": ["27", 0], "audio2": ["28", 0], "merge_method": "add"}},
            "27": {"class_type": "AudioAdjustVolume",   # margine prima della somma: niente picchi tagliati
                   "inputs": {"audio": ["20", 1], "volume": -3}},
            "28": {"class_type": "AudioAdjustVolume",
                   "inputs": {"audio": ["26", 0], "volume": -3}},
            "25": {"class_type": "SaveAudioMP3",
                   "inputs": {"audio": ["24", 0], "filename_prefix": "N43/musica_mia_voce", "quality": "V0"}},
        })
    return wf


def _wf_modifica(istruzione, immagini_comfy, clip, seme, alta=False):
    """Qwen-Image-Edit 2511 come il template ufficiale ComfyUI. immagini_comfy[0] = foto da modificare."""
    m = MODIFICA
    modello = ["4", 0] if alta else ["5", 0]   # qualita' alta: senza LoRA Lightning
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip, "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "33": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.1}},
        "4": {"class_type": "CFGNorm", "inputs": {"model": ["33", 0], "strength": 1.0}},
        "5": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"lora_name": m["lora"], "strength_model": 1.0, "model": ["4", 0]}},
        "10": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["20", 0]}},
        "11": {"class_type": "VAEEncode", "inputs": {"pixels": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "TextEncodeQwenImageEditPlus",
               "inputs": {"clip": ["2", 0], "vae": ["3", 0], "prompt": istruzione, "image1": ["10", 0]}},
        "13": {"class_type": "TextEncodeQwenImageEditPlus",
               "inputs": {"clip": ["2", 0], "vae": ["3", 0], "prompt": "", "image1": ["10", 0]}},
        "14": {"class_type": "FluxKontextMultiReferenceLatentMethod",
               "inputs": {"conditioning": ["12", 0], "reference_latents_method": "index_timestep_zero"}},
        "15": {"class_type": "FluxKontextMultiReferenceLatentMethod",
               "inputs": {"conditioning": ["13", 0], "reference_latents_method": "index_timestep_zero"}},
        "16": {"class_type": "KSampler",
               "inputs": {"model": modello, "positive": ["14", 0], "negative": ["15", 0], "latent_image": ["11", 0],
                          "seed": seme, "steps": m["passi_alta"] if alta else m["passi"],
                          "cfg": m["cfg_alta"] if alta else m["cfg"],
                          "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "17": {"class_type": "VAEDecode", "inputs": {"samples": ["16", 0], "vae": ["3", 0]}},
        "18": {"class_type": "SaveImage", "inputs": {"images": ["17", 0], "filename_prefix": "N43/modifica"}},
    }
    for i, nome in enumerate(immagini_comfy[:3]):
        wf[str(20 + i)] = {"class_type": "LoadImage", "inputs": {"image": nome}}
        if i > 0:   # foto di riferimento: image2, image3
            for nodo in ("12", "13"):
                wf[nodo]["inputs"][f"image{i + 1}"] = [str(20 + i), 0]
    return wf


# ---------------------------------------------------------------- esecuzione
def comfy_acceso() -> bool:
    try:
        return requests.get(COMFY_URL + "/system_stats", timeout=3).ok
    except requests.RequestException:
        return False


def _errore_dalla_storia(voce: dict) -> str:
    for nome, dati in (voce.get("status") or {}).get("messages") or []:
        if nome == "execution_error":
            msg = str(dati.get("exception_message", "")).strip()
            if "out of memory" in msg.lower() or "allocation" in msg.lower():
                return ("memoria video insufficiente. Il modello linguistico e ComfyUI usano la stessa scheda: "
                        "sposta il modello su un'altra scheda, usane uno piu' piccolo o chiudilo.")
            return f"{dati.get('node_type', '')}: {msg}"
    return "generazione non riuscita (nessun dettaglio da ComfyUI)"


def _carica_immagine(percorso: str) -> str:
    """Manda una foto a ComfyUI (cartella input) e restituisce il nome da usare in LoadImage."""
    if not os.path.isfile(percorso):
        raise RuntimeError(f"la foto di partenza non esiste: {percorso}")
    with open(percorso, "rb") as f:
        r = requests.post(COMFY_URL + "/upload/image", timeout=60,
                          files={"image": (os.path.basename(percorso), f)},
                          data={"type": "input", "subfolder": "N43", "overwrite": "true"})
    if not r.ok:
        raise RuntimeError(f"ComfyUI non ha accettato la foto: {r.text[:300]}")
    d = r.json()
    return f"{d['subfolder']}/{d['name']}" if d.get("subfolder") else d["name"]


def _esegui(workflow, tipo, cartella, prefisso, fermato, avanza, progresso=lambda stato: None) -> list:
    """Manda il workflow, aspetta la fine e scarica i file prodotti. Restituisce i percorsi salvati."""
    cliente, cronometro = uuid.uuid4().hex, avanzamento.Cronometro(workflow, tipo)
    progresso(None)                      # comincia una generazione
    in_diretta = cronometro.collega(COMFY_URL, cliente)
    try:
        salvati = _esegui_seguendo(workflow, tipo, cartella, prefisso, fermato, avanza, progresso, cliente,
                                   cronometro, in_diretta)
    finally:
        cronometro.chiudi()
        progresso({})
    return salvati


def _esegui_seguendo(workflow, tipo, cartella, prefisso, fermato, avanza, progresso, cliente, cronometro,
                     in_diretta) -> list:
    r = requests.post(COMFY_URL + "/prompt", timeout=30, json={"prompt": workflow, "client_id": cliente})
    if not r.ok:
        try:
            err = r.json()
            dettaglio = err.get("error", {}).get("message", "") + " " + str(err.get("node_errors", ""))[:400]
        except ValueError:
            dettaglio = r.text
        raise RuntimeError(f"ComfyUI ha rifiutato la richiesta: {dettaglio[:600]}")
    id_lavoro = cronometro.id_lavoro = r.json()["prompt_id"]

    inizio, limite = time.time(), TIMEOUT[tipo]
    if not in_diretta:                   # senza messaggi da ComfyUI resta la stima a tempo
        cronometro.inizio = inizio
    while True:
        if fermato():
            requests.post(COMFY_URL + "/interrupt", timeout=5)
            raise RuntimeError("generazione interrotta dall'utente")
        if time.time() - inizio > limite:
            requests.post(COMFY_URL + "/interrupt", timeout=5)
            raise RuntimeError(f"tempo scaduto ({limite // 60} minuti)")
        voce = requests.get(f"{COMFY_URL}/history/{id_lavoro}", timeout=10).json().get(id_lavoro)
        stato = (voce or {}).get("status") or {}
        if stato.get("status_str") == "error":
            raise RuntimeError(_errore_dalla_storia(voce))
        if stato.get("completed"):
            break
        progresso(cronometro.stato())
        time.sleep(1)

    cronometro.salva()
    file_comfy = []
    for uscita in (voce.get("outputs") or {}).values():
        for elenco in uscita.values():
            if isinstance(elenco, list):
                file_comfy += [f for f in elenco if isinstance(f, dict) and f.get("filename")
                               and f.get("type", "output") == "output"]
    if not file_comfy:
        raise RuntimeError("ComfyUI ha finito ma non ha restituito file.")

    os.makedirs(cartella, exist_ok=True)
    marca = datetime.now().strftime("%Y%m%d_%H%M%S")
    salvati = []
    for i, f in enumerate(file_comfy):
        dati = requests.get(COMFY_URL + "/view", timeout=300,
                            params={"filename": f["filename"], "subfolder": f.get("subfolder", ""),
                                    "type": f.get("type", "output")}).content
        estensione = os.path.splitext(f["filename"])[1] or ".bin"
        # nome dal prefisso dato in ComfyUI (es. musica_miavoce_00001_.mp3 -> musica_miavoce)
        base = re.sub(r"_\d+_?$", "", os.path.splitext(f["filename"])[0]) or prefisso
        stessa_base = sum(1 for g in file_comfy if g["filename"].startswith(base + "_")) > 1
        nome = f"{base}_{marca}" + (f"_{i + 1}" if stessa_base else "") + estensione
        percorso = os.path.join(cartella, nome)
        with open(percorso, "wb") as out:
            out.write(dati)
        salvati.append(percorso)
        _togli_copia_comfy(f, len(dati))
    durata = int(time.time() - inizio)
    avanza(f"✅ pronto in {durata // 60} min {durata % 60} s" if durata >= 60 else f"✅ pronto in {durata} s")
    return salvati


def _togli_copia_comfy(f, dimensione):
    """Dopo averlo salvato in N43, cancella il file dalla cartella output di ComfyUI (solo quelli di N43)."""
    if not CARTELLA_OUTPUT_COMFY or f.get("type", "output") != "output" or not (f.get("subfolder") or "").startswith("N43"):
        return
    originale = os.path.join(CARTELLA_OUTPUT_COMFY, f["subfolder"], f["filename"])
    try:
        if os.path.getsize(originale) == dimensione:     # cancella solo se la copia in N43 e' completa
            os.remove(originale)
    except OSError:
        pass


def _controlla():
    if not comfy_acceso():
        raise RuntimeError(f"ComfyUI non risponde su {COMFY_URL}: avvialo e riprova.")


def stima(tipo, formato="", secondi=5.0, qualita="veloce", misura=None) -> float:
    """Secondi previsti per una foto, una modifica o un video (per la barra dei lavori in piu' parti)."""
    alta = (qualita or "").strip().lower().startswith("alt")
    if tipo == "immagine":
        wf = _wf_immagine("", *FORMATI_IMMAGINE.get(formato, FORMATI_IMMAGINE["quadrato"]), 0, 1)
    elif tipo == "modifica":
        wf = _wf_modifica("", [""], "", 0, alta)
    else:
        l, a = misura or FORMATI_VIDEO.get(formato, FORMATI_VIDEO["orizzontale"])
        wf = _wf_video("", l, a, _fotogrammi(secondi), 0, None, alta)
    return avanzamento.stima(wf, tipo)


# ---------------------------------------------------------------- funzioni usate da N43
def genera(prompt: str, formato: str = "quadrato", cartella: str = ".", quante: int = 1, seme=None,
           fermato=lambda: False, avanza=lambda testo: None,
           progresso=lambda stato: None) -> list:
    """Immagini (Z-Image Turbo). Restituisce i percorsi dei PNG salvati."""
    _controlla()
    larghezza, altezza = FORMATI_IMMAGINE.get((formato or "").strip().lower(), FORMATI_IMMAGINE["quadrato"])
    quante, seme = max(1, min(4, int(quante or 1))), _seme(seme)
    avanza(f"🎨 immagine {larghezza}x{altezza}, {quante} variante/i, seme {seme}"
           " (al primo uso ComfyUI carica il modello: circa 1 minuto)")
    return _esegui(_wf_immagine(prompt, larghezza, altezza, seme, quante), "immagine", cartella, "immagine",
                   fermato, avanza, progresso)


def genera_video(prompt: str, secondi: float = 5, formato: str = "orizzontale", foto_partenza: str = "",
                 qualita: str = "veloce", cartella: str = ".", seme=None, fermato=lambda: False, avanza=lambda testo: None,
           progresso=lambda stato: None) -> list:
    """Video con audio (MiniMax H3 turbo). Con foto_partenza il video parte da quella foto."""
    _controlla()
    larghezza, altezza = FORMATI_VIDEO.get((formato or "").strip().lower(), FORMATI_VIDEO["orizzontale"])
    secondi = max(2.0, min(30.0, float(secondi or 5)))
    fotogrammi, seme = _fotogrammi(secondi), _seme(seme)
    if not re.search(r"\bno (added )?text\b", prompt.lower()):   # riga finale: evita scritte e aspetto finto
        prompt = (prompt.rstrip() + "\n\nNo text, subtitles, logos or watermarks of any kind, no overly-CG look, "
                  "keep the live-action texture.")
    immagine_comfy = _carica_immagine(foto_partenza) if foto_partenza else None
    alta = (qualita or "").strip().lower().startswith("alt")
    avanza(f"🎬 video {larghezza}x{altezza}, {secondi:g} s ({fotogrammi} fotogrammi), seme {seme}"
           + (f", parte dalla foto {os.path.basename(foto_partenza)}" if foto_partenza else "")
           + (" · qualita' alta (20 passaggi): diversi minuti" if alta else " · veloce: circa 1-2 minuti"))
    return _esegui(_wf_video(prompt, larghezza, altezza, fotogrammi, seme, immagine_comfy, alta), "video", cartella,
                   "video", fermato, avanza, progresso)


def continua_video(prompt: str, coda: str, fotogrammi: int, formato: str = "orizzontale", qualita: str = "veloce",
                   cartella: str = ".", fermato=lambda: False, avanza=lambda testo: None,
           progresso=lambda stato: None) -> str:
    """Prosegue un video: coda = clip con i suoi ultimi 22 fotogrammi, che il nuovo video ripete all'inizio
    (poi si tolgono). Cosi' il movimento continua senza stacchi, meglio che ripartire da un fotogramma solo."""
    _controlla()
    larghezza, altezza = FORMATI_VIDEO.get((formato or "").strip().lower(), FORMATI_VIDEO["orizzontale"])
    alta = (qualita or "").strip().lower().startswith("alt")
    wf = _wf_video(prompt, larghezza, altezza, fotogrammi, _seme(None), None, alta)
    wf["30"] = {"class_type": "LoadVideo", "inputs": {"file": _carica_immagine(coda)}}
    wf["31"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["30", 0]}}
    wf["32"] = {"class_type": "MiniMaxH3AddGuide",
                "inputs": {"positive": ["6", 0], "latent": ["6", 1], "vae": ["1", 0], "image": ["31", 0],
                           "frame_idx": 0}}
    wf["10"]["inputs"]["conditioning"] = ["32", 0]
    return _esegui(wf, "video", cartella, "continuazione", fermato, avanza, progresso)[0]


def genera_musica(stile: str, testo: str = "", secondi: float = 60, cartella: str = ".", seme=None,
                  mia_voce: bool = False, tono: int = 0,
                  fermato=lambda: False, avanza=lambda testo: None,
           progresso=lambda stato: None) -> list:
    """Brano MP3 (MiniMax Music 3). testo vuoto = strumentale.
    mia_voce=True: salva anche una versione cantata con la voce dell'utente (RVC); tono = semitoni."""
    _controlla()
    secondi = max(10.0, min(240.0, float(secondi or 60)))
    seme = _seme(seme)
    if mia_voce and not MIA_VOCE["attiva"]:
        raise RuntimeError("la voce dell'utente non e' configurata (MIA_VOCE in comfy.py). "
                           "Rifai la canzone con la voce AI (mia_voce = no) e diglielo.")
    mia_voce = bool(mia_voce) and bool(testo.strip())   # senza testo non c'e' voce da convertire
    tono = max(-14, min(14, int(tono or 0)))
    if mia_voce and not re.search(r"\b(fe)?male\b", stile.lower()):
        stile = stile.rstrip(". ") + ", male lead vocal, baritone range"   # adattala alla tua voce
    avanza(f"🎵 brano fino a {secondi:g} s, " + ("con testo cantato" if testo.strip() else "strumentale")
           + (f", poi con la TUA voce (tono {tono:+d})" if mia_voce else "")
           + f", seme {seme} · richiede qualche minuto")
    return _esegui(_wf_musica(stile, testo.strip() or "[Instrumental]", secondi, seme, mia_voce, tono), "musica",
                   cartella, "musica", fermato, avanza, progresso)


def _modelli_presenti(cartella: str) -> list:
    try:
        return requests.get(f"{COMFY_URL}/models/{cartella}", timeout=10).json()
    except (requests.RequestException, ValueError):
        return []


def modifica_foto(istruzione: str, foto: str, riferimenti=(), qualita: str = "veloce", cartella: str = ".",
                  seme=None, fermato=lambda: False, avanza=lambda testo: None,
           progresso=lambda stato: None) -> list:
    """Modifica una foto seguendo un'istruzione (Qwen-Image-Edit 2511). riferimenti: fino a 2 foto in piu'."""
    _controlla()
    m = MODIFICA
    mancanti = [n for n, c in ((m["unet"], "diffusion_models"), (m["vae"], "vae"), (m["lora"], "loras"))
                if n not in _modelli_presenti(c)]
    encoder = _modelli_presenti("text_encoders")
    clip = next((c for c in m["clip"] if c in encoder), None)
    if not clip:
        mancanti.append(m["clip"][0])
    if mancanti:
        raise RuntimeError("mancano i modelli di Qwen-Image-Edit in ComfyUI: " + ", ".join(mancanti) +
                           ". Se il download e' appena finito, riavvia ComfyUI.")
    foto_tutte = [foto] + [r for r in (riferimenti or []) if r][:2]
    nomi = [_carica_immagine(p) for p in foto_tutte]
    alta, seme = (qualita or "").strip().lower().startswith("alt"), _seme(seme)
    avanza(f"🖌️ modifica di {os.path.basename(foto)}"
           + (f" con {len(nomi) - 1} foto di riferimento" if len(nomi) > 1 else "")
           + (" · qualita' alta (40 passaggi): diversi minuti" if alta else " · veloce (4 passaggi)")
           + " · al primo uso ComfyUI carica il modello (20 GB): qualche minuto")
    return _esegui(_wf_modifica(istruzione, nomi, clip, seme, alta), "modifica", cartella, "modifica",
                   fermato, avanza, progresso)
