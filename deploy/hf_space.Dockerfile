# Search API on a Hugging Face Docker Space (free cpu-basic: 2 vCPU / 16 GB, disk not persistent).
# Same image as be/Dockerfile; the serving data is pulled at boot from the private dataset IMGSEARCH_HF_DATA
# (pushed by deploy/push_hf.py). Qdrant -> Qdrant Cloud, PostgreSQL -> Neon (IMGSEARCH_PG_DSN), graph in memory.
# Space secrets: HF_TOKEN, IMGSEARCH_HF_DATA, IMGSEARCH_QDRANT_URL, IMGSEARCH_QDRANT_API_KEY, IMGSEARCH_PG_DSN,
# IMGSEARCH_SERVICE_TOKEN.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONPATH=/srv/be/src IMGSEARCH_DATA=/data HF_HUB_OFFLINE=1 OPENBLAS_NUM_THREADS=1 \
    PIP_NO_CACHE_DIR=1 IMGSEARCH_GRAPH_BACKEND=memory IMGSEARCH_DIA_CHINH=cu_moi \
    IMGSEARCH_IMAGE_THREADS=2 IMGSEARCH_CAPTION_WORKERS=2 IMGSEARCH_IMG_DEADLINE_MS=150
WORKDIR /srv

COPY be/requirements.txt be/
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r be/requirements.txt

COPY be/src be/src
COPY fe/web fe/web
RUN mkdir -p /data && chown 1000 /data /srv
USER 1000

EXPOSE 8100
CMD HF_HUB_OFFLINE=0 python -c "import os; from huggingface_hub import snapshot_download as d; d(os.environ['IMGSEARCH_HF_DATA'], repo_type='dataset', local_dir='/data')" \
    && exec uvicorn imgsearch.api.app:app --host 0.0.0.0 --port 8100 --proxy-headers --forwarded-allow-ips '*'
# ponytail: X-Forwarded-For is trusted as is (only the HF proxy reaches the container), so a client can pick the IP
# the per-IP login limit sees; Supabase rate-limits the real sign-in. Pin the Vercel/HF proxy ranges if abused.
