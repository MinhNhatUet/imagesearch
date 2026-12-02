"""ONNX Runtime query encoders with the same interface as the PyTorch ones (encode_queries)."""
from __future__ import annotations

import numpy as np

from .. import config

MODELS_DIR = config.DATA / "models"


class OnnxTextEncoder:
    def __init__(self, key: str, variant: str = "int8", threads: int = 4):
        import onnxruntime as ort
        from transformers import AutoTokenizer
        self.key = key
        self.spec = config.MODELS[key]
        folder = MODELS_DIR / key
        self.tokenizer = AutoTokenizer.from_pretrained(folder / "tokenizer")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.enable_cpu_mem_arena = False  # the arena kept freed buffers; small hosts (Heroku 1 GB) need them back
        name = "model.int8.onnx" if variant == "int8" else "model.onnx"
        self.session = ort.InferenceSession(str(folder / name), options, providers=["CPUExecutionProvider"])
        self.inputs = [i.name for i in self.session.get_inputs()]

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        if self.spec["kind"] == "clip":
            batch = self.tokenizer([t.lower() for t in texts], padding="max_length", max_length=64,
                                   truncation=True, return_tensors="np")
        else:
            batch = self.tokenizer([self.spec["query_prefix"] + t for t in texts], padding=True, truncation=True,
                                   max_length=64, return_tensors="np")
        feed = {name: batch[name].astype(np.int64) for name in self.inputs}
        return self.session.run(None, feed)[0].astype(np.float32)


class OnnxImageEncoder:
    """SigLIP2 image tower exported by onnx_export_vision (vision.onnx + image_processor/): search by an uploaded
    image without PyTorch or a HuggingFace download (02/12). Same encode_images interface as encoders.ClipEncoder."""

    def __init__(self, key: str, threads: int = 4):
        import onnxruntime as ort
        from transformers import AutoImageProcessor
        folder = MODELS_DIR / key
        self.processor = AutoImageProcessor.from_pretrained(folder / "image_processor", backend="pil")  # no torchvision
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        name = "vision.int8.onnx" if config.ONNX_VARIANT == "int8" and (folder / "vision.int8.onnx").exists() else "vision.onnx"
        self.session = ort.InferenceSession(str(folder / name), options, providers=["CPUExecutionProvider"])

    def encode_images(self, paths, batch_size: int = 8) -> np.ndarray:
        from PIL import Image
        out = []
        for i in range(0, len(paths), batch_size):
            images = [Image.open(p).convert("RGB") for p in paths[i:i + batch_size]]
            pixels = self.processor(images=images, return_tensors="np")["pixel_values"].astype(np.float32)
            out.append(self.session.run(None, {"pixel_values": pixels})[0])
        return np.concatenate(out).astype(np.float32)
