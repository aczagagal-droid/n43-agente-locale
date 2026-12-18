# -*- coding: utf-8 -*-
"""
N43 - Studio creativo: foto, modifica foto, video (anche parlati) e musica con campi guidati.

L'utente scrive in italiano; il modello locale prepara il prompt inglese nel formato giusto per ogni
modello di ComfyUI, poi comfy.py esegue la generazione. Le battute dei video e la voce NON passano dal
modello: vengono inserite cosi' come sono, per non essere cambiate.
"""

import math
import os
import re
import shutil
import subprocess
import threading

import agente as A
import comfy
import manuale as M

# ---------------------------------------------------------------- modalita' della tendina
FOTO = "🎨 Genera foto"
MODIFICA = "🖌️ Modifica foto"
VIDEO = "🎬 Video senza parlato"
VIDEO_UOMO = "🗣️ Video con voce maschile"
VIDEO_DONNA = "🗣️ Video con voce femminile"
VIDEO_DUE = "👫 Video con dialogo tra uomo e donna"
MUSICA = "🎵 Canzone o musica"
MODI = [FOTO, MODIFICA, VIDEO, VIDEO_UOMO, VIDEO_DONNA, VIDEO_DUE, MUSICA]
MODI_VIDEO = (VIDEO, VIDEO_UOMO, VIDEO_DONNA, VIDEO_DUE)
MODI_PARLATI = (VIDEO_UOMO, VIDEO_DONNA, VIDEO_DUE)
USI_FOTO = ["📦 Prodotto o oggetto da mettere nella scena (spot)", "🖼️ Prima scena del video (la anima così com'è)"]
PRODOTTO = USI_FOTO[0]

TIPI_MUSICA = ["Canzone: testo scritto da N43", "Canzone con il mio testo", "Solo musica (strumentale)"]
VOCI_CANTO = ["Voce maschile", "Voce femminile"]
LINGUE_PARLATO = ["Italiano", "Inglese", "Spagnolo", "Francese", "Tedesco", "Napoletano"]
LINGUE_EN = {"Italiano": "Italian", "Inglese": "English", "Spagnolo": "Spanish", "Francese": "French",
             "Tedesco": "German", "Napoletano": "Neapolitan Italian"}

PAROLE_AL_SECONDO = 2.5

# Termini del mestiere che il modello traduce male fuori contesto (es. "caschetto" = taglio di capelli)
GLOSSARIO = """Italian trade terms (electricians, installers): "caschetto", "casco", "elmetto" = white/coloured
safety hard hat worn on the head (NOT a bob haircut); "quadro" / "quadro elettrico" = electrical distribution
panel with circuit breakers; "interruttori" = circuit breakers; "salvavita" / "differenziale" = residual-current
breaker; "tuta" = work overalls; "tester" = multimeter; "impianto fotovoltaico" = rooftop solar panel system;
"capannone" = industrial warehouse; "cantiere" = construction site."""


