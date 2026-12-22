# Operator reference

[First change](getting-started.md) · [Troubleshooting](#troubleshooting) · [Architecture](architecture.md) · [Run commands](#run-commands) · [Evaluations](#evaluations) · [Upgrades](#upgrades-and-rollback)

Run project commands from the target repository and `examples/` scripts from the Software Factory checkout. If your shell can't find `factory` after installation, add the directory printed by `uv tool dir --bin` to `PATH`.

## Workstation checks

Run these before installing from this checkout. They read local settings and contact the selected Docker daemon. The Python lookup disables downloads.

```sh
uname -sm
git --version
uv --version
uv python find --offline --no-python-downloads --system '>=3.12'
docker context show
docker version --format 'client={{.Client.Version}} server={{.Server.Version}}'
docker info --format 'os={{.OSType}} arch={{.Architecture}} cgroup={{.CgroupVersion}}'
docker info --format 'cpu_period={{.CPUCfsPeriod}} cpu_quota={{.CPUCfsQuota}} memory={{.MemoryLimit}} swap={{.SwapLimit}} pids={{.PidsLimit}}'
```

Expect a Python path, a reachable local server, `os=linux`, `cgroup=1` or `cgroup=2`, and five `true` values. The engine reports its own architecture and cgroup version, which can differ from the host. See [troubleshooting](#troubleshooting) if a check fails.

| Where | Requirements |
| --- | --- |
| CLI host | Python 3.12+ for a standard install, POSIX file locking and process signals, Git and a committed target for project commands. Installation supplies Typer 0.16+, Pydantic 2.10+ and pytest 8+. The checkout walkthrough and offline installer use uv. Git needs a commit identity to create the sample. |
| Verification host | Docker CLI on PATH, access to a local Linux Docker daemon and writable temporary space. Keep private run state outside the repository. The daemon must be able to bind-mount the temporary checkout read-only. |
| Check image | Cache each profile image for the engine architecture. Include the runtime, tools and project dependencies. Source checks run as UID 65534 with read-only source, writable temporary storage and no external network. Host packages are unavailable. |
| Optional features | [Live agents](#live-agents) need the selected CLI and authentication. [Browser checks](#browser-checks) need the browser image. [Managed preparation](managed-dependencies.md) needs BuildKit and the selected base images. [Final-image checks](final-image.md) use the deployed numeric UID and a separate trusted probe. Ordinary verification needs no model account or host Node installation. |

### Tested scope

- **Linux x86_64** — tested the baseline suite with Docker Engine 29.9.1 on cgroup v2, Git 2.43.0, CPython 3.12 and uv 0.13.3. Tested the candidate's doctor and effective container limits with Docker Engine 26.1.5 in isolated x86_64 Linux VMs using cgroup v1 and v2. The CLI rejected missing limits on both versions. The Linux x86_64 offline installation passed with networking disabled. Factory sets no numeric Git or Docker minimum.
- **Unverified here** — newer Python versions meet the standard package's version constraint but were not exercised. The [offline installer](#offline-installation) also targets native Apple Silicon. Verification on macOS, Linux ARM64, WSL, Docker Desktop, Rancher Desktop and Podman remains unverified. Native Windows lacks the POSIX APIs the CLI imports. Factory calls `docker` directly and has no `nerdctl` backend.

### Corporate workstations

Confirm the approved Docker context and permission to run Linux containers, enforce limits and share the temporary checkout with the engine. For a Rancher Desktop trial, use [dockerd (moby)](https://docs.rancherdesktop.io/ui/preferences/container-engine/general/) with the Docker CLI. A version string alone cannot confirm isolation. After installation, run the [readiness checks](#readiness) and verify a disposable project before using private code.

Use the approved package index, proxy and CA for installation. Configure registry trust separately for Docker image pulls. [Managed dependency settings](managed-dependencies.md#operator-settings) apply to preparation only. Keep credentials outside the source tree. If outbound access is blocked, arrange [offline installation](#offline-installation) and [image transfer](#offline-verification) in advance.

## Project setup

For locked Python, npm or mixed repositories see [managed dependencies](managed-dependencies.md). It covers subproject discovery, machine trust, explicit preparation and offline execution.

`factory onboard --repo .` reads metadata without installing dependencies or running project scripts. Add `--write` to create a missing `.factory/config.toml`. The generated file lists Python presets only. If it contains `checks = []`, choose presets or provide a versioned profile.

| Setup | What to prepare |
| --- | --- |
| Python presets | Select `pytest`, `unittest`, `ruff-check`, or `ruff-format`. Run `sh examples/python/build-image.sh` once. The image tag is `software-factory-python:local`. |
| Versioned profile | Set `version = 1` and define `[harness]`. Start from the [data and command profile](../examples/events/data.toml) or [browser profile](../examples/annotations/verification.toml). |
| Legacy delivery | Use the [external profile](../examples/events/verification.toml). Add `--project-checks` to include reviewed presets from the working copy at submission. |

Commit approved project settings for local verification. Pull or build trusted images with dependencies ahead of time. Verification never pulls missing images.

For Software Factory itself, run `sh scripts/build-self-image.sh` from the reviewed checkout. The committed profile runs Ruff and the non-Docker suite with Git, package metadata and Tini to reap subprocesses within the PID limit. Run Docker integration tests separately as described in [development checks](../AGENTS.md#development-checks).

### Pytest integrity

For functional tasks, keep independent data or browser acceptance in an external version 1 profile. Add `commands` to its capabilities and select one required command by name. If it already exists, add only the last table.

```toml
[[harness.commands]]
name = "unit"
image = "software-factory-python:local"
command = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
required = true

[harness.test_integrity]
mode = "report"
check = "unit"
```

Use this exact single-process command, optionally followed by simple relative test paths. No service, Python environment overrides or distributed workers. Omission preserves existing behavior. Preview issue choices with `factory issues run --repo . --policy "$policy" --dry-run`. Start with publication disabled.

- `mode = "report"` records changes without adding a rejection. Standalone external report profiles show current execution only.
- `mode = "enforce"` requires a pinned functional baseline. A previously passing identity must still pass. Renames, changed parameters, skips, expected failures and deselections cannot replace a pass. New skips and suspicious assertions are advisory. No generated test is required.
- Read `factory inspect RUN_ID`. Compare baseline and attempt `pytest` counts and phases, `test_integrity` decisions and affected counts, independent checks, and reviews separately. Absent evidence gives no per-test assurance. The project can influence its own runner. Hashed node IDs distinguish parameter labels, not changes behind an unchanged label.

The reporter supports 1,000 selected and deselected cases combined and 512,000 report bytes. Unverified means evidence was incomplete or incomparable. Inspect collection, limits, image and dependencies before resuming. Keep the original private artifacts for offline replay. For an intentional migration, pause intake, reconcile outstanding runs under the old policy and approve a new baseline. Roll back by omitting the table for new work. Never waive a held attempt.

### Readiness

Run `factory doctor --repo .` after committing reviewed settings, or include `--verification PATH` for an external profile. Doctor and verification check the engine's [reported limits](#workstation-checks) before resolving images. Docker can otherwise discard a requested limit when the kernel lacks its controller.

- `environment_ready` means a committed Git root and supported Docker engine were detected. `docker` is `ready`, `unavailable` or `unsupported`.
- `configuration` identifies a valid `committed` or `external` profile. Other results are `unchecked`, `missing`, `uncommitted` and `invalid` (including empty checks). `capabilities` lists the configured checks when parsing succeeds.
- `verification_ready` also requires available images and a successful browser probe if applicable. `issues` explains blockers. Doctor does not run project tests, inspect every edit, prove bind mounts work or measure kernel enforcement.

From the reviewed Factory checkout with development dependencies and `python:3.12-slim` cached, run `uv run --offline pytest -q tests/integration/test_delivery.py::test_isolation_and_timeout` to check effective CPU, memory, swap and PID limits and timeout cleanup.

The `scope` field reminds you to run `factory verify` to exercise application imports. The [invoice example](../examples/invoices/README.md) demonstrates a ready image with a missing dependency.

Exit 0 means prerequisites are ready. Exit 2 means prerequisites or settings need attention. Older
versions could exit 0 with only a Git revision when the profile was missing.
Use `docker info` for an environment-only check.

## Local verification

`factory verify --repo .` includes tracked edits, deletions, and nonignored untracked regular files. It reads current working-tree contents, including for staged paths. Keep secrets outside the tree.

- Changes under `.factory/`, sensitive filenames, symlink edits, and files over 4 MB are rejected.
- Hidden edits cause exit 1. Check `git ls-files -v` for lowercase or `S` entries. Absent sparse-checkout paths keep their committed contents.
- `--capability commands|browser|data` narrows development checks. For independent checks, supply a trusted external `--task` or `--verification`.

From the Factory checkout in the demo shell, these commands check the original example. Expect `verify` to exit 1 until you fix the checkout.

```sh
target=examples/events/.demo
factory doctor --repo "$target" --verification examples/events/verification.toml
factory verify --repo "$target" --task examples/events/task.toml --json
```

For a failed local pytest check, the terminal may show a repository test name, assertion location and counts. These hints are derived from bounded output and checked against the candidate. They cannot establish the cause or change the outcome. For a parameterized test, Factory checks the failure heading against the summary and omits the parameter ID. Multiple failures, custom output, complex source layouts and private external checks may have no location. The hint stays out of reports and provider feedback. Retained pytest logs contain only recognized error categories and test counts. Keep saved patches private because they may contain literal values from your edits. See [diagnose a failure](getting-started.md#4-break-the-boundary-and-fix-it).

## Task inputs

Start with the [events task](../examples/events/task.toml). List exact editable UTF-8 paths in `allowed_paths`. The factory also reads `context`, the root README and pyproject, and applicable AGENTS files. Proposals can replace regular files only. The source limit is 256,000 bytes and the proposal limit is 128,000 bytes.

By default, `verification.toml` lives beside the task. Use `--verification PATH` to select your own profile for a third-party task. Keep trusted assertions, expected results, and baselines outside the target.

Set `kind = "documentation"` for documentation-only changes. The factory classifies the cumulative diff. Functional work must change implementation beyond tests and docs.

## Requirement mapping

For opt-in functional delivery, add `--requirements PATH` to `factory run`. See the [copyable example](../examples/spans/README.md). The mapping applies only to independent named JSON cases in a version 1 data profile. Other mandatory checks and enforced review still gate delivery.

1. Commit a UTF-8 Markdown file in the target. List it in the task's `context` and exclude it from `allowed_paths`. Every level-two heading must be a line like `## R1 — Preserve distinct spans` with a unique positive ID (R plus 1–9 digits, no leading zero). Use plain headings without fenced blocks. Plans and task breakdowns are optional. The spec and mapping each have a 64,000-byte limit.
2. Outside the target, write a [TOML mapping](../examples/spans/requirements.toml) with `version = 1`, the repository-relative `spec` path and one `[[requirements]]` row per ID. Give each row an `id`, a distinct `check_id` and a `baseline` of `expected_failure` or `must_pass`. Include at least one of each. Check IDs start with an ASCII letter or digit and use letters, digits, underscores or hyphens, up to 64 characters.
3. Supply an external [profile](../examples/spans/verification.toml) with a [JSON array](../examples/spans/cases.json) of 2–32 objects containing exactly `check_id`, `input` and `expected`. Map every case once. Use distinct inputs and keep private values out of the task and target. Each invocation receives only its own input. Factory compares the entire JSON output outside the container. All cases share the data timeout.
4. A valid JSON mismatch from a successful process establishes a behavioral failure. The intended defects must reproduce, controls must pass and unrelated required checks must pass. Missing results, malformed output and timeouts cannot establish reproduction. Each candidate must pass every mapped check on the same patch.

The terminal and `factory inspect RUN_ID` show the latest coverage. Each completed attempt also records its own `coverage`, including the patch SHA-256, check IDs, baseline and candidate outcomes, and evidence references. Follow a run-relative file path and JSON Pointer after `#`. An absent result is `unverified`. Coverage counts passed requirements independently of the overall delivery verdict.

Keep the original approval files unchanged for resume. Changes to the mapping, spec, profile or data cases require a new submission. Replay uses pinned copies and rechecks only the candidate, with references into the separate replay JSON. The baseline and review stay historical. Runs without requirements have no coverage section.

## Check configuration

| Type | Contract |
| --- | --- |
| Shared runtime | Set `image`, relative `cwd`, public literal `env`, up to 4 CPUs, 64–4096 MiB of memory, and a 1–300 second timeout. Write under `/tmp`. |
| Commands | Use argument arrays. Set `required = false` for optional commands. A command with `service = true` joins the application over loopback after HTTP readiness. Service checks without Chromium need a cached `python:3.12-slim` probe. |
| Data | Supply 1–32 trusted input and expected-output pairs. Each pair starts a new container. The timeout covers the whole check. |
| Legacy pytest | The host fixture `execute(data)` sends JSON to the container's stdin. The command must exit 0 with a single JSON value across stdout and stderr. Tests must exercise the container and cannot skip checks. |

Legacy profiles allow up to 16 supplemental commands, each with a 1–300 second timeout. Each runs under `/app` in a fresh container without shell expansion. With project checks enabled, existing conventional tests, pytest and Ruff configuration, `conftest.py`, and `pyproject.toml` are protected. New regression tests are allowed.

```toml
[[checks]]
name = "regression"
command = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
timeout_seconds = 120
```

## Browser checks

Use the [annotation profile](../examples/annotations/verification.toml). From the Factory checkout, cache `python:3.12-slim`, build the browser image with network access and run setup once.

```sh
docker build -t software-factory-browser:1.56 - < examples/annotations/Dockerfile
sh examples/annotations/setup.sh
factory doctor --repo examples/annotations/.demo --verification examples/annotations/verification.toml
factory run --demo --repo examples/annotations/.demo --task examples/annotations/task.toml --max-retries 1
```

Compare `attempts/NNN/verification.json` and the private `evidence/` directories. The first proposal saves to the wrong record and loses the selection on refresh.

Playwright scenarios use a fresh context per test. The application starts once per verification. Chromium runs in a separate container restricted to the approved origin. Set `width` and `height`, and optionally `headless = false` for Xvfb. An optional `baseline` names a reviewed PNG. Replay never updates it.

Use synthetic data. Screenshots and accessibility text may expose sensitive content. Set `retention`, `screenshots`, and `tracing` to `never`, `on-failure`, or `always`. Retention defaults to failures and does not expire old files. Tracing defaults off. Disabling screenshots also suppresses visual differences and accessibility text. Repairs receive check summaries. Browser assertions and media stay private.

## Live agents

Choose `--agent codex` or `--agent copilot`, or set `FACTORY_AGENT`. The factory stops before submission if you select neither a live agent nor `--demo`. There is no provider fallback.

- **Codex** requires an authenticated Codex CLI.
- **GitHub Copilot** requires the standalone CLI on `PATH` and `COPILOT_GITHUB_TOKEN` in the worker environment. The adapter uses a temporary home and ignores stored logins, `GH_TOKEN`, and `GITHUB_TOKEN`.

Keep credentials out of arguments, tasks, source, and images. Review what you send. Failure feedback can include 4 KiB of diagnostics. Review context can include up to 64 KB of the original architecture document. Live calls may incur charges.

## Review options

```sh
factory run --repo . --task ../tasks/task.toml \
  --verification ../checks/verification.toml \
  --agent copilot --review advisory --review-agent codex
```

This example needs both providers. Review policy defaults to `off`. Select `advisory` or `enforced` to enable it. The reviewer defaults to Codex. Use `--review-agent copilot` with `run`, `review`, or `eval review --live` to switch. Choose models separately with `--agent-model` and `--review-model`.

**Enabling review with `--demo` still requests a live reviewer.** For scripted review, also pass `--review-fixtures DIR` with numbered `1.json`, `2.json` responses in the review schema. Scripted proposals come from `fixtures/` beside the task or `--fixtures PATH`. The uv option `--offline` does not disable live providers. Update discovery also honors `UV_OFFLINE=1`.

### Standalone review

Choose one input. These commands request a fresh advisory review and never initiate repairs.

```sh
factory review --base main --head HEAD --json
factory review --working-tree --json
factory review RUN_ID --json
```

From a Git root, branch review compares the merge base to the pinned head and ignores local edits. Working-tree review uses [local verification inputs](#local-verification). Both report `unverified` and save private evidence under `$FACTORY_HOME/reviews`. For offline Git review use `--demo --review-fixtures DIR`. Saved review needs the original revision and intact evidence. It leaves the delivery status unchanged.

### Authorize a review repair

For an unexpected P1 on an enforced delivery, use `factory inspect RUN_ID` to find the ID. Apply the patch in a disposable checkout of the recorded base. Run `factory verify --verification /path/to/trusted.toml --json` there with one relevant independent acceptance case. Use a distinct check for each finding.

- Record evidence only with `factory resume RUN_ID --review-evidence FINDING_ID=VERIFY_RUN_ID`. This leaves the run blocked (exit 3) without calling a model.
- To attest relevance and permit generation, use `factory resume RUN_ID --review-repair FINDING_ID=VERIFY_RUN_ID`. Repeat the flag for each P1.

The factory checks the base, candidate, patch and evidence digests. A completed behavioral failure confirms the claim. Passing or conflicting evidence, timeouts and infrastructure failures cannot authorize repair. Reserve preauthorization on `run --review enforced` for predictable regressions with an exact finding ID and a focused failing check from the same base. The factory must reproduce the failure on the actual candidate.

`--max-review-repairs` defaults to two within `--max-retries` and is fixed at authorization. Inspect `review_assessments`, `review_probes`, `review_repairs` and `repair_budget` for evidence and remaining limits. Restore missing prerequisites before resuming. If a repair provider times out or terminates with uncertain completion, inspect the run. Resume will not repeat that dispatch or charge a completed repair.

## Codex skills

Run `factory skills install`, check `factory skills list`, then open Codex in the project. The installer links packaged skills into `~/.agents/skills` and preserves conflicting entries.

| Work | Skills |
| --- | --- |
| Prepare a task | `$factory-onboard-repo`, `$factory-create-task` |
| Run and diagnose | `$factory-run`, `$factory-triage` |
| Review or improve the factory | `$factory-review`, `$factory-self-improve` |

Editing a link changes the package. Keep custom skills separate. Run `factory skills sync` after upgrades and `factory skills uninstall` before moving or removing the tool.

## Run commands

Keep state outside the target. The default is `$XDG_STATE_HOME/software-factory` or `~/.local/state/software-factory`. Use the same `FACTORY_HOME` or `--out PATH` across commands. The command option overrides the environment for one invocation. It selects a private directory for SQLite, run evidence and replay records. It does not select the target or redirect stdout.

From the Factory checkout, try a separate state directory without changing your shell defaults.

```sh
sh examples/events/setup.sh
state="$(mktemp -d)"
factory run --demo --repo examples/events/.demo --task examples/events/task.toml --out "$state"
factory status --out "$state"
```

This example uses temporary state. For [durable findings and correction links](final-image.md#find-the-failure-after-restart), keep a persistent home. Use the printed ID with `factory inspect RUN_ID --out "$state"` and `factory replay RUN_ID --out "$state"`. Keep that directory private and available.

| Command | Effect |
| --- | --- |
| `factory status --json` | List run IDs, states, and attempt counts, newest first. |
| `factory inspect RUN_ID` | Read recorded checks and reviews without calling a model. |
| `factory diff RUN_ID` | Show the saved patch without applying it. Check status first. |
| `factory review RUN_ID` | Request a new live advisory review of a verified patch. Delivery status stays unchanged. |
| `factory replay RUN_ID` | Recheck the saved candidate and retained regression checks without a model. See [replay requirements](architecture.md#replay). |
| `factory metrics` | Compare live, scripted, local verification, and replay outcomes. Check `by_agent` and `usage_samples` before comparing costs. |
| `factory worker` | Drain the queue serially and exit. Equivalent to `factory worker --jobs 1`. |
| `factory worker --jobs 2` | Run up to two independent Git repositories concurrently in this state home. |
| `factory resume RUN_ID` | Continue a blocked task after restoring prerequisites. |

`run` and `resume` can process other queued tasks. Use `run --queue-only` to submit without starting work. Preserve the original commit, images, and provider configuration for recovery.

### Parallel execution

Submit tasks with `factory run --queue-only` using one private state directory. Start one foreground coordinator with `factory worker --jobs 4 --per-repo 2`. Supported job counts are 1 (default), 2 and 4. Each repository can use 1 (default) or 2 slots, up to the job count. A second coordinator exits without claiming work. Separate clones and state homes are independent.

The worker scans in submission order. Linked worktrees and aliases share a Git identity. A task writes its exact `allowed_paths` and reads them, its declared `context`, README.md, pyproject.toml, ancestor AGENTS.md files and, for reviews, docs/architecture.md. Declare other inputs in context. Directory/file collisions, shared writes and reads of another task's writes serialize. Earlier eligible waiters reserve conflicting paths. Unknown scope runs alone in its repository. Independent tasks can pass a busy repository. This controls declared overlap only. Whole-project tests and independent changes can still interact after integration.

Use `--after RUN_ID` repeatedly with `--queue-only` for an ordering dependency. Only existing deliveries in this state home qualify. All must pass. The dependent stays queued across restarts while any prerequisite is queued, running, failed or blocked. Inspect `factory status --json` for `waiting_for` and `factory inspect RUN_ID` for the pinned commit. Resume a recoverable prerequisite before draining again. A terminal failure leaves dependent work waiting. Submit a new task with corrected prerequisites if necessary. Every delivery uses its own committed HEAD from submission. To consume another change, integrate it yourself and submit from that new commit.

Each task gets its own workspace, deadlines, repair budget and container limits. Budget for simultaneous resources and provider calls. Completion lines can arrive out of order. A successful worker exit means the eligible queue drained. Ctrl+C or SIGTERM stops new parallel claims and waits for dispatched tasks. After a hard kill, surviving children retain the locks. Restart once they exit, then inspect interrupted runs before resuming. [Recovery details](architecture.md#state-and-recovery)

### GitHub draft PRs

Drafts start disabled. Install GitHub CLI once, authenticate with `gh auth login --hostname github.com` and check `gh auth status --hostname github.com`. Factory reuses the CLI's login. Never paste tokens into Git remotes, tasks or project settings.

GitHub.com needs no settings file. For Enterprise, privately create `$XDG_CONFIG_HOME/software-factory/github.toml` (default `~/.config/software-factory/github.toml`, mode 600) with approved hostnames. Use `gh auth login --hostname code.example.org` for each approved host. These are optional machine defaults.

```toml
enterprise_hosts = ["code.example.org"]
remote = "origin"
```

From the intended checkout, inspect the local proposal then query the authenticated repository metadata. Factory selects origin or a sole remote unless overridden. Use `--github-remote upstream` when necessary. SSH, SCP-style Git and credential-free HTTPS URLs work. Review the returned hostname, repository and actual default branch. Only run the approval command for an authorized destination.

```sh
factory onboard --repo .
factory onboard --repo . --github
factory doctor --repo . --github
factory onboard --repo . --approve-drafts github.com/hobrian3/software-factory
```

The approval lives in a mode-600 file under the operator's private software-factory/github directory, scoped to the Git common directory. Linked worktrees share this decision. New clones need separate approval. At publication Factory rechecks the selected remote, approval generation, GitHub repository ID, default branch and push permission. If they change, inspect and renew approval. Doctor reports authentication and repository permissions separately from Docker readiness. Push permission alone cannot prove token scopes, branch rules or permission to open PRs. `factory onboard --repo . --disable-drafts` removes the standing approval, including for pending work tied to it.

For daily use, submit with the existing approved live agent and `--review enforced`. No destination arguments are needed. Use `--no-draft-pr` to keep a delivery local. Demo, advisory and offline work never automatically writes to GitHub. An explicitly authorized delivery completed offline remains eligible for manual reconciliation.

For **one delivery only**, add `--review enforced --draft-pr hobrian3/software-factory --pr-base main` to the submission. Substitute the approved GitHub repository and branch. Explicit one-run authorization is independent of standing approval. Project configuration, agent output and previews cannot grant it. Use a clean GitHub.com HTTPS or SSH origin for that repository, SHA-1 Git objects and a trusted GitHub CLI (`gh`) signed in with access to read the repository and create branches and pull requests. Keep credentials in the operator's credential manager. Only the worker or reconciling operator needs this access. The target's CI can run on branch creation. Review its workflows, permitted paths, audience and provider choices before opting in.

For an unconfigured run, preview offline with `factory draft RUN_ID --target hobrian3/software-factory --base main`. For an authorized run use `factory draft RUN_ID`. Preview reconstructs the verified tree locally. A scripted enforced pass can demonstrate the preview and remains ineligible for submission. Live delivery and a separate live enforced review must both pass for automatic publication. No repair or replay can substitute for the exact passing attempt and its review.

Factory checks the saved manifest, verification, patch, task scope, candidate, review, origin and remote base. Only changed candidate files and minimal Git/PR metadata go to GitHub. Review candidate content for sensitive data before authorizing this automation. The body excludes private reports, prompts and transcripts. Each branch uses the run ID and tree prefix. The worker serializes writes per state home and creates a draft without merging. A stale base requires a new verified delivery. GitHub does not atomically lock the base across API calls. Inspect any change reported during creation before proceeding.

The recorded verdict survives a publication failure. `FACTORY_OFFLINE=1` or `UV_OFFLINE=1` prevents remote draft calls. Inspect the run's private `draft.json` when present. In online mode, `factory draft RUN_ID --submit` explicitly continues or reconciles that run's original authorization. It checks existing branches and open or closed PRs, leaves conflicting refs untouched and holds unresolved writes for investigation. Check GitHub before taking any manual action. A missing response can leave an unattached commit or a branch without a PR. Do not submit a replacement blindly.

### Self-development

Use the [reference exercises](../examples/self/README.md) with an installed, reviewed harness and separate target. Keep the verifier outside the target. The same submission and authorization rules apply to other repositories.

| Command | Exit codes |
| --- | --- |
| `doctor` | 0 ready, 2 unavailable or missing configuration |
| `verify` | 0 passed, 1 failed or hidden edits, 2 unavailable |
| `run` or `resume` | 0 passed or queued, 1 failed, 2 invalid input, 3 blocked |
| `review` | 0 passed, 1 other verdict, 2 error |
| `replay` | 0 matching pass, 1 failed or different result, 2 unavailable |

## Retries and blockers

Before review, the factory retries invalid proposals, failed candidate checks, and timed-out attempts within the retry budget (`--max-retries`, default 2, range 0–10). Repeating a failed patch or exhausting attempts ends the run.

A baseline timeout, missing prerequisite, interrupted Docker client, or failed implementation process blocks the run. After you fix the cause, `resume` checks the saved patch and retries interrupted verification before asking for another proposal.

The run deadline defaults to 900 seconds (`--timeout`). Agent calls default to 300 seconds (`--agent-timeout`), legacy suites to 60 seconds, and shared runtimes to 30 seconds each.

Inspect `events.jsonl`, `report.json`, `baseline.json` for functional runs, and `attempts/NNN/verification.json`. Replay stores separate records under `replays/`. Only replay trusted local state because local legacy tests execute on the host.

## Bundle commands

For verified legacy delivery runs only. Before sharing, check the task, tracked files, and image layers for secrets. Send the printed SHA-256 through a trusted channel.

```sh
factory bundle create RUN_ID --portable --include-image --output run.tar
```

On the receiving machine, set `TRUSTED_SHA256` to the digest supplied separately by the trusted sender.

```sh
factory bundle inspect run.tar
factory bundle verify run.tar --sha256 "$TRUSTED_SHA256"
factory replay --bundle run.tar --sha256 "$TRUSTED_SHA256"
```

`inspect` and `verify` neither load images nor execute tests. Replay can load a missing embedded image into local Docker, where it stays cached. Never import an untrusted image. Imported pytest suites run in a separate container. Review their criteria independently.

Omit `--include-image` if the exact image is cached. Without `--portable`, supply `--repo PATH` with the pinned commit for verification and replay. The verifier and dependency fingerprints must match.

## Evaluations

| Command | Default behavior |
| --- | --- |
| `factory eval list` | List scenarios and configurations. |
| `factory eval run` | Validate 11 defective/reference pairs in Docker. |
| `factory eval run --suite identifiers --tests test_generated.py` | Probe a pytest file importing `process` from `processor` against both variants. Build the Python image first. |
| `factory eval review --suite regression --json` | Score a scripted reviewer that passes everything. Use `--repeat 2` to measure consistency. |
| `factory eval compare` | Preview the A–H pilot budget. Add `--demo` for scripted execution. |

Live evaluation requires `--live` and `--max-calls`. The limit is 40 adapter calls per batch. A full reviewer pass requests 22 calls. Call budgets do not cap tokens or charges.

A review finding must match the annotated file, line, category, mechanism, and consequence to count as a hit. Any finding on a clean control is a false positive. Inspect ambiguous matches manually. Consistency measures agreement across repeats.

In the implementation benchmark, A/B use one-shot Codex/Copilot. C/D add repair. E/F add same-provider enforced review. G/H use cross-provider review. Check `hidden_evaluated` for coverage. The default pilot allows up to 14 implementation calls and 8 reviews. The full regression matrix requires up to 242 calls across batches.

Experiments keep separate queues and `evaluation.json` under `FACTORY_HOME/evaluations/ID`. Missing usage and undefined rates are `null`.

## Offline verification

The [offline CLI archive](#offline-installation) supplies Python wheels. Verification needs Docker and the check images. The following Linux smoke test needs no model or credentials. Live Codex or Copilot use separately requires provider access and authentication.

**Connected preparation.** Use a trusted checkout and a machine matching the destination architecture. From the Factory root, prepare the demo, Python preset and [invoice](../examples/invoices/README.md) images. Use a new transfer directory.

```sh
docker pull python:3.12-slim
sh examples/python/build-image.sh
sh examples/invoices/build-image.sh
transfer="$(mktemp -d)"
docker image save -o "$transfer/check-images.tar" python:3.12-slim software-factory-python:local invoices-check:local
(cd "$transfer" && sha256sum check-images.tar >check-images.tar.sha256)
echo "$transfer"
```

Transfer both files and the reviewed checkout through approved channels. Authenticate the checksum separately. Include any additional images named by your profile. Browser checks also need the [browser image](#browser-checks).

**Disconnected machine.** Install the CLI separately. From the transfer directory run the following with the local Linux Docker daemon ready. Loading restores the saved tags, so check for conflicts first. Stop if verification fails.

```sh
sha256sum -c check-images.tar.sha256 && docker image load -i check-images.tar
```

Then from the transferred Factory root run the smoke test below. It uses a new target and private state. Git needs a configured commit identity.

```sh
export FACTORY_OFFLINE=1
lab="$(mktemp -d)"
export FACTORY_HOME="$lab/history"
cp -R examples/invoices "$lab/target"
cd "$lab/target"
git init -q
git add .
git commit -m "Invoice checks"
factory doctor --repo .
factory verify --repo .
```

Expect `verification_ready` to be true and `development passed`. A missing image requires another trusted transfer. A missing import requires rebuilding the application image before transfer. Factory disables networking in the check container. `FACTORY_OFFLINE` suppresses update requests. It does not configure the host network.

## Offline installation

Before disconnecting, install uv and native CPython 3.12, then run `uv python find --offline --no-python-downloads --no-config --system cpython@3.12`. Have a POSIX shell, tar with gzip support, a SHA-256 utility and writable user tool directories. Follow the [installer checklist](../scripts/offline/README.md#before-disconnecting) for architecture, libc and filesystem requirements. Transfer a trusted, version-matched archive and checksums. A standard wheel alone needs its dependencies separately.

Download the matching archive and `SHA256SUMS` from the [qualified v0.11.2 release](https://github.com/hobrian3/software-factory/releases/tag/v0.11.2). Choose `software-factory-0.11.2-offline-linux-amd64.tar.gz` for Linux x86_64 or `software-factory-0.11.2-offline-macos-arm64.tar.gz` for native Apple Silicon. From the download directory, set `archive` to the matching filename and run:

```sh
grep -F "  $archive" SHA256SUMS | shasum -a 256 -c - &&
  tar -xzf "$archive" &&
  (cd software-factory-offline && ./install.sh)
```

For an existing installation, follow [upgrades and rollback](#upgrades-and-rollback). The offline CLI archive excludes Docker and project images. Follow [offline verification](#offline-verification) for those.

The historical examples below document the original installers and their limitations.

### Published v0.6.0 installer

The [published release](https://github.com/hobrian3/software-factory/releases/tag/v0.6.0)
includes a wheel, source distribution and **Apple Silicon** offline archive.
Download the [Mac archive](https://github.com/hobrian3/software-factory/releases/download/v0.6.0/software-factory-0.6.0-offline-macos-arm64.tar.gz)
and [SHA256SUMS](https://github.com/hobrian3/software-factory/releases/download/v0.6.0/SHA256SUMS)
to one directory before disconnecting. With native CPython 3.12 and uv installed,
run the following in that directory.

```sh
archive=software-factory-0.6.0-offline-macos-arm64.tar.gz
grep -F "  $archive" SHA256SUMS | shasum -a 256 -c -
tar -xzf "$archive"
cd software-factory-offline
./install.sh
export PATH="$(uv tool dir --bin):$PATH"
factory --help
factory skills install
```

Stop if the checksum fails. The [v0.6.0 script](https://github.com/hobrian3/software-factory/blob/48abf4e7dcf05e162466304119c3b6b1c67611c3/scripts/offline/install.sh)
supports a plain installation. It does not implement the new installer flags or
the update command. To use the standard wheel with an approved package index,
install from the downloaded wheel or run this connected command.

```sh
uv tool install https://github.com/hobrian3/software-factory/releases/download/v0.6.0/software_factory-0.6.0-py3-none-any.whl
```

### v0.6.1 release targets

These are archive targets. Native verification is required before publication. The v0.6.0 release does not include a Linux archive.

For a user-level installation, preinstall uv (tested with 0.13.3) and native
CPython 3.12. No package index, existing cache or administrator access is needed.

| Archive suffix | System | Python |
| --- | --- | --- |
| `macos-arm64` | macOS 11+ on Apple Silicon, native terminal | CPython 3.12 |
| `linux-amd64` | Linux x86_64, glibc 2.17+ | CPython 3.12 |

These targets describe installation. Docker, verification images, model providers
and project dependencies remain separate. Standard wheel and source installation
still support Python 3.12+.

Download the archive and SHA256SUMS from the same [trusted release](https://github.com/hobrian3/software-factory/releases)
or approved mirror. Verify the hash before running anything. Use a fresh extraction
directory. For example, on Apple Silicon with v0.6.1, run

```sh
archive=software-factory-0.6.1-offline-macos-arm64.tar.gz
grep -F "  $archive" SHA256SUMS | shasum -a 256 -c -
tar -xzf "$archive"
cd software-factory-offline
./install.sh --verify
./install.sh
"$(uv tool dir --bin)/factory" --help
```

On Linux substitute `linux-amd64` and use `sha256sum -c -`. Put the directory
printed by `uv tool dir --bin` on PATH. The installer accepts a repeat invocation,
synchronizes missing packaged skill links and preserves custom entries.
Check `factory skills list` for conflicts. Keep the archive for recovery.

## Updates

These commands start with v0.6.1. There is no automatic download or installation.

Update management operates on the current user's uv tool installation. The original
installation method does not determine connectivity. No update path resolves packages
against PyPI. Do not run an installer while other users or processes are using the
same tool. Keep the original interpreter installed.

| Command | Behavior |
| --- | --- |
| `factory update --check` | Request the latest stable version without downloading any assets. |
| `factory update` | Show the version change and request approval before downloading the checksums and native archive. Declining leaves the installation untouched. |
| `factory update --yes` | Explicitly authorize this download and installation for an unattended run. |
| `factory update --offline PATH` | Authorize a local upgrade from an extracted directory or an archive with its adjacent SHA256SUMS. |
| `factory update --rollback` | Restore the last compatible tool environment without a download. |

Automatic discovery is off by default. Set `FACTORY_UPDATE_CHECK=1` to allow a
background request on ordinary commands, at most once every 24 hours per source.
A later command prints a cached notification to stderr. Explicit checks request
fresh metadata. Failures do not block regular commands. Set `FACTORY_OFFLINE=1`
or `UV_OFFLINE=1` to disable automatic and manual network checks. Local upgrades
and rollback still work. These settings control updates, not agent or Docker access.

The default metadata endpoint is GitHub Releases for `hobrian3/software-factory`.
To use an internal mirror, set `FACTORY_UPDATE_SOURCE` to its HTTPS **latest stable
release JSON** URL. Serve a GitHub-compatible response such as

```json
{
  "tag_name": "v0.6.1",
  "draft": false,
  "prerelease": false,
  "assets": [
    {"name": "SHA256SUMS", "browser_download_url": "https://packages.example.org/v0.6.1/SHA256SUMS"},
    {"name": "software-factory-0.6.1-offline-linux-amd64.tar.gz", "browser_download_url": "https://packages.example.org/v0.6.1/software-factory-0.6.1-offline-linux-amd64.tar.gz"}
  ]
}
```

Provide a matching asset for each supported platform. Use trusted HTTPS endpoints
and your organization's approved proxy and CA configuration. The client does not
provide mirror login or a certificate bypass. Checksums detect corruption, but an
attacker controlling both the archive and checksum file could replace both.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| `factory` missing or wrong version | Run `uv tool list`, `command -v factory` and `uv tool dir --bin`. Add that bin directory to PATH and open a fresh shell. Check for an active virtual environment shadowing it. |
| Package download blocked | Use your approved uv index and proxy settings for a standard install. Ask for a trusted mirror of the platform archive and SHA256SUMS if no index is reachable. An internal Python index and an update metadata endpoint serve different purposes. |
| TLS validation fails | Check the machine clock, approved proxy, certificate chain and corporate CA installation for the failing client. Keep verification enabled. Transfer verified assets offline if access is prohibited. |
| `environment_ready` is false | Confirm the Git root and committed HEAD. Run the [workstation checks](#workstation-checks). Start the approved daemon or ask IT for access to the correct Linux context. |
| Unsupported engine or a limit reports `false` | Use Linux cgroup v1 or v2. Ask the runtime administrator to enable CPU quotas, memory and swap accounting and PID controls in the engine VM. Repeat the checks before retrying. |
| Mount denied or source missing | Check that the daemon can read the host temporary directory. Use an approved shared location for `TMPDIR` and retry with a disposable project. |
| Missing image or Python module | Check `docker image ls`. Prepare images from the Factory checkout or load approved archives. Install project libraries into the check image. Host installations cannot supply them. |
| Missing or invalid profile | Run `factory onboard --repo .`. Review [project settings](#project-setup), commit them or supply a trusted profile with `--verification`. Resolve relative paths from the profile directory. |
| Empty checks or unsupported capability | `checks = []` selects nothing. Choose a reviewed preset that discovers tests or configure `commands`, `data` or `browser` with matching settings. JavaScript discovery alone does not configure npm execution. |
| Local edits rejected | Commit reviewed changes under `.factory/`. Check `git status --short` and `git ls-files -v`. Remove sensitive, oversized or symlink edits from the candidate. Keep private state outside the repository. |
| Run blocked | Inspect the saved report. Restore the missing prerequisite or supply authorized evidence, then follow [recovery](#retries-and-blockers). Never resubmit an uncertain provider dispatch blindly. |
| Upgrade failed | Stop active commands and use the same account, interpreter and tool paths. Follow [rollback](#upgrades-and-rollback). Retain the old state backup and runtime images. |

## Upgrades and rollback

1. Stop workers and back up private state, including SQLite and run artifacts.
   Keep the old wheel, interpreter, dependency constraints and runtime images.
2. For v0.6.0 or earlier, run `./install.sh --upgrade` from the verified new
   archive. For newer uv tool installations, use an update command above. The
   checkout workflow remains `uv tool install --force .` followed by
   `factory skills sync` for existing shared skills.
3. Check `factory status` and replay a known run. Matching Python patch, verifier,
   dependencies and runtime images are still required. A compatible existing
   CPython 3.12 interpreter is reused on upgrade.

For a managed upgrade, run `factory update --rollback` or `./install.sh --rollback`
to restore the previous tool. This leaves newer execution data intact. If the
process was killed mid-upgrade, rerun the installer from the verified bundle to
recover. Keep the same HOME, UV_TOOL_DIR and UV_TOOL_BIN_DIR. An older CLI or
another state directory can lack a shared execution lock, so stop those commands
first. The parent of the uv tools directory must be writable and on the same filesystem as the tool.

For a manual checkout installation or incompatible runtime, preserve newer state
separately and reinstall the old wheel with matching dependencies and state backup.
Never edit recorded versions or digests to force replay.

## Evidence-driven improvements

Use one private, absolute FACTORY_HOME per authorized trust domain, outside every target. Keep separate XDG_CONFIG_HOME directories for corporate and personal work. Protect each directory with mode 700. Never point a personal installation at corporate state. This workflow has no background sender or model.

### Triage

```sh
factory improvements analyze
factory improvements list --priority P1
factory improvements list --status proposed
factory improvements --json metrics
factory improvements inspect "$id"
factory improvements propose "$id"
```

Set `id` to a listed improvement ID. Group options such as `--json` and `--out` go before the subcommand. Terminal outcomes, preparation attempts and operator errors are collected without prompting. Analyze imports retained task, preparation, image, replay and compatible benchmark records. Run it again after a storage interruption or a benchmark. It never reruns a task. Historical mutable reports cannot restore overwritten states. The standalone installer stages sanitized receipts in the installations directory. The improvements CLI imports them without making the installer migrate an older database. Replay continues to write only its own JSON files. List, metrics and analyze index these automatically, keeping insufficient evidence separate from mismatches. Failures before argument parsing or without accessible state remain outside collection.

Inspect shows private history, confidence and action. Priority is a triage aid. An operator-confirmed integrity incident remains P0 even once. Confirmed misclassification or recurrent interruption, compatibility and verification risks are P1. Other frequent, blocking, performance and support observations are P2. Remaining unconfirmed symptoms are P3. Ties favor broader impact, frequency, blocks and measured duration. Durations include failed work that might be reusable. A registry prefix denial may simply need explicit configuration. Check operator settings before proposing a product change.

Use `factory improvements confirm integrity` or `factory improvements confirm misclassification` only after independent operator assessment. Each confirmation is a distinct operator report unless you supply the same generic `--signature`. Only its digest is retained. For other cases, retain unknown causes. A proposal is a deterministic specification outline with a synthetic procedure. It cannot prove a cause. Review every suggested control. Use `factory improvements dismiss "$id"` or `factory improvements reopen "$id"` for triage. Reopening requires a new proposal and approval.

### Local correction

Use a trusted installed harness outside the target and a separate committed development checkout. Create a private mode-600 file at `$FACTORY_HOME/improvements.toml`. Replace the example checkout with an absolute canonical path. Set the integration ref to an independently maintained branch, never a candidate branch.

```toml
checkout = "/absolute/path/to/software-factory-development"
integration_ref = "refs/remotes/origin/main"
destination = "github.com/hobrian3/software-factory"
issues = false
drafts = false
```

After reviewing the proposal, prepare the [task](architecture.md#task-contract), versionless Python verification profile and its independent Python tests outside the target. These tests run in the trusted harness and must come from the operator. Use only synthetic inputs, a failing example exercising the original symptom, a passing control and relevant historical checks. The operator must check semantic relevance. This first workflow supports Python black-box acceptance with optional project checks. Versioned data and browser harnesses remain available through regular delivery. Approval generates a task from the reviewed scope and criteria and freezes the profile, suite, base and Docker image ID.

```sh
factory improvements approve "$id" --task "$task" --verification "$profile"
factory improvements reproduce "$id"
factory improvements implement "$id" --fixtures "$proposals" --review-fixtures "$reviews" --retries 1
factory worker --jobs 4 --per-repo 2
factory improvements inspect "$id"
factory inspect "$run_id"
FACTORY_OFFLINE=1 factory replay "$run_id"
```

The implementation command queues exactly one delivery. Scripted fixtures are test controls. For a separately authorized live run, replace both fixture options with explicit `--agent` and `--review-agent` choices. Live providers may receive the selected target context. Never select them for restricted material without approval. Each implementation has zero retries by default and a maximum of two. Blocked work retains its existing run ID. Dismissing a blocked or superseded implementation prevents stale resume and publication. Investigate uncertain dispatch before using the normal resume procedure. A failed implementation needs explicit reopening and renewed approval. Neither observations nor worker restarts enqueue another improvement.

The next improvement command reconciles a finished run. After independent integration use `factory improvements resolve "$id"`. This compares the trusted local ref with the exact verified Git tree and ancestry, validates enforced review and reruns the frozen suite including project checks. It never fetches or integrates code. Refresh your local integration ref independently. A branch containing additional changes needs separate verification. A later matching observation reopens the finding.

### Optional external actions

Everything stays local by default. Inspect the full private record first. After organizational approval, `factory improvements export "$id" --authorized` prints a generic allowlisted specification. Review the output before transferring it. No source, raw evidence, original task, paths or credentials are included. Do not copy a state directory between domains.

For **issue-only** access set `issues = true`, `drafts = false` and the exact destination in the private file above. Select the same `FACTORY_HOME` throughout. Before approving the improvement, authorize the checkout from the operator terminal. Use the actual target in place of this example.

```sh
factory onboard --repo "$checkout" --approve-issues github.com/hobrian3/software-factory
```

This checks the authenticated repository, selected remote, default branch and availability of Issues. It does not create a test issue. The result `issue_write_unverified` means GitHub will enforce Issues write access on submission. Repository push access is unnecessary. Approval is private to this checkout and state home. If using `improvements --out`, select that same directory with `FACTORY_HOME` when onboarding.

After approval and reproduction, preview with `factory improvements issue "$id"`. Only after organizational authorization, send once with `factory improvements issue "$id" --submit --authorized`. This creates no implementation run or draft. If the response is lost, run `factory improvements inspect "$id"` and search open and closed issues in the approved repository for the improvement ID. Confirm the result with the repository owner. The uncertain reservation stays in place. Do not delete it or retry from another home.

Revoke with `factory onboard --repo "$checkout" --disable-issues`. A changed checkout, destination or renewed approval requires a new improvement approval and reproduction. Earlier draft approvals remain valid for drafts only. If you previously enabled drafts solely to submit issues, revoke that separate standing permission with `factory onboard --repo "$checkout" --disable-drafts`. Older improvements without a frozen issue approval need a new approval cycle before issue submission.

For **draft PRs**, use [GitHub onboarding](#github-draft-prs) separately. Standing draft approval still requires push permission and can enable ordinary eligible deliveries across state homes. Improvement deliveries additionally require `drafts = true` and explicit `--publish-draft` on a live implementation. Review the task scope and target workflows first. Use the draft command for preview and reconciliation. Factory never merges or releases.

### Effectiveness

Metrics count operational events, including separate candidate and repair failures. Rates use observations within each component and version. One run can contribute more than one event. Repository totals count distinct known repositories among affected observations. Since v0.11.2 the local identifier binds the resolved Git common directory and its filesystem identity. Aliases, linked worktrees and subprojects share a count. Separate clones count separately. Moving or replacing a checkout can change its identity.

Use `factory improvements --json inspect "$id"` to see each opaque project and repository identifier. A null repository ID means unknown. The `unattributed_observations` count includes legacy observations without a confirmed identity and events with no repository. These still contribute to occurrence counts. Analysis never infers a past identity from today's checkout or rewrites old project identifiers. Earlier test receipts remain in the history.

Recurrence uses observed reopenings per resolution. Timing starts at first observation. Missing values mean insufficient evidence. Do not infer reduced defects or operator effort from silence. List, metrics and analyze automatically compare retained benchmark sessions. Benchmark imports require equal environment, self target, methodology and outcomes, at least five clean samples per mode and a median increase of at least 10% for a performance finding.

## GitHub issue inbox

The development issue inbox uses the selected Git remote and existing GitHub CLI
authentication. Use repository metadata and Issues read permissions. For a GitHub
Enterprise host, use the existing private GitHub host configuration.

```sh
factory issues sync --repo .
factory issues list --repo .
factory issues draft 42 --repo .
factory issues watch --repo . --interval 60
```

Sync imports open issues labeled `factory`. List and draft use the private inbox
offline. Draft shows the cached request reference and whether it was held at
the last sync. Stop the foreground watcher with Ctrl+C. A failed poll retains
the previous snapshot. The label identifies requests for inspection. Delivery requires the separate operator grant below.

For a scoped task preview, keep a mode-0600 operator policy and verification
profile outside the checkout. Fill the approval table with the immutable
issue ID and exact revision from the latest inbox entry.

```toml
host = "github.com"
target = "example/service"
repository_id = 99
base = "trunk"
verification = "/absolute/private/verification.toml"
allowed_paths = ["service.py"]
acceptance_criteria = ["Match the independently recorded service output"]

[approvals]
200 = "replace-with-the-cached-issue-revision"
```

```sh
factory issues draft 42 --repo . --policy "$policy"
```

The preview includes untrusted issue text for local inspection and hashes of
the verification inputs. An issue edit invalidates the approval on the next
successful sync.

## GitHub issue delivery

Use one dedicated runner, one private Factory state home and one writer per
target. Coordination uses local SQLite and file locks. Independent runners or
state homes cannot coordinate issue ownership. Keep the same state home for
recovery. Start from a trusted checkout with Git, Docker, a preloaded verification
image, Codex and authenticated GitHub CLI. GitHub discovery uses the configured
remote, origin or a sole remote. Configure `remote` and `enterprise_hosts` in
the existing private GitHub settings for enterprise hosts.

Read access needs repository metadata, issues, issue events and Git contents.
Publishing additionally needs contents and pull request write permission.
Merge monitoring reads checks, pull requests, reviews, review threads, rules and
branch protection (administration read). Use an identity subject to branch
protection. Grant no bypass. Check enterprise support before enabling writes.

[GitHub branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)
is available on public repositories with GitHub Free. Private repositories
require Pro, Team or Enterprise. If protection cannot be enforced or inspected,
keep automatic merging disabled.

### One-time setup

Choose a private directory outside every checkout. Prepare a reviewed external
verification profile and operator-owned acceptance files. The example uses
the existing independent Python profile format. Make the profile and policy
mode 0600 and remove group and other write permissions from test inputs.
Set the absolute state path before discovery.

```sh
export FACTORY_HOME="$HOME/.local/state/factory-runner"
policy="$HOME/.config/software-factory/service.toml"
factory issues setup --repo .
factory issues sync --repo .
factory issues list --repo .
```

Copy the six identity values from setup into the private policy. The following
illustrates a reusable class of work. Replace the example values. Enabling
execution authorizes live planning, implementation and independent
review. The call budget uses one planning response and at most one initial
implementation plus `retries` repairs per issue. Use provider-side billing
limits for monetary caps. `batch` limits newly reserved issues per cycle.

```toml
host = "github.com"
target = "example/service"
repository_id = 99
base = "trunk"
checkout = "opaque-checkout-identity-from-setup"
state = "/absolute/private/state"
verification = "/absolute/private/verification.toml"
allowed_paths = ["src/service.py", "src/format.py"]
acceptance_criteria = ["Match the external service contract"]
maintainers = ["approved-maintainer"]
execute = false
publish = false
merge = false
paused = false
jobs = 2
batch = 2
timeout = 600
retries = 1
checks = ["verify"]
sensitive_paths = ["auth/"]
```

Each sync makes one additional GraphQL read per imported issue. Allow read access
to issue text, labels, label actors and timeline events. Verify these fields on
your Enterprise version. Each authorization check reads fresh REST and GraphQL
evidence. Size the polling interval for the issue count and API budget. More
than 100 labels or 100 filtered events, conflicting snapshots or an unknown
active label application or actor leave the issue ineligible. An empty revision
indicates unavailable evidence. A transport failure retains the prior inbox.

Comments and PR references can advance GitHub's activity timestamp without
changing approval. Text edits, renames, label changes (including a temporary
hold), closure, reopening and transfer invalidate earlier delivery evidence.
After upgrade, sync again and inspect the current request before replacing
an explicit revision. A stale explicit entry blocks maintainer fallback.
Previous receipts and held PRs stay in place for manual review. Restarting
the watcher cannot renew an approval or republish a held delivery.

A trusted maintainer applies `factory` strictly after the latest edit. Alternatively
use the exact issue ID and revision under `[approvals]`. Optional `[profiles]`
entries map immutable issue IDs to private profile paths. Optional `[after]`
entries map issue IDs to arrays of prerequisite issue numbers. Ordering waits
for a passing delivery, while integration requires a refreshed base.
Set `batch` and `jobs` above one to admit and run independent issues together.
The worker serializes overlapping writes and conflicting reads, including
repository guidance. Integration runs serially. After a merge, Factory fetches
the updated default branch into private storage. A peer verified on the old
base needs human revalidation. An unclear plan or missing acceptance requires
operator clarification.

### Issue agents

Append these tables to the private policy **before** starting a batch. Replace
the example ID with the immutable `issue_id` from `factory issues list`. Replace
the example model with an approved identifier or omit it for the adapter default.

```toml
[agents]
planner = { agent = "codex" }
implementer = { agent = "copilot", model = "approved-copilot-model-id" }
reviewer = { agent = "codex" }

[issue_agents."200"]
implementer = { agent = "codex" }
reviewer = { agent = "copilot" }
```

Each issue binding replaces the entire repository binding for that role.
Unspecified roles default to Codex. A legacy top-level `model` applies to all
three Codex roles. To migrate, remove it and put that model on each desired
role. Do not combine the two formats. Agent choices grant no permissions.

Install each selected CLI on the runner. Configure Codex as for ordinary
deliveries and supply `COPILOT_GITHUB_TOKEN` only through the worker environment
for Copilot. GitHub CLI authentication alone does not supply this token.
Dry runs show requested models with availability unverified. They refresh
GitHub reads without executing providers. Inspect `planner_agent`, `planner_model`,
`agent`, `agent_model`, `review_agent` and `review_model` with `factory inspect`.
A null model requests the default. These are requests, not proof of the
served model. Older runs may have no planner evidence.

Planning, implementation and independent review use separate sessions.
Repairs retain the implementer. There is no automatic fallback. Inspect
ambiguous calls before explicitly retrying a pre-execution hold. Editing
even one override changes the whole grant and can suspend other deliveries.
To roll back, stop polling, reconcile outstanding work under its original
policy, then restore the previous settings for new work. Keep all receipts.

### Daily operation

```sh
factory issues run --repo . --policy "$policy" --dry-run
factory issues draft 42 --repo . --policy "$policy"
factory issues run --repo . --policy "$policy"
factory issues watch --repo . --policy "$policy" --interval 60
factory issues list --repo .
```

The dry run refreshes the cache and previews work. Set `execute = true` to
authorize dispatch. Add `publish = true` to open ready linked PRs for human
review. Set `merge = true` only for approved automatic integration. The
conservative automatic path requires strict required checks pinned to their
GitHub app, enforced protection, complete rule evidence, a clean merge state
and resolved threads. Merge queues, unsupported rules, missing approval,
sensitive changes and changed bases require human handling. Inspect the
recorded reason and original run. Changes to policy or acceptance evidence
invalidate the earlier grant. A stale PR needs fresh verification and review.

### Protected merging

Enable merge commits and require a PR. Require branches to be up to date,
pin each required check to its GitHub App, enforce protection for administrators
and require conversation resolution. Match `checks` to the exact job names.
Use classic protection without additional active rulesets or a merge queue.
Factory submits the verified head with the merge-commit method. It never
approves its own work or uses an administrator override.

With a PR review policy and no GitHub review decision, Factory requires an
explicit zero approval count and both code-owner and last-push approval
requirements disabled. A positive requirement needs an approved decision.
A pending check waits. Failed checks, a return to draft or a required human
decision leave the PR open. Inspect the hold before taking further action.

### Pause and recovery

Use Ctrl+C to stop polling. Set `paused = true` in the policy to suspend the
next authorized action, or remove the policy to revoke it. To start a paused
process set `FACTORY_ISSUES_PAUSED=1`. Use `hold` or `factory-hold` on a
request or PR. An in-flight provider call can finish. Inspect local status
and evidence before retrying.

```sh
factory issues list --repo .
factory inspect "$run_id"
factory issues reconcile 42 --repo . --policy "$policy"
factory issues retry 42 --repo . --policy "$policy"
factory issues run --repo . --policy "$policy"
FACTORY_OFFLINE=1 factory replay "$run_id"
```

Reconciliation reads matching PR identities. Retry releases only inspected
pre-execution reservations. A fresh cycle checks prior branch and PR receipts
and can recover a confirmed remote success. Investigate ambiguous writes,
interrupted provider dispatch and failed deliveries manually. Never repeat an
uncertain write. Use a new approved request for a new attempt after terminal
failure. Retain the private state and Git mirror for replay.

## Portable verification

From any editor, use a trusted configured Git checkout and preloaded images.

```sh
factory verify --repo . --json
echo "$?"
```

A passing snapshot exits 0. A failed check exits 1. Inspect the JSON status and named checks. No coding provider is needed. This says nothing about the editor or author. Managed delivery separately pins a commit, reconstructs the patch and applies operator acceptance and review. The six canonical instructions live under `.agents/skills`. Use the CLI directly if your client does not discover them. Skill installation does not prove client discovery. No native Cursor integration or Piccolo runtime is qualified here.

### Local issue review with Pi

| Issue role | Adapters |
| --- | --- |
| planner | codex, copilot |
| implementer | codex, copilot |
| reviewer | codex, copilot, pi |

Repairs reuse the implementation binding. Pi is optional and restricted to local review of GitHub issue deliveries. Keep publication and merge disabled. No Pi-reviewed run can be promoted later. Other roles still send data under their existing policies.

Use an operator-controlled Node installation on PATH (tested with Node 24.22.1) and a trusted loopback OpenAI-compatible server at `http://127.0.0.1:PORT/v1/chat/completions` that accepts an inert local key. Protect the port from other users. The following optional one-time setup assumes an absolute private FACTORY_HOME outside every checkout and an approved npm source. Use an unused directory, and set the port to your own endpoint.

```sh
umask 077
mkdir -p "$FACTORY_HOME/pi"
npm install --prefix "$FACTORY_HOME/pi" --ignore-scripts --save-exact @earendil-works/pi-coding-agent@1.10.0
printf 'port = 8080\n' > "$FACTORY_HOME/pi/plain.toml"
```

Replace the agents table in your external policy with this example. Replace the exact model ID with one approved locally. For an issue override set the same complete reviewer binding in the appropriate issue_agents table.

```toml
[agents]
planner = { agent = "codex" }
implementer = { agent = "codex" }
reviewer = { agent = "pi", profile = "plain", model = "physical-test" }
```

Preview with `factory issues run --repo . --policy "$policy" --dry-run`. Preview checks local prerequisites without contacting a model. A missing or invalid private runtime blocks selection. Pi runs with fresh private state, tools and resource discovery disabled. The server must return one streaming choice, the requested model ID on each data chunk, a stop reason and a final [DONE] marker. Factory checks the endpoint identity against Pi's report. Neither can attest the physical weights. Zero or unreported usage and cost remain unknown. Do not automatically retry an interrupted review.

```sh
factory inspect "$RUN_ID"
FACTORY_OFFLINE=1 factory replay "$RUN_ID"
```

Compare the attempt's candidate digest and test integrity decision with the matching review's provider, model, observed model, runtime and verdict. Replay checks deterministic outcomes without invoking any reviewer. Pause intake and reconcile outstanding grants before restoring the previous reviewer for new work.

### Public command index

Each group name is also a command. The index excludes hidden and framework options.

```text
. update run draft status findings note-finding link-finding metrics inspect review replay resume worker onboard diff verify verify-image prepare doctor
skills install list uninstall sync
improvements list inspect analyze dismiss reopen confirm propose approve reproduce implement resolve export issue metrics
issues sync list draft watch run setup retry reconcile
eval list run compare review
bundle create inspect verify
maintenance check assess status
```

## Maintenance

The mapped defaults below are checked against their Python declarations.
`factory worker` resolves `@DEFAULT` from the state directory.

| Interface | Default |
| --- | --- |
| `factory worker --out` | `@DEFAULT` |
| `factory worker --jobs` | `1` |
| `factory worker --per-repo` | `1` |
| `Grant.jobs` | `1` |
| `Grant.batch` | `2` |
| `Grant.retries` | `1` |
| `Grant.merge` | `false` |
| `Grant.publish` | `false` |

### Installation and opt-in

Use a trusted installation outside the checkout. Review the repository's
[policy](../.factory/maintenance.toml) at the approved base. A second application
could commit this mapping in the same location.

```toml
version = 1
exclude = ["vendor", "generated"]
[[interfaces]]
source = "app.py"
symbol = "run"
command = "demo run"
guide = "Guide.md"
```

Map one top-level Python function per command. Use literal defaults and conventional
long flags derived from parameter names. For a settings class, replace `command`
with `settings = ["jobs"]` listing public fields. Add a backticked command name
and one row per default using the table format above. Defaults are JSON literals
or symbolic references such as `@DEFAULT`. To validate a partial TOML example
against selected class keys and literal types, use a fence like ```toml Grant.
Dynamic registration, aliases, custom converters, behavioral prose and unrelated
languages need human review. Keep the existing public command index test.

```sh
factory maintenance check --repo . --base "$BASE_SHA" --head "$HEAD_SHA" --json
factory maintenance assess --repo . --revision "$HEAD_SHA" --json
factory maintenance status --repo . --json
```

Land the reviewed `.factory/maintenance.toml` on the target branch **before**
enabling the PR check. The checker reads policy from `--base`. If only the
head has a mapping, it exits 2 with `missing_history_policy_or_analysis`.
Confirm the file exists at the target revision as well as checking history.

Install the [read-only CI example](../.github/maintenance.example.yml) in
`.github/workflows` on an ephemeral runner with the audited CLI at the indicated
absolute path. Protect the workflow through repository rules and run it from a
trusted base. Include every PR regardless of author or label. Require an up-to-date
head and rerun after a base advance. Check the recorded target and head, fetch full
history if the merge base is unavailable. Manual assessment leaves watcher counters
untouched. Keep results in private state, never attach raw reports to public PRs.

For the maintenance watcher, grant the GitHub identity **Pull requests: Read**
on the selected repository in addition to the [inbox permissions](#github-issue-inbox).
The watcher reads merged PR history across labels and authors. This requires
no write access. A watcher without a policy only syncs the issue inbox.

For managed GitHub delivery, add the digest below as a quoted top-level
`maintenance_sha256` in the private issue policy. Include each approved source
and its exact existing guide in `allowed_paths`. A mapping grants no write rights.
Finish outstanding work under its original grant before changing policy.

```sh
git show "$BASE_SHA:.factory/maintenance.toml" | sha256sum
factory issues watch --repo . --policy "$policy" --interval 60
```

The planner sees the mapping. Factory reserves mapped guides for selected
sources, including potential internal changes, so tasks sharing a guide wait.
The implementer updates relevant prose and examples or explains an internal
change. Inspect the documentation decision and reviewer evidence with
`factory inspect RUN_ID`. An unchanged public surface can still need prose review.
Report mode adds no rejection. Only after local qualification, optionally set
`enforce = ["DOC_DEFAULT"]` above the mapping tables and renew the digest.
A selected violation fails the candidate, missing required evidence holds it.
Other selectable rules are DOC_GUIDE, DOC_CONFIG, DOC_COMMAND, DOC_OPTION and
DOC_LINK. Branch counts, complexity over ten and nesting over four stay advisory.
Only byte-identical unique moves retain complexity history. Edited moves can
look like new functions. List generated and vendor paths explicitly in exclude.
Check output for omitted files, gaps and inherited debt. Exit 1 indicates
enforced violations, 2 unavailable required inputs. Report-only gaps appear
as unverified in JSON.

### Watcher recovery

The first complete watch poll checkpoints existing merged PR IDs. Each cycle
reconciles all default-branch merges, including unlabeled and rebased PRs.
One assessment becomes due after 20 new IDs and waits until seven days after
the previous successful automatic assessment. Additional IDs join that batch.
Use one runner and private state home per target. Separate homes cannot coordinate.
Manual scans never satisfy the automatic checkpoint.

If status shows incomplete_history, check read permissions, pagination and
target identity. The limit is ten pages of 100 merged PRs. The approved pinned commit
is fetched by enabled delivery before assessment. For a read-only watcher,
the checkout must already contain it. Failed scans keep their pending IDs.

Check `factory maintenance status --repo . --json`. After three failed or
interrupted attempts, wait for the next eligible poll to report `retry_limit`.
Fix the cause and run `factory maintenance status --repo . --retry` only in
that state. It resets the attempt counter and reports `retry_requested`.
Earlier states such as `scan_failed` and `scanning` are unchanged by `--retry`.
The watcher retries on its next eligible cycle. The command itself runs no scan.

To roll back, stop the watcher, reconcile pending deliveries under the original
grant, remove the digest for new work and disable the CI example. Preserve state.
