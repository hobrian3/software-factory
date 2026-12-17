# Software Factory

Turn one engineering task and a local Git commit into a reviewable patch with independent acceptance results. Run locally with Codex or replay deterministic proposals offline. The factory never commits to the target, pushes, merges or deploys.

## Run the example

Use Linux, Python 3.12+, uv, Git and a local Docker Engine with cgroup v2. The operator needs access to the Docker daemon. Run from this directory.

Prepare once with network access.

```sh
uv sync --locked
docker pull python:3.12-slim
sh examples/events/setup.sh
```

The setup script creates a separate Git repository in `examples/events/.demo` and refuses to overwrite it. The following command can now run offline.

```sh
uv run --offline factory run \
  --repo examples/events/.demo \
  --task examples/events/task.toml \
  --verification examples/events/verification.toml \
  --agent mock
```

The first proposal deduplicates events but fails two validation checks. The second passes all six. See the [recorded recovery](examples/events/reports/recovered.json) and [other example runs](examples/events/README.md).

## Queue and resume

The default state directory is `$XDG_STATE_HOME/software-factory` or `~/.local/state/software-factory`. Set `FACTORY_HOME` or pass `--out` consistently across commands to select another private directory. Each directory contains one SQLite queue, a worker lock and one directory per run.

```sh
uv run --offline factory run --repo examples/events/.demo --task examples/events/task.toml --queue-only
uv run --offline factory run --repo examples/events/.demo --task examples/events/count/task.toml --queue-only
uv run --offline factory worker
uv run --offline factory status
```

`run` normally drains the queue in the foreground. Use `--queue-only` to submit and return immediately. A single `worker` processes queued runs in submission order and exits when the queue is empty. If the worker lock is busy, a new submission remains queued. Run `worker` again to collect any late arrivals. The worker prints each outcome and exits successfully when it finishes draining, including when individual runs block.

Use `factory inspect RUN_ID` for JSON. Fix a missing prerequisite and run `factory resume RUN_ID` to continue a blocked run. Use `resume RUN_ID --timeout 1800` to extend the execution budget. The [blocked-task walkthrough](examples/events/README.md#blocked-task-walkthrough) demonstrates this without credentials.

## Review a run

The CLI prints its directory inside the state directory. Inspect `report.json` for the base commit, image ID, hashes, attempts and final status. Read `events.jsonl` for the execution timeline and `attempts/001/verification.json` for diagnostics. Each accepted proposal produces a cumulative patch relative to the base.

**Only a final status of `passed` indicates a verified patch.** Failed runs can retain partial changes for diagnosis. Replace `RUN_ID` with the printed ID to check a patch against the clean demo without applying it.

```sh
run="${FACTORY_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/software-factory}/RUN_ID"
git -C examples/events/.demo apply --check "$(realpath "$run/change.patch")"
git apply --stat "$run/change.patch"
```

| Exit | Meaning |
| --- | --- |
| 0 | Passed or accepted into the queue. Check the printed state |
| 1 | Candidate failed, was rejected or repeated a previous failure |
| 2 | Invalid invocation or configuration |
| 3 | Blocked pending operator action |

## Use Codex or another repository

Install and authenticate the Codex CLI separately. Tested with `codex-cli 0.178.0`. Replace `--agent mock` with `--agent codex` to send the selected context and failure feedback to Codex. This requires network access and may incur usage charges. Check the selected files for sensitive content first.

- Supply a Git root with a committed HEAD. Staged, unstaged and untracked files are excluded.
- Copy the [task](examples/events/task.toml). List exact editable UTF-8 file paths in `allowed_paths`. Use `context` for additional files. The runner includes the README, pyproject.toml and applicable AGENTS.md files automatically when present.
- By default the CLI trusts `verification.toml` beside the task. Use `--verification` to choose a different profile, especially for third-party tasks. Supply an operator-reviewed [verification profile](examples/events/verification.toml) and a standalone [pytest file](examples/events/acceptance/test_events.py) outside the target. **The test file executes on the host.** Never take it from an untrusted task or candidate.
- Cache a trusted, credential-free image containing the application dependencies. The command receives JSON on stdin and must emit one JSON value without extra logging. Each call to `execute(data)` starts a fresh restricted container.
- Set `--timeout` for each execution (default 900 seconds), `--agent-timeout` for each proposal (300 seconds) and `timeout_seconds` in the verification profile (60 seconds). Use `--out` outside the target and `--max-retries` from 0 to 10. The default is two retries. Mock proposals come from numbered JSON files under `fixtures/` beside the task or from `--fixtures`.

## Working on the factory itself

Use the same CLI with `--repo .` once the implementation is committed. Keep the trusted profile, tests and state outside the target. Run the installed factory from a stable checkout. The candidate source is mounted only in Docker. An example task in [examples/self](examples/self/task.toml) adds the run ID to structured events. The following offline test commits a private copy of the factory source, generates a mock edit and verifies the changed logger in Docker.

```sh
uv run --offline pytest -q tests/test_queue.py::test_self_delivery
```

## Development

```sh
uv run pytest -m 'not docker'
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

The full suite needs Docker and the cached image. Tests use a simulated Codex process and require no model login. See [architecture and trust boundaries](docs/architecture.md), [roadmap](docs/roadmap.md) and [contributor instructions](AGENTS.md).

Licensed under [Apache-2.0](LICENSE).
