# Software Factory

Software Factory is a local CLI for checking a Git change before you accept it. It runs checks in a disposable checkout and keeps the patch, results and inputs together so you can reproduce a failure later.

Write the change yourself, use Codex or GitHub Copilot directly, or delegate a task to either CLI. The same checks decide whether the candidate passes. You decide what to apply. Factory never pushes, merges or deploys.

**[Verify your first Python change](docs/getting-started.md)** · [Try the credential-free demo](#run-the-demo) · [Troubleshooting](docs/reference.md#troubleshooting)

**Local v0.8 preview** · [Prepare locked Python and npm dependencies](docs/managed-dependencies.md) from approved HTTPS registries. [Run the mixed example](examples/managed/README.md) with synthetic credentials and a local CA.

**Local v0.7 preview** · [Deliver a Markdown feature spec](examples/spans/README.md) with two independent checks, a rejected partial fix and a model-free replay. Use the wheel built from this checkout for this example.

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

For the walkthrough and demo, use Linux, Git, Python 3.12+, uv and a local Linux Docker Engine with cgroup v2. Verification needs the project dependencies **inside the check image**. Only live model calls require provider credentials.

| Choose | Platform and prerequisites | Installation |
| --- | --- | --- |
| Published v0.6.0 wheel | Python 3.12+, uv and an approved package index | [Release wheel](docs/reference.md#published-v060-installer) |
| Published v0.6.0 offline CLI | Native Apple Silicon, CPython 3.12 and uv | [Verified Mac archive](docs/reference.md#published-v060-installer) |
| Reviewed v0.6.1 checkout | Python 3.12+ and uv, Linux for this walkthrough | [Install this revision](docs/getting-started.md#1-install-and-prepare-the-check-image) |
| v0.6.1 offline candidates | Linux x86_64 or Apple Silicon, native CPython 3.12 and uv | [Pre-release targets](docs/reference.md#v061-release-targets) |

For disconnected verification, [prepare and transfer Docker images](docs/reference.md#offline-verification) separately. The [invoice project](examples/invoices/README.md) shows how to include application dependencies.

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
docker pull python:3.12-slim
sh examples/events/setup.sh
export FACTORY_HOME="$(mktemp -d)"
factory run --demo --repo examples/events/.demo --task examples/events/task.toml
factory status
```

Expect a pass after two scripted attempts. The first patch mishandles invalid events. The second fixes them. Substitute the printed ID in `factory inspect RUN_ID`, `factory diff RUN_ID` and `factory replay RUN_ID`. Replay requires the recorded Python patch version, matching verifier and dependencies, original Git history and cached images. See [replay requirements](docs/architecture.md#replay). The example repository stays unchanged. Keep this shell for those commands, then unset `FACTORY_HOME` to return to normal state.

## Choose a workflow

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
