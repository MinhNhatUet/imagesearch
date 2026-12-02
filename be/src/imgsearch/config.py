"""Paths, model registry and service settings for imgsearch."""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA = Path(os.environ.get("IMGSEARCH_DATA", PROJECT_ROOT / "db"))  # db/: compose of the databases + all runtime data
# Files the user keeps by hand for the offline flow (addresses, parishes, leaf-label groups, judged test queries).
INPUTS = PROJECT_ROOT / "offline" / "input"
CURRENT = DATA / "current"
# The image-filter project (loc_anh, separate since 2026-11-29) hands over files only, read from here:
# review CSVs (approve=yes), .pages_raw (raw article HTML), ner_ket_qua.jsonl, incoming/ (new-image inbox).
# Images are never read from its thumbnail cache (user 2026-11-29): embedding downloads image_url.
LOC_ANH_DATA = Path(os.environ.get("LOC_ANH_DATA", PROJECT_ROOT.parent / "loc_anh" / "work"))
EMBEDDINGS = DATA / "embeddings"
EVAL = DATA / "eval"

QDRANT_URL = os.environ.get("IMGSEARCH_QDRANT_URL", "http://127.0.0.1:6333")
QDRANT_API_KEY = os.environ.get("IMGSEARCH_QDRANT_API_KEY") or None  # Qdrant Cloud; unset for the local service
# Supabase Auth (sign-in hosted apart from the API): set both to switch the password login off; the API then
# trades a Supabase access token for its own session (auth.supabase_login). Emails in IMGSEARCH_ADMIN_EMAILS
# become admin on their first sign-in.
SUPABASE_URL = (os.environ.get("IMGSEARCH_SUPABASE_URL") or os.environ.get("SUPABASE_URL", "")).rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("IMGSEARCH_SUPABASE_ANON_KEY") or os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
# server-only key: the API makes sign-ups itself, confirmed at once (no email: the free mailer allows a few an hour)
SUPABASE_SECRET_KEY = os.environ.get("IMGSEARCH_SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SECRET_KEY", "")
ADMIN_EMAILS = {e.strip().lower() for e in os.environ.get("IMGSEARCH_ADMIN_EMAILS", "").split(",") if e.strip()}
# Origins besides the API's own allowed to send state-changing requests (the frontend host proxying to the API)
ALLOWED_ORIGINS = {o.strip().rstrip("/") for o in os.environ.get("IMGSEARCH_ALLOWED_ORIGINS", "").split(",") if o.strip()}
COLLECTION = os.environ.get("IMGSEARCH_COLLECTION", "images_v1")
PASSAGE_COLLECTION = os.environ.get("IMGSEARCH_PASSAGE_COLLECTION", "passages_v1")
DEFAULT_TENANT = "default"

# kind "text": caption encoder (query and document are both text).
# kind "clip": joint image/text encoder (documents are images, queries are text or images).
MODELS = {
    "e5-small": {"hf": "intfloat/multilingual-e5-small", "kind": "text", "pooling": "mean",
                 "query_prefix": "query: ", "doc_prefix": "passage: ", "dim": 384},
    "e5-base": {"hf": "intfloat/multilingual-e5-base", "kind": "text", "pooling": "mean",
                "query_prefix": "query: ", "doc_prefix": "passage: ", "dim": 768},
    "bge-m3": {"hf": "BAAI/bge-m3", "kind": "text", "pooling": "cls",
               "query_prefix": "", "doc_prefix": "", "dim": 1024},
    "siglip2-base": {"hf": "google/siglip2-base-patch16-256", "kind": "clip", "dim": 768},
    # siglip2-base with its text tower taught Vietnamese (embed/finetune_text.py, 29/11); image vectors are unchanged
    "siglip2-base-vi": {"hf": str(DATA / "models" / "siglip2-base-vi"), "kind": "clip", "dim": 768},
}

# Models used by the running service. e5-small beat e5-base on test set v0 (see db/eval/results/offline_e5.json).
CAPTION_MODEL = os.environ.get("IMGSEARCH_CAPTION_MODEL", "e5-small")
IMAGE_MODEL = os.environ.get("IMGSEARCH_IMAGE_MODEL", "siglip2-base")
# text queries for the image branch may use another text tower over the same image vectors (siglip2-base-vi)
IMAGE_QUERY_MODEL = os.environ.get("IMGSEARCH_IMAGE_QUERY_MODEL", IMAGE_MODEL)

