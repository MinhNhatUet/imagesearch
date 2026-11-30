"""Export the query-side text encoders to ONNX and quantise them to int8.

Only query encoding runs online, so only the text paths are exported:
  e5-small      full sentence encoder (mean pooling + L2 normalisation inside the graph)
  siglip2-base  text tower + projection (get_text_features), normalised inside the graph

Outputs go to db/models/<key>/{model.onnx, model.int8.onnx}. Document and image
embeddings stay on the PyTorch path (offline, run once per new image).

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.embed.onnx_export --model e5-small
"""
from __future__ import annotations

import argparse
import json

import torch

from .. import config

MODELS_DIR = config.DATA / "models"


class _E5(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, input_ids, attention_mask):
        hidden = self.model(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        mask = attention_mask.unsqueeze(-1).to(hidden.dtype)
        pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        return torch.nn.functional.normalize(pooled, dim=-1)


class _SiglipText(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, input_ids):
        out = self.model.get_text_features(input_ids=input_ids)
        out = out if isinstance(out, torch.Tensor) else out.pooler_output
        return torch.nn.functional.normalize(out, dim=-1)


def export(key: str) -> dict:
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from transformers import AutoModel, AutoTokenizer

    spec = config.MODELS[key]
    out_dir = MODELS_DIR / key
    out_dir.mkdir(parents=True, exist_ok=True)
    tokenizer = AutoTokenizer.from_pretrained(spec["hf"])
    model = AutoModel.from_pretrained(spec["hf"]).eval()
    if spec["kind"] == "clip":
        wrapper = _SiglipText(model).eval()
        sample = tokenizer(["mặt tiền nhà thờ"], padding="max_length", max_length=64, truncation=True, return_tensors="pt")
        args, names = (sample["input_ids"],), ["input_ids"]
        axes = {"input_ids": {0: "batch"}, "embedding": {0: "batch"}}
    else:
        wrapper = _E5(model).eval()
        sample = tokenizer(["query: mặt tiền nhà thờ"], padding=True, return_tensors="pt")
        args, names = (sample["input_ids"], sample["attention_mask"]), ["input_ids", "attention_mask"]
        axes = {n: {0: "batch", 1: "seq"} for n in names} | {"embedding": {0: "batch"}}
    fp32 = out_dir / "model.onnx"
    with torch.inference_mode():
        torch.onnx.export(wrapper, args, str(fp32), input_names=names, output_names=["embedding"],
                          dynamic_axes=axes, opset_version=17, dynamo=False)
    int8 = out_dir / "model.int8.onnx"
    quantize_dynamic(str(fp32), str(int8), weight_type=QuantType.QInt8)
    tokenizer.save_pretrained(out_dir / "tokenizer")
    info = {"model": key, "hf": spec["hf"], "fp32_mb": round(fp32.stat().st_size / 2**20, 1),
            "int8_mb": round(int8.stat().st_size / 2**20, 1)}
    (out_dir / "export.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, choices=["e5-small", "siglip2-base", "siglip2-base-vi"])
    print(json.dumps(export(parser.parse_args().model)))
