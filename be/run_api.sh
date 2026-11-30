#!/usr/bin/env bash
# Start or stop the imgsearch API on 127.0.0.1:8100.  Usage: be/run_api.sh start|stop
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
pidfile="$here/../db/api.pid"
case "${1:-start}" in
  stop)
    [ -f "$pidfile" ] && kill "$(cat "$pidfile")" 2>/dev/null || true
    rm -f "$pidfile" ;;
  start)
    "$0" stop; sleep 1
    # Models are cached locally; without this the Hugging Face DNS retries delay start-up past the wait loop.
    # numpy (OpenBLAS) single-threaded: its spinning worker threads competed with the ONNX encoders
    # under concurrent requests (+80-140 ms p90 at c=10 once passages were searched, plan doc 8.16).
    OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}" HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}" PYTHONPATH="$here/src" nohup "$here/.venv/bin/uvicorn" imgsearch.api.app:app \
      --host 127.0.0.1 --port 8100 > "$here/../db/api.log" 2>&1 &
    echo $! > "$pidfile"
    for _ in $(seq 1 60); do curl -s -m 2 http://127.0.0.1:8100/healthz >/dev/null && { echo "api up (pid $(cat "$pidfile"))"; exit 0; }; sleep 2; done
    echo "api did not start; see $here/../db/api.log" >&2; exit 1 ;;
esac