# Online query encoding. "onnx" uses db/models/<key>/model.onnx (fp32; exported by
# imgsearch.embed.onnx_export) and falls back to PyTorch when the file is missing.
# int8 was measured and rejected: e5-small Recall@10 0.820 -> 0.810, SigLIP 2 text 0.320 -> 0.204.
QUERY_ENCODER_RUNTIME = os.environ.get("IMGSEARCH_QUERY_RUNTIME", "onnx")
# ONNX weights: fp32 (default) or int8 (model.int8.onnx / vision.int8.onnx, onnxruntime quantize_dynamic). int8 is for
# small hosts: the API took 2.8 GB with fp32 (SigLIP2 text 1.4 GB), Heroku Standard-2X has 1 GB (02/12).
ONNX_VARIANT = os.environ.get("IMGSEARCH_ONNX_VARIANT", "fp32")
# Caption encoder (e5-small): batching and intra-op threads gain little on CPU, parallel
# single-threaded calls on one session gain a lot. Measured 2026-11-14, 16 logical CPUs:
# 4 threads x 1 worker 216 queries/s (4.6 ms per call); 1 thread x 6 workers 423 queries/s (13 ms per call).
CAPTION_QUERY_THREADS = int(os.environ.get("IMGSEARCH_CAPTION_THREADS", "1"))
CAPTION_QUERY_WORKERS = int(os.environ.get("IMGSEARCH_CAPTION_WORKERS", "6"))
IMAGE_QUERY_THREADS = int(os.environ.get("IMGSEARCH_IMAGE_THREADS", "6"))

# Multi-hop graph is switched on only once the approved corpus is large enough
# (user decision 2026-11-12: focus on single/multi-intent first, graph at 10k images).
GRAPH_MIN_IMAGES = int(os.environ.get("IMGSEARCH_GRAPH_MIN_IMAGES", "10000"))


# Where the semantic graph is served from (user decision 2026-11-22: Neo4j).
# "neo4j": queries go to the Neo4j service in deploy/docker-compose.yml, loaded from
# db/graph/*.jsonl by imgsearch.graph.neo4j_load (the JSONL files stay the source).
# "memory": the in-process store read straight from the JSONL files. The service falls back
# to it when Neo4j cannot be reached and reports that in /healthz (graph_backend).
GRAPH_BACKEND = os.environ.get("IMGSEARCH_GRAPH_BACKEND", "neo4j")
NEO4J_URI = os.environ.get("IMGSEARCH_NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = os.environ.get("IMGSEARCH_NEO4J_USER", "neo4j")
ENV_FILE = PROJECT_ROOT / ".env"  # the one env file of the project (keys, DB passwords, tokens)


def secret(name: str) -> str:
    """A value from the environment, else from .env (mode 600); "" when unset."""
    value = os.environ.get(name, "")
    if not value and ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                value = line.split("=", 1)[1].strip()
    return value


def postgres_dsn() -> str:
    """Postgres connection string; IMGSEARCH_PG_DSN overrides the .env password."""
    # Neon: DATABASE_URL is its pooled string (neon env pull), right for per-request connections; environment only,
    # so the offline machine keeps its local database even with the Neon keys in .env
    dsn = os.environ.get("IMGSEARCH_PG_DSN") or os.environ.get("DATABASE_URL")
    if dsn:
        return dsn
    return (f"host={os.environ.get('IMGSEARCH_PG_HOST', '127.0.0.1')} port=5432 dbname=imgsearch "
            f"user=imgsearch password={secret('POSTGRES_PASSWORD')} connect_timeout=3")


def api_headers() -> dict[str, str]:
    """Header that lets project tools (pipeline, MCP server, benchmarks) call the API without a login."""
    token = secret("IMGSEARCH_SERVICE_TOKEN")
    return {"X-Imgsearch-Token": token} if token else {}


def neo4j_password() -> str:
    value = os.environ.get("IMGSEARCH_NEO4J_PASSWORD")
    if value:
        return value
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("NEO4J_PASSWORD="):
                return line.split("=", 1)[1].strip()
    raise RuntimeError(f"Neo4j password not set: IMGSEARCH_NEO4J_PASSWORD or {ENV_FILE}")


def approved_image_count() -> int:
    import json
    history = DATA / "state" / "sync_history.jsonl"
    if not history.exists():
        return 0
    lines = history.read_text(encoding="utf-8").splitlines()
    return json.loads(lines[-1])["approved_images"] if lines else 0


def graph_enabled() -> bool:
    return approved_image_count() >= GRAPH_MIN_IMAGES
