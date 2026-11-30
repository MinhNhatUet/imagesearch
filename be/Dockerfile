# Search API image for the online server (Oracle Cloud Always Free, ARM64, 2 OCPU / 12 GB).
# Code only: models, graph and the serving data live in the /data volume, pushed by deploy/push_data.sh.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONPATH=/srv/be/src IMGSEARCH_DATA=/data HF_HUB_OFFLINE=1 OPENBLAS_NUM_THREADS=1 \
    PIP_NO_CACHE_DIR=1
# Build context is the repository root (deploy/docker-compose.oracle.yml). config.PROJECT_ROOT is three levels
# above be/src/imgsearch: /srv, so the pages are found at /srv/fe/web as on the offline machine.
WORKDIR /srv

COPY be/requirements.txt be/
# CPU-only torch (the API imports it; inference runs on ONNX Runtime)
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r be/requirements.txt

COPY be/src be/src
COPY fe/web fe/web

EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=4)"
CMD ["uvicorn", "imgsearch.api.app:app", "--host", "0.0.0.0", "--port", "8100"]
