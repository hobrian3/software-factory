# Managed Python and npm dependencies

This local v0.8 preview separates online preparation from offline execution. Start with the [mixed example](../examples/managed/README.md). Existing Python workflows need neither a machine profile nor Node.

## First installation

Use the approved [offline installer](reference.md#offline-installation) for your platform or bootstrap the reviewed wheel with the workstation's approved native [pip trust](https://pip.pypa.io/en/stable/topics/https-certificates/) or [uv trust](https://docs.astral.sh/uv/concepts/authentication/certificates/) and [index settings](https://docs.astral.sh/uv/concepts/indexes/). Factory cannot configure its own initial download. The general installer contains no project packages or Node runtime.

Provision the trusted base images through your approved Docker channel. Image pulls use [Docker host and daemon trust](https://docs.docker.com/engine/network/ca-certs/). The profile below does not change it. For an approved direct pull, use only the images needed for your projects.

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
```

Use absolute paths to files supplied by your secret mechanism. Each optional file holds one read-only bearer token. The host sends it only to the corresponding HTTPS prefix during preparation. Mapped scopes do not inherit the default token. Other scopes use the default registry. Enable `use_https_proxy` only for an approved HTTP CONNECT proxy in `HTTPS_PROXY`. Proxy credentials may use Basic authentication. No ambient index, npm configuration or proxy is selected automatically.

Use plain HTTPS prefixes without user information, query strings, encoded paths or fragments. Redirects and alternate download hosts are refused. A registry serving artifacts outside its approved path is unsupported. Keep project files free of credentials and private machine settings. Standard npm locks contain resolved package URLs, so use only paths permitted in the repository. Treat locks, installed packages, local images, caches and run state as private.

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

## Workstation smoke test

On the approved machine, use the installed package and a local reviewed checkout. Run the commands above. Compare host and build results separately. The optional probes send unauthenticated registry GETs with a four-second socket timeout. Access denial may indicate a protected root even when authenticated package retrieval works. A missing build probe can indicate unavailable host networking. Docker pull connectivity stays untested by Factory. Test it separately through the approved Docker channel.

Disconnect registry access, then use the printed run ID and the same state directory.

```sh
FACTORY_OFFLINE=1 factory replay "$run_id"
```

Expect matching results. In a disposable copy make one required script exit 1 and confirm verification fails while the other checks still run. Restore it and repeat. Keep prepared dependencies local. Versioned harness evidence is private. Preserve the original CLI, images and state for historical runs with different harness fingerprints.

`FACTORY_OFFLINE=1`, `UV_OFFLINE=1`, `PIP_NO_INDEX=1` or `NPM_CONFIG_OFFLINE=true` block preparation and skip connectivity probes. Use `FACTORY_OFFLINE=1` for Factory-wide offline operation.
