"""Encoders behind one small interface so models can be swapped without touching callers."""
from __future__ import annotations

from pathlib import Path

import functools

import numpy as np

from .. import config

# torch is imported only when a PyTorch encoder runs: the serving image (Heroku) has no torch and encodes queries
# with ONNX (onnx_encoders.py), but imports modules (embed.build, index.desc_index) that import this one.


def _inference(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        import torch
        with torch.inference_mode():
            return fn(*args, **kwargs)
    return wrapped


def _normalize(t: torch.Tensor) -> np.ndarray:
    import torch
    return torch.nn.functional.normalize(t, dim=-1).cpu().numpy().astype(np.float32)


class TextEncoder:
    """Sentence encoder for captions and queries."""

    def __init__(self, key: str):
        from transformers import AutoModel, AutoTokenizer
        self.spec = config.MODELS[key]
        self.tokenizer = AutoTokenizer.from_pretrained(self.spec["hf"])
        self.model = AutoModel.from_pretrained(self.spec["hf"]).eval()

    @_inference
    def _encode(self, texts: list[str], max_length: int) -> np.ndarray:
        batch = self.tokenizer(texts, padding=True, truncation=True, max_length=max_length, return_tensors="pt")
        hidden = self.model(**batch).last_hidden_state
        if self.spec["pooling"] == "cls":
            pooled = hidden[:, 0]
        else:
            mask = batch["attention_mask"].unsqueeze(-1).to(hidden.dtype)
            pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        return _normalize(pooled)

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        return self._encode([self.spec["query_prefix"] + t for t in texts], 64)

    def encode_documents(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        out = []
        for i in range(0, len(texts), batch_size):
            out.append(self._encode([self.spec["doc_prefix"] + t for t in texts[i:i + batch_size]], 256))
        return np.concatenate(out) if out else np.zeros((0, self.spec["dim"]), np.float32)


class ClipEncoder:
    """Joint image/text encoder: text queries and images share one vector space."""

    def __init__(self, key: str):
        from transformers import AutoModel, AutoProcessor
        self.spec = config.MODELS[key]
        self.processor = AutoProcessor.from_pretrained(self.spec["hf"])
        self.model = AutoModel.from_pretrained(self.spec["hf"]).eval()

    @staticmethod
    def _tensor(features) -> torch.Tensor:
        import torch
        return features if isinstance(features, torch.Tensor) else features.pooler_output

    @_inference
    def encode_queries(self, texts: list[str]) -> np.ndarray:
        batch = self.processor(text=[t.lower() for t in texts], padding="max_length", max_length=64,
                               truncation=True, return_tensors="pt")
        return _normalize(self._tensor(self.model.get_text_features(**batch)))

    @_inference
    def encode_images(self, paths: list[Path], batch_size: int = 16) -> np.ndarray:
        from PIL import Image
        out = []
        for i in range(0, len(paths), batch_size):
            images = [Image.open(p).convert("RGB") for p in paths[i:i + batch_size]]
            batch = self.processor(images=images, return_tensors="pt")
            out.append(_normalize(self._tensor(self.model.get_image_features(**batch))))
        return np.concatenate(out) if out else np.zeros((0, self.spec["dim"]), np.float32)


def load_encoder(key: str):
    return ClipEncoder(key) if config.MODELS[key]["kind"] == "clip" else TextEncoder(key)
