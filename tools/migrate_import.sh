#!/usr/bin/env bash
# Run on the TARGET machine after nhat/ (with _migrate/ from tools/migrate_export.sh) is in place.
# Same user (tts) and same path required: .venv, systemd units and crontab use absolute paths.
# Refuses to run if the database volumes already exist there, and never overwrites an existing crontab.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
in="$root/_migrate"
compose=(docker compose -f "$root/db/docker-compose.yml" --env-file "$root/.env")
q=http://127.0.0.1:6333
[ "$root" = /home/tts/Projects/VinSmartFuture/nhat ] || { echo "project must sit at /home/tts/Projects/VinSmartFuture/nhat (is $root)" >&2; exit 1; }
[ -f "$in/postgres.dump" ] || { echo "missing $in/postgres.dump" >&2; exit 1; }
for v in imgsearch_postgres_data imgsearch_neo4j_data imgsearch_qdrant_storage; do
  if docker volume inspect "$v" >/dev/null 2>&1; then echo "volume $v already exists here; not overwriting" >&2; exit 1; fi
done
retry() { for _ in $(seq 1 60); do "$@" >/dev/null 2>&1 && return 0; sleep 3; done; echo "timed out: $*" >&2; return 1; }

"${compose[@]}" up -d

echo "postgres"
retry docker exec imgsearch-postgres-1 pg_isready -U imgsearch -d imgsearch
docker exec -i imgsearch-postgres-1 pg_restore -U imgsearch -d imgsearch --no-owner < "$in/postgres.dump"

retry curl -sf "$q/readyz"
for f in "$in"/qdrant_*.snapshot; do
  c="${f##*/qdrant_}"; c="${c%.snapshot}"
  echo "qdrant $c"
  curl -sf -X POST "$q/collections/$c/snapshots/upload?priority=snapshot&wait=true" -F "snapshot=@$f" >/dev/null
done

echo "neo4j (reload from db/graph)"
retry env PYTHONPATH="$root/be/src" "$root/be/.venv/bin/python" -m imgsearch.graph.neo4j_load --force

mkdir -p "$HOME/.cache" "$HOME/.config/systemd"
tar xf "$in/hf_cache.tar" -C "$HOME/.cache"
tar xf "$in/systemd_user.tar" -C "$HOME/.config/systemd"
systemctl --user daemon-reload
systemctl --user enable --now imgsearch-api.service imgsearch-pipeline.timer

if [ -s "$in/crontab.txt" ]; then
  if crontab -l >/dev/null 2>&1; then echo "target already has a crontab; merge $in/crontab.txt by hand"
  else crontab "$in/crontab.txt"; fi
fi

retry curl -sf -m 2 http://127.0.0.1:8100/healthz && echo "api up" || { echo "api not up; see $root/db/api.log" >&2; exit 1; }
