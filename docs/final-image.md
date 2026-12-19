# Final images and local findings

A passing development suite can miss a startup failure under the deployed UID. Use `verify-image` for a **standalone observation** of a prebuilt local image. Factory records HEAD as context. It cannot attest which revision or patch built that image. No image result satisfies candidate acceptance, changes a verdict or authorizes repair.

## Run the synthetic example

From this source checkout with the candidate CLI on PATH, use Linux, Git, a local Linux engine, BuildKit, a cached `python:3.12-slim` and a trusted Linux uv executable matching the engine architecture. Keep public egress disabled. The example builds two local images without a project mount or package download. It writes a trusted profile and image IDs outside the repository.

```sh
export FACTORY_HOME="${XDG_STATE_HOME:-$HOME/.local/state}/factory-image-example"
lab="$FACTORY_HOME/fixture"
mkdir -p -m 700 "$FACTORY_HOME"
sh examples/final-image/build.sh "$lab"
repo="$lab/repo"
git init -q "$repo"
cp examples/final-image/service.py "$repo/"
git -C "$repo" add service.py
git -C "$repo" -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm fixture
factory verify --repo "$repo" --verification "$PWD/examples/final-image/development.toml"
factory verify-image "$(cat "$lab/broken")" --verification "$lab/check.toml" --repo "$repo"
factory verify-image "$(cat "$lab/fixed")" --verification "$lab/check.toml" --repo "$repo"
```

Use a fresh fixture directory. Run the checks individually. The development HTTP check starts Python directly and passes. The first image check exits 1. The real uv entrypoint exits 2 trying to create `/root/cache` under UID 10001. The second changes only the cache setting to `/scratch/cache`. It should pass as UID 10001. The test independently asserts the permission diagnostic. A service exit alone cannot establish its cause in another application.

## Supply an external profile

Use the generated `check.toml` as a template. Set `platform` to the expected Linux OS/architecture, `uid` to a positive numeric UID and `writable` to up to eight absolute temporary directories. Each gets a private 32 MiB non-executable tmpfs. The image must declare that numeric user and contain its complete entrypoint, arguments, working directory and synthetic configuration. Named users, declared Docker volumes and external services such as a database are unsupported. No deployment overrides are applied.

Choose a trusted local probe image with Python 3 on PATH. Obtain its immutable `probe_id` with `docker image inspect --format '{{.Id}}' python:3.12-slim`. The service itself needs no probe tools. Set `port`, `path`, a 2xx `status`, a top-level JSON string `field` and expected string `value`. Use public synthetic values only. The probe polls HTTP on loopback for up to `timeout_seconds` (1–120), reads at most 64 KiB per response and requires another second of stable responses. No host port, external network, credentials, source mounts or Docker socket are supplied.

The checker resolves a tag or digest locally on every invocation and starts the immutable ID. It records a repository digest when unambiguous, separately from the local ID and platform. Exit 0 means ready, 1 means rejected and 2 means blocked. Check local image availability, platform, probe dependencies, Docker resource controls and numeric UID visibility for blocked checks. Engine UID translation may prevent verification. Retain the CLI, both images, probe and private state for offline replay.
