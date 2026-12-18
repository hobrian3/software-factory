# Verify a Python src project with locked dependencies

[Invoice formatting](src/invoices.py) uses the third-party library `humanize`. The [test](tests/test_invoices.py) imports the module from `src/`. The [committed verification profile](.factory/config.toml) selects a project-specific image containing pytest and the application library.

## Build and verify

On Linux with uv, Python 3.12, Git, Docker and Factory installed, run from the **Software Factory root**. Build only reviewed inputs. The [build script](build-image.sh) stages hash-checked wheels from [requirements.lock](requirements.lock) into a temporary directory. The [Dockerfile](Dockerfile) inherits the Python check image and adds the staged dependencies without network access.

```sh
docker pull python:3.12-slim
sh examples/python/build-image.sh
sh examples/invoices/build-image.sh
lab="$(mktemp -d)"
export FACTORY_HOME="$lab/history"
cp -R examples/invoices "$lab/target"
cd "$lab/target"
git init -q
git add .
git commit -m "Invoice checks"
factory doctor --repo .
factory verify --repo .
```

Expect `pytest passed (exit 0)` and `development passed`. For disconnected machines use the [image transfer procedure](../../docs/reference.md#offline-verification).

## Diagnose a missing dependency

In the **disposable sample target only**, switch to the generic preset. It includes pytest but lacks `humanize`.

```sh
echo 'checks = ["pytest"]' >.factory/config.toml
git commit -am "Reproduce missing dependency"
factory doctor --repo .
factory verify --repo .
```

Doctor reports `"verification_ready": true` because the profile and image are available. Verification exits 1. The inner pytest process exits 2 during collection.

```text
pytest failed (exit 2)
  Import failure. Check the image dependencies and Python path.
```

Restore the project profile and verify again.

```sh
git restore --source HEAD~1 .factory/config.toml
git commit -am "Restore reviewed image"
factory verify --repo .
```

## Rebuild after changing dependencies

From the **target root**, edit [requirements.in](requirements.in) and regenerate the lock with your approved index. Review the full lock before building. Retain the previous image by ID for replay.

```sh
uv pip compile --generate-hashes --only-binary :all: --no-header requirements.in -o requirements.lock
git diff -- requirements.in requirements.lock
sh build-image.sh
factory doctor --repo .
factory verify --repo .
```

Commit the reviewed dependency files with the change. Keep independent acceptance profiles outside the target as described in [the walkthrough](../../docs/getting-started.md#5-add-independent-acceptance).
