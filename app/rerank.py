"""Optional CPU reranking; requests never download weights or run remote model code."""

import argparse
import math
from dataclasses import replace
from functools import lru_cache
from threading import Lock
from time import perf_counter

MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
FILES = [
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "vocab.txt",
    "sentence_bert_config.json",
]
_lock = Lock()


@lru_cache(maxsize=1)
def load_model():
    from sentence_transformers import CrossEncoder

    model = CrossEncoder(
        MODEL,
        revision=REVISION,
        local_files_only=True,
        token=False,
        trust_remote_code=False,
        device="cpu",
        max_length=512,
        model_kwargs={"use_safetensors": True},
    )
    import torch

    # Materialize mmap-backed CPU weights; the local macOS build otherwise produced NaNs.
    with torch.no_grad():
        for parameter in model.parameters():
            parameter.data = parameter.detach().clone().contiguous()
            parameter.requires_grad_(False)
    return model.eval()


def rerank_sources(question, sources, mode="off"):
    start = perf_counter()
    if mode == "off" or not sources:
        return sources, "off" if mode == "off" else "empty", 0.0
    if mode != "cross_encoder":
        raise ValueError("Unknown reranking mode.")
    try:
        with _lock:
            model = load_model()
            scores = model.predict(
                [(question, (s.title + "\n" + s.text)[:6000]) for s in sources],
                batch_size=8,
                show_progress_bar=False,
            )
        values = [float(score) for score in scores]
        if len(values) != len(sources) or not all(math.isfinite(v) for v in values):
            raise ValueError("Invalid reranker scores.")
        ranked = sorted(enumerate(values), key=lambda item: (-item[1], item[0]))
        return (
            [replace(sources[i], rerank_score=score) for i, score in ranked],
            "applied",
            (perf_counter() - start) * 1000,
        )
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, ImportError):
        return sources, "unavailable", (perf_counter() - start) * 1000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--download", action="store_true", help="Download pinned public weights once."
    )
    args = parser.parse_args()
    if args.download:
        from huggingface_hub import snapshot_download

        snapshot_download(MODEL, revision=REVISION, allow_patterns=FILES, token=False)
    load_model()
    print("Pinned CPU reranker is available locally.")


if __name__ == "__main__":
    main()
