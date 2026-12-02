#!/bin/sh
# Qdrant first (local, baked-in collections), then the API on Heroku's $PORT. Heroku kills a web dyno that does not
# bind $PORT within 60 s (R10), so Qdrant gets at most 30 s before the API starts anyway.
set -e
cd /qdrant && qdrant > /tmp/qdrant.log 2>&1 &
python - <<'EOF'
import time, urllib.request
for _ in range(60):
    try:
        urllib.request.urlopen("http://127.0.0.1:6333/readyz", timeout=1)
        print("qdrant ready", flush=True)
        break
    except Exception:
        time.sleep(0.5)
else:
    print("qdrant not ready after 30 s; starting the API anyway", flush=True)
EOF
cd /srv
exec uvicorn imgsearch.api.app:app --host 0.0.0.0 --port "${PORT:-8100}" --proxy-headers --forwarded-allow-ips '*'
