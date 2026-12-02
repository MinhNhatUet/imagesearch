#!/usr/bin/env bash
# Start (or restart) the API + quick tunnel on this machine and point the Vercel site at the tunnel.
# Run again after a reboot or when the site stops answering: the tunnel gets a new name each start.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
compose=(docker compose -f "$here/deploy/docker-compose.local.yml" --env-file "$here/.env")
"${compose[@]}" up -d --build
host=""
for _ in $(seq 1 60); do
  host=$("${compose[@]}" logs tunnel 2>&1 | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | grep -v '//api\.' | tail -1 | sed 's#https://##') || true
  [ -n "$host" ] && break; sleep 2
done
[ -n "$host" ] || { echo "tunnel did not start"; "${compose[@]}" logs --tail 20 tunnel; exit 1; }
echo "tunnel: https://$host"
for _ in $(seq 1 90); do curl -sf -m5 http://127.0.0.1:8110/healthz >/dev/null && break; sleep 3; done
curl -sf -m5 http://127.0.0.1:8110/healthz >/dev/null || { echo "API not healthy"; "${compose[@]}" logs --tail 30 api; exit 1; }
current=$(grep -s '^BACKEND_HOST=' "$here/.env" | cut -d= -f2- | tr -d "\r\"'" || true)
if [ "$current" != "$host" ]; then
  grep -v '^BACKEND_HOST=' "$here/.env" > "$here/.env.tmp"; echo "BACKEND_HOST=$host" >> "$here/.env.tmp"; mv "$here/.env.tmp" "$here/.env"
  bash "$here/deploy/push_netlify.sh"   # main site: 0 failed of 120 searches vs 40 on Vercel (30/11)
  bash "$here/deploy/push_vercel.sh" || echo "vercel redeploy failed (the Netlify site is the main one)"
fi
echo "site: https://imgsearch-nhat.netlify.app (also https://imgsearch-one.vercel.app)"
