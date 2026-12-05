"""Checks build_dataset's web files against manifest.json and prints the data
file names, one per line. Exits non-zero on any mismatch or unlisted .bin."""

import hashlib
import json
import os
import sys

web = sys.argv[1]
with open(os.path.join(web, "manifest.json")) as f:
    manifest = json.load(f)
entries = [manifest["hands"]] + manifest["scenarios"]
for e in entries:
    with open(os.path.join(web, e["file"]), "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != e["sha256"] or len(data) != e["bytes"]:
        sys.exit(f"{e['file']} doesn't match manifest.json")
listed = {e["file"] for e in entries}
extra = sorted(f for f in os.listdir(web) if f.endswith(".bin") and f not in listed)
if extra:
    sys.exit("files not in manifest.json: " + ", ".join(extra))
print("\n".join(sorted(listed)))
