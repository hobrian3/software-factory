# Architecture

The operator controls the task, verification profile and acceptance suite. The agent proposes file replacements. The factory enforces scope, determines success and produces a patch for human review. Project-specific behavior belongs in external tasks and checks.

## Task contract

The [task](../examples/events/task.toml) names the objective and acceptance criteria. List exact editable UTF-8 paths in `allowed_paths` and extra read-only files in `context`. Context also includes the root README.md, pyproject.toml and applicable AGENTS.md files when present. Use `kind = "documentation"` for explicit documentation work.

The CLI defaults to `verification.toml` beside the task. For third-party tasks, select your own reviewed profile with `--verification PATH`. The [profile](../examples/events/verification.toml) names the cached image, command argument array and pytest file relative to the profile. The host fixture `execute(data)` sends JSON over stdin. The command must exit zero with a single JSON value across combined stdout and stderr.

Mock proposals are numbered JSON files in `fixtures/` beside the task or the directory selected by `--fixtures PATH`. The uv flag `--offline` controls dependency resolution only. It does not disable live model calls.

## Verification

Functional work requires independent evidence of changed behavior. Before generation, run the same trusted suite against the pinned base commit and require a failure. An already passing baseline ends the run without spending a proposal. A timeout or infrastructure error blocks it. Keep checks deterministic and exercise observable results. A failing baseline alone cannot establish that a check tests the right behavior.

The factory classifies the cumulative Git diff, so listing an unchanged source file cannot disguise a documentation-only edit. Recognized documentation includes Markdown, MDX, reStructuredText, AsciiDoc, plain or `.txt` README, CHANGELOG, CONTRIBUTING and AUTHORS files, and `.txt` files under root `doc/` or `docs/`. Explicit documentation tasks skip the baseline and can change only these files. Every candidate must pass independent checks to qualify for review.

The host runs a standalone pytest suite with plugin discovery and conftest loading disabled. The suite must exercise the container and cannot skip checks. Each call starts a fresh container. Only the operator's assertions decide whether the output is correct.

Up to 16 supplemental commands may be pinned in the external profile. Each has a 1–300 second timeout. With these checks enabled, candidates cannot replace existing conventional test files, pytest or Ruff configuration, conftest.py or pyproject.toml. New regression tests are allowed. Project results are supplemental because project code can affect its own tooling. Independent behavioral assertions must stay external.

### Project checks

Onboarding reads metadata without running project scripts or installing dependencies. The optional `.factory/config.toml` accepts a list such as `checks = ["pytest", "ruff-check", "ruff-format"]`. The fourth preset is `unittest`. The CLI captures these settings at submission only when given `--project-checks`. The file need not be committed.

For standard-library projects, run `sh examples/python/build-image.sh` from the factory checkout and select `image = "software-factory-python:local"` in the external profile. Add custom commands there as separate tables with unique names.

```toml
[[checks]]
name = "regression"
command = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
timeout_seconds = 120
```

Each command runs in a fresh container under `/app` without shell expansion. Results include the exit code, duration and last 4 KiB of output. Only independent acceptance runs on the baseline.

## Isolation and limits

Trust the local operator, Git administrative configuration, factory installation, Docker daemon, image and acceptance code. Treat repository content, proposed edits and candidate output as untrusted. Docker shares the host kernel. This design assumes one trusted operator.

- A detached `git clone --no-local` keeps Git metadata independent. Allow disk space for repository history. Edits are limited to regular files without symlink traversal. The agent receives up to 256,000 bytes of source and may replace up to 128,000 bytes per proposal.
- Codex runs separately in read-only mode with shell execution and hooks disabled. Failure feedback can include up to 4 KiB of diagnostics. Keep secrets out of source, test data, images and shared artifacts.
- Candidate containers see only the disposable source tree mounted read-only at `/app`, with Git metadata masked. They receive no host credentials, Docker socket or external network. The factory never falls back to host execution.
- Containers use UID/GID 65534, a read-only root, dropped capabilities, no privilege escalation, one CPU, 512 MiB memory, 64 processes, 32 MiB temporary storage and 64 KiB combined output per invocation. A timeout kills the pytest process group and requests container removal. A daemon outage can prevent cleanup.

## State and recovery

The default state directory is `$XDG_STATE_HOME/software-factory` or `~/.local/state/software-factory`. Override it with `FACTORY_HOME` or `--out PATH`. Keep it outside the target.

`run` and `resume` return 0 for passed or queued, 1 for failed, 2 for invalid input and 3 for blocked. A successful worker exit only means the worker finished. Use `status --json` for run ID, task ID, state and completed attempt count.

SQLite is authoritative for status. A Linux file lock serializes workers without holding a database transaction during generation or verification. A new worker marks abandoned running tasks blocked. Report files and SQLite writes are separate, so a crash can leave partial artifacts. Keep state private and manage retention locally.

Submission captures the commit and copies the task, profile and checks. The worker checks their hashes and pins the local image ID. Preserve the original commit and image for resume. Mock fixtures are read on demand so missing proposals can be supplied later.

- Invalid proposals, failed checks and attempt timeouts consume the retry budget (`--max-retries`, default 2, range 0–10). Repeating a failed patch or exhausting attempts ends the run.
- Missing prerequisites, agent process errors and execution deadlines block the run and release the worker. Resume checks the previous patch digest, restores completed changes and returns the last diagnostics to the agent. An unfinished model call may run again.
- Resume renews the execution deadline (`--timeout`, default 900 seconds) and preserves the attempt limit. Agent calls default to 300 seconds (`--agent-timeout`). Each suite defaults to 60 seconds (`timeout_seconds` in the profile). Cleanup can extend beyond the deadline.

## Execution records

Each run retains `events.jsonl`, `report.json`, functional `baseline.json` and per-attempt diagnostics under `attempts/NNN/verification.json`. Patches are cumulative from the base commit. Review diagnostics for private data before sharing.

`factory metrics` uses completed runs for success, failure and first-attempt success rates. Blocked frequency counts runs ever blocked, including resumed runs, divided by started runs. Repairs count completed attempts after the first. Duration sums recorded execution seconds across runs and resumes. Failure categories can overlap.

Token and USD totals include only observed measurements. Check `usage_samples` for coverage. Missing measurements and undefined rates are null. Cached input and reasoning tokens are breakdowns of the totals.
