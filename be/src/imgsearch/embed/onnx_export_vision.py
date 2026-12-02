"""Export the SigLIP2 image tower to ONNX: uploaded-image search without PyTorch (Heroku image, 02/12).
   python -m imgsearch.embed.onnx_export_vision      (needs torch + transformers + network once for the weights)
Writes db/models/<IMAGE_MODEL>/vision.onnx (input pixel_values [n,3,H,W], output image_embeds L2-normalised) and
image_processor/ (resize + normalise settings, read by onnx_encoders.OnnxImageEncoder). Checks the ONNX output
against PyTorch on one image before keeping it."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from .. import config
from .onnx_encoders import MODELS_DIR


def main() -> None:
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel

    key = config.IMAGE_MODEL
    hf = config.MODELS[key]["hf"]
    out = MODELS_DIR / key
    model = AutoModel.from_pretrained(hf).eval()
    proc = AutoImageProcessor.from_pretrained(hf)

    class Vision(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, pixel_values):
            f = self.m.get_image_features(pixel_values=pixel_values)
            f = f if isinstance(f, torch.Tensor) else f.pooler_output
            return torch.nn.functional.normalize(f, dim=-1)

    sample = Image.new("RGB", (320, 240), (120, 90, 60)) if len(sys.argv) < 2 else Image.open(sys.argv[1]).convert("RGB")
    pixels = proc(images=[sample], return_tensors="pt")["pixel_values"]
    wrapped = Vision(model).eval()
    with torch.inference_mode():
        ref = wrapped(pixels).numpy()
    tmp = out / "vision.onnx.tmp"
    torch.onnx.export(wrapped, (pixels,), str(tmp), input_names=["pixel_values"], output_names=["image_embeds"],
                      dynamic_axes={"pixel_values": {0: "n"}, "image_embeds": {0: "n"}}, opset_version=17, dynamo=False)
    import onnxruntime as ort
    got = ort.InferenceSession(str(tmp), providers=["CPUExecutionProvider"]).run(None, {"pixel_values": pixels.numpy()})[0]
    cos = float((ref * got).sum())
    print(f"onnx vs torch cosine {cos:.6f}")
    if cos < 0.9999:
        sys.exit("ONNX output differs from PyTorch; not kept")
    tmp.replace(out / "vision.onnx")
    proc.save_pretrained(out / "image_processor")
    print("wrote", out / "vision.onnx", f"{(out / 'vision.onnx').stat().st_size >> 20} MB")


if __name__ == "__main__":
    main()
