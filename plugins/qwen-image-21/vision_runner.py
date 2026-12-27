from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Force 100% CPU execution so Strata (:8080) GPU VRAM is never touched
os.environ["CUDA_VISIBLE_DEVICES"] = ""

import torch
from PIL import Image
from transformers import AutoModelForImageTextToText, AutoProcessor

DEFAULT_QUESTION = (
    "Descrivi questa immagine nel dettaglio, includendo eventuali testi visibili, colori, oggetti, layout UI o errori."
)


def _load_vision_model(model_name: str, cache_dir: str) -> tuple[Any, Any]:
    load_target = model_name
    if cache_dir and (Path(cache_dir) / "config.json").is_file():
        load_target = cache_dir
    processor = AutoProcessor.from_pretrained(load_target)
    model = AutoModelForImageTextToText.from_pretrained(
        load_target,
        dtype=torch.bfloat16,
        device_map="cpu",
    )
    model.eval()
    return processor, model


def _infer_image(
    processor: Any,
    model: Any,
    image_path: Path,
    question: str,
    max_tokens: int = 384,
    max_side: int = 560,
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
    with torch.inference_mode():
        generated_ids = model.generate(**inputs, max_new_tokens=max(64, min(max_tokens, 768)))
    trimmed = [out_ids[len(in_ids):] for in_ids, out_ids in zip(inputs.input_ids, generated_ids)]
    output_text = processor.batch_decode(trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False)
    return (output_text[0] if output_text else "").strip()


def _serve(processor: Any, model: Any, port: int, idle_timeout: int, max_side: int) -> None:
    infer_lock = threading.Lock()
    state = {"last_used": time.monotonic()}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send_json(200, {"ok": True})
                return
            self._send_json(404, {"ok": False})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/inspect":
                self._send_json(404, {"ok": False, "error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                img_path = Path(str(body.get("image", ""))).expanduser().resolve()
                question = str(body.get("question") or DEFAULT_QUESTION)
                max_tokens = int(body.get("max_tokens", 384))
                with infer_lock:
                    state["last_used"] = time.monotonic()
                    text = _infer_image(processor, model, img_path, question, max_tokens=max_tokens, max_side=max_side)
                    state["last_used"] = time.monotonic()
                self._send_json(200, {"ok": True, "text": text})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)

    if idle_timeout > 0:
        def _idle_watchdog() -> None:
            while True:
                time.sleep(15)
                if not infer_lock.locked() and (time.monotonic() - state["last_used"]) > idle_timeout:
                    os._exit(0)

        threading.Thread(target=_idle_watchdog, daemon=True).start()

    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="On-demand CPU Vision runner (Huihui-Qwen3-VL-2B-abliterated)")
    parser.add_argument("--image", default="", help="Path to image file (single-shot mode)")
    parser.add_argument("--question", default=DEFAULT_QUESTION, help="Question or instruction about the image")
    parser.add_argument("--model", default="huihui-ai/Huihui-Qwen3-VL-2B-Instruct-abliterated")
    parser.add_argument("--cache-dir", default="")
    parser.add_argument("--max-tokens", type=int, default=384)
    parser.add_argument("--max-side", type=int, default=560)
    parser.add_argument("--serve", action="store_true", help="Run persistent CPU HTTP worker")
    parser.add_argument("--port", type=int, default=8190)
    parser.add_argument("--idle-timeout", type=int, default=600)
    args = parser.parse_args()

    processor, model = _load_vision_model(args.model, args.cache_dir)

    if args.serve:
        _serve(processor, model, port=args.port, idle_timeout=args.idle_timeout, max_side=args.max_side)
        return

    if not args.image:
        raise ValueError("--image is required when not using --serve")
    img_path = Path(args.image).expanduser().resolve()
    print(_infer_image(processor, model, img_path, args.question, max_tokens=args.max_tokens, max_side=args.max_side))


if __name__ == "__main__":
    main()
