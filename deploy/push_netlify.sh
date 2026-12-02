#!/usr/bin/env bash
# Frontend -> Netlify (same pages as deploy/push_vercel.sh); _redirects proxies /api and /images to the API (/search is the search page)
# (BACKEND_HOST in .env, the tunnel), so the session cookie and CSRF checks work as on one origin.
#   deploy/push_netlify.sh        (needs `npx netlify-cli login` once; the site is created on the first run)
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
val() { [ -n "${!1:-}" ] && echo "${!1}" || grep -s "^$1=" "$here/.env" | cut -d= -f2- | tr -d "\r\"'" || true; }
NETLIFY_AUTH_TOKEN=$(val NETLIFY_AUTH_TOKEN); export NETLIFY_AUTH_TOKEN   # personal access token (the CLI login crashed here)
backup=$(val BACKEND_HOST); [ -n "$backup" ] || { echo "set BACKEND_HOST in .env"; exit 1; }   # tunnel to this machine
# main server (01/12: Heroku); /b/... always goes to the backup here, fe/src/services/api.js switches on 502/503/504
backend=$(val PRIMARY_HOST); backend=${backend:-$backup}
tmp=$(mktemp -d); out="$tmp/site"; mkdir "$out"
trap 'rm -rf "$tmp"' EXIT
(cd "$here/fe/web" && tar cf - --exclude=assets --exclude='*.html' --exclude=vercel.json .) | (cd "$out" && tar xf -)
(cd "$here/fe" && VITE_API_BASE_URL= VITE_BACKUP_PREFIX=/b npx vite build --outDir "$out" --emptyOutDir false) >/dev/null
cp "$out/index.html" "$out/login.html"; cp "$out/index.html" "$out/admin.html"
cat > "$out/_redirects" <<EOF
/api/*        https://$backend/api/:splat     200
/images/*     https://$backend/images/:splat  200
/admin/reload https://$backend/admin/reload   200
/healthz      https://$backend/healthz        200
/b/api/*      https://$backup/api/:splat      200
/b/images/*   https://$backup/images/:splat   200
/b/healthz    https://$backup/healthz         200
/static/*     /:splat                         200
/login        /login.html                     200
/admin        /admin.html                     200
/search       /index.html                     200
EOF
dir=$(command -v cygpath >/dev/null && cygpath -w "$out" || echo "$out")
site=$(val NETLIFY_SITE_ID)
if [ -z "$site" ]; then
  site=$(npx --yes netlify-cli@latest sites:create --name imgsearch-nhat --disable-linking --json | python -c "import sys,json;print(json.load(sys.stdin)['id'])")
  printf '\nNETLIFY_SITE_ID=%s\n' "$site" >> "$here/.env"   # leading newline: .env may not end with one
fi
npx --yes netlify-cli@latest deploy --prod --dir "$dir" --site "$site" --no-build
