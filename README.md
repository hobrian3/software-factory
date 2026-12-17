# Software Factory

A local-first software delivery harness that turns engineering tasks into independently verified, reviewable Git patches.

Software Factory runs a coding agent against a disposable copy of your repository, checks its work in Docker and returns failures to the agent for repair. You review the patch and decide whether to apply it. The factory never pushes, merges or deploys changes.

## How it works

```mermaid
flowchart TD
    A[Engineering task and committed HEAD] --> B[Isolated workspace]
    B --> C[Coding agent]
    C --> D[Independent verification]
    D --> E{Passed?}
    E -->|Yes| F[Patch and report for review]
    E -->|No| G{Retry available?}
    G -->|Yes| H[Return diagnostics to agent]
    H --> C
    G -->|No| I[Save failed run for review]
    C -->|Blocked| J[Save state and release worker]
    D -->|Blocked| J
    J --> K[Operator resolves blocker and resumes]
    K --> L[Restore last completed attempt]
    L --> C
```

For functional tasks, the factory first checks that the acceptance suite fails on the original commit. A candidate must pass that same suite and any configured project checks. Blocked tasks release the worker so independent work can continue.

## Quickstart

Use Linux with Python 3.12+, uv, Git and a local Docker Engine with cgroup v2. From the factory checkout, prepare the example once with network access.

```sh
uv sync --locked
docker pull python:3.12-slim
sh examples/events/setup.sh
```

Run the example offline with a private queue. The scripted demonstration needs no credentials.

```sh
demo_state=$(mktemp -d)
uv run --offline factory run --repo examples/events/.demo \
  --task examples/events/task.toml --demo --out "$demo_state"
uv run --offline factory status --out "$demo_state"
```

Expect **passed after 2 attempts**. The first proposal removes duplicates but accepts invalid events. The second fixes validation. Open `change.patch` and `report.json` in the printed run directory to review the changes and both attempts. To repeat the example, reuse `examples/events/.demo` and skip setup.

## Installation

Install the CLI for use across repositories. From the directory containing the factory checkout, run the following commands.

```sh
uv tool install ./software-factory
factory --help
```

If the shell cannot find `factory`, add the directory printed by `uv tool dir --bin` to your `PATH`.

## Usage

### Prepare and submit a task

From the target repository root, run `factory onboard --repo .` to inspect dependencies, CI and suggested checks. Add `--write` to create `.factory/config.toml` if absent. Review the presets before enabling them with `--project-checks`.

Start with the [example task](examples/events/task.toml), [verification profile](examples/events/verification.toml) and [acceptance tests](examples/events/acceptance/test_events.py). Keep the profile and tests outside the target. **The acceptance file runs on the host.** Review it before submission and use a trusted, locally cached image.

Normal runs require an authenticated Codex CLI and either `--agent codex` or `FACTORY_AGENT=codex`. For fixture-based tests, use `--demo` instead. An unconfigured run stops before submission.

```sh
factory run --repo . --task ../tasks/task.toml \
  --verification ../checks/verification.toml --agent codex
```

### Inspect and recover

| Command | Purpose |
| --- | --- |
| `factory status` | List runs newest first. Add `--json` for scripts. |
| `factory inspect RUN_ID` | Read the full JSON report, including attempts and diagnostics. |
| `factory replay RUN_ID` | Recheck the saved candidate without an agent and compare results as JSON. See [replay requirements](docs/architecture.md#replay). |
| `factory metrics` | View live, scripted and replay metrics separately. |
| `factory worker` | Drain queued tasks and exit when idle. |
| `factory resume RUN_ID` | Continue a blocked run after fixing its prerequisite. |

Both `run` and `resume` can process other queued tasks. Use `run --queue-only` to submit without starting work. Keep the same `FACTORY_HOME` or `--out` directory across commands. For the quickstart, append `--out "$demo_state"`.

Only **passed** identifies a verified patch. A **failed** run may retain a partial patch for diagnosis. Only **blocked** runs can resume. See the [recovery walkthrough](examples/events/README.md#blocked-task-walkthrough).

### Share a verified candidate

Create a [portable bundle](docs/architecture.md#execution-bundles) to replay without the original checkout or database. Add `--include-image` for an offline receiver with matching factory and verifier versions. Send the printed SHA-256 through a trusted channel.

```sh
factory bundle create RUN_ID --portable --include-image --output run.tar
factory bundle inspect run.tar
factory bundle verify run.tar --sha256 "$TRUSTED_SHA256"
factory replay --bundle run.tar --sha256 "$TRUSTED_SHA256"
```

## Codex integration

Review selected source and diagnostics before sharing them with Codex. Live calls may incur charges. Replay never calls a coding agent.

Run `factory skills install`, confirm with `factory skills list`, then open Codex in a project. The installer links the packaged skills into `~/.agents/skills` and preserves conflicting entries. Run `factory skills uninstall` before moving or removing the tool.

| Skill | Use it to |
| --- | --- |
| `$factory-onboard-repo` | Assess a repository and identify verification requirements. |
| `$factory-create-task` | Define one task and independent acceptance criteria. |
| `$factory-run` | Execute a task and collect its artifacts. |
| `$factory-triage` | Diagnose a failure or blocker. |
| `$factory-review` | Review the patch and replay checks independently. |
| `$factory-self-improve` | Turn a reproducible factory issue into a task for the factory itself. |

## Current limitations

- Execution uses committed Git HEAD. Uncommitted changes are excluded even when onboarding detects them.
- One worker runs per local state directory. There is no persistent background service.
- Independent acceptance uses a JSON command interface. Native pytest, unittest, Ruff and custom commands supplement it.
- Containers have no external network. Prepare dependencies in the image before running. Docker shares the host kernel, so use a trusted local host.

## Further documentation

- [Architecture, task contract and isolation](docs/architecture.md)
- [Example tasks and recovery](examples/events/README.md)
- [Changelog and upgrades](CHANGELOG.md) · [Roadmap](docs/roadmap.md)
- [Contributor guide](AGENTS.md) · [Apache-2.0 license](LICENSE)
