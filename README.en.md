# N43 – from notes to manual, on your own PC

[Italiano](README.md) · **English**

N43 turns messy notes into **formatted Word and PDF manuals**, and translates them into more than 25
languages. It uses a language model running on your Windows PC with
[llama.cpp](https://github.com/ggml-org/llama.cpp): your documents are not sent to online services.

![On the left the original notes, on the right the manual created by N43](immagini/before_after.png)

This example is real and unedited: from one page of notes to a 12-page manual in about 35 seconds, with
Gemma 4 26B and two graphics cards (16 + 8 GB). You can compare the files (in Italian):
[the notes](esempi/appunti_compressore.txt), [the PDF](esempi/manuale_compressore.pdf) and
[the Word file](esempi/manuale_compressore.docx). The company and the product are made up.

**Note:** the interface, the comments in the code and the agent's answers are in Italian. Manuals are written
in Italian too, and can then be translated.

## 📘 Manuals
![The Crea manuale tab](immagini/crea_manuale.png)

1. In the **Crea manuale** (Create manual) tab, load a `.txt`, `.docx`, `.md` or `.pdf` file.
2. If you like, enter title, company, author and version, and choose the colour.
3. Press **Crea il manuale**.

You get a cover, revision history, table of contents, symbol legend, numbered chapters with tables and safety
warnings, and a glossary. The Word file stays editable. N43 also saves an `.md` file: edit it in Notepad, load
it again and Word and PDF are rebuilt without rewriting the text.

**Always proofread the result**, especially technical data and safety warnings: a language model can leave out
or change something.

## 🌍 Translation
The **Traduci** (Translate) tab handles manuals, Word, PDF and text files. Manuals created by N43 are fully
translated, including contents, legend and warnings, and laid out again. Word files keep their formatting.

## What else it does
- **💬 Chat with tools**: reads PDF (scans included), Word, Excel, text and photos, creates files, searches the
  web and runs Python code after you confirm.
- **🎬 Studio creativo** (Creative studio, optional, needs ComfyUI): photos, photo editing, video with or
  without speech, and music.
- **🖐️ Hybrid mode** (optional): the local model thinks and plans, Claude Code edits files and runs commands.
  In this case the data involved goes through Anthropic.
- **🎛️ Analogue meters** at the top of the page: memory of each NVIDIA graphics card, CPU load and RAM.
- **⏳ Progress bar** with the time left for photos, videos and music. It is an estimate: it improves after the
  first few runs.
- Adjustable **answer style**, including a manual temperature setting, and conversation memory.

![N43 with the meters at the top of the page](immagini/strumenti.png)

## ⚠️ Security: read before using
N43 acts on your PC with your permissions.
- **It asks for confirmation** before running code, overwriting files, reading or writing outside the
  `lavoro` folder (for reading, once per file in each conversation), changing its own code or handing a task to Claude. Always read what you are approving:
  approved code is not sandboxed and can do anything you can do.
- **It does not ask** before reading files inside `lavoro` (attachments included) and creating new ones
  there, searching the web or opening web pages. In hybrid mode it also reads the project folder freely.
- A web page or document may contain text written to trick the model. Do not let it read sensitive data
  in the same conversation in which it opens pages you do not know.
- In hybrid mode, once you confirm, Claude Code can edit files and run commands in the project folder
  **without further confirmation**. Instructions and the files it reads are sent to Anthropic.
- Conversations and memory stay on your PC, unencrypted, in the `memoria` folder.
- The interface is reachable only from your own PC.

## Requirements
- Windows 10 or 11.
- Python 3.10 or newer (tested with 3.10).
- llama.cpp's `llama-server` with a model that supports tool calling, such as Gemma 4 or Qwen3. Reading
  photos and scans also needs the model's `mmproj` file.
- A context of 32768 tokens is recommended.

## Installation
1. Download the project (**Code → Download ZIP**) and unzip it.
2. Run `installa.bat`: it creates the `venv` folder and installs the dependencies. If you have several
   Python versions you can choose one: `installa.bat "C:\Program Files\Python310\python.exe"`.

If you are updating an earlier version, run `installa.bat` again: two more libraries are needed.

## Usage
1. Start `llama-server` on port 8080. `avvia_llama.bat` is an example: open it in Notepad and set your
   own paths.
2. Start `avvia_N43.bat`: http://127.0.0.1:7860 opens.

`avvia_N43_console.bat` opens the command-line version. Created files go to `lavoro/`.

You can also start it from [Launcher AI locale](https://github.com/aczagagal-droid/launcher-ai-locale):
set the N43 folder in the advanced settings.

## Creative studio with ComfyUI
ComfyUI must be running on http://127.0.0.1:8188. N43 looks for models with **these exact names**; if
yours differ, change them at the top of `comfy.py`.

| Feature | Files |
|---|---|
| Photos (Z-Image Turbo) | `z_image_turbo_bf16`, `qwen_3_4b`, `ae` |
| Photo editing (Qwen-Image-Edit 2511) | `qwen_image_edit_2511_int8_convrot`, `qwen_2.5_vl_7b_fp8_scaled`, `qwen_image_vae`, `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16` |
| Video (MiniMax H3) | `minimax_h3_fl2va_pruned_int8_convrot`, `qwen3vl_32b_minimax_h3_nvfp4_awq`, `minimax_h3_video_vae_fp16`, `minimax_h3_audio_vae_fp32`, `minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16` |
| Music (MiniMax Music 3) | `minimax_music3_dit_fp16`, `minimax_music3_text_encoder_pruned_int8_convrot`, `minimax_music3_dav` |

All of them are `.safetensors` files. They need a lot of video memory and disk space. Mixing ambient
sounds into videos with speech, and making videos longer than the spoken line, also needs `ffmpeg` in PATH.

Do not use other people's photos or voices without their consent.

## Settings (environment variables)
| Variable | Purpose | Default |
|---|---|---|
| `N43_LLAMA_URL` | llama-server address | `http://127.0.0.1:8080/v1` |
| `N43_PORTA` | interface port | `7860` |
| `N43_LAVORO` | working folder | `lavoro` |
| `N43_COMFY_URL` | ComfyUI address | `http://127.0.0.1:8188` |
| `N43_COMFY_OUTPUT` | ComfyUI output folder: if set, N43 deletes its own copies there once it has saved the files | empty |
| `N43_MANI` | `claude` turns on hybrid mode (Claude Code must be installed) | empty |
| `N43_PROGETTO` | folder Claude works in | working folder |

## License
N43's code is MIT, see [LICENSE](LICENSE). Libraries and models have their own licenses: in particular
PyMuPDF is AGPL (or commercial), which matters if you want to redistribute N43 in a closed product.
