# Software Factory

A local-first software delivery harness that turns engineering tasks into independently verified, reviewable Git patches.

Software Factory runs a coding agent against a disposable copy of your repository, checks its work in Docker and returns failures to the agent for repair. You review the patch and decide whether to apply it. The factory never pushes, merges or deploys changes.

## How it works

```mermaid
flowchart TD
    A[Engineering task and committed HEAD] --> B[Isolated workspace]
    B --> C[Coding agent]
    C --> D[Isolated commands, data or browser scenarios]
    M[Local edits or saved replay] --> D
    D --> N[Private evidence and results]
    N -->|Verify or replay| O[Report without generation]
    N -->|Delivery| E{Passed?}
    E -->|Yes| R{Review policy}
    R -->|Off, advisory or cleared| F[Patch and report for review]
    R -->|Blocking findings and budget| H
    R -->|Unresolved| J
    E -->|No| G{Retry available?}
    G -->|Yes| H[Return diagnostics to agent]
    H --> C
    G -->|No| I[Save failed run for review]
    C -->|Blocked| J[Save state and release worker]
    D -->|Blocked| J
    J --> K[Operator resolves blocker and resumes]
    K --> L[Restore saved candidate]
    L -->|Verification interrupted| D
    L -->|Verified| R
    L -->|Needs implementation| C
```

For functional tasks, the factory first checks that the acceptance suite fails on the original commit. A candidate must pass that same suite and any required project checks. Blocked tasks release the worker so independent work can continue.

## Installation

Use Linux with Python 3.12+, uv, Git and local Docker Engine with cgroup v2. From this checkout, install once with `uv tool install .`. If `factory` is missing from your shell, add the directory printed by `uv tool dir --bin` to your `PATH`.

### Updating the factory

