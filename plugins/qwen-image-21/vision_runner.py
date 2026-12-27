from __future__ import annotations

import argparse
import os
from pathlib import Path

import torch
from PIL import Image
from transformers import AutoModelForImageTextToText, AutoProcessor

DEFAULT_QUESTION = (
    "Descrivi questa immagine nel dettaglio in italiano, includendo ogni elemento visibile, "
    "colori, espressioni, pose, testi, layout UI o eventuali errori."
)


def _load_vision_model(model_name: str, cache_dir: str, device: str) -> tuple[Any, Any]:
    load_target = model_name
    if cache_dir and (Path(cache_dir) / "config.json").is_file():
        load_target = cache_dir
    processor = AutoProcessor.from_pretrained(load_target)
    use_cuda = device == "cuda" and torch.cuda.is_available()
    model = AutoModelForImageTextToText.from_pretrained(
        load_target,
        dtype=torch.bfloat16,
        device_map="cuda:0" if use_cuda else "cpu",
        attn_implementation="sdpa",
        use_kernels=False,
    )
    model.eval()
    return processor, model


def _infer_image(
    processor: Any,
    model: Any,
    image_path: Path,
    question: str,
    max_tokens: int = 1024,
    max_side: int = 1024,
) -> str:
    if not image_path.is_file():
        raise FileNotFoundError(f"Image not found: {image_path}")
    img = Image.open(image_path).convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": img},
                {"type": "text", "text": question or DEFAULT_QUESTION},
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
    inputs = inputs.to(model.device)
    with torch.inference_mode():
        generated_ids = model.generate(**inputs, max_new_tokens=max(128, min(max_tokens, 2048)))
    trimmed = [out_ids[len(in_ids):] for in_ids, out_ids in zip(inputs.input_ids, generated_ids)]
    output_text = processor.batch_decode(trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False)
    return (output_text[0] if output_text else "").strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="On-demand GPU Vision runner (Huihui-Qwen3-VL-2B-abliterated)")
    parser.add_argument("--image", required=True, help="Path to image file")
    parser.add_argument("--question", default=DEFAULT_QUESTION, help="Question or instruction about the image")
    parser.add_argument("--model", default="huihui-ai/Huihui-Qwen3-VL-2B-Instruct-abliterated")
    parser.add_argument("--cache-dir", default="")
    parser.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    parser.add_argument("--max-tokens", type=int, default=1280)
    parser.add_argument("--max-side", type=int, default=1024)
    args = parser.parse_args()

    if args.device == "cpu":
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    processor, model = _load_vision_model(args.model, args.cache_dir, args.device)
    img_path = Path(args.image).expanduser().resolve()
    print(_infer_image(processor, model, img_path, args.question, max_tokens=args.max_tokens, max_side=args.max_side))


if __name__ == "__main__":
    main()
