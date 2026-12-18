#!/bin/sh
set -eu
cd "$(dirname "$0")"
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
python=$(uv python find --no-config --system cpython@3.12) || {
    echo "Install uv and native CPython 3.12 before going offline." >&2
    exit 1
}
exec "$python" -IB installer.py "$@"
