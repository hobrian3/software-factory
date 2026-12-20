#!/bin/sh
# Keep imports on /app/src. The tests also need installed distribution metadata.
set -eu
cd "$(dirname "$0")/.."
sh examples/python/build-image.sh
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
uv build --wheel --out-dir "$context"
docker build -t software-factory-self:0.10.0 -f - "$context" <<'DOCKER'
FROM software-factory-python:local
RUN apt-get update && apt-get install -y --no-install-recommends git tini && rm -rf /var/lib/apt/lists/*
COPY *.whl /tmp/
RUN python -m zipfile -e /tmp/*.whl /tmp/package && mv /tmp/package/*.dist-info /deps/ && rm -rf /tmp/package /tmp/*.whl
DOCKER
