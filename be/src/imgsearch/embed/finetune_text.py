"""Teach SigLIP 2's text tower Vietnamese (29/11, user: "bạn test trước đi nếu ổn thì làm"): the image tower and the
stored image vectors stay as they are; the text tower learns to put an approved image's Vietnamese description
(records.description_document: captions without entity names) next to that image's stored vector.
Loss: InfoNCE over the batch (text -> its image, other images of the batch as negatives), temperature TAU.
A held-out 2% of images checks text->image Recall@10 during training. Queries of the test sets are never seen.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.embed.finetune_text [--steps N] [--epochs E]
      -> db/models/siglip2-base-vi/ (text tower + processor; the image side is unchanged)
"""
from __future__ import annotations

import argparse
import json
import random
import time

import numpy as np
import torch

from .. import config, records

OUT = config.DATA / "models" / "siglip2-base-vi"
TAU = 0.05
BATCH = 48
LR = 2e-5
SEED = 20261129
TRAIN_LAYERS = 4


def pairs() -> tuple[list[str], np.ndarray, list[str]]:
    z = np.load(config.DATA / "embeddings" / f"{config.IMAGE_MODEL}.npz")
    vec = {str(i): v for i, v in zip(z["ids"], z["vectors"])}
    texts, ys, ids = [], [], []
    for r in records.load_images():
        t = " ".join(records.description_document(r).split()).lower()
        if r["image_id"] in vec and len(t.split()) >= 5:
            texts.append(t), ys.append(vec[r["image_id"]]), ids.append(r["image_id"])
    y = np.stack(ys).astype(np.float32)
    return texts, y / np.linalg.norm(y, axis=1, keepdims=True), ids


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=0, help="stop after N steps (timing / smoke run)")
    ap.add_argument("--epochs", type=float, default=1.0)
    ap.add_argument("--threads", type=int, default=8)
    args = ap.parse_args()
    torch.set_num_threads(args.threads)
    torch.manual_seed(SEED)
    from transformers import AutoModel, AutoProcessor
    spec = config.MODELS[config.IMAGE_MODEL]
    proc = AutoProcessor.from_pretrained(spec["hf"])
    model = AutoModel.from_pretrained(spec["hf"])
    text = model.text_model
    model.vision_model = None  # image vectors are stored; the image tower is not needed to train
    for p in model.parameters():
        p.requires_grad = False
    import gc
    gc.collect()
    n_layers = len(text.encoder.layers)
    top = tuple(f"encoder.layers.{i}." for i in range(n_layers - TRAIN_LAYERS, n_layers))
    for name, p in text.named_parameters():
        # only the top layers and the head learn: the 256k-word embedding table (~197M weights) and the lower layers
        # stay as they are (RAM on this machine, and the model keeps what it knew)
        p.requires_grad = name.startswith(top) or name.startswith(("final_layer_norm.", "head."))
    texts, y, _ = pairs()
    order = list(range(len(texts)))
    random.Random(SEED).shuffle(order)
    held = order[: len(order) // 50]
    train = order[len(order) // 50:]
    Y = torch.from_numpy(y)

    def encode(batch_texts, grad):
        b = proc(text=batch_texts, padding="max_length", max_length=64, truncation=True, return_tensors="pt")
        with torch.set_grad_enabled(grad):
            out = text(input_ids=b["input_ids"]).pooler_output
        return torch.nn.functional.normalize(out, dim=-1)

    def held_recall():
        text.eval()
        hits = 0
        for i in range(0, len(held), 128):
            idx = held[i:i + 128]
            q = encode([texts[j] for j in idx], False)
            top = (q @ Y.T).topk(10, dim=1).indices
            hits += sum(int(j in set(t.tolist())) for j, t in zip(idx, top))
        text.train()
        return round(hits / len(held), 4)

    print(json.dumps({"pairs": len(texts), "train": len(train), "held": len(held), "held_r10_before": held_recall()}), flush=True)
    opt = torch.optim.AdamW([p for p in text.parameters() if p.requires_grad], lr=LR, weight_decay=0.01)
    total = int(len(train) / BATCH * args.epochs) if not args.steps else args.steps
    text.train()
    t0, step = time.time(), 0
    while step < total:
        random.Random(SEED + step).shuffle(train)
        for i in range(0, len(train) - BATCH + 1, BATCH):
            idx = train[i:i + BATCH]
            q = encode([texts[j] for j in idx], True)
            logits = q @ Y[idx].T / TAU
            loss = torch.nn.functional.cross_entropy(logits, torch.arange(len(idx)))
            opt.zero_grad()
            loss.backward()
            opt.step()
            step += 1
            if step % 50 == 0 or step == total:
                print(json.dumps({"step": step, "of": total, "loss": round(loss.item(), 4),
                                  "sec_per_step": round((time.time() - t0) / step, 2)}), flush=True)
            if step % 300 == 0:
                print(json.dumps({"step": step, "held_r10": held_recall()}), flush=True)
            if step >= total:
                break
    print(json.dumps({"held_r10_after": held_recall(), "minutes": round((time.time() - t0) / 60, 1)}), flush=True)
    if not args.steps:
        OUT.mkdir(parents=True, exist_ok=True)
        model.save_pretrained(OUT)
        proc.save_pretrained(OUT)
        print(json.dumps({"saved": str(OUT)}), flush=True)


if __name__ == "__main__":
    main()
