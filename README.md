# Software Factory

Turn a task and a local Git commit into an independently checked patch. The factory works in a disposable clone and leaves review and integration to you.

## Run the example

Use Linux with Python 3.12+, uv, Git and access to a local Docker Engine with cgroup v2. Prepare once from the factory root.

```sh
uv sync --locked
docker pull python:3.12-slim
sh examples/events/setup.sh
```

Setup creates `examples/events/.demo` and refuses to overwrite it. Run the mock agent offline.

```sh
uv run --offline factory run --repo examples/events/.demo --task examples/events/task.toml
uv run --offline factory status
```

The first proposal misses invalid events. The second corrects the behavior. See [example tasks and recovery](examples/events/README.md) for other scenarios.

## Task contract

Use the root of a local repository. The factory pins committed HEAD at submission and excludes uncommitted changes.

- Start from the [task TOML](examples/events/task.toml). List exact editable UTF-8 paths in `allowed_paths` and extra read-only files in `context`. The agent also receives the root README.md, pyproject.toml and applicable AGENTS.md files when present.
- **Review the verification profile and acceptance file before submission.** The CLI defaults to `verification.toml` beside the task. For untrusted tasks, supply your own `--verification PATH`. Both files must be outside the target. The [pytest file](examples/events/acceptance/test_events.py) runs on the host and must use `execute(data)` to exercise the candidate in Docker.
- The [profile](examples/events/verification.toml) names a cached, credential-free image and a command. Each invocation reads JSON on stdin and must return one JSON value without extra logging. Resolve the test path relative to the profile.
- Functional tasks are the default. Include a deterministic check that fails on the base commit and exercises the requested behavior. The candidate must change more than documentation and pass the entire suite. If the baseline already passes, submit a new task with a discriminating check.
- Set `kind = "documentation"` for documentation-only work. Verify the requested content independently. See [verification rules](docs/architecture.md#verification) for supported paths.

The default mock reads numbered JSON proposals from `fixtures/` beside the task or `--fixtures PATH`. For live generation, install and authenticate Codex CLI and select `--agent codex`. Review the selected files first. Source and failure diagnostics go to the model and may incur charges. The uv flag `--offline` only controls dependency resolution.

## Queue and resume

Use `uv run factory` from the project or `factory` in its activated environment. The state directory defaults to `$XDG_STATE_HOME/software-factory` or `~/.local/state/software-factory`. Use the same `FACTORY_HOME` or `--out PATH` across commands. Choose a private location outside the target.

| Command | Behavior |
| --- | --- |
| `factory run --repo PATH --task FILE` | Submit and drain the queue in the foreground. Add `--queue-only` to return immediately. |
| `factory worker` | Process queued tasks in order, skip blocked runs and exit when idle. |
| `factory status` | List runs newest first. Add `--json` for machine-readable summaries. |
| `factory inspect RUN_ID` | Print the persisted JSON report. |
| `factory resume RUN_ID` | After fixing a blocker, continue from the last completed attempt. Use `--timeout 1800` to extend the budget. |

`factory status --json` returns an array of `run_id`, `status`, `task_id` and `attempt_count` records, or `[]` for an empty queue. The count covers completed attempts. Use `inspect` for detailed results. Its diagnostics can include private data.

One worker owns each queue. If busy, submissions remain queued. Run `worker` again for late arrivals or after interruption. See [recovery semantics](docs/architecture.md#state-and-recovery).

`run` and `resume` return 0 for passed or queued, 1 for failed, 2 for invalid input and 3 for blocked. A successful worker exit only means the worker finished. Check individual results with `status`.

## Review a run

Only `passed` identifies a verified patch. Failed runs can retain partial changes. Use the printed directory to review `report.json`, `events.jsonl`, functional `baseline.json` and `attempts/001/verification.json`. Each patch is cumulative from the recorded base commit. Keep execution evidence in the state directory.

Replace `RUN_ID` with the example run ID to check applicability without applying changes.

```sh
run="${FACTORY_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/software-factory}/RUN_ID"
git -C examples/events/.demo apply --check "$(realpath "$run/change.patch")"
git apply --stat "$run/change.patch"
```

## Development

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The full suite needs Docker and the cached image. Without Docker, use `uv run pytest -m 'not docker'` and report the missing coverage. Tests require no model login.

For self-development, run the installed factory from a stable checkout against a committed target. Keep the trusted checks external. The [self-task](examples/self/task.toml) exercises the candidate logger in Docker. Run it against a disposable source copy with `uv run --offline pytest -q tests/test_queue.py::test_self_delivery`.

[Architecture](docs/architecture.md) · [Roadmap](docs/roadmap.md) · [Contributor guide](AGENTS.md) · [Apache-2.0](LICENSE)
