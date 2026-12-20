# Managed Python and npm dependencies

Factory separates online preparation from offline execution. Start with the [mixed example](../examples/managed/README.md). Existing Python workflows need neither a machine profile nor Node.

## First installation

Use the approved [offline installer](reference.md#offline-installation) for your platform or bootstrap the reviewed wheel with the workstation's approved native [pip trust](https://pip.pypa.io/en/stable/topics/https-certificates/) or [uv trust](https://docs.astral.sh/uv/concepts/authentication/certificates/) and [index settings](https://docs.astral.sh/uv/concepts/indexes/). Factory cannot configure its own initial download. The general installer contains no project packages or Node runtime.

Provision the trusted base images through your approved Docker channel. Image pulls use [Docker host and daemon trust](https://docs.docker.com/engine/network/ca-certs/). The profile below does not change it. For a private registry, skip these public names and follow [Approved Docker bases](#approved-docker-bases). For approved direct pulls, use only the images needed for your projects.

```sh
docker pull python:3.12-slim
docker pull node:22-alpine
```

Preparation needs local images with repository digests and a local Docker BuildKit builder. The optional build probe also uses the Python image and host networking. Use a trusted local Docker daemon and restrict access to its cache and images.

## Operator settings

Create a private TOML file outside the target, task, provider context and Factory state. Keep it out of source control. Replace these placeholders. Omit unused tables and optional keys. Omit `ca_bundle` for system OpenSSL trust. A custom bundle replaces that trust and must contain PEM CA certificates only, up to 500 KiB.

```toml
[trust]
ca_bundle = "/path/to/approved-ca.pem"
use_https_proxy = false

[python]
index = "https://packages.example.com/simple/"
token_file = "/path/to/read-only-python-token"

[npm]
registry = "https://packages.example.com/npm/"
token_file = "/path/to/read-only-npm-token"

[npm.scopes]
"@internal" = "https://packages.example.com/private/"

[npm.scope_tokens]
"@internal" = "/path/to/read-only-scope-token"

# Synthetic pins. Replace both with independently approved values.
[docker.base_images]
"docker.io/library/python:3.12-slim" = "registry.example.com:5443/team/python@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
"docker.io/library/node:22-alpine" = "registry.example.com:5443/team/node@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
```

Use absolute paths to files supplied by your secret mechanism. Each optional file holds one read-only bearer token. The host sends it only to the corresponding HTTPS prefix during preparation. Mapped scopes do not inherit the default token. Other scopes use the default registry. Enable `use_https_proxy` only for an approved HTTP CONNECT proxy in `HTTPS_PROXY`. Proxy credentials may use Basic authentication. No ambient index, npm configuration or proxy is selected automatically.

Use plain HTTPS prefixes without user information, query strings, encoded paths or fragments. Redirects and alternate download hosts are refused. A registry serving artifacts outside its approved path is unsupported. Keep project files free of credentials and private machine settings. Standard npm locks contain resolved package URLs, so use only paths permitted in the repository. Treat locks, installed packages, local images, caches and run state as private.

### Python wheel directories

With only `index`, wheels must be under the index. For a repository with a separate artifact directory, replace the Python table in the **private operator profile** with the approved settings. Retain the existing token file if required.

```toml
[python]
index = "https://registry.example.com/repository/python/simple/"
artifact_prefixes = ["https://registry.example.com/repository/python/packages/"]
```

Discovery stays under the index. Factory resolves wheel links against the project page. For example, `../../packages/demo/` from `simple/demo/` resolves to `packages/demo/`. Each extra prefix must end in a slash and be a strict subdirectory of the same HTTPS repository containing `simple/`. Approving a directory also authorizes sending the Python bearer token there. Approve only required directories. Both pip and uv still require locked SHA-256 hashes.

## Approved Docker bases

Pass the same absolute `--operator` path across repositories. Omit the entire table for the original preloaded tags. With the table, list each needed base once. The short keys `python:3.12-slim` (pip and uv) and `node:22-alpine` (npm) also work. Python alone needs only the Python entry. Missing entries block preparation without public fallback. Project images, service probes and project Dockerfiles keep their own names. `--image` names the prepared output.

Get the exact repository and SHA-256 pin from the image approval owner or signed inventory. Use a lowercase dotted registry host or IPv4 address, optional port, repository path and 64 lowercase hex digits. Exclude URL schemes, credentials, tags and variables. These Factory defaults are tags. The operator approves content independently of a pull. A byte-preserving mirror keeps the digest at the same level. A rebuild needs separate approval.

Preload that exact reference outside Factory. A tag alone or the same digest under another path fails the local `RepoDigests` check. Docker may shorten official `docker.io/library/` references when it reports local digests. An index can select a different manifest per Linux engine architecture. Keep the approved index or single-manifest digest separate from Docker's local ID. Factory checks the selected manifest when Docker exposes descriptors. Classic Docker reports the repository digest, platform and local ID without that descriptor chain.

Use approved Docker credentials and configure engine and builder trust through your administrator. Package tokens, CA settings and pip, uv or npm configuration cannot authorize an image pull. Factory supplies the pinned `FROM` to the bundled Dockerfile frontend without an external syntax image. It issues no pull command. BuildKit may still contact the registry even with `--pull=false` and networking disabled for installation. Have infrastructure enforce approved egress, including mirrors and authentication endpoints.

Retain the prepared image and private records in `$XDG_STATE_HOME/software-factory/base-images` (default `~/.local/state/software-factory/base-images`). Records include the profile path. Keep this directory outside repositories and exports. To rotate, change the approved pin in the same profile, preload it and prepare each affected output again. Keep old images and records for replay. New work checks the preparation profile when present. Removing it permits offline use of the recorded approval. Missing evidence or a platform mismatch blocks execution.

## Review project inputs

Select a directory relative to the Git root, defaulting to the root. Review inputs before explicitly authorizing downloads. Discovery reads metadata only.

```sh
repo=$PWD
profile="$HOME/.config/software-factory/operator.toml"
factory onboard --repo "$repo" --project backend
factory onboard --repo "$repo" --project frontend
factory doctor --repo "$repo" --operator "$profile"
```

Doctor reports missing prepared images until preparation completes. Local checks leave connections untested. Remove conflicting project settings such as `.npmrc`, `pip.conf`, `uv.toml` or project-defined indexes from the selected tree and its ancestors within the repository before preparing.

- **Python** needs a complete `requirements.lock` with exact versions and SHA-256 hashes for every dependency. Use the format produced by a hashed requirements compile, with one `name==version` per entry and one or more `--hash=sha256:` values. Only prebuilt wheels from HTML Simple index pages under the approved prefix are supported. No source builds, markers, editable installs or direct URLs. Existing `uv.lock` and project manifests are preserved and bound when present. A native uv lock alone is insufficient.
- **npm** needs `package.json` and exactly one [version 2 or 3 lock](https://docs.npmjs.com/cli/v10/configuring-npm/package-lock-json/) named `package-lock.json` or `npm-shrinkwrap.json`. Use matching dependency declarations, registry tarballs at `<registry>/<package>/-/<file>.tgz` and SHA-512 integrity. Regenerate and review stale locks separately. Workspaces, pnpm, Yarn, aliases, overrides, bundled packages, Git and local links are unsupported. Packages requiring install hooks are unsupported.

## Prepare and verify

For example, commit this development profile as `.factory/config.toml` with the corresponding backend check and frontend scripts. Use an external approved verification profile for independent acceptance. Only select declared scripts among test, lint and build.

```toml
version = 1
[harness]
capabilities = ["commands"]

[[harness.commands]]
name = "service"
dependencies = "python"
cwd = "backend"
image = "factory-deps:service"
command = ["python", "check.py"]

[[harness.commands]]
name = "unit"
dependencies = "npm"
cwd = "frontend"
image = "factory-deps:ui"
command = ["npm", "run", "test"]

[[harness.commands]]
name = "assets"
dependencies = "npm"
cwd = "frontend"
image = "factory-deps:ui"
command = ["npm", "run", "build"]
```

Use unique local image names per project. Preparing again replaces the local name. Retain pinned images for replay.

```sh
factory prepare --operator "$profile" --repo "$repo" --project backend --tool pip --image factory-deps:service
factory prepare --operator "$profile" --repo "$repo" --project frontend --tool npm --image factory-deps:ui
factory doctor --repo "$repo" --operator "$profile" --connect
FACTORY_OFFLINE=1 factory verify --repo "$repo"
```

For uv substitute `--tool uv` on the backend command. Provide a trusted Linux executable on PATH matching the builder architecture. Preparation stages approved inputs and hash-checked artifacts in a clean directory. Each download is limited to 128 MiB. Credentials stay with the host downloader. [BuildKit secrets](https://docs.docker.com/build/building/secrets/) supply temporary CA and installer configuration. The fixed installation recipe runs with networking disabled. pip and uv use only staged wheels. npm seeds an isolated cache and runs [npm ci](https://docs.npmjs.com/cli/v10/commands/npm-ci/) with `--ignore-scripts --no-audit --no-fund --offline` and a temporary [strict TLS configuration](https://docs.npmjs.com/cli/v10/configuring-npm/npmrc/). There is no install fallback.

Keep the JSON receipt with its input digest, tool versions, OS, architecture and image ID. Checks use the pinned image and compare the reconstructed inputs before execution. Changed inputs require review and fresh preparation. A missing script or image blocks verification. npm runs only the selected script in a disposable copy with read-only dependencies. The existing 32 MiB temporary filesystem limits build output and project size. Use projects that fit and do not require writable dependencies. No credentials or registry connectivity are needed during verification, repair or replay.

## Troubleshooting and preparation history

- For `artifact_path_not_approved`, check the resolved wheel directory with the repository operator. Keep the index URL for discovery. Redirects, encoded paths and other repositories remain unsupported.
- Help for prepare, doctor and verify needs no writable installation or state. Factory readers, updates and rollbacks use the same Factory-owned `.software-factory.lock` in the uv tools directory, including v0.9.1 writers. The file survives replacement of the tool and is independent of home and state settings. If busy, let active commands finish. Never remove or replace an active lock.
- On first use Factory creates the file if missing. Before making a fresh uv installation read-only, run `factory status` with private state while the tools directory is writable, or have the installer provision the empty regular file. Readers only need read access to an existing lock. If it is missing on a read-only installation, protected commands block because a legacy writer could otherwise start concurrently. Do not change workstation permissions or uv's own locks.
- For `lock_rejected`, check the dependency lock before diagnosing registry access. Python requires exact versions and SHA-256 hashes. A `wheel_download_rejected` occurs after the Python lock passes validation.
- A parsed preparation writes one private SQLite row, including blocked and failed attempts before a delivery run exists. A new invocation gets a new ID. Internal retries share one attempt. Project IDs hash the local project location. Moving it changes that identifier. These records stay local and grant no acceptance or repair authority. Help and argument parsing errors produce no attempt. If history is unavailable, check that the absolute private state directory is writable and outside the repository. Factory preserves the preparation result without writing a fallback log.

Read attempts and reason counts after restarting the CLI with the same state setting.

```sh
state=${FACTORY_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/software-factory}
sqlite3 -readonly -header "$state/tasks.sqlite3" \
  'SELECT * FROM preparations ORDER BY timestamp;
   SELECT reason, count(*) AS attempts FROM preparations GROUP BY reason;'
```

## Managed Mac smoke test

This is a validation procedure for a managed Mac with a Linux Docker engine. The Linux tests use cached base images and a disposable TLS package registry. Corporate authentication, Rancher Desktop and Apple silicon remain unverified.

Start with a disposable committed Git fixture at `$repo` containing only the service command above, `backend/check.py` and an approved hashed lock. Set `$wheel` to the candidate wheel, `$wheelhouse` to its approved host dependencies and `$profile` to a private test profile using the full Python key above. Omit npm and Node. Use a private shell with tracing disabled. Keep all output local.

```sh
work=$(mktemp -d)
python3.12 -m venv "$work/env"
"$work/env/bin/python" -m pip install --no-index --find-links "$wheelhouse" "$wheel"
export PATH="$work/env/bin:$PATH" FACTORY_HOME="$work/runs" XDG_STATE_HOME="$work/state" FACTORY_UPDATE_CHECK=0
cp "$profile" "$work/operator.toml"
profile="$work/operator.toml"
docker version --format '{{.Server.Os}}/{{.Server.Arch}}'
base=$(python -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["docker"]["base_images"]["docker.io/library/python:3.12-slim"])' "$profile")
docker pull "$base"
docker image inspect "$base" --format '{{json .RepoDigests}} {{.Os}}/{{.Architecture}} {{.Id}}'
```

Authenticate first through approved Docker tooling. A registry API challenge only shows that the endpoint answered. Stop on TLS, authorization or pull errors and report them separately. Confirm the exact repository and digest appear together in the local list. Use a fresh fixture and output name. Doctor may exit 2 until the output exists.

```sh
factory doctor --repo "$repo" --operator "$profile"
factory prepare --repo "$repo" --operator "$profile" --project backend --tool pip --image factory-deps:service
factory doctor --repo "$repo" --operator "$profile" --connect
```

Expect a verified local digest. Check private builder records for metadata resolution and `FROM` at the approved pin. Check egress logs for any public lookup. Default doctor leaves connectivity untested. Optional `--connect` probes approved package HTTPS prefixes without credentials on the host and in a Python build using host networking (also requires Python for npm-only probes). It also tries the mapped Node base when needed. Protected package roots may deny probes. Docker pull access stays untested. A successful package request alone cannot prove builder access.

Disconnect registry access and set aside only the test copy. Use the printed run ID for each replay.

```sh
mv "$profile" "$work/operator.saved"
export FACTORY_OFFLINE=1
factory verify --repo "$repo"
factory replay "$run_id"
```

Expect a match. Change the disposable check to exit 1 and repeat both commands with the new run ID. Expect a matching failure. Keep the original CLI, images and state for runs with different harness fingerprints.

`FACTORY_OFFLINE=1`, `UV_OFFLINE=1`, `PIP_NO_INDEX=1` or `NPM_CONFIG_OFFLINE=true` block preparation and skip connectivity probes. Use `FACTORY_OFFLINE=1` for Factory-wide offline operation.
