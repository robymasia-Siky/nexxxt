from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Qwen-Image-2.1 generation/editing")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--width", type=int, default=1024)
    parser.add_argument("--height", type=int, default=1024)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--model", default="")
    parser.add_argument("--image", action="append", default=[])
    args = parser.parse_args()

    import torch
    from diffusers import QwenImage21Pipeline
    from PIL import Image

    model_id = (args.model or os.getenv("QWEN_IMAGE_MODEL", "Qwen/Qwen-Image-2.1")).strip() or "Qwen/Qwen-Image-2.1"
    dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32

    pipe = QwenImage21Pipeline.from_pretrained(model_id, torch_dtype=dtype)
    if torch.cuda.is_available():
        vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        use_seq = os.getenv("QWEN_IMAGE_SEQ_OFFLOAD", "auto")
        if use_seq == "1" or (use_seq == "auto" and vram_gb <= 10.0):
            # Layer-by-layer offload fits 8 GB GPUs (RTX 4060) without CUDA OOM
            pipe.enable_sequential_cpu_offload()
        else:
            pipe.enable_model_cpu_offload()
        if hasattr(pipe, "vae"):
            if hasattr(pipe.vae, "enable_tiling"):
                pipe.vae.enable_tiling()
            if hasattr(pipe.vae, "enable_slicing"):
                pipe.vae.enable_slicing()

    call_kwargs: dict = {
        "prompt": args.prompt,
        "width": args.width,
        "height": args.height,
        "num_inference_steps": args.steps,
    }
    if torch.cuda.is_available():
        call_kwargs["generator"] = torch.Generator("cuda").manual_seed(args.seed)

    if args.image:
        imgs = [Image.open(p) for p in args.image]
        call_kwargs["image"] = imgs[0] if len(imgs) == 1 else imgs

    result = pipe(**call_kwargs).images[0]
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result.save(out_path)
    print(f"SAVED:{out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
