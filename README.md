# NEXXXT — Dark Neural Studio

Agente AI autonomo locale per coding, automazione e generazione immagini, alimentato da **Qwen4-35B-A3B Abliterated** (via **Strata**) e **Qwen-Image-2.1 Uncensored** (via **ComfyUI**), con interfaccia web live, assistente vocale neurale (**Elsa Neural**) e auto-aggiornamento in tempo reale da GitHub.

## Caratteristiche principali

- **Coding Agent autonomo**: contesto 128K, subagenti paralleli, verifica automatica, anti-loop, auto-riparazione e approvazione di sicurezza su comandi di sistema.
- **Generazione Immagini locale (VRAM handoff automatico)**: mette in pausa Strata (`:8080`), avvia ComfyUI headless (`:8188`) con barra di avanzamento e percentuale in tempo reale, poi riavvia Strata automaticamente.
- **Assistente Vocale Neurale**: sintesi vocale Edge TTS (`it-IT-ElsaNeural`), riconoscimento vocale e saluto personalizzato all'avvio.
- **Onboarding guidato al primo avvio**: rileva cosa manca sul PC dell'utente e installa in 1 click ambiente ComfyUI/CUDA e i modelli esatti.
- **Aggiornamenti in tempo reale da GitHub**: rileva automaticamente nuovi commit su `robymasia-Siky/nexxxt` e aggiorna l'app con riavvio automatico preservando sessioni, memoria e modelli.

## Modelli utilizzati

- **LLM Locale (Strata)**: `qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated` (`http://127.0.0.1:8080/v1`, context `131072`)
- **Generazione Immagini (ComfyUI)**:
  - UNET: `NoctQ_V4_int8_convrot.safetensors` (`Noctaluna/Noct-Q-Uncensored-Qwen-Image-2.1`)
  - Text Encoder: `qwen3vl_8b_w4a8.safetensors` (`Comfy-Org/Qwen-Image-2.1`)
  - VAE: `qwen_image_2.1_vae_bf16.safetensors` (`Comfy-Org/Qwen-Image-2.1`)

## Installazione e Avvio

```powershell
git clone https://github.com/robymasia-Siky/nexxxt.git
cd nexxxt
uv sync
uv run qwen4-app
```

Apri `http://127.0.0.1:8765` nel browser: al primo avvio si aprirà la finestra di **Configurazione Iniziale** per completare l'installazione dei modelli e dell'ambiente immagini.
