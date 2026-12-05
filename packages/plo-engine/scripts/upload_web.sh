#!/bin/sh
# Uploads build_dataset's web files to Vercel Blob under plo5/<dataset version>/.
#
#   BLOB_READ_WRITE_TOKEN=... scripts/upload_web.sh ~/plo5-data/<version>/dataset/web
#
# Each dataset version is uploaded once and never changed: the CLI refuses to
# overwrite an existing path, so a fix means a new dataset version. Every file
# is checked against manifest.json before anything is sent, and the manifest
# goes last, so a half-finished upload has no manifest and the page won't load it.
set -eu

WEB=${1:?usage: upload_web.sh WEB_DIR}
: "${BLOB_READ_WRITE_TOKEN:?set BLOB_READ_WRITE_TOKEN to the read-write token of the Blob store}"
MANIFEST="$WEB/manifest.json"

VERSION=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["dataset_version"])' "$MANIFEST")
FILES=$(python3 -I "$(dirname "$0")/check_web.py" "$WEB")

echo "uploading dataset $VERSION ($(echo "$FILES" | wc -l | tr -d ' ') data files + manifest)"
for f in $FILES manifest.json; do
  vercel blob put "$WEB/$f" --pathname "plo5/$VERSION/$f" --multipart false --rw-token "$BLOB_READ_WRITE_TOKEN"
done
echo "done: set BLOB_BASE in apps/visualize-ev/app/poker/dataset.ts to the store's public URL"
