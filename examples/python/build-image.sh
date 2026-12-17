#!/bin/sh
# Build a local check image using the factory lockfile on Linux with Python 3.12.
set -eu
cd "$(dirname "$0")/../.."
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
uv export --locked --no-emit-project -o "$context/requirements.txt" >/dev/null
uv pip install --python-version 3.12 --target "$context/deps" --require-hashes -r "$context/requirements.txt"
docker build --network=none -t software-factory-python:local -f - "$context" <<'DOCKER'
FROM python:3.12-slim
COPY deps /deps
ENV PYTHONPATH=/app/src:/app:/deps PATH=/deps/bin:$PATH PYTHONDONTWRITEBYTECODE=1 RUFF_NO_CACHE=true HOME=/tmp
DOCKER
