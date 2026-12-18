# Architecture

Normal generation requires an explicit live adapter. `--demo` selects numbered fixtures for harness tests. Both adapters implement the same proposal interface. Replay bypasses the generation worker.

The operator controls the task, verification profile and acceptance suite. The agent proposes file replacements. The factory enforces scope, determines success and produces a patch for human review. Project-specific behavior belongs in external tasks and checks.

## Task contract

The [task](../examples/events/task.toml) names the objective and acceptance criteria. List exact editable UTF-8 paths in `allowed_paths` and extra read-only files in `context`. Context also includes the root README.md, pyproject.toml and applicable AGENTS.md files when present. Use `kind = "documentation"` for explicit documentation work.

The CLI defaults to `verification.toml` beside the task. For third-party tasks, select your own reviewed profile with `--verification PATH`. The [profile](../examples/events/verification.toml) names the cached image, command argument array and pytest file relative to the profile. The host fixture `execute(data)` sends JSON over stdin. The command must exit zero with a single JSON value across combined stdout and stderr.

Scripted proposals (`--demo` only) are numbered JSON files in `fixtures/` beside the task or the directory selected by `--fixtures PATH`. The uv flag `--offline` controls dependency resolution only. It does not disable live model calls.

## Verification

Before verification, the factory applies the cumulative patch with `git apply --index` in another disposable checkout of the pinned base. The reconstructed file bytes and modes must match the proposed snapshot. A mismatch blocks delivery, including on resume. Inspect Git attributes, line endings and executable bits before resubmitting. Local verification also compares tracked files that Git omitted from its diff and rejects hidden changes.

Functional work requires independent evidence of changed behavior. Before generation, run the same trusted suite against the pinned base commit and require a failure. An already passing baseline ends the run without spending a proposal. A timeout or infrastructure error blocks it. Keep checks deterministic and exercise observable results. A failing baseline alone cannot establish that a check tests the right behavior.

The factory classifies the cumulative Git diff, so listing an unchanged source file cannot disguise a documentation-only edit. Recognized documentation includes Markdown, MDX, reStructuredText, AsciiDoc, plain or `.txt` README, CHANGELOG, CONTRIBUTING and AUTHORS files, and `.txt` files under root `doc/` or `docs/`. Explicit documentation tasks skip the baseline and can change only these files. Every candidate must pass independent checks to qualify for review.

For legacy profiles, the host runs a standalone pytest suite with plugin discovery and conftest loading disabled. The suite must exercise the container and cannot skip checks. Each call starts a fresh container. Only the operator's assertions decide whether the output is correct.

Up to 16 supplemental commands may be pinned in the external profile. Each has a 1–300 second timeout. With these checks enabled, candidates cannot replace existing conventional test files, pytest or Ruff configuration, conftest.py or pyproject.toml. New regression tests are allowed. Project results are supplemental because project code can affect its own tooling. Independent behavioral assertions must stay external.

### Shared checks

Use `version = 1` and `[harness]` in a committed `.factory/config.toml` for development or an operator-owned external verification profile for acceptance. Review images, scripts and literal settings before running them. Discovery never executes them. Legacy task profiles and check presets remain supported.

