#!/usr/bin/env bash
# Push what the online search reads from this (offline) machine to the Oracle server.
#   deploy/push_data.sh            data files + Qdrant collections + PostgreSQL serving tables + Neo4j + API reload
#   deploy/push_data.sh --full     the same, and every PostgreSQL table (first time only: accounts and review answers
#                                  made on the server would be overwritten)
# Needs ORACLE_HOST (user@ip) and optionally ORACLE_SSH_KEY in the environment or in .env.
# Called by update.sh after a run that changed the data. Data never goes through git or GitHub.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
val() { [ -n "${!1:-}" ] && echo "${!1}" || grep -s "^$1=" "$here/.env" | cut -d= -f2-; }
host=$(val ORACLE_HOST); key=$(val ORACLE_SSH_KEY); key=${key:-$HOME/.ssh/imgsearch_oracle}
[ -n "$host" ] || { echo "ORACLE_HOST not set: nothing pushed"; exit 0; }
full=0; [ "${1:-}" = "--full" ] && full=1
ssh_=(ssh -i "$key" -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$host")
remote="cd /srv/imgsearch && docker compose -f deploy/docker-compose.oracle.yml --env-file deploy/oracle.env"
step() { echo "== $(date '+%F %T') $*"; }

step "data files (models, graph, attributes, wiki, ...)"
# only what search reads at run time; raw articles, the offline LLM, embeddings and backups stay here
rsync -az --delete -e "ssh -i $key -o BatchMode=yes" --relative \
  "$here/db/./models/e5-small" "$here/db/./models/siglip2-base" \
  "$here/db/./graph" "$here/db/./attributes" "$here/db/./current" "$here/db/./state" \
  "$here/db/./external/wiki" "$here/db/./external/passages" "$here/db/./external/wikidata" \
  "$here/db/./external/admin_units" "$here/db/./external/catholic" "$here/db/./external/catalogs" \
  "$here/db/./external/openpagerank.json" \
  "$host:/srv/imgsearch-data/"

step "Qdrant collections (snapshot -> upload through an SSH tunnel)"
port=16333
"${ssh_[@]}" -f -N -L "$port:127.0.0.1:6333" -o ExitOnForwardFailure=yes
tunnel_pid=$(pgrep -n -f "$port:127.0.0.1:6333")
trap 'kill $tunnel_pid 2>/dev/null || true' EXIT
tmp=$(mktemp -d); trap 'kill $tunnel_pid 2>/dev/null || true; rm -rf "$tmp"' EXIT
for c in $(curl -s http://127.0.0.1:6333/collections | python3 -c "import sys,json; print(' '.join(x['name'] for x in json.load(sys.stdin)['result']['collections']))"); do
  snap=$(curl -s -X POST "http://127.0.0.1:6333/collections/$c/snapshots" | python3 -c "import sys,json; print(json.load(sys.stdin)['result']['name'])")
  curl -s -o "$tmp/$c.snapshot" "http://127.0.0.1:6333/collections/$c/snapshots/$snap"
  curl -s -X DELETE "http://127.0.0.1:6333/collections/$c/snapshots/$snap" >/dev/null
  curl -s -X POST "http://127.0.0.1:$port/collections/$c/snapshots/upload?priority=snapshot" -F "snapshot=@$tmp/$c.snapshot" \
    | python3 -c "import sys,json; r=json.load(sys.stdin); print('  $c:', r.get('status'))"
  rm -f "$tmp/$c.snapshot"
done

step "PostgreSQL ($([ $full = 1 ] && echo 'all tables' || echo 'serving tables, corrections, hidden images'))"
# serving copy + what admins edit on THIS machine (name corrections, hidden images); accounts, sessions and search
# history are the server's own
tables=(); [ $full = 1 ] || tables=(-t 'serving_*' -t entity_corrections -t hidden_images)
docker exec imgsearch-postgres-1 pg_dump -U imgsearch --clean --if-exists --no-owner "${tables[@]}" imgsearch | gzip \
  | "${ssh_[@]}" "gunzip | ($remote exec -T postgres psql -q -U imgsearch -d imgsearch) >/dev/null"

step "Neo4j (load the pushed graph files)"
"${ssh_[@]}" "$remote exec -T api python -m imgsearch.graph.neo4j_load" | tail -1

step "reload API"
"${ssh_[@]}" "$remote exec -T api python -" < "$here/deploy/reload_api.py"
