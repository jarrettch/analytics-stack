#!/bin/bash
# Collect the Lambda's code and Linux packages in build/, which Terraform zips.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf build
# manylinux2014 would silently pick a much older DuckDB.
uv pip install --quiet --target build --python-version 3.13 \
  --python-platform aarch64-manylinux_2_28 --only-binary :all: -r requirements.txt
cp handler.py requirements.txt ../../scripts/archive_player_props.py build/
find build -name __pycache__ -prune -exec rm -rf {} +
du -sh build
