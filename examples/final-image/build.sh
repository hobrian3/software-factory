#!/bin/sh
# Linux fixture only. Build into a fresh private directory outside the project.
set -eu
dir=$1
mkdir -m 700 "$dir"
base=python:3.12-slim
probe=$(docker image inspect --format '{{.Id}}' "$base")
platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$base")
cat > "$dir/check.toml" <<EOF
platform = "$platform"
uid = 10001
writable = ["/scratch"]
timeout_seconds = 5
probe_id = "$probe"
port = 8080
path = "/ready"
status = 200
field = "state"
value = "ok"
EOF
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
cp "$(command -v uv)" "$context/uv"
cp "$(dirname "$0")/service.py" "$context/"
cat > "$context/Dockerfile" <<'EOF'
FROM python:3.12-slim
COPY uv /usr/local/bin/uv
COPY service.py /service.py
ARG cache=/scratch/cache
ARG mode=ready
ARG uid=10001
ENV MODE=$mode UV_CACHE_DIR=$cache HOME=/scratch
USER $uid
ENTRYPOINT ["uv","run","--offline","--no-project","--no-python-downloads","--python","/usr/local/bin/python","--","python","-I","/service.py"]
EOF
for variant in broken fixed ${CONTROLS:-}; do
    case $variant in
        broken) arg=cache=/root/cache ;;
        fixed) arg=mode=ready ;;
        root) arg=uid=0 ;;
        exit|wrong|slow) arg=mode=$variant ;;
        *) exit 2 ;;
    esac
    docker build --pull=false --network=none --provenance=false --build-arg "$arg" --iidfile "$dir/$variant" "$context"
done
