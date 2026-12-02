"""Search API on Modal (Starter plan: $30/month free credit, no card). DB = Neon, vectors = Qdrant Cloud, auth = Supabase,
pages = Vercel (proxies /api, /search, /images here). Measured 30/11: 3.2 GB RAM idle, 124 s to start -> 2 CPU / 4 GB,
one container kept warm (about $21 a week).
   python -m modal deploy deploy/modal_app.py        (after deploy/push_modal_data.sh filled the volume)
Settings come from nhat/.env at deploy time (see SECRETS); the secret key of Supabase is never sent.
"""
import os
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[1]
SECRETS = {  # name on Modal <- name in .env (first one set)
    "IMGSEARCH_PG_DSN": ("IMGSEARCH_PG_DSN", "DATABASE_URL"),
    "IMGSEARCH_QDRANT_URL": ("IMGSEARCH_QDRANT_URL",),
    "IMGSEARCH_QDRANT_API_KEY": ("IMGSEARCH_QDRANT_API_KEY",),
    "IMGSEARCH_SUPABASE_URL": ("IMGSEARCH_SUPABASE_URL", "SUPABASE_URL"),
    "IMGSEARCH_SUPABASE_ANON_KEY": ("IMGSEARCH_SUPABASE_ANON_KEY", "SUPABASE_PUBLISHABLE_KEY"),
    "IMGSEARCH_ADMIN_EMAILS": ("IMGSEARCH_ADMIN_EMAILS",),
    "IMGSEARCH_ALLOWED_ORIGINS": ("IMGSEARCH_ALLOWED_ORIGINS",),
    "IMGSEARCH_SERVICE_TOKEN": ("IMGSEARCH_SERVICE_TOKEN",),
}


def _env() -> dict[str, str]:
    file = {}
    if (ROOT / ".env").exists():
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            file[k.strip()] = v.strip().strip("\"'")
    out = {}
    for name, sources in SECRETS.items():
        value = next((os.environ.get(s) or file.get(s) for s in sources if os.environ.get(s) or file.get(s)), "")
        if value:
            out[name] = value
    return out


image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("torch", index_url="https://download.pytorch.org/whl/cpu")
    .pip_install_from_requirements(str(ROOT / "be/requirements.txt"))
    .env({"PYTHONPATH": "/srv/be/src", "IMGSEARCH_DATA": "/data", "HF_HUB_OFFLINE": "1", "OPENBLAS_NUM_THREADS": "1",
          "IMGSEARCH_GRAPH_BACKEND": "memory", "IMGSEARCH_DIA_CHINH": "cu_moi", "IMGSEARCH_IMAGE_THREADS": "2",
          "IMGSEARCH_CAPTION_WORKERS": "2", "IMGSEARCH_IMG_DEADLINE_MS": "150", "IMGSEARCH_COOKIE_SECURE": "1"})
    # config.PROJECT_ROOT is three levels above be/src/imgsearch: /srv, so the pages sit at /srv/fe/web
    .add_local_dir(str(ROOT / "be/src"), "/srv/be/src", ignore=["**/__pycache__"])
    .add_local_dir(str(ROOT / "fe/web"), "/srv/fe/web", ignore=["vercel.json"])
)
app = modal.App("imgsearch")
data = modal.Volume.from_name("imgsearch-data", create_if_missing=True)


@app.function(image=image, volumes={"/data": data}, secrets=[modal.Secret.from_dict(_env())],
              cpu=2, memory=4096, min_containers=1, max_containers=1, timeout=600)
@modal.concurrent(max_inputs=32)
@modal.asgi_app()
def web():
    from imgsearch.api.app import app as api
    return api
