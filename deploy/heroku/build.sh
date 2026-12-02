#!/usr/bin/env bash
# Stage what the API reads at run time, build the image, push it to Heroku and release it.
#   bash deploy/heroku/build.sh [--no-push]          (needs: heroku login, docker; app name in HEROKU_APP)
# Data list = deploy/push_hf.py DATA; models: only the ONNX files the query encoders load.
set -euo pipefail
here="$(cd "$(dirname "$0")/../.." && pwd)"
app="${HEROKU_APP:-img-search}"
stage="${STAGE:-$here/work/heroku_stage}"
rm -rf "$stage" && mkdir -p "$stage/data/models" "$stage/be" "$stage/fe"
cp "$here/deploy/heroku/Dockerfile" "$here/deploy/heroku/start.sh" "$stage/"
cp -r "$here/be/src" "$here/be/requirements.txt" "$stage/be/"
cp -r "$here/fe/web" "$stage/fe/"
for m in e5-small siglip2-base; do
  mkdir -p "$stage/data/models/$m" && cp -r "$here/db/models/$m/model.onnx" "$here/db/models/$m/tokenizer" \
    "$here/db/models/$m/export.json" "$stage/data/models/$m/"
  for extra in vision.onnx image_processor; do   # SigLIP2 image tower (embed/onnx_export_vision.py): image upload search
    [ -e "$here/db/models/$m/$extra" ] && cp -r "$here/db/models/$m/$extra" "$stage/data/models/$m/"
  done
done
for p in graph attributes current state external/wiki external/passages external/wikidata external/admin_units \
         external/catholic external/catalogs external/openpagerank.json; do
  [ -e "$here/db/$p" ] && mkdir -p "$stage/data/$(dirname "$p")" && cp -r "$here/db/$p" "$stage/data/$p"
done
find "$stage" -name __pycache__ -prune -exec rm -rf {} +
# Qdrant collections: copied from the local Qdrant (idle: nothing writes outside the pipeline run)
docker cp imgsearch-qdrant-1:/qdrant/storage "$stage/qdrant_storage"
docker build -t "registry.heroku.com/$app/web" "$stage"
[ "${1:-}" = "--no-push" ] && exit 0
# Heroku's registry refuses the OCI index + attestations `docker push` sends (Docker 29: "unsupported", 02/12):
# push from buildx with Docker v2 media types instead (layers come from the build cache, so this is quick)
heroku container:login
docker buildx build --platform linux/amd64 --provenance=false --sbom=false   --output "type=registry,name=registry.heroku.com/$app/web,oci-mediatypes=false" "$stage"
heroku container:release web -a "$app"