# ---------------------------------------------------------------- modello locale
def _immagine_per_llm(percorso: str, lato: int = 896) -> dict:
    """Foto rimpicciolita in JPEG base64, nel formato dei messaggi OpenAI (llama-server con mmproj)."""
    import base64, io
    from PIL import Image
    im = Image.open(percorso).convert("RGB")
    im.thumbnail((lato, lato))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return {"type": "image_url",
            "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}}


def _chiedi_json(sistema: str, utente: str, schema: dict, max_token: int = 1500, immagini=()) -> dict:
    client, modello = M._client()
    immagini = [f for f in immagini if f]
    if immagini:
        # il modello guarda le foto; se quello caricato non ha la vista, si riprova solo con il testo
        try:
            contenuto = [{"type": "text", "text": utente}] + [_immagine_per_llm(f) for f in immagini]
            testo, _ = M._chiedi(client, modello, sistema, contenuto, max_token, schema=schema)
            return M._estrai_json(testo)
        except Exception:
            pass
    testo, _ = M._chiedi(client, modello, sistema, utente, max_token, schema=schema)
    return M._estrai_json(testo)


def _schema(*campi):
    return {"type": "object", "properties": {c: {"type": "string"} for c in campi}, "required": list(campi)}


SISTEMA_FOTO = """You write prompts for Z-Image Turbo, a photorealistic image model.
Turn the user's Italian request into ONE detailed English prompt (60-120 words): subject, setting, details,
lighting, lens/camera, composition, mood. Photorealistic unless the user asks for another style.
Text that must appear in the image goes in double quotes, in the language the user wants.
Answer only with JSON: {"prompt": "..."}
""" + GLOSSARIO

SISTEMA_MODIFICA = """You write editing instructions for Qwen-Image-Edit.
You can see image 1 (the photo to edit) and, if present, image 2 (a reference). Turn the user's Italian
request into ONE detailed English instruction of 30-70 words. Always write it in ENGLISH, even if the user writes in Italian (only text that must appear in the image stays as written). Short or vague instructions make the
editor return the image unchanged, so always:
- name the exact element to change as it looks in image 1: colour, position (top/bottom/left/right), any
  text written on it;
- say exactly what to do: remove / replace / add / recolour / restyle;
- when removing something, say what fills that area (e.g. "continue the dark blue background");
- when adding something, describe the object, where it goes, its size and that it matches light and style;
- when using image 2, describe what to take from it;
- end with "Keep <the main elements you see, named> unchanged."
Answer only with JSON: {"istruzione": "..."}
""" + GLOSSARIO

SISTEMA_VIDEO = """You write screenplays for MiniMax H3, a text-to-video model with sound.
From the user's Italian scene description write these English sections (no dialogue: it is added later):
- "stile": one line starting with "Realistic live-action cinematic look: practical film photography style, "
  then place, time of day, lens (e.g. 35mm), depth of field, film grain, light, colours.
- "scena": 2-3 sentences: who is there, where, what happens, atmosphere.
- "storyboard": one line per shot with timings covering exactly the whole duration, like
  "[0s-2s] Shot 1: medium shot: ..." (2-3 shots for 5 s; ONE continuous shot if a start photo is used).
- "camera": camera movement and type of cuts.
- "audio": ambient sounds and actions (and music only if the user wants it). If a character speaks, write
  ONLY a few soft, quiet ambient sounds (e.g. gentle breeze, distant birds, soft room tone): never voices,
  speech, crowds, machinery or loud noises, and do not mention the character's voice (it is added later).
- "personaggio": one or two English words naming the speaking character's role, e.g. "Technician",
  "Electrician", "Engineer" (empty if nobody speaks).
Respect gender and age of the characters exactly as the user says. Answer only with JSON.
""" + GLOSSARIO

SISTEMA_MUSICA = """You prepare songs for MiniMax Music 3.
"stile": English caption of the style: genre, instruments, mood, tempo in BPM, and the lead vocal
(as requested), e.g. "Italian pop ballad, acoustic guitar, soft piano, warm male lead vocal, 95 BPM".
"testo": the lyrics, in the requested language, with section tags like [Verse] [Chorus] [Bridge] [Outro];
length must fit the requested duration (about 2 short lines every 5 seconds). Empty if not requested.
Answer only with JSON."""


# ---------------------------------------------------------------- preparazione dei prompt
def stima_secondi_battuta(battuta: str) -> int:
    parole = len((battuta or "").split())
    return math.ceil(parole / PAROLE_AL_SECONDO) + 1 if parole else 0


_PREFISSI = {"uomo": "u", "lui": "u", "u": "u", "maschio": "u", "m": "u",
             "donna": "d", "lei": "d", "d": "d", "femmina": "d", "f": "d"}


def leggi_dialogo(testo: str) -> list:
    """'Uomo: ...' / 'Donna: ...' una battuta per riga -> [("u"|"d", frase)]. Errore se manca chi parla."""
    battute = []
    for n, riga in enumerate((testo or "").splitlines(), 1):
        riga = riga.strip()
        if not riga:
            continue
        chi, sep, frase = riga.partition(":")
        if not sep or chi.strip().lower() not in _PREFISSI or not frase.strip():
            raise ValueError(f"riga {n}: scrivi all'inizio chi parla, es. \"Uomo: ...\" oppure \"Donna: ...\"")
        battute.append((_PREFISSI[chi.strip().lower()], frase.strip().replace('"', "'")))
    return battute


def prompt_foto(descrizione: str) -> str:
    return _chiedi_json(SISTEMA_FOTO, descrizione, _schema("prompt"))["prompt"].strip()


def prompt_modifica(richiesta: str, foto: str = "", riferimento: str = "") -> str:
    utente = richiesta + ("\n(There is a reference image: image 2.)" if riferimento else "")
    return _chiedi_json(SISTEMA_MODIFICA, utente, _schema("istruzione"), immagini=[foto, riferimento])[
        "istruzione"].strip()


SEGNO_SUONI = "[AMBIENT SOUNDS MIXED IN AFTERWARDS:"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def _separa_suoni(prompt: str):
    """Toglie dal prompt la riga dei suoni da mescolare dopo. Restituisce (prompt per MiniMax, suoni o "")."""
    m = re.search(r"\n*" + re.escape(SEGNO_SUONI) + r"\s*(.*?)\][ \t]*(?=\n|$)", prompt)
    if not m:
        return prompt, ""
    return (prompt[:m.start()] + prompt[m.end():]).strip(), m.group(1).strip()


def _volume_medio(file: str) -> float:
    uscita = subprocess.run([FFMPEG, "-hide_banner", "-i", file, "-vn", "-af", "volumedetect", "-f", "null", "-"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", uscita)
    return float(m.group(1)) if m else -40.0


def _aggiungi_suoni(video: str, suoni_en: str, secondi: float, k: dict, avanza) -> str:
    """Genera a parte una piccola clip con solo i suoni d'ambiente (MiniMax, senza voci) e la mescola sotto le
    voci del video, circa 14 dB piu' bassa. Sostituisce il file del video. In caso di problemi lascia il video."""
    avanza("🔊 genero i suoni d'ambiente a parte...")
    prompt = ("Realistic live-action ambience recording, nobody in frame.\n\nStoryboard:\n"
              f"[0s-{secondi:g}s] Static shot of the place where these sounds happen.\n\n"
              f"Audio: {suoni_en}, clearly audible, constant for the whole duration. No voices, no speech, no music.")
    cartella = os.path.join(A.CARTELLA_VIDEO, "_suoni")
    clip = comfy._esegui(comfy._wf_video(prompt, 416, 240, comfy._fotogrammi(secondi), comfy._seme(None)),
                         "video", cartella, "suoni", k["fermato"], lambda testo: None)[0]
    try:
        guadagno = (_volume_medio(video) - 14) - _volume_medio(clip)
        guadagno = max(-10.0, min(30.0, guadagno))
        uscita = video[:-4] + "_suoni.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", video, "-i", clip, "-filter_complex",
                        f"[1:a]volume={guadagno:.1f}dB[s];[0:a][s]amix=inputs=2:duration=first:normalize=0[a]",
                        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", uscita],
                       check=True, capture_output=True)
        os.replace(uscita, video)
        avanza(f"🔊 suoni d'ambiente aggiunti sotto le voci")
    except (OSError, subprocess.CalledProcessError) as e:
        avanza(f"⚠️ non sono riuscito a mescolare i suoni ({e}): il video resta senza")
    finally:
        shutil.rmtree(cartella, ignore_errors=True)
    return video


def _video_con_suoni(prompt, secondi, formato, foto, qualita, k, avanza) -> list:
    """Genera il video; se nel prompt c'e' la riga dei suoni da mescolare, li aggiunge dopo."""
    prompt_minimax, suoni_en = _separa_suoni(prompt)
    file = comfy.genera_video(prompt_minimax, secondi, formato, foto or "", qualita, A.CARTELLA_VIDEO, **k)
    if suoni_en and file:
        file[0] = _aggiungi_suoni(file[0], suoni_en, secondi, k, avanza)
    return file


def _sottofondo(suoni_en: str) -> str:
    """Audio di fondo per i video parlati: i rumori forti diventano parole inventate, quindi volume basso."""
    if not suoni_en.strip():
        return ("Very quiet, calm ambience: only a soft room tone and a light gentle breeze, no music, no other "
                "voices. ")
    # Con le voci MiniMax non genera i suoni richiesti (provato: fondo a -53 dB). Il video parlato tiene un fondo
    # tranquillo; i suoni si generano a parte e si mescolano dopo (vedi _aggiungi_suoni).
    return ("Very quiet, calm ambience: only a soft room tone, no music, no other voices. ")


def prompt_video(scena: str, secondi: float, modo: str, battuta: str = "", lingua: str = "Italiano",
                 con_foto: bool = False, prodotto: bool = False, suoni: str = ""):
    """Restituisce il prompt per MiniMax; con prodotto=True restituisce (prompt, primo_fotogramma, oggetto)."""
    parla = modo in (VIDEO_UOMO, VIDEO_DONNA) and battuta.strip()
    due = modo == VIDEO_DUE and battuta.strip()
    chi = "a man" if modo == VIDEO_UOMO else "a woman"
    utente = (f"Scene: {scena}\nDuration: {secondi:g} seconds.\n"
              + ("A start photo is used: describe one continuous shot coherent with it.\n"
                 if con_foto and not prodotto else "")
              + ("This is a commercial for a PRODUCT the user shows in a photo (the product named in the scene). "
                 "The product must be clearly visible and well lit for the whole shot, with its label facing "
                 "the camera. Use ONE single continuous shot.\n" if prodotto else "")
              + (f"The main character is {chi} who speaks to the camera during the shot: describe {'him' if modo == VIDEO_UOMO else 'her'} "
                 "facing the camera with clear lip movements in sync with the words. Use ONE single continuous "
                 "shot for the whole duration (no cuts while speaking); the character starts speaking at "
                 "about 0.5 s.\n" if parla else "")
              + ("Two characters, a man and a woman, talk to each other: ONE single continuous two-shot, both "
                 "faces clearly visible for the whole duration, each with clear lip movements only while speaking "
                 "their own lines; the first one starts speaking at about 0.5 s.\n" if due else ""))
    suoni = (suoni or "").strip()
    if suoni:
        utente += (f"AMBIENT SOUNDS requested by the user: {suoni}. In \"audio\" write ONLY these sounds, in English, "
                   "as a short list (no voices, no speech, no other noises).\n")
    campi = ["stile", "scena", "storyboard", "camera", "audio", "personaggio"] + (["personaggio2"] if due else [])
    if due:
        utente += ('"personaggio" = one or two English words for the MAN\'s role, "personaggio2" = the same for '
                   "the WOMAN's role (e.g. \"Electrician\", \"Customer\").\n")
    if prodotto:
        campi += ["primo_fotogramma", "oggetto"]
        utente += ('Also write "primo_fotogramma": a 60-100 word English photo prompt of the very first frame '
                   "(same place, light and characters, the product held or placed in clear view, photorealistic), "
                   'and "oggetto": two or three English words for the product type, e.g. "wine bottle".\n')
    d = _chiedi_json(SISTEMA_VIDEO, utente, _schema(*campi), 2500)
    parti = [d["stile"].strip(), "Scene overview: " + d["scena"].strip().removeprefix("Scene overview:").strip(),
             "Storyboard:\n" + d["storyboard"].strip().removeprefix("Storyboard:").strip(),
             "Camera: " + d["camera"].strip().removeprefix("Camera:").strip()]
    audio = d["audio"].strip().removeprefix("Audio:").strip()
    if parla:
        voce = "warm adult male voice" if modo == VIDEO_UOMO else "warm adult female voice"
        # Formato copiato dal video riuscito (video_20261218_163235): chi parla ha un ruolo ("Technician"),
        # la battuta occupa da 0,5 s alla fine, l'audio ha solo suoni tenui e poi la voce in primo piano.
        # Rumori forti o descrizioni della voce nell'audio facevano nascere parole inventate.
        personaggio = (d.get("personaggio") or "").strip().strip('".:').title() or "Technician"
        battuta_pulita = battuta.strip().replace('"', "'")
        parti.append(f"Dialogue (spoken in {LINGUE_EN.get(lingua, lingua)}, {voce}, clear lip-sync):\n"
                     f"[0.5s-{secondi:.1f}s] {personaggio}: \"{battuta_pulita}\"")
        lui_lei = "his" if modo == VIDEO_UOMO else "her"
        # L'audio scritto da Gemma NON si usa: confrontando i video, ogni rumore di fondo forte (macchinari,
        # clangori, passi, musica) diventava parole inventate; i video puliti avevano solo brezza/uccellini.
        audio_suoni = audio if suoni else ""
        audio = (_sottofondo(audio if suoni else "") + f"The {personaggio.lower()}'s voice is clearly audible "
                 f"in the foreground, speaking only {lui_lei} line.")
    if due:
        battute = leggi_dialogo(battuta)
        ruolo = {"u": (d.get("personaggio") or "").strip().strip('".:').title() or "Man",
                 "d": (d.get("personaggio2") or "").strip().strip('".:').title() or "Woman"}
        if ruolo["u"].lower() == ruolo["d"].lower():
            ruolo = {"u": "Man", "d": "Woman"}
        etichetta = {"u": f"{ruolo['u']} (man)", "d": f"{ruolo['d']} (woman)"}
        # tempi: da 0,5 s alla fine, divisi in proporzione alle parole, con una pausa di 0,3 s tra le battute
        pausa = 0.3
        disponibile = max(1.0, secondi - 0.5 - pausa * (len(battute) - 1))
        parole = [max(1, len(f.split())) for _, f in battute]
        t, righe = 0.5, []
        for (chi_parla, frase), n in zip(battute, parole):
            fine = min(secondi, t + disponibile * n / sum(parole))
            righe.append(f"[{t:.1f}s-{fine:.1f}s] {etichetta[chi_parla]}: \"{frase}\"")
            t = fine + pausa
        parti.append(f"Dialogue (spoken in {LINGUE_EN.get(lingua, lingua)}; the man has a warm adult male voice, "
                     "the woman a warm adult female voice; clear lip-sync):\n" + "\n".join(righe))
        audio_suoni = audio if suoni else ""
        audio = (_sottofondo(audio if suoni else "") + "The man's and the woman's voices are clearly audible in "
                 "the foreground, each speaking only their own lines.")
    parti.append("Audio: " + audio)
    if suoni and (parla or due):
        parti.append(f"{SEGNO_SUONI} {audio_suoni.strip().rstrip('.')}]")
    if prodotto:
        oggetto = (d.get("oggetto") or "product").strip().lower()
        parti.insert(2, f"Product: the {oggetto} shown in the first frame stays exactly identical for the whole "
                        "video: same shape, colours, label and label text, clearly visible.")
        parti.append("No text overlays, subtitles or watermarks (the product label stays as it is), no animation or "
                     "cartoon rendering, no overly-CG look, keep the live-action texture.")
        return "\n\n".join(parti), d.get("primo_fotogramma", "").strip(), oggetto
    parti.append("No text, subtitles, logos or watermarks of any kind, no animation or cartoon rendering, "
                 "no overly-CG look, keep the live-action texture.")
    return "\n\n".join(parti)


def prompt_musica(descrizione: str, tipo: str, testo_utente: str, voce: str, secondi: float,
                  lingua: str = "Italiano") -> tuple:
    strumentale = tipo == TIPI_MUSICA[2]
    scrive_n43 = tipo == TIPI_MUSICA[0]
    voce_en = "male lead vocal" if voce == VOCI_CANTO[0] else "female lead vocal"
    utente = (f"Request: {descrizione}\nDuration: {secondi:g} seconds.\n"
              + ("Instrumental only, no vocals, empty lyrics.\n" if strumentale else f"Lead vocal: {voce_en}.\n")
              + (f"Write the lyrics in {LINGUE_EN.get(lingua, lingua)}.\n" if scrive_n43 else
                 "Do NOT write lyrics (empty): the user provides them.\n"))
    d = _chiedi_json(SISTEMA_MUSICA, utente, _schema("stile", "testo"), 2500)
    stile = d["stile"].strip()
    if strumentale:
        return stile + ", instrumental", ""
    if voce_en.split()[0] not in stile.lower():
        stile += ", " + voce_en
    return stile, (d["testo"].strip() if scrive_n43 else testo_utente.strip())


def _spot_prodotto(modo, l, descrizione, battuta, lingua, secondi, formato, foto, qualita, fisso, k, suoni=""):
    """Spot con la foto di un prodotto: 1) Z-Image crea la scena iniziale, 2) Qwen-Image-Edit ci mette il
    prodotto vero, 3) MiniMax anima quella scena. Usare la foto del prodotto direttamente come primo
    fotogramma non funziona: e' ritagliata e il modello la ignora."""
    if fisso.startswith("START FRAME:"):          # spunta "rifai": riusa tutto, cambia solo il seme
        testa, _, prompt = fisso.partition("\n\n")
        primo = testa.split("PRODUCT:")[0].removeprefix("START FRAME:").strip()
        oggetto = testa.split("PRODUCT:")[1].strip() if "PRODUCT:" in testa else "product"
    else:
        l.avanza("✍️ N43 scrive la sceneggiatura dello spot...")
        prompt, primo, oggetto = prompt_video(descrizione, secondi, modo, battuta, lingua, True, True, suoni)
    l.prompt = f"START FRAME: {primo}\nPRODUCT: {oggetto}\n\n{prompt}"
    l.avanza("1/3 🎨 creo la scena di partenza...")
    scena = comfy.genera(primo, formato, A.CARTELLA_IMMAGINI, **k)[0]
    l.avanza("2/3 🖌️ metto il tuo prodotto nella scena...")
    istruzione = (f"Replace the {oggetto} in image 1 with the exact product from image 2: identical shape, "
                  "colours, cap, label and label text, at a realistic size, with natural light, shadows and "
                  "perspective. Keep everything else in image 1 exactly unchanged.")
    con_prodotto = comfy.modifica_foto(istruzione, scena, [foto], "veloce", A.CARTELLA_IMMAGINI, **k)[0]
    l.avanza("3/3 🎬 animo la scena...")
    video = _video_con_suoni(prompt, secondi, formato, con_prodotto, qualita, k, l.avanza)
    return [con_prodotto] + video


# ---------------------------------------------------------------- esecuzione con avanzamento
class Lavoro:
    """Esegue una generazione in un thread e raccoglie gli aggiornamenti per l'interfaccia."""

    def __init__(self):
        self.passi, self.file, self.prompt, self.errore = [], [], "", None
        self.stop = threading.Event()
        self.fine = threading.Event()

    def avanza(self, testo):
        self.passi.append(testo)

    def avvia(self, funzione):
        def corpo():
            try:
                self.file = funzione(self) or []
            except Exception as e:
                self.errore = A_errore(e)
            finally:
                self.fine.set()
        threading.Thread(target=corpo, daemon=True).start()


def A_errore(e) -> str:
    msg = str(e)
    if "Connection" in msg or "connect" in msg.lower():
        if "8188" in msg:
            return "ComfyUI non risponde: avvialo e riprova."
        return f"il modello locale non risponde su {A.LLAMA_URL}: avvia llama-server e riprova."
    return msg


def esegui(modo, l: Lavoro, *, descrizione="", battuta="", lingua="Italiano", secondi=5, formato="orizzontale",
           foto=None, riferimento=None, qualita="veloce", varianti=1, tipo_musica=TIPI_MUSICA[0],
           testo_canzone="", voce_canto=VOCI_CANTO[0], prompt_fisso="", uso_foto=PRODOTTO, suoni=""):
    """Corpo del lavoro (gira nel thread). Restituisce i percorsi dei file creati."""
    k = dict(fermato=l.stop.is_set, avanza=l.avanza)
    fisso = (prompt_fisso or "").strip()   # se c'e', si riusa la sceneggiatura di prima (cambia solo il seme)
    if fisso:
        l.avanza("🔁 Riuso la stessa sceneggiatura, cambia solo il seme casuale")
    if modo == FOTO:
        l.avanza("✍️ N43 prepara la descrizione per il modello...")
        l.prompt = fisso or prompt_foto(descrizione)
        return comfy.genera(l.prompt, formato, A.CARTELLA_IMMAGINI, quante=int(varianti), **k)
    if modo == MODIFICA:
        l.avanza("✍️ N43 prepara l'istruzione di modifica...")
        l.prompt = fisso or prompt_modifica(descrizione, foto, riferimento)
        return comfy.modifica_foto(l.prompt, foto, [riferimento] if riferimento else [], qualita,
                                   A.CARTELLA_IMMAGINI, **k)
    if modo in MODI_VIDEO and foto and uso_foto == PRODOTTO:
        return _spot_prodotto(modo, l, descrizione, battuta, lingua, float(secondi), formato, foto, qualita,
                              fisso, k, suoni)
    if modo in MODI_VIDEO:
        l.avanza("✍️ N43 scrive la sceneggiatura...")
        l.prompt = fisso or prompt_video(descrizione, float(secondi), modo, battuta, lingua, bool(foto),
                                         suoni=suoni)
        return _video_con_suoni(l.prompt, float(secondi), formato, foto, qualita, k, l.avanza)
    if modo == MUSICA:
        l.avanza("✍️ N43 prepara stile" + (" e testo..." if tipo_musica == TIPI_MUSICA[0] else "..."))
        if fisso.startswith("STILE:"):
            stile, _, testo = fisso[len("STILE:"):].partition("TESTO:")
            stile, testo = stile.strip(), testo.strip()
        else:
            stile, testo = prompt_musica(descrizione, tipo_musica, testo_canzone, voce_canto, float(secondi), lingua)
        l.prompt = f"STILE: {stile}" + (f"\n\nTESTO:\n{testo}" if testo else "")
        return comfy.genera_musica(stile, testo, float(secondi), A.CARTELLA_MUSICA, **k)
    raise RuntimeError(f"funzione sconosciuta: {modo}")
