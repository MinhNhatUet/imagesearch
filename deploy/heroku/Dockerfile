# Search API on Heroku (user 01/12: Performance-L dyno, database stays on Neon). Qdrant runs inside the same dyno,
# its collections baked into the image (Heroku has no persistent disk): new vectors mean a new image.
# Built from the staging dir deploy/heroku/build.sh makes (not the repo root: db/ is tens of GB).
FROM qdrant/qdrant:v1.13.4 AS qdrant

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/srv/be/src IMGSEARCH_DATA=/data HF_HUB_OFFLINE=1 OPENBLAS_NUM_THREADS=1 \
    PIP_NO_CACHE_DIR=1 IMGSEARCH_GRAPH_BACKEND=memory IMGSEARCH_DIA_CHINH=cu_moi IMGSEARCH_COOKIE_SECURE=1 \
    IMGSEARCH_BACKGROUND_START=1 \
    IMGSEARCH_QDRANT_URL=http://127.0.0.1:6333 QDRANT__STORAGE__STORAGE_PATH=/qdrant/storage \
    QDRANT__SERVICE__HTTP_PORT=6333 QDRANT__SERVICE__GRPC_PORT=6334 QDRANT__TELEMETRY_DISABLED=true
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends libunwind8 ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=qdrant /qdrant/qdrant /usr/local/bin/qdrant

# Data first (5 GB, slow to send from Windows; changes only when the index does), so a code or dependency change
# reuses these layers. Heroku runs the container as a non-root user: Qdrant writes its WAL, the API its caches.
# --chmod on COPY, not a RUN chmod -R: that layer held a second copy of everything (4.8 GB, 01/12).
COPY --chmod=777 data /data
COPY --chmod=777 qdrant_storage /qdrant/storage

COPY be/requirements.txt be/
# No torch: queries are encoded with ONNX Runtime (search.service_query); torch is only for local export/fine-tune.
# requirements.txt has CRLF endings, so '^torch.?$' (a plain '^torch$' kept torch: 6 GB CUDA build, 01/12).
# The build fails if torch still gets in.
RUN grep -vE '^torch.?$' be/requirements.txt > /tmp/req.txt && pip install -r /tmp/req.txt && ! pip show torch

COPY be/src be/src
COPY fe/web fe/web
COPY --chmod=755 start.sh /start.sh
RUN chmod 777 /srv
CMD ["/start.sh"]
