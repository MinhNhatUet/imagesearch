#!/usr/bin/env bash
# Pack what the system needs from OUTSIDE nhat/ into nhat/_migrate/, with the databases still running:
#   Postgres  -> pg_dump (consistent snapshot of the live DB)
#   Qdrant    -> one snapshot per collection (made, downloaded, then the server copy deleted)
#   Neo4j     -> not copied: it is a copy of db/graph/*.jsonl, reloaded by migrate_import.sh
#   + Hugging Face model cache (API runs with HF_HUB_OFFLINE=1), systemd user units, crontab.
# (Stopping containers fails on this machine with "permission denied" from Docker/AppArmor, so no downtime path.)
# Then copy nhat/ to the target (rsync, or nhat.zip + _migrate/) and run tools/migrate_import.sh there.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="$root/_migrate"
q=http://127.0.0.1:6333
mkdir -p "$out"
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

echo "postgres"
docker exec imgsearch-postgres-1 pg_dump -U imgsearch -Fc imgsearch > "$out/postgres.dump.tmp"
mv "$out/postgres.dump.tmp" "$out/postgres.dump"

for c in $(curl -sf "$q/collections" | json '" ".join(c["name"] for c in d["result"]["collections"])'); do
  echo "qdrant $c"
  snap=$(curl -sf -X POST "$q/collections/$c/snapshots?wait=true" | json 'd["result"]["name"]')
  curl -sf -o "$out/qdrant_$c.snapshot" "$q/collections/$c/snapshots/$snap"
  curl -sf -X DELETE "$q/collections/$c/snapshots/$snap" >/dev/null   # only the snapshot made just above
done

echo "hugging face cache, systemd units, crontab"
tar cf "$out/hf_cache.tar" -C "$HOME/.cache" huggingface
tar cf "$out/systemd_user.tar" -C "$HOME/.config/systemd" user
crontab -l > "$out/crontab.txt" 2>/dev/null || true
ls -lh "$out"
