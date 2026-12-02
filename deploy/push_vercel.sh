#!/usr/bin/env bash
# Frontend -> Vercel. The pages call the API on their own origin; vercel.json proxies /api, /search, /images
# to the Hugging Face Space, so the session cookie and CSRF checks work as when the API serves the pages.
#   deploy/push_vercel.sh            (needs `npx vercel login` once, or VERCEL_TOKEN)
# Reads from nhat/.env: VITE_SUPABASE_URL, VITE_SUPABASE_ANON_KEY (built into the pages) and BACKEND_HOST
# (e.g. nhatnhoem-imgsearch.hf.space). VITE_API_BASE_URL must stay empty here.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
val() { [ -n "${!1:-}" ] && echo "${!1}" || grep -s "^$1=" "$here/.env" | cut -d= -f2- | tr -d "\r\"'" || true; }
backend=$(val BACKEND_HOST); [ -n "$backend" ] || { echo "set BACKEND_HOST in .env"; exit 1; }
tmp=$(mktemp -d); out="$tmp/imgsearch"; mkdir "$out"   # folder name = Vercel project name
trap 'rm -rf "$tmp"' EXIT
# static files the pages use (fonts, showcase photos), without the API-served build
(cd "$here/fe/web" && tar cf - --exclude=assets --exclude='*.html' .) | (cd "$out" && tar xf -)
(cd "$here/fe" && VITE_API_BASE_URL= npx vite build --outDir "$out" --emptyOutDir false)
cp "$out/index.html" "$out/login.html"; cp "$out/index.html" "$out/admin.html"
sed -i "s/BACKEND_HOST/$backend/g" "$out/vercel.json"
token=$(val VERCEL_TOKEN)
# --cwd, not a path argument: on Windows the CLI misreads a /tmp path; the project is named after the folder
dir=$(command -v cygpath >/dev/null && cygpath -w "$out" || echo "$out")
npx --yes vercel@latest deploy --cwd "$dir" --prod --yes ${token:+--token "$token"}
