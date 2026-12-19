# Final images and local findings

A passing development suite can miss a startup failure under the deployed UID. Use `verify-image` for a **standalone observation** of a prebuilt local image. Factory requires HEAD to resolve to an existing commit and records it as context. It cannot attest which revision or patch built that image. No image result satisfies candidate acceptance, changes a verdict or authorizes repair.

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

The checker resolves a tag or digest locally on every invocation and starts the immutable ID. It records a repository digest when unambiguous, separately from the local ID and platform. Exit 0 means ready, 1 means rejected and 2 means blocked. Check local image availability, platform, probe dependencies, Docker resource controls and numeric UID visibility for blocked checks. Engine UID translation may prevent verification. A container runtime error identifying a missing or non-executable entrypoint rejects the image. An ambiguous launch error blocks the check. Retain the CLI, both images, probe and private state for offline replay.

Replay reports `comparison` as `matched`, `different` or `insufficient_evidence`. For a service exit the verifier looks for a permission or missing-file diagnostic in the last 8 KiB of standard error. Only the observation category is stored. It describes application output and cannot establish root cause. When either exit lacks a distinct observation, equal exit codes and categories yield `insufficient_evidence` and `matches: false`. A different observation also returns `matches: false`. Replaying a rejection always exits 1 unless replay itself is blocked. Older reports remain inspectable. Incompatible verifier fingerprints block replay.

## Find the failure after restart

The normal home persists at `$XDG_STATE_HOME/software-factory` or `~/.local/state/software-factory`. An explicit `--out` takes precedence over `FACTORY_HOME`, which overrides that default. Use the same home for the CLI and worker. Tests and some demos intentionally choose temporary homes. Doctor reports the source and warns about likely temporary storage without printing the path. It cannot guarantee disk retention.

In a fresh shell, select the example home again. Set `failure` and `passing` to the two printed `img-` run IDs. The image finding ID is the failed run ID.

```sh
export FACTORY_HOME="${XDG_STATE_HOME:-$HOME/.local/state}/factory-image-example"
export FACTORY_OFFLINE=1
repo="$FACTORY_HOME/fixture/repo"
factory doctor --repo "$repo"
factory findings --repo "$repo"
factory findings "$failure" --repo "$repo"
factory inspect "$passing"
factory link-finding "$failure" --repo "$repo" --fix "$(git -C "$repo" rev-parse HEAD)" --regression final-image --confirm "$passing"
factory replay "$failure"
factory replay "$passing"
```

Doctor can report unrelated missing project prerequisites. Use the confirming run's full Git revision for `--fix`. The example tests both images at one HEAD. For a real correction, record a new check at the fix revision. A verified image link requires a later pass from the same repository with the same profile and verifier. It establishes the observed check result only. It never rewrites the original. A matching rejection still exits 1. Missing inputs block replay. Image runs are separate from the worker queue.

Repository identity hashes the resolved checkout root. Moving the checkout changes that identity. Findings project existing failures, including failed attempts before a successful retry. For a project failure, supply the original check name. Factory checks both replay manifests, the trusted profile and inputs, runtime identity and verifier compatibility. A different check or a whole-run pass cannot confirm it. Retain the manifests and their artifacts. The `correction.verification` field is `verified` for a supported match. Operator associations for external observations or failures without a specific check, including `run` for a whole run, are `unverified`. Existing links with missing or incompatible proof also display as `unverified`. The index uses a hash of the check name. The correction shows the check type and ID. Project check IDs end in the one-based attempt and check numbers. Follow the run ID with `factory inspect` for private details.

For an external observation, set `evidence_hash` to an opaque 64-character lowercase SHA-256 reference. Choose a fixed summary from `factory note-finding --help`.

```sh
factory note-finding permission-denied --repo "$repo" --evidence "$evidence_hash"
```

External observations are unconfirmed. Repeating the same note at the same revision or repeating a link is idempotent. Use synthetic profile values only. Never supply secrets, internal URLs, transcripts or customer data. Keep the SQLite database private. Factory does not search other homes, migrate pilot data, export annotations or use them for policy or repair.
