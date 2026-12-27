from __future__ import annotations

import argparse
import os
from pathlib import Path

# Force 100% CPU execution so Strata (:8080) GPU VRAM is never touched
os.environ["CUDA_VISIBLE_DEVICES"] = ""

import torch
from PIL import Image
from transformers import AutoModelForImageTextToText, AutoProcessor


def main() -> None:
    parser = argparse.ArgumentParser(description="On-demand CPU Vision runner (Qwen3-VL-2B)")
    parser.add_argument("--image", required=True, help="Path to image file")
    parser.add_argument(
        "--question",
        default="Descrivi questa immagine nel dettaglio, includendo eventuali testi visibili, colori, oggetti, layout UI o errori.",
        help="Question or instruction about the image",
    )
    parser.add_argument("--model", default="huihui-ai/Huihui-Qwen3-VL-2B-Instruct-abliterated")
    parser.add_argument("--cache-dir", default="")
    parser.add_argument("--max-tokens", type=int, default=384)
    args = parser.parse_args()

    img_path = Path(args.image).expanduser().resolve()
    if not img_path.is_file():
        raise FileNotFoundError(f"Image not found: {img_path}")

    img = Image.open(img_path).convert("RGB")
    max_side = 896
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

    load_target = args.model
    if args.cache_dir and (Path(args.cache_dir) / "config.json").is_file():
        load_target = args.cache_dir

    processor = AutoProcessor.from_pretrained(load_target)
    model = AutoModelForImageTextToText.from_pretrained(
        load_target,
        dtype=torch.bfloat16,
        device_map="cpu",
    )
    model.eval()

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": img},
                {"type": "text", "text": args.question},
            ],
        }
    ]
    inputs = processor.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        return_dict=True,
        return_tensors="pt",
    )
    with torch.inference_mode():
        generated_ids = model.generate(**inputs, max_new_tokens=max(64, min(args.max_tokens, 768)))
    trimmed = [out_ids[len(in_ids):] for in_ids, out_ids in zip(inputs.input_ids, generated_ids)]
    output_text = processor.batch_decode(trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False)
    print((output_text[0] if output_text else "").strip())


if __name__ == "__main__":
    main()
