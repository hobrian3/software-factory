# Adopt FactoryLight in an existing repository

For GitHub pull requests, use [Actions onboarding](downstream.md#start-with-read-only-verification). This guide covers local checks.

Choose one rule that your project must enforce. Write down a boundary input and the expected result before you edit the code.
For example, a shipping fee applies at `$49.99` but not at `$50`. Keep those cases outside the editable checkout.

Already installed? [Preview the repository](#inspect-a-committed-python-repository), then [check the rule independently](#keep-independent-acceptance-separate) against the same edits.
You need neither a model account nor a GitHub token. This procedure does not authorize publication, merging or deployment.

## Installation

The [v0.23.0 release](https://github.com/hobrian3/factorylight/releases/tag/v0.23.0)
was published on 2027-01-01 from
`99049acfbebff3d394c6aa995bbb2283d5034273`.

Use Python 3.12+, uv, Git and a POSIX host for a standard installation.
Verification also needs a local Linux Docker daemon with resource controls.
Check the [tested environments and workstation requirements](reference.md#workstation-checks).
A successful installer does not prove Docker or application compatibility.

**Disconnected:** Skip the wheel commands. Use the matching [offline installation bundle](reference.md#offline-installation) and [transfer the repository, trusted checks and images](reference.md#offline-verification). Keep both offline flags set. Resume at [repository inspection](#inspect-a-committed-python-repository). Use only a complete local checkout without lazy fetches or network hooks.

**Connected:** Download the wheel and checksums from the same release into a fresh directory.
This command downloads public files. It does not execute project code.

```sh
mkdir factorylight-0.23.0
cd factorylight-0.23.0
curl -fL https://github.com/hobrian3/factorylight/releases/download/v0.23.0/SHA256SUMS -o SHA256SUMS
curl -fL https://github.com/hobrian3/factorylight/releases/download/v0.23.0/software_factory-0.23.0-py3-none-any.whl -o software_factory-0.23.0-py3-none-any.whl
```

Confirm the wheel entry below against the trusted release record.
Stop on a missing entry or mismatch before installation.

```sh
(
  set -eu
  entry='997a3d63ac2f1bd02230e0509a1d2a088c03c7ea4517aee7c5285514f8be7d9c  software_factory-0.23.0-py3-none-any.whl'
  grep -Fx "$entry" SHA256SUMS > wheel.sha256
  if command -v sha256sum >/dev/null; then
    sha256sum -c wheel.sha256
  else
    shasum -a 256 -c wheel.sha256
  fi
)
```

Only after verification, install with your approved package index and trust settings.
The wheel does not contain its dependencies.

```sh
uv tool install ./software_factory-0.23.0-py3-none-any.whl
export PATH="$(uv tool dir --bin):$PATH"
factory --help
factory onboard --help
```

For an existing installation, use [upgrades and rollback](reference.md#upgrades-and-rollback).
Keep the prior installation, private state and images when historical replay matters.
Skills are optional. Install their links explicitly with `factory skills install`.

| Published v0.23.0 asset | SHA-256 |
| --- | --- |
| `software_factory-0.23.0-py3-none-any.whl` | `997a3d63ac2f1bd02230e0509a1d2a088c03c7ea4517aee7c5285514f8be7d9c` |
| `software_factory-0.23.0.tar.gz` | `0793db6f0664d2b512fa46335ba43739853ee4f1e91f92643bf0163b021878fd` |
| `software-factory-0.23.0-offline-linux-amd64.tar.gz` | `b79545163eee02ac9557c81b202bade48ddd5297c6607f7c598a0bb7fbe51011` |
| `software-factory-0.23.0-offline-macos-arm64.tar.gz` | `11eb0be0d8e26c0f6eb40493b66ced8ccd3b4bc4efc21c34eca41bb0f9cf568b` |

### Matching source

For v0.23.0 scripts or a source installation, review this checkout outside the candidate repository:

```sh
git clone https://github.com/hobrian3/factorylight.git
cd factorylight
git checkout --detach 99049acfbebff3d394c6aa995bbb2283d5034273
```

If you need a source installation instead of the wheel, install from that reviewed checkout:

```sh
uv tool install .
export PATH="$(uv tool dir --bin):$PATH"
factory --help
```
Use [development setup](development.md#set-up-a-laptop) to work on FactoryLight itself.

## Inspect a committed Python repository

Start from its Git root with a clean, committed baseline.
Keep secrets and private acceptance files outside the checkout.
Use a child shell and a fresh private state directory outside every target.
The following example uses your existing repository, not the FactoryLight source tree.
Keep this shell until you finish the guide. It preserves your previous environment on exit.

```sh
sh
FACTORY_HOME=$(mktemp -d)
export FACTORY_HOME
factory onboard --repo .
```

The JSON report lists dependency files, locks, CI hints and suggested checks.
Discovery reads metadata. It does not install packages or execute project scripts.
Review `suggested_checks`, `commands` and `limitations` against the real project.
Discovery cannot establish that a suggested command supplies adequate acceptance.

For Python presets, provision `software-factory-python:local` through your trusted image process.
Only on a connected preparation host, use the [reviewed source script](../scripts/build-python-image.sh) to build that image.
Run it from the FactoryLight source checkout, not from the target repository.
It needs the approved Python base image and package access during the build.
A project with additional imports needs its own image or [managed preparation](managed-dependencies.md).
Host-installed packages are unavailable inside verification containers.

After review, create the missing configuration explicitly:

```sh
factory onboard --repo . --write
git diff -- .factory/config.toml
git status --short
```

Normal onboarding creates only `.factory/config.toml` with suggested Python presets.
It never overwrites an existing file. An empty `checks = []` cannot verify edits.
Review untracked content with your editor because `git diff` omits new files.
Select only supported presets: `pytest`, `unittest`, `ruff-check` and `ruff-format`.
Have the maintainer review and commit the settings before verification.
Do not create a replacement GitHub workflow for local checks.

```sh
factory doctor --repo .
factory verify --repo . --json
```

Doctor prints JSON without a `--json` option.
Inspect `environment_ready`, `configuration`, `verification_ready`, `issues` and `scope`.
Exit 0 means prerequisites are ready. Exit 2 means configuration or prerequisites need attention.
Doctor does not run project tests or prove application imports work.

Verify snapshots current tracked edits and nonignored untracked regular files.
It runs checks in containers, not on the host. It stores private evidence under `FACTORY_HOME`.
Exit 0 means the selected checks passed. Exit 1 means checks failed or hidden edits were detected.
Exit 2 means verification was unavailable. Read the JSON result and stderr with the exit status.
A clean baseline pass does not establish that a later change satisfies a requirement.
Use the [first-change tutorial](getting-started.md) for a synthetic failure and repair.

## Keep independent acceptance separate

Project tests provide development feedback. They do not become independent acceptance because they pass.
Keep maintainer-owned expected results and thresholds outside the agent's write scope.
Use a trusted external version 1 profile with data or browser acceptance for independent tasks.
The [events profile](../examples/events/data.toml) shows data and command checks.
The [browser profile](../examples/annotations/verification.toml) shows a different acceptance capability.
Do not copy their expected results into a real application's contract.

Leave your edits unchanged between runs. For an already reviewed external profile, use its absolute path:

```sh
factory doctor --repo . --verification /absolute/private/verification.toml
factory verify --repo . --verification /absolute/private/verification.toml --json
```

Resolve referenced fixture paths relative to the profile directory.
Provision every referenced image and application dependency before verification.
Commands-only external profiles provide development feedback, not independent functional acceptance.
A reviewer must approve the specification, cases, boundaries and regression cases separately.
For ordinary PR CI, commit a separate approved data-only `.factory/ci.toml` and JSON fixture.
That restricted CI format is not a substitute for the full local profile.
Follow [ordinary PR verification](downstream.md), not the controller pilot, for that next step.

## Match the repository to supported checks

| Repository or requirement | Next action and limit |
| --- | --- |
| Python with presets | Review discovery and provision the preset image. Extra imports need an application image. |
| Node | Discovery suggests package scripts. It does not generate Node checks or install Node. Use a versioned command profile. |
| Locked npm or Python | Use [managed dependencies](managed-dependencies.md). Preparation is explicit and separate from offline checks. |
| Mixed repository or subproject | Inspect with `factory onboard --repo . --project backend`. Use versioned commands with `cwd`. Subproject `--write` is rejected. |
| Browser | Provision the [browser image and trusted checks](reference.md#browser-checks). Browser acceptance does not fit the ordinary downstream data-only job. |
| Private dependencies | Keep registry tokens, CA paths and operator settings outside the checkout. Use [private preparation settings](managed-dependencies.md#operator-settings). |
| Unsupported package manager or install hook | Keep existing CI. Managed preparation does not support pnpm, Yarn, npm workspaces or install hooks. |
| Production or external evidence | Use separately approved evidence and review. A local pass grants no deployment or merge permission. |

## Assign ownership before automation

| Input or state | Owner and location | Candidate authority |
| --- | --- | --- |
| Application source and project tests | Repository maintainers, in the target | Only explicitly allowed paths |
| `AGENTS.md` and repository rules | Maintainers, reviewed repository history | Context is not permission to change rules |
| `.factory/config.toml` | Maintainers, committed target | No acceptance authority from candidate edits |
| Independent profile, cases and thresholds | Acceptance owner, outside target or protected base | Read only when approved as context, never writable acceptance |
| `.factory/ci.toml` and JSON cases | Acceptance owner, reviewed base Git blobs | PR edits cannot replace the current run's approved inputs |
| `.factory/maintenance.toml` | Maintainers, approved base | Maps documentation, interfaces, examples and boundaries. Findings grant no cleanup authority. |
| `.factory/decisions.toml` | Policy owner, approved base | Conditions for issue actions. Separate private grants still control actions. |
| `.factory/merge.toml` | Automation owner, protected base | Controller policy. Starts in report mode, not merge authority. |
| `.github/workflows/factorylight-pr.yml` and optional `factorylight-reconcile.yml` | Automation owner, reviewed repository history | Reviewed pins and permissions. Do not alter these from candidate content. |
| Operator trust and dependency profile, such as `~/.config/software-factory/operator.toml` | Workstation operator, private external file selected with `--operator` | Never include credentials or machine paths in provider context |
| Issue delivery policy and approvals | Operator, private mode-0600 policy outside target | No policy or approval edits |
| `~/.config/software-factory/github.toml` and checkout-scoped GitHub approvals | Operator, private settings and approvals | No authority from labels or agent responses alone |
| Run history, receipts and SQLite state | Operator, external `FACTORY_HOME` | Preserve for inspection and recovery |
| App key and environment restrictions | Repository owner, restricted GitHub environment | Never pass to PR verification or candidate code |

Keep independent state homes from controlling the same target writer.
Do not delete receipts or loosen checks to clear a hold.
For a failed readiness check, inspect its `issues` before you change settings.
For a failed verification, inspect the check and fix the application or its environment.
If the acceptance contract is wrong, request separate maintainer review.
For rollback, stop workers and preserve evidence before you restore reviewed configuration.

## Choose the next level

Use the [eight automation levels](github-delivery.md#choose-an-automation-level)
to choose the minimum authority for your goal.
Start with local verification or read-only PR CI.
The [GitHub qualification pilot](downstream-pilot.md) remains blocked on protection evidence. Keep automatic merging off.
No example in this guide authorizes an external write or a paid model call.

## Finish or roll back the pilot

Inspect the saved run before changing settings. Use `factory inspect RUN_ID`, `factory diff RUN_ID` and `factory replay RUN_ID`.
A matching replay can reproduce a failure and exit 1. Preserve the original runtime and images for replay.
Record the state path, then leave the child shell to restore your previous environment.

```sh
printf 'Keep private evidence at %s\n' "$FACTORY_HOME"
exit
```

Keep your application repository. Do not delete existing settings or shared state.
If you discontinue the pilot, review a separate change that removes only the configuration you added.
Delete the recorded temporary state directory only when its evidence is no longer required.
For GitHub CI removal, follow the [downstream rollback](downstream.md#troubleshoot-and-migrate).
