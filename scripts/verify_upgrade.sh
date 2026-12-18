#!/bin/sh
# Linux release gate. Use only the scripted event example and a disposable home.
set -eu
base=$(mktemp -d)
trap 'rm -rf "$base"' EXIT
python=$(uv python find --system 3.12)
export HOME="$base" UV_TOOL_DIR="$base/tools" UV_TOOL_BIN_DIR="$base/bin"
export FACTORY_HOME="$base/history" UV_OFFLINE=1 PATH="$base/bin:$(dirname "$python"):$PATH"
tar -xzf dist/*-offline-*.tar.gz -C "$base"
bundle="$base/software-factory-offline"
uv tool install --python "$python" --no-cache --no-index --find-links "$bundle/wheels" "${1:-previous}"/*.whl
cp -R examples/events "$base/events"
cd "$base"
sh events/setup.sh
factory run --repo "$base/events/.demo" --task "$base/events/task.toml" --demo
factory status --json > before.json
id=$("$python" -c 'import json; run, = json.load(open("before.json")); assert run["status"]=="passed"; print(run["run_id"])')
find "$FACTORY_HOME" -type f -exec sha256sum {} + > state.sha
"$bundle/install.sh" --upgrade
sha256sum --quiet -c state.sha
factory status --json > after.json
cmp before.json after.json
factory replay "$id"
factory update --rollback
factory status --json > rollback.json
cmp before.json rollback.json
