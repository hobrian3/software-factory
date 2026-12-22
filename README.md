# Software Factory

Use [model-free verification](docs/reference.md#portable-verification) from any editor. Optional [Pi review](docs/reference.md#local-issue-review-with-pi) stays local.
Use optional [repository maintenance](docs/reference.md#maintenance) to check mapped defaults, guides and complexity changes.


Software Factory is a local CLI for checking a Git change before you accept it. It runs checks in a disposable checkout and keeps the patch, results and inputs together so you can reproduce a failure later.

Write the change yourself, use Codex or GitHub Copilot directly, or delegate a task to either CLI. The same checks decide whether the candidate passes. You decide what to apply. [GitHub draft PRs](docs/reference.md#github-draft-prs) require explicit per-checkout or per-run authorization. Factory never merges or deploys.

**[Verify your first Python change](docs/getting-started.md)** · [Try the credential-free demo](#run-the-demo) · [Troubleshooting](docs/reference.md#troubleshooting)

Use `factory worker --jobs 4 --per-repo 2` to [run independent work in parallel](docs/reference.md#parallel-execution), including disjoint tasks in one repository. The default remains serial. See [offline throughput measurements](benchmarks/README.md) for reproducible worker comparisons.
See [private improvement history](docs/reference.md#evidence-driven-improvements) for local triage, synthetic reproduction and approved self-development.


## Prerequisites

- **Host** — Python 3.12+ and Git with a committed target. The walkthrough uses Linux x86_64 and uv. Metadata discovery works without Docker.
- **Verification** — a local Docker CLI and Linux engine with cgroup v1 or v2 and CPU, memory, swap and PID limits. Cache the matching images with the project's runtime and dependencies inside.
- **Optional** — provider CLIs and credentials for live calls, a browser image for browser checks, or BuildKit and preloaded [managed Python and Node bases](docs/managed-dependencies.md#approved-docker-bases) for dependency preparation. Private registry pins belong in your operator profile. [Standalone startup checks](docs/final-image.md) need a prebuilt service and a trusted local probe image.

[Check your workstation before installation](docs/reference.md#workstation-checks) · [Offline installation](docs/reference.md#offline-installation) · [Transfer check images](docs/reference.md#offline-verification)

```mermaid
flowchart LR
  Edits[Working tree] -->|verify| Copy[Disposable checkout]
  Head[Committed HEAD] -->|run| Patch[Agent or scripted patch] --> Copy
  Copy --> Checks[Isolated checks]
  Checks --> Evidence[Local report and diff]
  Evidence -->|replay| Checks
  Evidence --> Human[Developer decision]
```

## Install

[Install this checkout and prepare a check image](docs/getting-started.md#1-install-and-prepare-the-check-image). Use this checkout for cgroup v1 validation.

For a disconnected machine, use the [qualified offline installers](docs/reference.md#offline-installation).

## Use your own repository

From a Python target's Git root, preview suggested checks with `factory onboard --repo .`. Use `factory onboard --repo . --write` only to create a missing configuration. Review and commit the selected checks, then prepare their image from the Factory checkout. In the target, run

```sh
factory doctor --repo .
factory verify --repo .
```

Look for `verification_ready` in the first result and `development passed` in the second. [Follow the walkthrough](docs/getting-started.md) to see a real failure, correct it and replay the result. For independent acceptance, keep trusted checks outside the target.

<a id="quickstart"></a>

## Run the demo

From the **Factory checkout** in a fresh shell, [review the trusted host tests](examples/events/acceptance/test_events.py). Prepare the image and create the example repository. Rerunning setup reuses an unchanged copy. If setup detects local work, move that directory aside before retrying.

```sh
docker image inspect python:3.12-slim >/dev/null || docker pull python:3.12-slim
sh examples/events/setup.sh
export FACTORY_HOME="$(mktemp -d)"
factory run --demo --repo examples/events/.demo --task examples/events/task.toml
factory status
```

Expect a pass after two scripted attempts. The first patch mishandles invalid events. The second fixes them. Substitute the printed ID in `factory inspect RUN_ID`, `factory diff RUN_ID` and `factory replay RUN_ID`. Replay requires the recorded Python patch version, matching verifier and dependencies, original Git history and cached images. See [replay requirements](docs/architecture.md#replay). The example repository stays unchanged. Keep this shell for those commands, then unset `FACTORY_HOME` to return to normal state.

## Choose a workflow

For locked Python or npm projects, see [managed dependencies](docs/managed-dependencies.md) and the [mixed example](examples/managed/README.md). For independent checks against a Markdown feature spec, try the [two-requirement example](examples/spans/README.md).

Only `onboard --write` below writes target configuration. Commands can save private state outside the repository.

| Command | Input and purpose | Model |
| --- | --- | --- |
| `factory onboard` | Inspect current metadata. Optionally create project settings. | No |
| `factory doctor` | Check Git, Docker, committed configuration or an external profile and images. | No |
| `factory verify` | Test current working-tree edits against HEAD, including nonignored new files. | No |
| `factory review` | Review a working tree, committed range or saved patch. Leaves verification separate. | Live by default |
| `factory run` | Propose and check a patch from committed HEAD. | Live unless scripted with `--demo` |
| `factory inspect` | Read a saved run report. | No |
| `factory diff` | Print a saved patch. | No |
| `factory replay` | Reconstruct and recheck the recorded candidate. | No |
| `factory resume` | Continue a blocked delivery from saved inputs. | May reuse live providers |

Functional delivery needs a failing baseline. For behavior-preserving refactors, [verify and review your edits](docs/getting-started.md#everyday-workflows). Optional live review can incur charges even with scripted implementation.

[Operator reference](docs/reference.md) · [Architecture](docs/architecture.md) · [Examples and recovery](examples/events/README.md) · [Upgrades](docs/reference.md#upgrades-and-rollback) · [Changelog](CHANGELOG.md) · [Contributing](AGENTS.md) · [License](LICENSE)

## GitHub issue delivery

Start with `factory issues sync --repo .` and `factory issues list --repo .` for a read-only GitHub inbox. Follow the [one-time operator setup](docs/reference.md#github-issue-delivery) to authorize execution, publication and merge separately.

With a private policy, run `factory issues watch --repo . --policy "$policy" --interval 60`. A trusted maintainer labels an issue `factory` after its last edit. Codex handles all roles by default. The [private role policy](docs/reference.md#issue-agents) can select Codex or Copilot independently for planning, implementation and review. Factory isolates the work, verifies it against external checks, bounds repairs and requires independent review before opening a linked PR. Keep `merge = false` for human integration. Opt in to protected merging only after qualifying the repository’s checks and review rules.