- `factory verify` snapshots tracked edits and nonignored untracked regular files, including staged paths at their working-tree contents. Keep secrets outside the source tree. Review local inputs first. Files larger than 4 MB, sensitive names, symlink edits and changes under `.factory` are rejected. `--capability commands|browser|data` narrows development checks only. Supply an external `--task` or `--verification` for independent checks.
- [Data and command example](../examples/events/data.toml). Capabilities and commands run in listed order. A data check compares parsed JSON against 1–32 external input/expected pairs within one timeout. Each pair starts a new container. Put schema checks in trusted acceptance or use a project validator as an additional command. A command alone yields development feedback. Use argument arrays such as `["npm","run","test"]`, `["tsc","--noEmit"]` or `["python","-m","pytest"]` with dependencies already present in the image. Set `required = false` for optional commands.
- Each runtime sets `image`, relative `cwd`, public literal `env`, `cpus` (up to 4), `memory_mb` (64–4096) and `timeout_seconds` (1–300). Use writable paths under /tmp. The application starts once per verification. A command with `service = true` joins its isolated loopback after HTTP readiness. Service checks without Chromium use a local python:3.12-slim probe. All approval inputs live outside the candidate mount.
- [Browser profile](../examples/annotations/verification.toml) and [synchronous Playwright scenarios](../examples/annotations/scenario.py). Set `width`, `height` and optionally `headless = false` for a virtual Xvfb display. Each test gets a new context at the readiness URL. The browser uses a separate container, origin filtering, blocked service workers and WebSockets, 256 processes and 192 MiB temporary storage. Chromium permits direct HTTP traffic only to the approved origin, including redirect hops and popup navigation. Other destinations use an unresolvable proxy. Use service commands for existing project Playwright suites. Trusted scenarios must include behavioral assertions. The syntax check catches empty suites but cannot establish assertion quality.
- Optional `baseline` points to a manually reviewed PNG. Compare initial renders at fixed viewport, UTC, en-US and reduced motion in the pinned image. Review image changes independently. Replay never updates baselines. Different platforms and fonts may change pixels.
- Set `retention` and browser `screenshots` or `tracing` to `never`, `on-failure` or `always`. Retention gates saved files, defaults to failure only and does not expire historical records. Tracing defaults off. Logs keep selected error types, counts and HTTP statuses. Disabling screenshots also suppresses visual differences and accessibility text. Traces retain action timing without network bodies, parameters or source. Screenshots and accessibility text can still contain sensitive data. Use synthetic inputs. Account for up to 256 KB combined command output and 12 MB encoded browser results per invocation. The repair loop receives check-level summaries. Media and browser assertions stay private.

### Project checks

Onboarding reads metadata without running project scripts or installing dependencies. The optional `.factory/config.toml` accepts a list such as `checks = ["pytest", "ruff-check", "ruff-format"]`. The fourth preset is `unittest`. The CLI captures these settings at submission only when given `--project-checks`. This legacy submission path reads the working copy. Local `factory verify` requires committed project configuration.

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
- Legacy containers use UID/GID 65534, a read-only root, dropped capabilities, no privilege escalation, one CPU, 512 MiB memory, 64 processes, 32 MiB temporary storage and 64 KiB combined output per invocation. A timeout or SIGTERM stops the pytest process group. Legacy checks, imported verification and shared checks remove only containers matching the generated name and ownership label, using the immutable container ID. A daemon outage can prevent cleanup.

### Provider boundaries

Each live role gets a fresh process outside the target. The provider receives serialized input, never the working directory. Only the factory applies a validated proposal. SQLite records the selected providers and requested models so resume uses the same configuration. A missing provider or failed implementation process blocks the task. Supply the prerequisite to the worker before resuming. No provider fallback occurs.

The Copilot adapter pipes the prompt on stdin. It uses a private temporary home, disables built-in MCP servers, custom instructions, updates and session sync, and denies shell, read, write and URL permissions. CLI 1.0.128 treats an empty tool list as the defaults, so the allowlist names a nonexistent tool. Recheck tool visibility when upgrading. The CLI is trusted software with access to its own token. The tool policy supplements Docker isolation for candidate execution.

Copilot text rendering can alter Python source. The adapter requires one tool-free JSONL assistant message and a successful result, then validates the embedded JSON against the same role schema as Codex. Only numeric model token counters enter usage metrics. Premium request units and AI credits are not dollar costs.

## Independent review

After deterministic success the factory reconstructs the pinned tree and checks the patch and candidate digests. Each independent review gets a fresh read-only session in an empty temporary directory with serialized task and acceptance criteria, diff, selected before/after sources, repository guidance, original architecture document (up to 64 KB) and deterministic outcomes. Private implementation messages and trusted test code stay out of the review request. Treat findings as untrusted suggestions. A review cannot grant merge authority or override failed checks.

