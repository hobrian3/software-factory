# Software Factory offline installation and upgrades

This archive installs the user-level `factory` command and synchronizes six packaged
Codex skills. It contains all Python runtime dependencies. Docker images, application
dependencies and model providers are separate. No administrator access is required.

## Before disconnecting

Install uv (tested with 0.13.3) and native CPython 3.12. Keep that interpreter
available for rollback. Check `uv --version` and `uv python find --offline --system cpython@3.12`.
Use a native terminal on Apple Silicon. Linux requires x86_64 and glibc 2.17 or
newer. Intel Macs, Rosetta, musl and other Python versions are unsupported by these
archives. The parent of the uv tools directory must be writable and on the same
filesystem as the tool. The standard wheel remains available separately.

Download the platform archive and SHA256SUMS from a trusted release source. Check
the archive hash against the matching line using `shasum -a 256` on macOS or
`sha256sum` on Linux. Extract into a new directory and run the following commands
from `software-factory-offline`.

## First installation

```sh
./install.sh --verify
./install.sh
"$(uv tool dir --bin)/factory" --help
```

Add the directory printed by `uv tool dir --bin` to PATH if necessary. The script
uses only local wheels and ignores the package cache. It leaves custom skill entries
in place. Check `factory skills list` for conflicts. Repeating installation verifies
the existing version and restores missing skill links.

## Upgrade and recovery

Stop workers, back up the state directory and keep the original Python installation.
Use the same account, HOME and uv tool directories. From the new archive, run

```sh
./install.sh --upgrade
./install.sh --verify
factory status
```

Older releases without the update command require this bootstrap step. Once installed,
use `factory update --offline PATH` with an extracted directory or a tar.gz next to
its trusted SHA256SUMS. To disable all release requests set `FACTORY_OFFLINE=1`.
Installing from this archive does not persist an offline setting.

Use `factory update --rollback` or `./install.sh --rollback` to restore one previous
tool environment. If a process was killed, rerun the installer from the same archive
to recover the pending change. A failed upgrade restores the prior environment.
Rollback leaves history, configuration and repository files in place. Verify a
known replay before restarting workers. Retain the archive for disconnected repairs.

## Connected maintenance

Run `factory update --check` to check for a stable release and `factory update` to
review and approve the download. Both standard uv tool and offline installations
use the platform archive for updates. Package index access is unnecessary.
Set `FACTORY_UPDATE_CHECK=1` to enable background discovery at most once per 24 hours.
Set `FACTORY_UPDATE_SOURCE` to the approved HTTPS release metadata endpoint for
an internal mirror. See the operator reference for the JSON contract.

The manifest lists the target, Python version, lock digest, packaged skill names,
wheel versions and hashes. LICENSES contains the bundled notices. The internal
SHA256SUMS checks the extracted files. A hash cannot authenticate an untrusted source.

The dashboard and HTTPS server ship with the install. Plain `factory ui` is loopback-only. LAN viewing needs an operator profile and a trusted certificate. Notifications require separate operator opt-in and a sender. Set `FACTORY_OFFLINE=1` to keep delivery results local. Stop the viewer and sender before upgrading.
