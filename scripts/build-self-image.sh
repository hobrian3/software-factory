#!/bin/sh
# Keep candidate imports on /app/src. Only distribution metadata comes from the wheel.
set -eu
cd "$(dirname "$0")/.."
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
if [ -n "${FACTORY_SELF_BASE:-}" ]; then
    # A preloaded trusted self image already contains Git, tini and locked dependencies.
    docker image inspect "$FACTORY_SELF_BASE" >/dev/null
    printf 'FROM %s\nRUN rm -rf /deps/software_factory-*.dist-info\n' "$FACTORY_SELF_BASE" > "$context/Dockerfile"
else
    sh scripts/build-python-image.sh
    cat > "$context/Dockerfile" <<'DOCKER'
FROM software-factory-python:local
RUN apt-get update && apt-get install -y --no-install-recommends git tini && rm -rf /var/lib/apt/lists/*
DOCKER
fi
uv build --wheel --out-dir "$context"
cat >> "$context/Dockerfile" <<'DOCKER'
COPY *.whl /tmp/
RUN python -m zipfile -e /tmp/*.whl /tmp/package && mv /tmp/package/*.dist-info /deps/ && rm -rf /tmp/package /tmp/*.whl
# Isolated worker children use python -I, which ignores PYTHONPATH.
RUN python -c 'import pathlib, site; (pathlib.Path(site.getsitepackages()[0]) / "factory.pth").write_text("/app/src\n/deps\n")'
ENV FACTORY_UPDATE_CHECK=0
DOCKER
# Tag the image with the version of the only wheel built above.
set -- "$context"/software_factory-*.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
version=${1##*/software_factory-}
docker build --pull=false -t "software-factory-self:${version%%-*}" "$context"