- **Off** skips review, including for historical runs. **Advisory** records findings, context preparation failures and provider errors without changing deterministic success. Evidence integrity failures block delivery in either review mode.
- **Enforced** sends critical and high findings back for repair. Each changed candidate must pass verification and fresh review. Generation shares `--max-retries` across both stages. Reviews use `--agent-timeout` within the worker deadline. Repeated blocked patches and exhausted budgets require a new task. For unavailable, malformed or inconclusive reviews, resolve the cause and resume the blocked run to retry review.
- `factory review` needs the original Git revision and intact local evidence. It appends a separate advisory result without changing delivery status. Exit codes are 0 for passed, 1 for another verdict and 2 for errors. For demonstration runs, `--review-fixtures DIR` reads `1.json`, `2.json`, etc. by review iteration using the [v1 response schema](../src/software_factory/review_result.py).

SQLite and the report bind each review to its patch SHA-256 and write-once `reviews/REVIEW_ID.json` digest. Repair outcomes link attempts to reviews separately. Metrics group by reviewer execution type, independently of implementation type. Pass rate uses completed reviews. Repair success counts attempts followed by a passing review. Unreported model identifiers and costs remain null. Bundles carry references for the final patch only, excluding finding text. Replay never runs a reviewer.

## Review evaluation

[Regression fixtures](../src/software_factory/evaluation/corpus.py) pair each task with two implementations against a neutral one-commit repository. Both must pass the same public check. A separate Docker probe checks the exact expected output or known failure before any review. The reviewer receives one candidate at a time through the ordinary read-only interface. No paired solution, labels, hidden tests or evaluation metadata are sent.

Each experiment has a private queue and `evaluation.json` under `FACTORY_HOME/evaluations/ID`. Its reviews stay out of delivery metrics. The default scripted control should miss every defect. For an authorized live pilot, `factory eval review --suite identifiers --live --max-calls 2 --model MODEL` requests two Codex reviews by default. Add `--review-agent copilot` to select Copilot. Calls equal twice the scenario count times `--repeat`. The CLI rejects budgets above 40 or below the required count. Each call has a 90-second timeout. These bounds do not cap tokens or billing. Provider failures are recorded without retries and return exit code 1.

- A detection requires the annotated file, line, category and evidence of both mechanism and consequence. Matching uses case-insensitive expressions over description and evidence. Check ambiguous paraphrases or additional findings manually.
- Candidate counts give one hit or miss per defective candidate. Any finding on a control counts as a false positive. A clean pass is a true negative. Empty inconclusive control reviews and provider failures are reported separately and excluded from rate denominators.
- Finding counts credit at most one match per defect. Extra findings count as false positives. Severity accuracy uses matched findings. Unknown usage and undefined rates are null.
- Consistency measures the fraction of repeated candidates with identical outcomes, verdicts and finding locations, categories and severities across all repeats. Candidates with execution failures are excluded. Agreement alone cannot establish accuracy.

### Test effectiveness

Functional submissions must change implementation beyond tests and documentation. Existing project tests and verification configuration are protected when project checks are enabled. Changed Python tests receive advisory `test_quality_flags` for missing assertions, mocking, skips or changes to existing verification. These heuristics can miss defects and flag legitimate mocks.

Use `factory eval run --suite identifiers --tests FILE` for a standalone pytest file importing `process` from `processor`. Build the check image with `sh examples/python/build-image.sh`. The factory probes the same file against both variants in isolated containers after the trusted hidden checks. A surviving defect suggests insufficient coverage. Failure against the reference warrants checking the specification or test setup. Warnings return exit 1. A clean probe does not promote a test into trusted acceptance.

### Implementation benchmark

`factory eval compare` plans the identifier pilot. A/B are one-shot Codex/Copilot adapter baselines, with the same isolated input and external scoring as factory runs. They receive no feedback or retries. C/D enable factory repair. E/F add enforced same-provider review. G/H pair Codex implementation with Copilot review and the reverse. All configurations share a pinned source revision, verification image and public checks. Hidden checks run only after successful delivery and never feed repair. Use the reported directory as `--out` for inspection and deterministic replay of public checks.

