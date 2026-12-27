<div align="center">

# NEXXXT — Dark Neural Studio

**Agente AI autonomo locale per Coding, Automazione, Immagini & Video Uncensored**  
*Powered by Qwen4-35B-A3B Abliterated (Strata) · Noct-Q Qwen-Image-2.1 · Wan 2.1 14B Video (ComfyUI) · Voice Core (Elsa Neural)*

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![LLM](https://img.shields.io/badge/LLM-Qwen4--35B--A3B%20Abliterated-8b5cf6?style=for-the-badge)](https://github.com/robymasia-Siky/nexxxt)
[![Image Gen](https://img.shields.io/badge/Image-Noct--Q%20Qwen--Image--2.1-3fb950?style=for-the-badge)](https://huggingface.co/Noctaluna/Noct-Q-Uncensored-Qwen-Image-2.1)
[![Video Gen](https://img.shields.io/badge/Video-Wan%202.1%2014B%20Uncensored-e85d04?style=for-the-badge)](https://huggingface.co/city96/Wan2.1-T2V-14B-gguf)
[![Context](https://img.shields.io/badge/Context-128K%20Tokens-f78166?style=for-the-badge)](https://github.com/robymasia-Siky/nexxxt)
[![Auto Update](https://img.shields.io/badge/Updates-Real--Time%20GitHub-0969da?style=for-the-badge&logo=github)](https://github.com/robymasia-Siky/nexxxt)

<br/>

<img src="docs/assets/demo-live.gif" alt="NEXXXT Dark Neural Studio — Demo Live" width="100%" />

</div>

---

## Cosa rende unico NEXXXT

NEXXXT nasce per trasformare un PC con **8 GB di VRAM** (es. RTX 4060) in una workstation AI completa, autonoma e senza censure, con un'interfaccia stile IDE/Studio a 3 colonne ridimensionabili, voce neurale integrata e controllo totale in locale.

- **Coding Agent Autonomo (128K Context)**: pianificazione, lettura/scrittura/modifica file, esecuzione comandi, subagenti paralleli, verifica automatica, anti-loop e auto-riparazione su errori.
- **Safety Gate Intelligente**: lavora liberamente nelle cartelle di progetto dell'utente, richiedendo conferma esplicita solo per operazioni critiche sul sistema Windows.
- **VRAM Handoff Automatico (Strata ⇄ ComfyUI) per Immagini & Video**: quando chiedi un'immagine o un video, NEXXXT mette in pausa Strata (`:8080`), avvia ComfyUI headless (`:8188`), mostra la **percentuale e gli step in tempo reale** (`Img:` / `Vid:`) accanto allo stato di Strata, mostra il risultato direttamente in chat con pulsanti **`Scarica`**, **`Salva in cartella...`** ed **`Elimina`**, e riavvia Strata automaticamente.
- **Generazione Video Uncensored (Text-to-Video & Image-to-Video)**: crea clip `.mp4` da **10+ secondi** (`161` frame @ `16 fps`) con **Wan 2.1 14B GGUF + CausVid Speedup LoRA** (8 step) direttamente da testo oppure animando un'immagine generata da **Noct-Q**, con player HTML5 integrato in chat.
- **Voice Core Neurale**: sintesi vocale **Elsa Neural (`it-IT-ElsaNeural`)** con visualizzatore audio reattivo, input microfono e saluto vocale personalizzato all'avvio.
- **Browser Autonomo & Pubblicazione Social (con Permesso d'Ingresso)**: apre Edge/Chrome visibile con profilo persistente, chiede sempre il **permesso d'ingresso** (`browser_request_login`) prima di entrare sui tuoi account (TikTok, YouTube, Instagram, X...) e la **conferma finale** prima di pubblicare o programmare post, supportando upload video/file ed editor `contenteditable`.
- **Onboarding Wizard 1-Click**: al primo avvio verifica cosa manca e installa automaticamente l'ambiente CUDA/ComfyUI e gli **stessi identici modelli** usati in produzione.
- **Aggiornamenti in Tempo Reale**: watcher GitHub integrato che notifica via WebSocket ogni nuovo commit su `main` e aggiorna l'app con riavvio automatico preservando sessioni, memoria e modelli.

> 🎬 **Video Promo TikTok (9:16 con voce Elsa Neural + musica epica):** [Guarda / Scarica `nexxxt_tiktok.mp4`](docs/assets/nexxxt_tiktok.mp4)

---

## Galleria Live

### Interfaccia Principale — Dark Neural Studio
<img src="docs/assets/hero-studio.png" alt="NEXXXT Main Studio" width="100%" />

<table>
  <tr>
    <td width="50%" align="center">
      <b>Wizard Configurazione Iniziale (1-Click)</b><br/><br/>
      <img src="docs/assets/onboarding-wizard.png" alt="Onboarding Wizard" width="100%" />
    </td>
    <td width="50%" align="center">
      <b>Pannello Strumenti, Skill, Plugin &amp; Memoria</b><br/><br/>
      <img src="docs/assets/tools-setup.png" alt="Strumenti e Setup" width="100%" />
    </td>
  </tr>
</table>

### Output Reale — Generazione Locale `Noct-Q Qwen-Image-2.1`
<div align="center">
  <img src="docs/assets/noctq_sample.png" alt="Output reale generato in locale con Noct-Q Qwen-Image-2.1" width="460" />
  <br/>
  <sub><i>Generato in locale su RTX 4060 (8 GB VRAM) con <code>NoctQ_V4_int8_convrot.safetensors</code> (1024×1024, 30 step)</i></sub>
</div>

---

## Architettura & VRAM Handoff

```mermaid
flowchart LR
    UI["Browser UI (NEXXXT Studio :8765)"] <-->|WebSocket + REST| API["FastAPI Core + Agent Loop"]
    API -->|Coding & Reasoning 128K| STRATA["Strata Server (:8080)<br/>Qwen4-35B-A3B Abliterated"]
    API -->|Auto-Pause Strata & Start| COMFY["ComfyUI Headless (:8188)<br/>Noct-Q Qwen-Image-2.1 + Wan 2.1 14B Video"]
    COMFY -->|WS Progress %| API
    API -->|Watcher 120s + ZIP/Git Pull| GH["GitHub (robymasia-Siky/nexxxt)"]
```

---

## Stack & Modelli Esatti

Ogni installazione di NEXXXT utilizza esattamente questi modelli per garantire la stessa qualità e compatibilità:

| Componente | Modello / File Esatto | Percorso / Porta |
|---|---|---|
| **LLM Locale (Strata)** | `qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated` (`131072` ctx) | `http://127.0.0.1:8080/v1` |
| **Image UNET (ComfyUI)** | `NoctQ_V4_int8_convrot.safetensors` ([Noct-Q V4](https://huggingface.co/Noctaluna/Noct-Q-Uncensored-Qwen-Image-2.1)) | `ComfyUI/models/unet/` |
| **Image Text Encoder** | `qwen3vl_8b_w4a8.safetensors` ([Comfy-Org](https://huggingface.co/Comfy-Org/Qwen-Image-2.1)) | `ComfyUI/models/text_encoders/` |
| **Image VAE** | `qwen_image_2.1_vae_bf16.safetensors` ([Comfy-Org](https://huggingface.co/Comfy-Org/Qwen-Image-2.1)) | `ComfyUI/models/vae/` |
| **Video T2V UNET** | `wan2.1-t2v-14b-Q4_K_M.gguf` ([Wan2.1 T2V GGUF](https://huggingface.co/city96/Wan2.1-T2V-14B-gguf)) | `ComfyUI/models/unet/` |
| **Video I2V UNET** | `wan2.1-i2v-14b-480p-Q4_K_M.gguf` ([Wan2.1 I2V GGUF](https://huggingface.co/city96/Wan2.1-I2V-14B-480P-gguf)) | `ComfyUI/models/unet/` |
| **Video Text Encoder** | `umt5_xxl_fp8_e4m3fn_scaled.safetensors` ([Wan Repackaged](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged)) | `ComfyUI/models/text_encoders/` |
| **Video VAE & CLIP Vision** | `wan_2.1_vae.safetensors` + `clip_vision_h.safetensors` | `ComfyUI/models/vae/` · `clip_vision/` |
| **Video Speedup LoRA** | `Wan21_CausVid_14B_T2V_lora_rank32_v2.safetensors` (8 step) | `ComfyUI/models/loras/` |
| **Voce Neurale (Default)** | `it-IT-ElsaNeural` (Edge TTS) | Integrato |

---

## Installazione Rapida (Windows & macOS)

### Opzione 1 — Release 1-Click (Consigliata)
Scarica l'ultima release da **[GitHub Releases (`v0.1.0`)](https://github.com/robymasia-Siky/nexxxt/releases/tag/v0.1.0)**:
- **Windows**: scarica `nexxxt-v0.1.0-windows.zip`, estrai e fai doppio clic su `START-NEXXXT.bat`.
- **macOS**: scarica `nexxxt-v0.1.0-macos.tar.gz`, estrai e fai doppio clic su `START-NEXXXT.command`.

### Opzione 2 — Da Git
```powershell
git clone https://github.com/robymasia-Siky/nexxxt.git
cd nexxxt
uv sync
uv run qwen4-app
```

1. Apri **`http://127.0.0.1:8765`** nel browser.
2. Al primo avvio si aprirà automaticamente la finestra **Configurazione Iniziale** per:
   - inserire il tuo nome (usato dal saluto vocale),
   - avviare/verificare **Strata** (`qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated`),
   - installare in 1 click `.venv-image` + **ComfyUI** + **PyTorch CUDA 12.8** + **ComfyUI-GGUF**,
   - scaricare automaticamente tutti e 3 i file esatti di **Noct-Q Qwen-Image-2.1**.

---

## Aggiornamenti in Tempo Reale

Quando vengono pubblicate modifiche su `main`, NEXXXT avvisa automaticamente tutti gli utenti tramite il banner **"Aggiornamento disponibile"** nella UI: cliccando **"Aggiorna ora"**, l'app scarica l'aggiornamento da GitHub preservando `sessions/`, `memory/`, `ComfyUI/`, `.venv-image/`, `models_cache/` e `.env`, quindi si riavvia automaticamente.
