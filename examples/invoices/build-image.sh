#!/bin/sh
set -eu
cd "$(dirname "$0")"
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
uv pip install --python-version 3.12 --target "$context/deps" --require-hashes \
    --only-binary :all: -r requirements.lock
docker build --network=none -t invoices-check:local -f Dockerfile "$context"