- `factory eval compare --configs DFGH --max-retries 0` previews the seven-call authentication smoke test. After authorization, append `--live --max-calls 7`. Pin provider models with `--codex-model` and `--copilot-model`.
- The default pilot allows one repair per factory task, at most 14 implementation calls and eight reviews. The full `--suite regression` matrix requires up to 242 calls. Split live runs into batches within the 40-call limit. Budgets count adapter invocations, not internal provider requests or billed tokens.
- `--demo` uses a deliberately failing proposal, a predetermined correction if allowed, and scripted passes for review. Provider names in the plan describe the intended live configurations only.
- Rates use all tasks in each configuration. Check `hidden_evaluated` for coverage. Repair effectiveness counts repaired tasks that pass delivery and hidden checks. Recorded resumes count as interventions. Blocked runs measure intervention required separately. Execution duration includes review. Use the paired review corpus for precision and recall since generated defects lack independent annotations.

## Upgrade and rollback

Stop workers and copy the private state directory, including SQLite and all run artifacts, before upgrading. Keep the previous wheel and locked environment. Run `uv tool install --force /path/to/new.whl`, `factory skills sync`, `factory status` and a known replay. No SQLite migration is needed. Replay accepts 0.4.0.dev0 records on 0.5.0.dev0 and both development versions on 0.5.0 only with matching dependencies, verifier hashes and environment. Keep the original wheel for runs with a different harness fingerprint. Other mismatches fail closed. To roll back, stop workers, preserve newer state separately, reinstall the old wheel with the previous dependency constraints, restore the matching state backup and synchronize skills with the supported installer.

## State and recovery

The default state directory is `$XDG_STATE_HOME/software-factory` or `~/.local/state/software-factory`. Override it with `FACTORY_HOME` or `--out PATH`. Keep it outside the target.

`run` and `resume` return 0 for passed or queued, 1 for failed, 2 for invalid input and 3 for blocked. A successful worker exit only means the worker finished. Use `status --json` for run ID, task ID, state and completed attempt count.

SQLite is authoritative for status. A Linux file lock serializes workers without holding a database transaction during generation or verification. A new worker marks abandoned running tasks blocked. Report files and SQLite writes are separate, so a crash can leave partial artifacts. Keep state private and manage retention locally.

Submission captures the commit and copies the task, profile and checks. The worker checks their hashes and pins the local image ID. Preserve the original commit and image for resume. Scripted fixtures are read on demand so missing proposals can be supplied later.

- Invalid proposals, failed checks and attempt timeouts consume the retry budget (`--max-retries`, default 2, range 0–10). Repeating a failed patch or exhausting attempts ends the run.
- A signal that terminates the Docker client blocks verification and cannot establish a failing baseline. Required checks that fail to start with Docker runtime diagnostics, missing prerequisites, agent process errors and execution deadlines block the run and release the worker. Resume checks the saved patch digest and retries interrupted verification before requesting another proposal. An unfinished model call may run again.
- Resume renews the execution deadline (`--timeout`, default 900 seconds) and preserves the attempt limit. Agent calls default to 300 seconds (`--agent-timeout`). Legacy suites default to 60 seconds. Shared runtimes default to 30 seconds each (`timeout_seconds`). Cleanup can extend beyond the deadline.

## Execution records

SQLite is authoritative. Report publication is serialized with database writers. The next worker retries interrupted publications from the latest committed state. It marks abandoned local verification sessions failed only after acquiring their per-run lock. Active checks can continue concurrently. A local timeout counts as a completed failure and retains its timeout outcome for replay.

Each run retains `events.jsonl`, `report.json`, functional `baseline.json` and per-attempt diagnostics under `attempts/NNN/verification.json`. Patches are cumulative from the base commit. Review diagnostics for private data before sharing.

`factory metrics` groups runs by `live`, `scripted`, `verification` and `unknown`. Legacy mock runs count as scripted. The separate `replay` group counts matches among completed comparisons, matching passes and unavailable attempts. A matching failure still counts as reproducible. Each generation group uses completed runs for success, failure and first-attempt success rates. Blocked frequency counts runs ever blocked, including resumed runs, divided by started runs. Repairs count completed attempts after the first. Duration sums recorded execution seconds across runs and resumes. Failure categories can overlap.

