#!/usr/bin/env bash
# Serving data (what search reads at run time, same list as deploy/push_data.sh) -> the Modal volume imgsearch-data,
# mounted at /data by deploy/modal_app.py. Re-run after the pipeline changed the data, then redeploy (or restart) the app.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
modal=(python -m modal)
"${modal[@]}" volume create imgsearch-data 2>/dev/null || true
for d in models/e5-small models/siglip2-base graph attributes current state external/wiki external/passages \
         external/wikidata external/admin_units external/catholic external/catalogs external/openpagerank.json; do
  echo "== $d"
  "${modal[@]}" volume put --force imgsearch-data "$here/db/$d" "/$d"
done
