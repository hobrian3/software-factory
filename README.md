# Software Factory

Software Factory is a local CLI for verifying local edits, reviewing Git changes, and checking patches proposed by Codex or GitHub Copilot. For delivery tasks, it works in a disposable checkout and saves a Git patch and a report for you to review.

For a functional delivery, the same acceptance suite must fail on the original commit and pass with the patch. When a proposal fails a behavioral check, the factory can send diagnostics back to the agent for repair within the retry budget.

Your working tree stays untouched until you apply the patch. The factory never pushes, merges, or deploys.

For restricted networks, see [offline installation](docs/reference.md#offline-installation) and [updates](docs/reference.md#updates).

<a id="quickstart"></a>

## Run the demo

You'll need Linux, Python 3.12+, uv, Git, and local Docker Engine with cgroup v2. Start in a fresh shell at the root of the Software Factory checkout. This scripted demo needs no credentials.

Candidate code runs in Docker. The example uses a legacy pytest suite that runs on your host, so [review the tests](examples/events/acceptance/test_events.py) first.

```sh
uv tool install .
docker pull python:3.12-slim
sh examples/events/setup.sh

export FACTORY_HOME="$(mktemp -d)"
target=examples/events/.demo
factory run --demo --repo "$target" --task examples/events/task.toml
```

Expect **passed after 2 attempts**. The first proposal still accepts invalid events. The second fixes the bug.

In the same shell, replace `RUN_ID` with the ID printed by the demo.

```sh
factory inspect RUN_ID
factory diff RUN_ID
factory replay RUN_ID
```

`replay` checks the saved patch without calling a model. Checking the original example still fails because the patch hasn't been applied.

## Use your own repository

Open a fresh shell in your project root to return to your usual state directory.

### Check local edits without an agent

```sh
factory onboard --repo .
```

Review the detected tooling. Add `--write` to create a missing `.factory/config.toml`. Choose checks and prepare their images, then commit the approved configuration.

```sh
factory doctor --repo .
factory verify --repo .
```

`verify` includes uncommitted edits. Project checks alone provide development feedback. For independent acceptance, supply a trusted external profile.

### Ask an agent for a patch

`run` starts from committed `HEAD`. Adapt the [example task](examples/events/task.toml), [verification profile](examples/events/verification.toml), and [acceptance tests](examples/events/acceptance/test_events.py) for your project. Keep all three outside the target repository and adjust the paths below.

[Configure Codex or GitHub Copilot](docs/reference.md#live-agents). Live calls can send selected source and diagnostics to the provider and may incur charges.

```sh
factory run --repo . --task ../tasks/task.toml \
  --verification ../checks/verification.toml --agent codex
```

Check `factory status`. Only **passed** identifies a verified patch. Inspect a failure or [resume a blocked run](examples/events/README.md#blocked-task-walkthrough).

From the Git root, review local edits with `factory review --working-tree --json` or committed changes with `factory review --base main --head HEAD --json`. This calls a live reviewer by default. It leaves verification and repair to separate steps. See [review options and repair authorization](docs/reference.md#review-options).

## Documentation

- [Architecture](docs/architecture.md) covers verification, optional review, isolation, and replay.
- [Operator reference](docs/reference.md) covers setup, browser checks, commands, evaluations, and upgrades.

[Examples and recovery](examples/events/README.md) · [Changelog](CHANGELOG.md) · [Contributing](AGENTS.md) · [Apache-2.0](LICENSE)