Token and USD totals include only observed measurements. Check `usage_samples` for coverage. Missing measurements and undefined rates are null. Cached input and reasoning tokens are breakdowns of the totals.

## Replay

Run `factory replay RUN_ID` with the original state directory. Keep the original repository path and reachable base commit, cached image ID, private SQLite database and run directory. The branch may advance. Only replay trusted local state because legacy pytest acceptance runs on the host. Version 1 harness profiles pin every runtime image, harness code, selected capability, browser versions, viewport and input digests. Browser and local verification records stay out of export bundles.

For a verified patch, `manifest.json` references the saved task, effective profile, acceptance suite, patch and attempt result by SHA-256. SQLite anchors the manifest digest. Replay checks these files and the recorded host versions, verifier source and image identity. It reconstructs the patch in a temporary clone, checks tracked file bytes and modes (new runs normalize disposable sources to 0644 or 0755), then reruns candidate acceptance and supplemental checks. It skips generation, repair and baseline execution. The output identifies the attempt, which can precede a later agent error.

Redirect stdout to a separate file to retain evidence. Exit 0 means a matching pass. Exit 1 means verification failed or results differed, even if a previous failure repeated exactly. Exit 2 means verification was unavailable, including v0.2 records without a manifest. The original execution stays unchanged. Each replay writes a separate JSON record under `replays/` in the selected state directory.

Comparison covers statuses, exit codes, acceptance counts and ordered project check outcomes. Timing and diagnostic text can vary. Image contents are pinned, but host services, clocks and nondeterministic test behavior can still affect outcomes. Digests detect corruption assuming trusted SQLite state. The manifest does not archive Git history or Docker images.

The installed distribution supplies the factory version from `pyproject.toml` through Python package metadata. The report schema and bundle format have separate version numbers. A package upgrade can make previously recorded environments incompatible, including the change from `0.3.0.dev0` to `0.3.0`. Retain the matching installation for replay. Never rewrite recorded version fields to bypass drift checks.

## Execution bundles

`factory bundle create RUN_ID --output run.tar` creates a lightweight archive. Supply `--repo PATH` to verify or replay it against a local repository containing the pinned commit. The exact Docker image must be cached. Add `--portable` at creation to include tracked source at the base revision. Only `--portable --include-image` embeds a Docker save archive. Existing destinations are never replaced.

The v1 USTAR archive contains a checksummed manifest, task, cumulative patch, effective profile and acceptance file. The manifest records generation provenance, the Git format and revision, file digests, candidate fingerprint, runtime versions and original outcomes. History, untracked files, SQLite, raw logs and absolute checkout paths are omitted. Review tracked files, tasks and image layers for secrets before sharing. Filename and credential checks catch common cases only.

`bundle inspect` validates member hashes and prints metadata. `bundle verify` also checks reconstruction when source is available and lists missing dependencies (exit 1). Invalid bundles exit 2. Neither loads images or runs acceptance code. A digest inside an archive detects corruption but cannot authenticate its author. Pin the whole archive with `--sha256` from a trusted producer. Replay requires this before loading a missing embedded image into the selected local Docker daemon. The image stays cached. Never import an image from an untrusted producer.

Bundle replay runs imported pytest code in a restricted container separate from the candidate. The factory supplies the pytest libraries and forwards bounded JSON over standard streams. Each invocation gets a fresh candidate container. The image must provide a compatible `python` interpreter. The host verifier, controller and dependency fingerprints must match. An imported suite can misrepresent its own results, so review the criteria independently.

The factory prepares the disposable controller and source mounts inside a private temporary directory, even under `umask 077`. The permission and lifecycle fixes changed the broker and verifier fingerprints. Use the matching original installation for older bundles, or create a new bundle from compatible trusted local run state. Never edit recorded fingerprints.

Limits are 4,096 artifacts, 64 MiB of source and inputs, a 2 MiB manifest, a 512 MiB image archive and 256 candidate calls per suite. Only regular files are supported. Allow additional disk space for Git reconstruction and unpacked Docker layers.