Stop workers and back up the state directory first. Keep the previous wheel and dependency constraints for replay or rollback. From the reviewed new checkout run `uv tool install --force .`, then `factory status`. If you installed shared skills, run `factory skills sync`. Check a known replay before resuming work. [Upgrade and rollback details](docs/architecture.md#upgrade-and-rollback)

## Quickstart

From this checkout, prepare the example once. Only the image download needs network access.

```sh
docker pull python:3.12-slim
sh examples/events/setup.sh
```

Keep the same shell and state directory for the rest of the walkthrough. The scripted example needs no credentials.

```sh
export FACTORY_HOME=$(mktemp -d)
target=examples/events/.demo
factory run --demo --repo "$target" --task examples/events/task.toml
```

Expect **passed after 2 attempts**. The first proposal accepts invalid events. Use the printed ID with `factory inspect RUN_ID`, `factory diff RUN_ID` and `factory replay RUN_ID`. Review the patch before applying it yourself. The original example remains defective.

## Usage

### Onboard a repository

In your project, run `factory onboard --repo .` to preview the detected tooling. Add `--write` to create a missing `.factory/config.toml`. The generated file lists Python presets only. If it contains `checks = []`, select checks or supply a [versioned profile](docs/architecture.md#shared-checks). For presets, run `sh examples/python/build-image.sh` once from the factory checkout. Review and commit the approved configuration. Run `factory doctor --repo .` and `factory verify --repo .` from the project root.

### Verify local edits without AI

To try a trusted external profile against the quickstart example, run these commands from the factory checkout.

```sh
factory onboard --repo "$target"
factory verify --repo "$target" --task examples/events/task.toml --json
```

Expect exit 1 until you correct the example. Verification includes local edits in a disposable copy. For missing prerequisites run `factory doctor --repo "$target" --verification examples/events/verification.toml`.

### Optional browser checks

Build the image once with network access. Run setup only once.

```sh
docker build -t software-factory-browser:1.56 - < examples/annotations/Dockerfile
sh examples/annotations/setup.sh
factory doctor --repo examples/annotations/.demo --verification examples/annotations/verification.toml
factory run --demo --repo examples/annotations/.demo --task examples/annotations/task.toml --max-retries 1
```

Compare the two `attempts/NNN/verification.json` files and private `evidence/` directories. The first proposal saves to the wrong record, filters incorrectly, loses the selection on refresh and changes the button color. See [shared checks](docs/architecture.md#shared-checks) for configuration and privacy.

### Prepare and submit a task

Run from the target repository root. For legacy delivery profiles, append the reviewed presets with `--project-checks`.

Start with the [example task](examples/events/task.toml), [verification profile](examples/events/verification.toml) and [acceptance tests](examples/events/acceptance/test_events.py). Keep the profile and tests outside the target. **Legacy pytest acceptance runs on the host.** Review it before submission and use a trusted, locally cached image.

Choose a coding agent with `--agent codex`, `--agent copilot` or the equivalent `FACTORY_AGENT` setting. For fixture-based tests, use `--demo`. An unconfigured run stops before submission.

- **Codex** requires an authenticated Codex CLI.
- **GitHub Copilot** requires the [standalone CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli) on `PATH` and a [Copilot token](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli) supplied as `COPILOT_GITHUB_TOKEN` in the worker environment. The adapter uses a temporary home and ignores stored logins, `GH_TOKEN` and `GITHUB_TOKEN`. Keep credentials out of tasks and command arguments.

```sh
factory run --repo . --task ../tasks/task.toml \
  --verification ../checks/verification.toml --agent codex
```

### Independent review

Select the reviewer independently. This example requires both providers to be configured.

```sh
factory run --repo . --task ../tasks/task.toml \
  --verification ../checks/verification.toml --agent copilot --review advisory --review-agent codex
```

Use `--review-agent codex` (default) or `--review-agent copilot` with `run`, `review` or `eval review --live`.

Review defaults to `off`. Add `--review advisory` to record findings without repair, or `--review enforced` to require a completed, conclusive review and resolve critical or high findings within the existing retry budget. Use `--agent-model` and `--review-model` to select models separately.

**Enabling review requests a live reviewer even with scripted implementation** (`--demo`). For offline testing, pair `--demo` with `--review-fixtures DIR` and supply numbered review responses. See [review policy and data sent](docs/architecture.md#independent-review).

### Evaluate implementations, reviews and tests

| Command | Default behavior |
| --- | --- |
| `factory eval list` | List scenarios and benchmark configurations. |
| `factory eval run` | Validate all 11 defective/reference pairs in Docker. |
| `factory eval run --suite identifiers --tests test_generated.py` | Probe one pytest file against both implementations. Requires the [Python check image](examples/python/build-image.sh). |
| `factory eval review --suite regression --json` | Score an always-pass scripted reviewer. Use `--repeat 2` to check consistency. |
| `factory eval compare` | Print the one-scenario A–H pilot budget. Add `--demo` for scripted execution. |

Live evaluation requires `--live` and `--max-calls`. A single reviewer pass over the corpus requests 22 calls. [Scoring](docs/architecture.md#review-evaluation) and [benchmark controls](docs/architecture.md#implementation-benchmark) explain which results can be compared.

### Inspect and recover

| Command | Purpose |
| --- | --- |
| `factory status` | List runs newest first. Add `--json` for scripts. |
| `factory inspect RUN_ID` | Print attempts, deterministic results and recorded reviews as JSON without a model call. |
| `factory diff RUN_ID` | Inspect the saved patch without applying it. Check the run status first. |
| `factory review RUN_ID [--json]` | Request a fresh live advisory review of a saved verified patch. |
| `factory replay RUN_ID` | Recheck the saved candidate without an agent and compare results as JSON. See [replay requirements](docs/architecture.md#replay). |
| `factory metrics` | View live, scripted and replay metrics and compare implementations under `by_agent`. |
| `factory worker` | Drain queued tasks and exit when idle. |
| `factory resume RUN_ID` | Continue a blocked run after fixing its prerequisite. |

Both `run` and `resume` can process other queued tasks. Use `run --queue-only` to submit without starting work. Keep the same `FACTORY_HOME` or `--out` directory across commands.

Only **passed** identifies a verified patch. A **failed** run may retain a partial patch for diagnosis. Only **blocked** runs can resume. See the [recovery walkthrough](examples/events/README.md#blocked-task-walkthrough).

### Share a verified candidate

For a legacy delivery run, create a [portable bundle](docs/architecture.md#execution-bundles) to replay without the original checkout or database. Keep the matching installation for bundles created before a verifier change. Add `--include-image` for an offline receiver with matching factory and verifier versions. Send the printed SHA-256 through a trusted channel.

```sh
factory bundle create RUN_ID --portable --include-image --output run.tar
factory bundle inspect run.tar
factory bundle verify run.tar --sha256 "$TRUSTED_SHA256"
factory replay --bundle run.tar --sha256 "$TRUSTED_SHA256"
```

## Codex integration

Review selected source and diagnostics before sharing them with either provider. Live calls may incur charges. Replay never calls a coding agent.

Run `factory skills install`, confirm with `factory skills list`, then open Codex in a project. The installer links the packaged skills into `~/.agents/skills` and preserves conflicting entries. Use `factory skills sync` after upgrades to restore missing links. Keep custom skills in separate directories because editing a link edits the package. Run `factory skills uninstall` before moving or removing the tool.

| Skill | Use it to |
| --- | --- |
| `$factory-onboard-repo` | Assess a repository and identify verification requirements. |
| `$factory-create-task` | Define one task and independent acceptance criteria. |
| `$factory-run` | Execute a task and collect its artifacts. |
| `$factory-triage` | Diagnose a failure or blocker. |
| `$factory-review` | Review the patch and replay checks independently. |
| `$factory-self-improve` | Turn a reproducible factory issue into a task for the factory itself. |

## Current limitations

**Design constraints**

- `factory run` pins the target’s committed Git HEAD at submission so generation, repair and replay share a reproducible baseline. Use `factory verify` to check uncommitted work without an agent.
- `factory verify` copies Git-reported edits and deletions plus nonignored untracked files. It uses current file contents even when a different version is staged. Verification stops with exit 1 if `assume-unchanged` or `skip-worktree` hides an edit. Inspect `git ls-files -v` for lowercase or `S` entries. Absent sparse-checkout paths retain their committed contents. Review `factory diff RUN_ID` to confirm what was tested.
- One worker drains each state directory’s queue and exits when idle. There is no persistent worker.

**Security boundaries**

- Local verification uses a committed development profile or a trusted external profile and rejects Git-reported edits under `.factory/`. Keep independent acceptance checks and approved baselines outside the target.
- Build or pull trusted images with dependencies in advance. Verification never pulls missing images. Containers have no external network access. Browser and service checks can reach the application over isolated loopback. Docker shares the host kernel.

**Acceptance and unsupported workflows**

- Browser acceptance uses Playwright with Chromium and needs no JSON command interface. Data checks send JSON to a command and compare its output with trusted examples. Legacy pytest acceptance also uses JSON commands and runs trusted tests on the host.
- Project commands alone provide development feedback. They cannot establish independent acceptance. Portable bundles support legacy delivery runs only.

**Replay compatibility**

Local replay needs saved state, the original repository and reachable revision, matching verifier code and cached runtime images. Browser replay also checks the Chromium version, Playwright version and viewport. Rendering differences can affect visual comparisons. See [replay requirements](docs/architecture.md#replay).

**Evidence limits** — Scripted tests validate orchestration. Live agent effectiveness, review accuracy and cost savings remain unverified.

## Further documentation

- [Architecture, task contract and isolation](docs/architecture.md)
- [Example tasks and recovery](examples/events/README.md)
- [Changelog and upgrades](CHANGELOG.md) · [Roadmap](docs/roadmap.md)
- [Contributor guide](AGENTS.md) · [Apache-2.0 license](LICENSE)
