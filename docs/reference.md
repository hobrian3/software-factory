# Operator reference

[Documentation](README.md) · [First change](getting-started.md) · [Troubleshooting](#troubleshooting) · [Architecture](architecture.md) · [Run commands](#run-commands) · [Evaluations](#evaluations) · [Upgrades](#upgrades-and-rollback)

[Issue delivery](github-delivery.md) · [Maintenance](maintenance.md) · [Approved cleanup](cleanup.md) · [Command index](#public-command-index)

For a first setup, use the [repository onboarding guide](onboarding.md).
This page is the detailed CLI and operator reference, not a beginner tutorial.
Run project commands from the target repository and `examples/` scripts from the FactoryLight checkout. If your shell can't find `factory` after installation, add the directory printed by `uv tool dir --bin` to `PATH`.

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
| Python presets | Select `pytest`, `unittest`, `ruff-check`, or `ruff-format`. Run `sh scripts/build-python-image.sh` once. The image tag is `software-factory-python:local`. |
| Versioned profile | Set `version = 1` and define `[harness]`. Start from the [data and command profile](../examples/events/data.toml) or [browser profile](../examples/annotations/verification.toml). |
| Legacy delivery | Use the [external profile](../examples/events/verification.toml). Add `--project-checks` to include reviewed presets from the working copy at submission. |

Commit approved project settings for local verification. Pull or build trusted images with dependencies ahead of time. Verification never pulls missing images.

For FactoryLight itself, run `sh scripts/build-self-image.sh` from the reviewed checkout. The committed profile runs Ruff and the non-Docker suite with Git, OpenSSH, package metadata and Tini to reap subprocesses within the PID limit. Run Docker integration tests separately as described in [development checks](../AGENTS.md#development-checks).

### GitHub CI onboarding

Use `factory onboard --github-ci` to prepare downstream GitHub Actions files offline.
Select the root of a committed Git repository. Start from a clean copy of the approved base.
Use a trusted CLI that matches the reviewed FactoryLight revision.

```text
factory onboard --repo PATH --github-ci [--automerge | --controller] [--base BRANCH]
    [--factorylight-sha PIN] [--write | --check]
```

| Option | Behavior |
| --- | --- |
| `--github-ci` | Preview the read-only **FactoryLight PR** caller at `.github/workflows/factorylight-pr.yml` as JSON. Do not combine this mode with a subproject, `--github`, `--github-remote` or approval changes. |
| `--automerge` | v0.25.0 candidate. Add `.github/workflows/factorylight-reconcile.yml` and `.factory/merge.toml` version 3. Start with built-in token reports. Generate local workflow hashes, not check approvals. |
| `--controller` | Legacy App only. Also include `.github/workflows/factorylight-reconcile.yml` and `.factory/merge.toml`. A new policy starts in `report` mode with unresolved workflow ID `0` and unconfirmed ownership. |
| `--base BRANCH` | Set the controller policy's base branch. The default is `main`. This option does not switch branches or discover the remote default. |
| `--factorylight-sha PIN` | Confirm the reviewed upstream commit. Supply 40 lowercase hexadecimal characters, not all zeros. With `--automerge`, omission selects the installed release pin. Missing or invalid release metadata requires an explicit reviewed override. Other modes show a placeholder preview without a pin. |
| `--write` | Create missing files only. Requires a confirmed pin. Preserves matching callers and valid custom policies with the same base and pin. Does not create acceptance checks. |
| `--check` | Compare local callers with the pinned templates and validate the selected policy and local acceptance inputs without writing. A passing check requires the pin. |

For [ordinary PRs](downstream.md#start-with-read-only-verification), preview `factory onboard --repo . --github-ci --automerge` first.
Review `preview`, `diff` and `native_workflows`. Caller bytes must match. Any missing, changed or extra native workflow requires review.
For new policies, the CLI suggests `native_checks` for simple PR workflows with unique static job names or IDs. Compare them with observed required contexts. Resolve matrices, expressions, duplicates and unsupported syntax manually. A local match does not prove that a workflow produced a GitHub check.

**Historical verifier example:** the following explicit pin is not for `--automerge`.

Resolve a published, approved `hobrian3/factorylight` revision to its full commit ID.
Review `.github/workflows/verify-downstream.yml` at that commit.
For the controller, also review `.github/actions/reconcile` and its dependencies there.
Do not substitute the downstream `HEAD`, a tag, a branch or an anticipated release SHA.
If the revision is unavailable, stop after preview. For the [published v0.21.0 read-only pin](downstream-pilot.md#verify-the-published-pin), confirm the commit before use:

```sh
PIN=1f3f2636f5f88925c73e2a7e299c860ba6990323
factory onboard --repo . --github-ci --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --factorylight-sha "$PIN" --check
```

Supply the approved `.factory/ci.toml` and its JSON cases separately. The check expects a version 1 data-only harness,
a digest-pinned Docker Official Image, a command array and 1–32 cases with `input` and `expected` fields.
The caller generator never substitutes `.factory/config.toml` or supplies passing examples.

Preview and successful file creation exit 0 even if `local_ok` is false. `--check` exits 0 for a local match or 2 for discrepancies.
Invalid options, unsafe paths and write conflicts exit 2. Inspect `files`, `profile`, `possible_ambiguous_workflows` and `rollout`.
In the published v0.21.1 CLI, only the exact audited reusable verifier and advisory self-check bytes bypass the ambiguity scan.
The content matters, not the filename. Other workflows that mention `FactoryLight` (any case), match common merge commands, request detected contents writes or exceed 1 MiB block `--write` and `--check`.
This scan cannot prove exclusive ownership. Inspect unknown actions and external integrations manually.
Review differences manually. Do not overwrite custom files to silence a warning.
Use `--write` only in a clean checkout with exclusive access on a filesystem that supports hard links.
The CLI stages all missing files under random hidden `.tmp` names in their destination directories.
It verifies each payload before creating a hard link at the final name without overwriting existing files.
The full installation and rollback are not atomic. On error, the CLI attempts to remove staging files and unchanged outputs it created.
Inspect the tree for remaining files or edits after errors or interruptions before retrying.
Repeating the same command preserves matching files.

The CLI inspects the working tree, not the approved remote commit. It does not run acceptance, authenticate, publish or change GitHub settings.
`remote` leaves permissions, pin availability, workflow identity, required checks, protection, ambiguous evidence and rollout readiness unknown.
If either controller file exists, restore a missing caller with a reviewed report policy and its matching option.
Use `--automerge` for version 3 or `--controller` for version 1. Neither option alone authorizes a merge.

### Changed Python tests

For permitted edits to existing Python tests, inspect `test_quality_flags` in each managed attempt. `assertion_removed_or_changed` means a Python `assert` expression from the pinned base no longer appears as often in the same test function or method. Reordering assertions and editing failure messages do not trigger it. A stronger replacement can also trigger it. Review the diff. This advisory neither proves weakening nor changes acceptance.

`assertion_comparison_unavailable` indicates an unreadable, invalid or oversized base file (over 128,000 bytes). The comparison does not cover helper behavior or assertion methods such as `assertEqual`. Protected tests remain off limits.

Nested definitions do not count as direct assertions. Check literal `or True` and `exit_only_check_behavior` warnings. Assert the payload or state when status alone is insufficient. Repeated calls can return different results. `read() != read()` alone is not a repeated-value warning.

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
- `--capability commands|browser|data` narrows development checks. Use `--verification` for a trusted external acceptance profile. Versioned profiles require data or browser acceptance for independent tasks. External commands alone are development feedback.

From the Factory checkout in the demo shell, these commands check the original example. Expect `verify` to exit 1 until you fix the checkout.

```sh
target=examples/events/.demo
factory doctor --repo "$target" --verification examples/events/verification.toml
factory verify --repo "$target" --task examples/events/task.toml --json
```

For a failed local pytest check, the terminal may show a repository test name, assertion location and counts. These hints are derived from bounded output and checked against the candidate. They cannot establish the cause or change the outcome. For a parameterized test, Factory checks the failure heading against the summary and omits the parameter ID. Multiple failures, custom output, complex source layouts and private external checks may have no location. The hint stays out of reports and provider feedback. Retained pytest logs contain only recognized error categories and test counts. Keep saved patches private because they may contain literal values from your edits. See [diagnose a failure](getting-started.md#4-break-the-boundary-and-fix-it).

## Task inputs

Start with the [events task](../examples/events/task.toml). List exact editable UTF-8 paths in `allowed_paths`. The factory also reads `context`, the root README and pyproject, and applicable AGENTS files. Proposals can create or replace allowed regular files. The source limit is 256,000 bytes and the proposal limit is 128,000 bytes.

By default, `verification.toml` lives beside the task. Use `--verification PATH` to select your own profile for a third-party task. Keep trusted assertions, expected results, and baselines outside the target.

Set `kind = "documentation"` for documentation-only changes. The factory classifies the cumulative diff. Functional work must change implementation beyond tests and docs.

## Requirement mapping

For opt-in functional delivery, add `--requirements PATH` to `factory run`. See the [copyable example](../examples/spans/README.md). The mapping applies only to independent named JSON cases in a version 1 data profile. Other mandatory checks and enforced review still gate delivery.

1. Commit a UTF-8 Markdown file in the target. List it in the task's `context` and exclude it from `allowed_paths`. Every level-two heading must be a line like `## R1 — Preserve distinct spans` with a unique positive ID (R plus 1–9 digits, no leading zero). Use plain headings without fenced blocks. Plans and task breakdowns are optional. The spec and mapping each have a 64,000-byte limit.
2. Outside the target, write a [TOML mapping](../examples/spans/requirements.toml) with `version = 1`, the repository-relative `spec` path and one `[[requirements]]` row per ID. Give each row an `id`, a distinct `check_id` and a `baseline` of `expected_failure` or `must_pass`. Include at least one of each. Check IDs start with an ASCII letter or digit and use letters, digits, underscores or hyphens, up to 64 characters.
3. Supply an external [profile](../examples/spans/verification.toml) with a [JSON array](../examples/spans/cases.json) of 2–32 objects containing exactly `check_id`, `input` and `expected`. Map every case once. Use distinct inputs and keep private values out of the task and target. Each invocation receives only its own input. Factory compares the entire JSON output outside the container. All cases share the data timeout.
4. A valid JSON mismatch from a successful process establishes a behavioral failure. The intended defects must reproduce, controls must pass and unrelated required checks must pass. Missing results, malformed output and timeouts cannot establish reproduction. Each candidate must pass every mapped check on the same patch.

If Factory rejects the mapping, compare spec headings and case IDs with the mapping locally. Check both directions for missing IDs. Check for duplicate IDs and collisions with runtime names too.

The terminal and `factory inspect RUN_ID` show the latest coverage. Each completed attempt also records its own `coverage`, including the patch SHA-256, check IDs, baseline and candidate outcomes, and evidence references. Follow a run-relative file path and JSON Pointer after `#`. An absent result is `unverified`. Coverage counts passed mapped checks independently of the overall delivery verdict. It does not prove business satisfaction. Give each required negative or boundary scenario its own explicit ID and independent case. A review opinion cannot replace a named result.

Keep the original approval files unchanged for resume. Changes to the mapping, spec, profile or data cases require a new submission. Replay uses pinned copies and rechecks only the candidate, with references into the separate replay JSON. The baseline and review stay historical. Runs without requirements have no coverage section.

### Share named checks in an approved run

For many-to-many links, replace the **external mapping** in step 2 with version 2.
Keep the same committed spec, profile and cases. For the spans example:

```toml
version = 2
spec = "specs/span-export/spec.md"

[[requirements]]
id = "R1"
criteria = "Keep distinct spans in input order within a trace."
stages = ["baseline", "candidate"]
evidence_source = "verification"
checks = ["distinct-spans"]
case_types = { distinct-spans = "regression" }
exclusions = { end-to-end = "This contract covers exported data, not the downstream collector." }
baseline = { distinct-spans = "expected_failure" }

[[requirements]]
id = "R2"
criteria = "Preserve each child's parent ID, including within a shared trace."
stages = ["baseline", "candidate"]
evidence_source = "verification"
checks = ["distinct-spans", "parent-link"]
case_types = { distinct-spans = "regression", parent-link = "positive" }
baseline = { distinct-spans = "expected_failure", parent-link = "must_pass" }
```

Name each spec ID once. Keep each check once in the case file. Reuse its ID
with the same baseline wherever it applies. Include both baseline controls
across the plan. Each of 1–32 requirements needs at least one check. Keep at
most 32 links in total so the reviewer summary can include all of them.
Both stages in the order shown and the verification source are mandatory.
Write a single printable line of criteria (1–1,024 characters). State what the
operator can observe. The operator must confirm that the checks prove it.

Three links here mean two distinct checks and two requirements. If only
`parent-link` passes, neither requirement passes. If only `distinct-spans`
passes, R1 passes and R2 fails. Inspect `coverage.checks` for unique check
counts and `coverage.requirements` for every link. Version 1 remains unchanged.

Select relevant cases in the approved plan. `case_types` assigns a named check
one of `positive`, `negative`, `boundary`, `regression`, `integration` or
`end-to-end`. Untyped checks remain `required`. No category applies by default.
To exclude a category, classify every check in the row and give a printable
reason (1–512 characters) in `exclusions`. An exclusion cannot cancel a required
check. It never counts as a pass or permits a runtime skip.

Approval rejects duplicate or unmapped requirement IDs and missing required data
checks. Humans must resolve ambiguous wording. During verification compare each
link's `expected` criteria with `observed` (the recorded named verdict, not the
private input or payload). `null` means no result. `coverage.unobserved` lists
those links even before execution. `coverage.exclusions` lists approved reasons.

Inspect `coverage.findings` for advisory signals from recorded checks. These
include empty runs, observed skips, conflicting counts or outcomes, weak Python
assertions and fewer test definitions in a compared file. A missing previously
passing test does not prove deletion. Static skip markers do not prove a skip.
`inconsistent_pytest_report` can mean malformed phases or contradictory results.
An empty findings list does not prove correctness. Replay recomputes
observations, not the original static review. Inspect the original attempt for
`test_quality_flags` and `test_integrity` when available.
For issue delivery, use the [approved base policy](#action-prerequisites) instead.

### Trace saved observations

Use `factory trace RUN_ID --requirements PATH [--out STATE] [--json]` to link several requirements to the same check or several checks to one requirement. This report does not replace the approved mapping above. Use a regular mapping file without additional hard links. Its path must not contain `..` or symbolic links. Use a passed run and its final verified candidate digest from the private manifest. For example, replace the placeholders with the run ID and digest and use names recorded by that run:

```toml
version = 1
run_id = "<32 lowercase hex digits>"
candidate_sha256 = "<64 lowercase hex digits>"
[[requirements]]
id = "R1"
checks = ["data/distinct-spans", "data/parent-link"]
[[requirements]]
id = "R2"
checks = ["data/parent-link"]
```

Use `data/CHECK_ID` or `browser/TEST_NAME` for named observations. The mapping supports up to 128 requirements with up to 128 links each, within 64,000 bytes. An aggregate project check such as `lint` remains `unverified` even when its command exits 0. For failed attempts, use `factory inspect RUN_ID` and read `attempts[].coverage` when available. `trace` reads only the final verified candidate of a passed run. It does not rerun checks or change approvals.

Exit 0 means Factory produced a report. It does not mean the trace is complete or that acceptance passed. For example, omit the R2 row above. R1 can still be `supported`, but `unmapped` lists R2 and `data/parent-link` even though R1 references that check. Compare the approved requirement IDs and checks, not just the check names.

`unmapped` is `[]` when no approved pairs are missing and `null` when there is no approved mapping to compare. `acceptance` stays `not_assessed`. Invalid inputs, unknown names or inconsistent passing evidence return 2.

For a separate [mandatory mapping decision](#mandatory-mapping-eligibility),
use `factory decision check` with `--require-mappings`. Do not use the trace
exit code as an eligibility check.

## Check configuration

| Type | Contract |
| --- | --- |
| Shared runtime | Set `image`, relative `cwd` and public literal `env`. Use `cpus` (greater than 0 through 4, default 1), `memory_mb` (64–4096 MiB, default 512) and `timeout_seconds` (1–300, default 30). Write under `/tmp`. |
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

Set the application's `ready_url` to a loopback HTTP URL with an explicit port, such as `http://127.0.0.1:8000/`. The browser's `memory_mb` defaults to 1024 MiB.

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

This example needs both providers. Review policy defaults to `off`. Select `advisory` or `enforced` to enable it. The reviewer defaults to Codex. Use `--review-agent copilot` to switch reviewers.

For `run` and `eval compare`, select the implementer model with `--agent-model` and the reviewer model with `--review-model`. For `review`, use `--review-model`. For `eval review --live`, use `--model`.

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

<a id="codex-skills"></a>

## Optional shared skills

Factory works without installed skills. Starting with v0.18, normal installation and updates do not create global links. For a client that discovers `~/.agents/skills`, run `factory skills install` explicitly. Check `factory skills list` before opening the client. Installation preserves conflicting entries and exits 1 on conflict.

| Work | Skills |
| --- | --- |
| Prepare a task | `$factory-onboard-repo`, `$factory-create-task` |
| Run and diagnose | `$factory-run`, `$factory-triage` |
| Review or improve the factory | `$factory-review`, `$factory-self-improve` |

Existing valid links continue to work at the same tool path. `factory skills sync` adds all missing links and skips conflicts. `factory skills uninstall` removes only direct links to this installation. Use it before moving the tool. Editing linked files changes the package. Keep custom skills separate.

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
| `factory inspect RUN_ID` | Read recorded checks and reviews without calling a model. Add `--classify` for the historical evidence behind a completed candidate manifest. |
| `factory diff RUN_ID` | Show the saved patch without applying it. Check status first. |
| `factory review RUN_ID` | Request a new live advisory review of a verified patch. Delivery status stays unchanged. |
| `factory replay RUN_ID` | Recheck the saved candidate and retained regression checks without a model. See [replay requirements](architecture.md#replay). |
| `factory metrics` | Compare live, scripted, local verification, and replay outcomes. Check `by_agent` and `usage_samples` before comparing costs. |
| `factory worker` | Drain the queue serially and exit. Equivalent to `factory worker --jobs 1`. |
| `factory worker --jobs 2` | Run up to two independent Git repositories concurrently in this state home. |
| `factory resume RUN_ID` | Continue a blocked task after restoring prerequisites. |

`run` and `resume` can process other queued tasks. Use `run --queue-only` to submit without starting work. Preserve the original commit, images, and provider configuration for recovery.

### Evidence classification

`factory inspect RUN_ID --classify` checks retained manifest inputs and matching final-attempt review artifacts before adding `classification`. Missing or inconsistent evidence, including older delivery records without candidate identity, returns 2. Image-only runs also return 2. Omit the flag to inspect the original report. Stage evaluation, inspection and replay also describe the original decision in JSON. Neither projection changes stored data or grants approval.

Read the [evidence boundaries](architecture.md#verification) with the candidate, policy, verifier, clock and limitations. A signed measurement authenticates its source at evaluation time. It does not prove the measurement was accurate.

### Action prerequisites

`factory decision check ACTION --repo PATH [--issue ID] [--base REV] [--head SHA] [--run-id ID] [--candidate-sha256 DIGEST] [--require-mappings] [--out STATE] [--json]`

`factory decision replay DECISION_ID [--out STATE] [--json]`

Use a trusted installation, the approved base (default `HEAD`) and existing private
state. Never execute the candidate in the decision job. An issue ID defaults to
zero for standalone assessments. `--head`, `--run-id` and `--candidate-sha256`
require the corresponding exact snapshot values. The commands do not contact
providers or GitHub. `check` records a dated conclusion in `tasks.sqlite3`.
A rejected or unreadable input can block before recording. `replay` reads a
retained record, recomputes its conclusion and never grants current authority.

| Action | Applicable inputs |
|---|---|
| `execute` | Issue revision and scope records. No candidate yet. |
| `create` | Current independently verified delivery and enforced live review. No PR checks. |
| `refresh` | Existing PR and old head, new base, freshly verified and reviewed candidate in the watcher. |
| `merge` | Exact PR head and base. Require current hosted opinions separately from local observations. |
| `release` | Signed artifact evidence for the selected build, never deployment observations. |
| `deployment` | Signed deployment, approved artifact, environment, deployment ID and observations. |

Start with the following `.factory/decisions.toml` in the **approved base**.
Add only the applicable gates. Use owner-controlled changes to approve new
bytes and [configure the private grant](github-delivery.md#preview-prerequisites).

```toml
version = 1
[[gates]]
action = "execute"
events = { issue = "maintainer", scope = "operator" }

[[gates]]
action = "create"
coverage = true
maintenance = true

[[gates]]
action = "merge"
events = { ci = "hosted", approval = "reviewer" }

[expected]
version = 2

[[expected.requirements]]
id = "R1"
criteria = "Shipping is free from $50, paid below $50. Reject negative totals."
stages = ["create"]
evidence_source = "verification"
checks = ["data/standard"]
boundary = ["data/below50", "data/exactly50"]
negative = ["data/invalid"]
```

For example, R1 requires free shipping on orders of at least $50. Charge for
shipping below $50. Reject negative totals. The application reads integer cents
and returns a JSON string. The operator supplies these independent data cases
outside the candidate checkout:

```json
[
  {"check_id": "standard", "input": 7500, "expected": "free"},
  {"check_id": "below50", "input": 4999, "expected": "paid"},
  {"check_id": "exactly50", "input": 5000, "expected": "free"},
  {"check_id": "invalid", "input": -1, "expected": "invalid"}
]
```

A strict `> 5000` comparison fails only `exactly50`. After correction, link all
four checks to R1 in the [candidate trace](#trace-saved-observations). Omitting
`data/exactly50` weakens the approved mapping even if every listed check passes.
The coverage step reports the missing link. Only enforcement makes this extra
step a veto. A failed mandatory data check already fails verification.

`coverage` and `maintenance` default to false. Supply all three case lists for
coverage. Use `[]` when boundary or negative cases do not apply. Put the
candidate-bound `factory trace` mapping in `mapping.toml` beside the snapshot.
Set `mapping_sha256` to its exact digest. A missing or skipped observation
cannot establish coverage. Static findings and reviewer judgments do not count
as executed examples. The example requires an approved `maintenance_sha256`
in the private issue grant and the matching `.factory/maintenance.toml` on
that base. Without an assessment, the maintenance step needs human review.
Legacy aggregate counts and Python command exit codes cannot establish named
coverage. Match each `data/` suffix to a distinct `check_id` in the private
data cases. Match `browser/` suffixes to recorded scenario check names.

#### Mandatory mapping eligibility

After preparing the protected policy and snapshot above, check the exact
candidate. For the `create` example, use the approved issue ID and base:

```sh
factory decision check create --repo . --issue "$ISSUE_ID" --base "$BASE" --run-id "$RUN" --candidate-sha256 "$CANDIDATE" --require-mappings --json
```

`--require-mappings` blocks an action without `coverage = true` (exit 2).
Omitting the flag never disables configured mappings. In `steps`, the
`requirements` step with `reason = "named_cases"` reports `eligible` separately
from the trace. Only a complete mapping with passing evidence for every
mandatory link qualifies. Inspect `coverage.requirements` for the named cases.
An absent step, a missing `eligible` field or a historical replay is not a
current pass. The command exits for **all** action prerequisites: 0 passed,
1 failed, 2 blocked, 3 unresolved. Even when the mappings qualify, an expired
snapshot or another prerequisite can prevent the action. No result grants permission.

A test count, 100% code coverage or a favorable review cannot establish that
an obligation holds. A test can execute a branch without checking its result.
For example, a test for $75 cannot decide whether $50 qualifies for free shipping.
If the policy omits that boundary, automation cannot infer the intended rule.
A person must resolve unspecified business intent, approve the expected outcome
and add the independent case before relying on the result.

#### Reuse requirements across issues

The outer decision policy stays at version 1. Existing `expected` rows without
an inner version still apply to every coverage gate. For `expected.version = 2`,
use the same stable ID for the same obligation across issues. Include observable
criteria as [above](#share-named-checks-in-an-approved-run). `stages` selects one
or more actions: `create`, `merge`, `release` or `deployment`. Each selected
action must enable `coverage` and each coverage action needs at least one row.
Do not use candidate results for `execute` or reuse them for a refreshed tree.

For `verification`, supply a candidate trace for the applicable verification
rows. Include every approved run ID in the policy, even if it applies to a
different action. Keep all approved run links in the trace. Factory rejects
unknown IDs and missing approved links. One trace can cover several actions.
Only the selected rows contribute results.
Keep at most 128 requirements, 128 links per requirement and 256 links per
action after overrides. The existing 1 MiB decision record limit also applies.

For external evidence, use `evidence_source = "stage/build"` with the exact
check IDs from that stage instead of trace names. Select `build` in the gate's
`stages`. Factory checks current evidence, not an old pass or another stage with
the same check name. Artifact and deployment receipts require signatures.
Candidate-only receipts retain their existing operator trust boundary.
Every named check is required for the mapping.
`total_checks` counts distinct source and check pairs for the action.
`passed_checks` requires all links for that pair. Inspect each row for the
criteria, applicable stages, source, override flag and individual case results.
Apply the same `case_types` and `exclusions` rules to `checks`. The separate
`boundary` and `negative` lists already select their types. Keep both lists,
even when empty. `omitted_required_case` identifies a missing link, not an
approved exclusion. Inspect the decision JSON for the named observation or
stage measurement and its reasons. No observation means no credit.

To change one issue, append a complete replacement in the same approved base
policy. Use the GitHub issue ID, not its display number. Here issue ID 81
also needs a zero-total boundary case. Replace
the illustrative digest with the exact approved issue revision. Add the
independent `zero` case and its trace link for that issue.

```toml
[[expected.overrides]]
issue = 81
revision = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
id = "R1"
criteria = "Shipping is paid for zero through $49.99, free from $50. Reject negative totals."
stages = ["create"]
evidence_source = "verification"
checks = ["data/standard"]
case_types = { "data/standard" = "positive" }
exclusions = { integration = "Carrier integration has a separate release gate." }
boundary = ["data/zero", "data/below50", "data/exactly50"]
negative = ["data/invalid"]
```

Keep the same ID and action set. Never take overrides from issue text, a
candidate trace or a snapshot. An unknown ID, duplicate replacement or stale
revision blocks evaluation of the affected mapping. Renew the private policy
pin and snapshot after approval. To revert, remove the replacement through
the same approval process. Historical replay retains the old decision.

#### Bind external stages and action records

For external stages set top-level `evidence_sha256` to the approved digest of
`STATE/evidence/policy.toml`. Add `stages = ["build"]` to the release gate, for
example. Use existing [evidence imports](#generalized-evidence-assessment) and map
stage names to decision IDs under `decisions` in the snapshot. Build and
deployment receipts must pass current signature, pointer and freshness checks.
Keep the existing whole-policy `evidence readiness` interface for all stages.

**Trusted input.** The operator or a trusted CI collector authenticates the
source, checks ordering and protects the current snapshot outside the target.
The collector must revoke stale snapshots when approvals, policy or grants
change. A source label or a reference hash cannot authenticate a log. Use
owner-only directories (0700) and regular files (0600). Same-user writers are
trusted. Do not give the candidate access. Set `STATE` to `--out` or the
Factory state directory. Under `STATE/decisions/CHECKOUT/`, write
`ISSUE-ACTION.json`. Use the checkout identity, not GitHub's numeric repository ID.
For execution, replace `binding` below with `decision_context` from the dry run.
The abbreviated values and dates illustrate the shape only.

```json
{
  "action":"execute", "valid_until":"2027-01-01T01:00:00Z",
  "binding":{"issue":200,"revision":"<issue digest>","repository_id":"<checkout>","base":"<commit>","grant_sha256":"<grant digest>","policy_sha256":"<policy digest>"},
  "events":{"issue":{"source":"maintainer","reference":"<receipt digest>","status":"passed","valid_until":"2027-01-01T01:00:00Z"}}
}
```

The example deliberately omits `scope`. Add a real independent scope record,
not a copy of the issue record. Each event needs a source matching policy, a
SHA-256 reference, a status and UTC expiry. Only declare a required order
with `before = [["authorization", "operation"]]` in a gate that selects both
events. Supply `occurred_at` in UTC. Missing or equal times cannot prove order.
Independent events need no relative timestamps. Only merge accepts `ci` and
`approval`. Each needs its own observed `head`. Other supported events are
`issue`, `scope`, `authorization` and `operation`.

For all later bindings include `run_id`, `attempt` and `candidate_sha256` from
the exact run. Issue decisions need the original checkout identity recorded
at reservation. An older run without this identity cannot establish a current
issue prerequisite. Historical inspection and legacy grants remain separate.
For refresh and merge include `pr` and `head`. For builds add
`artifact_sha256` and `build_ref`. For deployment add `environment` and
`deployment_id`. Standalone checks use issue 0, omit `revision` and use the
private approval digest as `grant_sha256`. The collector owns that approval.

```sh
factory decision check execute --repo . --issue 200 --brief
factory decision check execute --repo . --issue 200 --json
factory decision check merge --repo . --issue 200 --base "$BASE" --head "$HEAD_SHA" --run-id "$RUN" --candidate-sha256 "$CANDIDATE" --json
factory decision replay "$DECISION" --json
```

For local inspection, supply `--run-id "$RUN"` for a candidate action and the
same protected binding as CI. Factory checks the persisted run and current
records. It does not select the latest pass. `execute` precedes the run.
Use `--brief` for the verdict, one next step and the decision ID when stored.
Omit it for all prerequisites. `--json` always returns the complete report.

`next_step` contains `step`, `reason`, `owner`, `next_action` and `step_index`.
The index selects the first entry in `steps` with the overall status, starting
at zero. For example, a failure takes priority over a pending check. On a pass,
`step` is `authority` and the index is null. Check the separate grant and
protections. **No result grants permission.** Replay describes the original
assessment only. Its guidance does not apply to current work.

A protected CI job can consume `check` directly. Supply immutable identities
from trusted CI context, not a PR body. Do not include that job among its own
prerequisites. Check the exit code **and** require `historical=false`, the
expected action and bindings, and `status=passed`. The existing workflow does
not automatically opt in. Keep server branch protections and grants separate.

`passed` exits 0, `failed` 1, `blocked` 2. `pending`, `human_required`,
`advisory` and `inconclusive` exit 3. Invalid structure blocks first. A required
failure takes precedence over missing records. Inspect `steps`, `reason`,
`owner` and `next_action`. If CI reports B and approval reports A, request a
review of B. Successful historical replay exits 0 even for an old failure.
The offline snapshot is not a live poll. Only the watcher rechecks remote
authority at the write boundary.

### Generalized evidence assessment

This optional local assessment compares observations with an operator-approved policy for one candidate, artifact or deployment stage. It does not replace verification.

```sh
factory evidence evaluate RUN_ID --policy ABS_PATH --stage STAGE \
  --receipt RECEIPT_ID --input ABS_PATH --json
factory evidence inspect DECISION_ID --json
factory evidence replay DECISION_ID --json
```

Use a completed passing local run with intact manifest and verification artifacts in the selected state home. Assessment preserves its original check classification. Project checks do not become independent acceptance.

Use absolute paths for `--policy` and `--input`. The evidence input can be outside the private approval directory. Select the same state home with `--out PATH` or `FACTORY_HOME`. Add `--fixture` to use the separate simulated namespace. Scripted runs require `--fixture` and a receipt with `simulated: true`. Real assessments require `simulated: false`.

| Evaluation result | Exit | Meaning |
| --- | --- | --- |
| `PASS` | 0 | All required checks pass. |
| `FAIL` | 1 | At least one conclusive required check fails. |
| `BLOCKED` | 2 | A prerequisite or structural validation fails. Invalid prerequisites prevent decision storage. |
| `INCONCLUSIVE` | 3 | No required check fails conclusively, but required evidence is incomplete. |

A conclusive required failure takes precedence over incomplete required evidence. Optional checks cannot determine the overall result. Missing, skipped, errored, unavailable, stale or insufficient observations cannot pass a required check. Samples and observation windows must meet the policy limits. Measurements must match the approved metric, unit and value type.

Inspect and replay return exit 0 for a valid historical decision, including historical `FAIL` and `INCONCLUSIVE` results. Replay checks retained decision inputs. It does not authenticate the current producer, artifact or deployment. A historical pass grants no current permission.

#### Protected approval and ownership

Use an absolute, owner-controlled `FACTORY_HOME` outside every checkout. Set its mode to `0700`. The trusted approved operator or CI must use an OS identity separate from candidates and agents. Candidate and agent identities must not write the approval files or state.

The trusted identity must independently authenticate the producer, current subject, artifact provenance and active deployment. Factory cannot establish these facts from submitted JSON. Hashes bind bytes. They are not signatures or proof of producer identity.

Install the following protected files before evaluation.

```text
$FACTORY_HOME/evidence/                  mode 0700
  policy.toml                           mode 0600
  RECEIPT_ID.json                        mode 0600
  current-TARGET=STAGE.sha256             mode 0600
```

For `--fixture`, use `evidence-fixtures` instead of `evidence`. Simulated receipts belong only in that namespace. Do not use symbolic or hard links for approval or input files. Limit policy and evidence input files to 256 KiB each. Limit each receipt to 16 KiB.

`--policy` selects the approved protected `policy.toml`. The current pointer contains the lowercase SHA-256 hex digest of the exact receipt bytes. Install reviewed policy and receipt files through the trusted identity. Update the current pointer atomically after approval. Revoke the approval when its subject, provenance or deployment changes. Reauthenticate before installing replacement files. Use a new receipt ID when receipt bytes change. An imported receipt ID cannot identify different bytes.

An absent, revoked or mismatched current pointer blocks evaluation. Neither an unapproved receipt nor historical `PASS` can substitute for that pointer.

Evaluate fresh evidence and recheck current state for every designated stage. Assessment records stay in private SQLite history. They do not change delivery, publication, merge or deployment authority. See the [trust boundary and decision](architecture.md#generalized-evidence-boundary).

#### Policy and input records

All records require integer `version = 1`, not a string or boolean. `target`, `stage`, stage `id` and `receipt_id` use `[A-Za-z0-9][A-Za-z0-9_.-]{0,95}`. Other identifiers use `[A-Za-z0-9][A-Za-z0-9_.:/@+-]*` with a maximum of 128 characters. `run_id` uses 32 lowercase hexadecimal characters. SHA-256 values use 64 lowercase hexadecimal characters. Timestamps use UTC with a trailing `Z` and at most six fractional-second digits. `simulated` requires a JSON boolean.

The TOML policy contains `version`, `target` and a `stages` list. Each stage contains `id`, `scope`, `producer`, `max_age_seconds` and `checks`. Scope is `candidate`, `artifact` or `deployment`. Stage IDs and check IDs must be unique within their lists. Each stage needs at least one required check. A policy supports 1–64 stages and 1–256 checks per stage. `max_age_seconds` must be nonnegative.

Each check contains `id`, `metric`, `operator`, `threshold`, `unit` and boolean `required`. Operators are `eq`, `lte` and `gte`. Boolean thresholds permit only `eq`. Numeric thresholds support all three operators. `min_samples` defaults to 1 and must be positive. `min_window_seconds` defaults to 0 and must be nonnegative. Numeric values must be finite.

```toml
version = 1
target = "shipping"

[[stages]]
id = "candidate"
scope = "candidate"
producer = "trusted-ci"
max_age_seconds = 300

[[stages.checks]]
id = "boundary"
metric = "boundary-correct"
operator = "eq"
threshold = true
unit = "boolean"
required = true
```

The JSON receipt binds `version`, `receipt_id`, `repository_id`, `target`, `stage`, `producer`, `subject_id`, `run_id`, `attempt`, `manifest_sha256`, `candidate_sha256`, `policy_sha256`, `evidence_sha256` and `simulated`.

| Scope | Additional receipt fields |
| --- | --- |
| `candidate` | None. |
| `artifact` | `artifact_sha256`, `build_ref`. |
| `deployment` | Artifact fields plus `environment`, `deployment_id`, `running_sha256`, `deployment_start`. |

For deployment evidence, `running_sha256` must equal `artifact_sha256`. Observation windows must not precede `deployment_start` or extend into the future. Do not add artifact or deployment fields to a narrower scope.

The evidence JSON contains `version`, `target`, `stage`, `producer`, `subject_id` and `observations`. These identities must match the approved receipt and policy.

A measured observation contains `check_id`, `metric`, `status: "measured"`, `value`, `unit`, `samples`, `window_start` and `window_end`. A non-measured observation contains only `check_id`, `metric` and a status of `skipped`, `errored` or `unavailable`. An evidence record supports at most 256 observations with unique check IDs. `samples` must be nonnegative. Zero samples cannot satisfy a required check.

#### Prepare a receipt

Use the trusted identity after authenticating the producer and current subject. Select the run's original state home.

```sh
factory inspect RUN_ID --out "$FACTORY_HOME"
```

1. Copy `run_id`, `repository_id` and `manifest_sha256` from the JSON report. Read `$FACTORY_HOME/RUN_ID/manifest.json` and confirm its exact-byte SHA-256 matches the report.
2. Copy `attempt` and `candidate_sha256` from that manifest. Use the completed final passing attempt, not an earlier proposal.
3. Hash the exact installed policy bytes for `policy_sha256`. Hash the exact evidence input bytes for `evidence_sha256`. Do not hash parsed or reformatted records.
4. Set the matching `target`, `stage`, `producer` and `subject_id`. Add the scope fields from independently authenticated build and deployment records. Do not substitute the candidate digest for the artifact digest.
5. Set `version` to 1 and assign a new `receipt_id`. Set `simulated` to false for real approval. Serialize and install the protected JSON receipt.
6. Hash the exact installed receipt bytes. Atomically replace `current-TARGET=STAGE.sha256` with that digest through a protected temporary file in the same directory.
7. Recheck current subject and deployment state, then evaluate. Revoke the pointer if these facts change.

Use an approved local SHA-256 tool, such as `sha256sum`, for exact-byte hashes. Keep all approval files mode `0600`. A digest proves byte identity only, not producer authenticity.

#### Signed build and deployment evidence

For a real `artifact` or `deployment` stage, the producer must sign the exact receipt bytes before independent approval. The receipt includes the hash of the evidence, the verified candidate and the build identity. Use OpenSSH with Ed25519 and the namespace below. Run this command at the producer, never in the candidate checkout. Factory needs only the public key.

```sh
ssh-keygen -Y sign -f "$PRODUCER_KEY" -n software-factory-evidence-v1 "$RECEIPT_ID.json"
```

The operator must obtain the public key independently. Compute the lowercase SHA-256 hex digest of the UTF-8 `producer` name without a newline. Install one OpenSSH public key as `evidence/producer-<digest>.pub` and the detached signature as `evidence/<receipt_id>.json.sig`. Verify the binding and install the receipt unchanged. Approve the current pointer last. Factory uses `ssh-keygen -Y verify`. Missing tools, signatures or pins block signed checks. Candidate-only assessments and `--fixture` do not require signatures. The signature authenticates a statement, not the running software. Revoke affected pointers before key rotation and approve new receipts independently. Historical replay does not need the original key.

#### Release readiness

```sh
factory evidence readiness "$RUN_ID" --policy "$POLICY" \
  --decision "$BUILD_DECISION" --decision "$DEPLOY_DECISION" --json
```

Supply one evaluation decision ID per stage in the protected policy. Repeat `--decision` for additional stages. Use the same `--out` and `--fixture` selection as evaluation. A real policy must include an artifact or deployment stage. Factory checks the final run, exact policy, current receipts, pinned signatures and common artifact digest and build reference. It evaluates all observations again at one current clock. The report does not import evidence, save decisions or authorize publication.

An invalid binding, duplicate stage or revoked approval blocks the report (2). A required failure (1) takes precedence over missing stages or insufficient fresh evidence (3). All stages must pass for exit 0. Supply at least one decision. Obtain fresh evidence and evaluate the affected stages again after changes.

#### Recovery and limits

If evaluation blocks, check file ownership, modes, sizes, links, exact digests and the current pointer through the trusted identity. Restore missing prerequisites without editing historical records. Obtain new authenticated evidence for a changed subject or deployment. Then evaluate again.

For inconclusive evidence, restore the producer or collect sufficient fresh samples and a complete observation window. For a failed threshold, investigate the measured failure. Never lower acceptance thresholds solely to obtain a pass.

Keep the selected state home for inspection and replay. A historical replay does not renew approval or replace a fresh stage evaluation. The [synthetic walkthrough](getting-started.md#optional-assess-generalized-evidence) uses no live producer or deployment.

In `factory metrics`, run summaries count each passed or failed run with multiple attempts once in `repaired_runs`. `repair_success_rate` is the fraction of those runs that passed, or `null` if none completed. `repair_attempts` counts individual retries, including those on unresolved runs. Review-specific metrics use separate review outcomes.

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

Before each ordinary draft write, Factory rechecks the selected remote and any standing approval used for that delivery. Withdrawal stops later writes once detected. It cannot reverse completed writes or cancel requests in flight. Inspect GitHub and the saved receipt before another delivery.

For daily use, submit with the existing approved live agent and `--review enforced`. No destination arguments are needed. Use `--no-draft-pr` to keep a delivery local. Demo, advisory and offline work never automatically writes to GitHub. An explicitly authorized delivery completed offline remains eligible for manual reconciliation.

For **one delivery only**, add `--review enforced --draft-pr hobrian3/software-factory --pr-base main` to the submission. Substitute the approved GitHub repository and branch. Explicit one-run authorization is independent of standing approval. Project configuration, agent output and previews cannot grant it. Use a clean GitHub.com HTTPS or SSH origin for that repository, SHA-1 Git objects and a trusted GitHub CLI (`gh`) signed in with access to read the repository and create branches and pull requests. Keep credentials in the operator's credential manager. Only the worker or reconciling operator needs this access. The target's CI can run on branch creation. Review its workflows, permitted paths, audience and provider choices before opting in.

For an unconfigured run, preview offline with `factory draft RUN_ID --target hobrian3/software-factory --base main`. For an authorized run use `factory draft RUN_ID`. Preview reconstructs the verified tree locally. A scripted enforced pass can demonstrate the preview and remains ineligible for submission. Live delivery and a separate live enforced review must both pass for automatic publication. No repair or replay can substitute for the exact passing attempt and its review.

Factory checks the saved manifest, verification, patch, task scope, candidate, review, origin and remote base. By default, only changed candidate files and minimal Git/PR metadata go to GitHub. You can also approve [public facts](#public-pr-descriptions) for this candidate. Review candidate content for sensitive data before authorizing this automation. The body excludes private reports, prompts and transcripts. Each branch uses the run ID and tree prefix. The worker serializes writes per state home and creates a draft without merging. A stale base requires a new verified delivery. GitHub does not atomically lock the base across API calls. Inspect any change reported during creation before proceeding.

The recorded verdict survives a publication failure. `FACTORY_OFFLINE=1` or `UV_OFFLINE=1` prevents remote draft calls. Inspect the run's private `draft.json` when present. In online mode, `factory draft RUN_ID --submit` explicitly continues or reconciles that run's original authorization. It checks existing branches and open or closed PRs, leaves conflicting refs untouched and holds unresolved writes for investigation. Check GitHub before taking any manual action. A missing response can leave an unattached commit or a branch without a PR. Do not submit a replacement blindly.

### Self-development

Use the [reference exercises](../benchmarks/self/README.md) with an installed, reviewed harness and separate target. Keep the verifier outside the target. The same submission and authorization rules apply to other repositories.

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
| `factory eval compare` | Preview `one-shot,repair,review` on `identifiers`. Add `--demo` for scripted execution. |

`factory eval run --tests` returns 1 for quality warnings. Check for a defective variant that passes, a reference failure or missing pytest assertion evidence. Investigate mixed errors. One pair or an assertion line cannot establish why the test failed.

Live evaluation requires `--live` and `--max-calls`. The limit is 40 adapter calls per batch. A full regression reviewer pass requests 22 calls. Call budgets do not cap tokens or charges.

A review finding must match the annotated file, line, category, mechanism, and consequence to count as a hit. Any finding on a clean control is a false positive. Inspect ambiguous matches manually. Consistency measures agreement across repeats.

For implementation comparisons, select one `--agent` per plan. Live comparisons require that option. The `review` mode enforces review and defaults to Codex. Preview the exact role pair before authorizing calls:

```sh
factory eval compare --configs review --agent codex --review-agent copilot
```

The default three modes allow up to five implementation calls and two reviews per case. Split the 11-case regression workload into batches below the call ceiling. With zero retries, omit `repair` when selecting `one-shot`. Check `hidden_evaluated` for coverage.

**Migration from v0.17:** Version 1 reports retain their letters, configurations and rows. Version 2 accepts comma-separated mode names instead of letters. Old A/B map to `one-shot` with Codex/Copilot respectively. C/D map to `repair`. E/F map to `review` with the same agent in both roles. G is the example above. Reverse the roles for H. Replace `--codex-model` and `--copilot-model` with `--agent-model` and `--review-model` according to each role. These letters are unrelated to worker benchmark workloads.

Executed experiments keep separate queues under `FACTORY_HOME/evaluations/ID`. `eval run` writes `validation.json`, paired `eval review` writes `evaluation.json` and `eval compare` writes `comparison.json`. A comparison plan writes no report. Consumers of `eval list` must read mode names instead of letters in `configs`. Missing usage and undefined rates are `null`.

For `factory eval review` with `--suite maintenance`, use a [private approval and held-out corpus](maintenance.md#calibrate-a-maintenance-reviewer). Read `report.json` and `calibration.json`. Scripted responses never qualify a model.

## Offline verification

The [offline CLI archive](#offline-installation) supplies Python wheels. Verification needs Docker and the check images. The following Linux smoke test needs no model or credentials. Live Codex or Copilot use separately requires provider access and authentication.

### Connected preparation

On a connected Linux host matching the destination architecture, use the clean [reviewed checkout](onboarding.md#matching-source) for your release. Prepare the shipping and [invoice](../examples/invoices/README.md) images with approved package access. Stop on any error.

```sh
docker pull python:3.12-slim
sh scripts/build-python-image.sh
sh examples/invoices/build-image.sh
transfer="$(mktemp -d)"
docker image save -o "$transfer/check-images.tar" python:3.12-slim software-factory-python:local invoices-check:local
git archive --prefix=factorylight/ -o "$transfer/source.tar" HEAD
(cd "$transfer" && sha256sum check-images.tar >check-images.tar.sha256 && sha256sum source.tar >source.tar.sha256)
echo "$transfer"
```

Transfer both archives and their manifests through approved channels. Authenticate the manifests separately. For downstream work, also transfer the complete committed repository (including Git objects), trusted inputs and every profile image with its dependencies. Verify their approved checksums before use. Browser checks need the [browser image](#browser-checks).

### Disconnected image load

Complete [offline installation](#offline-installation) first. Keep both offline flags set. Use a fresh transfer directory and a local Linux Docker socket. Loading restores saved tags. Check for conflicts first. Stop on any error and request a new verified transfer from the connected host.

```sh
sha256sum -c source.tar.sha256 && tar -xf source.tar &&
  sha256sum -c check-images.tar.sha256 && docker image load -i check-images.tar
```

For shipping, [resume at the local checks](getting-started.md#local-checks). For an existing project, [inspect the transferred repository](onboarding.md#inspect-a-committed-python-repository).

**Optional invoice smoke test.** From the extracted `factorylight/` directory, use a new target and private state. Git needs a configured commit identity.

```sh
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

Before disconnecting, install uv and native CPython 3.12, then run `uv python find --offline --no-python-downloads --no-config --system cpython@3.12`. Have a POSIX shell, `awk`, tar with gzip support, `sha256sum` or `shasum`, and writable user tool directories. Follow the [installer checklist](../scripts/offline/README.md#before-disconnecting) for architecture, libc and filesystem requirements. Transfer a trusted, version-matched archive and checksums. A standard wheel alone needs its dependencies separately.

Choose the [latest stable release](https://github.com/hobrian3/factorylight/releases/latest)
or an approved earlier release. Download `SHA256SUMS` and the matching archive
from that same release. Check the release notes for the features you need.
An unreleased checkout may document features missing from the stable CLI.

| Host | Archive name (replace `VERSION` with the release number without `v`) |
| --- | --- |
| Linux x86_64 | `software-factory-VERSION-offline-linux-amd64.tar.gz` |
| Native Apple Silicon | `software-factory-VERSION-offline-macos-arm64.tar.gz` |

On the disconnected host, start a dedicated shell. Disable external access and use only local Git and Docker settings.
Use a fully qualified local hostname (for example, `offline.example.invalid`) or a local-only resolver.
Git can otherwise attempt DNS to infer an email domain during local snapshot creation, even with a configured commit identity.
The flags suppress update checks and uv downloads, not arbitrary network traffic. Do not run update, provider or GitHub commands.

In a new directory containing just the archive and authenticated manifest, verify before extracting.
Stop on any error. Request missing prerequisites or replacement files from the connected host.

```sh
export FACTORY_OFFLINE=1 UV_OFFLINE=1
(
  set -eu
  set -- software-factory-*-offline-*.tar.gz
  [ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
  awk -v archive="$1" '$2 == archive { print }' SHA256SUMS |
    if command -v sha256sum >/dev/null; then
      sha256sum -c -
    else
      shasum -a 256 -c -
    fi || exit 1
  tar -xzf "$1" || exit 1
  cd software-factory-offline || exit 1
  ./install.sh
) && bin=$(uv tool dir --bin) && export PATH="$bin:$PATH"
```

For an existing installation, follow [upgrades and rollback](#upgrades-and-rollback). The offline CLI archive excludes Docker and project images. Follow [offline verification](#offline-verification) for those.

For a new installation, see the [verified downloads and checksums](onboarding.md#installation) for both native archives.

<details>
<summary>Historical v0.6 installer recovery, not a new installation path</summary>

The following procedures remain for old installations and historical release links.
They do not recommend v0.6 for new users.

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
printed by `uv tool dir --bin` on PATH. The historical v0.6.1 installer
synchronizes missing skill links on repeat installation. For v0.18 and later,
use the [explicit skill commands](#optional-shared-skills). Keep the archive for recovery.

</details>

## Updates

These commands start with v0.6.1. There is no automatic download or installation.
The v0.18 installer preserves existing skill links without adding missing ones.
Use [explicit skill commands](#optional-shared-skills) if you want those links.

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
   checkout workflow remains `uv tool install --force .`. Use `factory skills sync`
   only if you want to add missing shared links.
3. Check `factory status` and replay a known run. Matching Python patch, verifier,
   dependencies and runtime images are still required. A compatible existing
   CPython 3.12 interpreter is reused on upgrade.

The v0.25.0 candidate permits direct replay from v0.23.0 and v0.24.0 with matching fingerprints and environment. It rejects v0.22.0 evidence. Preserve each original installation and its state. Do not chain replay exceptions.

The v0.24.0 candidate permits direct replay from v0.23.0 only with matching evidence and environment. It does not accept v0.22.0 runs or extend legacy mapping support.
The v0.23.0 installer gate tests only direct replay from v0.22.0. It does not extend legacy mapping support.
The v0.22.0 installer gate qualifies the explicit v0.21.2-to-v0.22.0 replay transition.
It checks unchanged historical state, matching replay and rollback with the audited harness and verifier fingerprints.
Other interpreter, dependency, profile, artifact and image requirements still apply. Other earlier versions gain no transitive transition to v0.22.0.
Preserve original environments and state for historical runs. Do not edit manifests or compatibility lists to force a match.
If replay reports a mismatch, restore the original environment or perform a fresh verification.
The historical v0.21.1-to-v0.21.2 qualification remains unchanged.
Check `matches`, not just the exit code. A reproduced failure still exits 1.
[Eligible earlier runs](architecture.md#replay) keep their original checks and
version 1 mappings. Keep the newer reader for version 2 mappings after rollback.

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

For **draft PRs**, use [GitHub onboarding](#github-draft-prs) separately. Standing draft approval still requires push permission and can enable ordinary eligible deliveries across state homes. Improvement deliveries additionally require `drafts = true` and explicit `--publish-draft` on a live implementation. Review the task scope and target workflows first. Use the draft command for preview and reconciliation. The improvement workflow stops at a draft PR. [Issue delivery](github-delivery.md#protected-merging) and the [downstream controller](downstream.md) have separate authorization requirements for protected merging.

### Effectiveness

Metrics count operational events, including separate candidate and repair failures. Rates use observations within each component and version. One run can contribute more than one event. Repository totals count distinct known repositories among affected observations. Since v0.11.2 the local identifier binds the resolved Git common directory and its filesystem identity. Aliases, linked worktrees and subprojects share a count. Separate clones count separately. Moving or replacing a checkout can change its identity.

Use `factory improvements --json inspect "$id"` to see each opaque project and repository identifier. A null repository ID means unknown. The `unattributed_observations` count includes legacy observations without a confirmed identity and events with no repository. These still contribute to occurrence counts. Analysis never infers a past identity from today's checkout or rewrites old project identifiers. Earlier test receipts remain in the history.

Recurrence uses observed reopenings per resolution. Timing starts at first observation. Missing values mean insufficient evidence. Do not infer reduced defects or operator effort from silence. List, metrics and analyze automatically compare retained benchmark sessions. Benchmark imports require equal environment, self target, methodology and outcomes, at least five clean samples per mode and a median increase of at least 10% for a performance finding.

## GitHub issue inbox

[Sync labeled issues and inspect cached requests](github-delivery.md#github-issue-inbox) without dispatching work.

## GitHub issue delivery

[Check runner prerequisites and GitHub permissions](github-delivery.md#github-issue-delivery) before granting access.

### One-time setup

[Bind a private policy to a checkout and state home](github-delivery.md#one-time-setup).

This fragment shows selected default limits and permissions. Set these keys at the top level of the full policy. Do not duplicate existing keys.

```toml Grant
jobs = 1
batch = 2
retries = 1
publish = false
merge = false
```

The timeout defaults to 600 seconds. Execution, stale PR revalidation and pausing default to `false`.

### Issue agents

[Select a planner, implementer and reviewer](github-delivery.md#issue-agents) for a repository or one issue.
Registration lists capabilities, not permissions or recommendations.

| Issue role | Adapters |
| --- | --- |
| planner | codex, copilot, external, piccolo |
| implementer | codex, copilot, external, piccolo |
| reviewer | codex, copilot, pi, external, piccolo |

An [operator plan](github-delivery.md#supply-an-exact-issue-plan) replaces one planning session. It is not an adapter.
Any [external harness](github-delivery.md#connect-a-trusted-coding-harness) or [Piccolo role](#local-issue-roles-with-piccolo) restricts the run to local execution, verification and review.
The [plain Pi reviewer](#local-issue-review-with-pi) remains for deprecated compatibility only. None of these local-only runs permits publication or merging.

### Daily operation

[Preview a cycle or start a watcher](github-delivery.md#daily-operation).

### Protected merging

[Check the protections required for automatic merging](github-delivery.md#protected-merging). The default is off.

### Repository manager

See [Linux repository manager](github-delivery.md#linux-repository-manager) for registration, options, limits, JSON status, systemd installation and recovery. The manager is optional. It does not change unrelated single-repository workflows.

### Manager failure notifications

`factory manager serve` writes one JSON line to stderr for each new failure condition. With the supplied user service and default systemd logging, read the journal with `journalctl --user -u factorylight-manager.service`. Use `factory manager status --json` to inspect the affected worker.

- `cycle_failure` includes `result`: `failed`, `launch_failed`, `timeout`, `interrupted` or `busy`.
- `issue_attention` includes the issue number (`issue`) and `phase`: `failed`, `held` or `needs_clarification`.

Both events include `time` (Unix seconds) and `repository` (`host:repository_id`). They omit issue text, reasons, paths, tokens and worker output. No external service receives notifications from the manager.

The manager compares conditions at cycle completion, including the first observation of existing issues. It stores current conditions in the private registry across restarts. A changed condition or a recurrence after observed recovery generates another event. An unreadable ledger preserves prior issue observations. Transient states between cycles can go unnoticed. Delivery is best effort. The manager commits the observation before writing stderr and does not replay a lost line.

### Manager action grants

A manager registration adds a separate operator gate. It does not replace the issue policy, independent acceptance, enforced review or GitHub protections. Unmanaged issue cycles retain their existing behavior. Never run an unmanaged watcher on a managed checkout.

The manager passes the registered grants path as `FACTORY_MANAGER_POLICY`. Use an absolute path outside the target and its linked worktrees. Keep it in a private operator directory, outside Git and separate from run evidence. Use an operator-owned regular file, not a symlink, with mode `0600` and at most 16,384 bytes. Missing grants authorize no writes.

For Factory-created documentation PRs, add `"documentation_only": true` to the private JSON policy. The default is false. With this option, the manager creates `documentation` tasks only when the entire issue policy scope is on the Markdown allowlist. It binds the standing grant to the reservation. Changing the grant invalidates that reservation, but rotating `approval` does not. Standalone issue tasks remain functional. This option limits every action to edits of existing `README.md` files or Markdown under `docs/`. The exact allowlist and protected-path exclusions still apply. Managed merging also requires the matching PR submission, original creation consent, body, head, plan and issue revision. A matching branch name is insufficient. The live PR body must match the approved creation body. A nested README under a protected directory such as `example-actions/` remains manual. A stale documentation PR requires manual handling. Do not reuse a guide-specific acceptance profile for unrelated files.

Start with a JSON policy **without consent**. Use exact low-risk paths, not patterns. The downstream protected-path exclusions always apply. An entry cannot authorize dependency manifests, security controls, credentials, worker code, tests or workflows. Both limits are positive integers. Count additions plus deletions in the verified patch. The check map pins each required context to its positive GitHub App ID.

```json
{
  "low_risk_paths": ["docs/guide.md"],
  "max_files": 1,
  "max_lines": 30,
  "trusted_checks": {"verify": 12345},
  "approval": null
}
```

1. Inspect `manager-request.json` in the private run directory. Compare the registration, repository ID, issue revision, base, branch, patch, candidate and verification evidence. Inspect the proposed body in `manager-pr-body.json` before PR creation. Reject a changed or incomplete request.
2. To approve **one** action, replace `approval` with an object. Set `request` to the entire reviewed JSON object, unchanged. Use integer Unix timestamps in seconds. Set `issued_at` to the current time and `expires_at` no more than 900 seconds later. Replace the private policy atomically. Never automate approval or accept policy edits from a task or agent.
3. Check `manager-<action>.json` and the delivery status. A receipt reserves an attempt, not success. Clear `approval` after use. Inspect GitHub before recovery. Never delete a reservation to repeat a write.

`prepare` uploads a verified tree and creates an unreferenced commit. GitHub assigns the commit ID. `push` creates the branch at that exact commit. `create` opens the PR. `update` is the single leased fast-forward push to an existing PR. It pins both heads and requires refreshed acceptance and review. `merge` targets one exact PR head. Each step needs new approval. A grant does not enable auto-merge.

Only explicitly reviewed Markdown (`.md`) paths qualify for managed merging. Other file types require human merging. Reject sensitive content even in an allowed document. A pending GitHub review waits for approval without a refresh. Managed merging requires strict app-bound checks matching the full trusted map, enforced administrator protection, no review bypasses or force pushes, stale review dismissal and resolved conversations. By default it requires independent human approval of the last push. A current human approval cannot come from the PR author. Ambiguous checks, missing evidence, unsupported rulesets and stale revisions block merging. GitHub's merge request pins the head, not the base. Keep strict base protection enabled.

#### Sole operator for Factory-created documentation PRs

For a personal repository with `documentation_only` enabled, GitHub REST may omit the review bypass list. Only for that omission, the manager checks the exact GraphQL rule for the registered repository and current base commit. Both bypass lists must be complete and empty. The review settings must match REST. The merge grant binds the rule ID. A replacement rule invalidates the grant. This path still requires independent approval of the latest push.

For a repository that already requires **zero** approving reviews, the local manager supports an opt-in `solo_rule` only with `documentation_only` set to true. This option does not change GitHub settings. It does not enable unattended writes. Keep independent Factory review, external verification and the separate exact operator approvals above. An operator grant is not a GitHub review.

Use `solo_rule` with the numeric `repository_id`, exact `base` branch name and `rule_id` from that branch's effective GraphQL protection rule. For example:

```json
{"solo_rule":{"repository_id":12345,"base":"main","rule_id":"EXAMPLE_RULE_ID"},"documentation_only":true}
```

Add these fields to the grants file before the first action. Pin every required check in both policies. Both REST and GraphQL must confirm the same organization repository, current base and compatible review settings. The rule must match the branch literally, disallow deletion and have no PR or force-push bypasses. Missing REST bypass lists alone require complete empty GraphQL evidence. A populated or malformed REST list always blocks. Required code-owner or last-push approval, a nonempty review decision, unresolved threads, conflicting reviews, stale evidence or an existing native auto-merge request blocks this path.

The manager rechecks eligibility before submission. It consumes the exact merge consent once. A changed head, protection snapshot or policy invalidates consent. Keep ordinary PRs and other controllers outside this path. This option does not apply to the stable downstream controller.

### Pause and recovery

A matching remote PR does not prove the manager created it. If the creation response is lost, inspect GitHub manually. Do not resubmit the request. Documentation-only merging requires a confirmed creation response in the private publication receipt. Older receipts without that evidence require human merging.

[Pause a watcher and reconcile an uncertain delivery](github-delivery.md#pause-and-recovery).

## Portable verification

From any editor, use a trusted configured Git checkout and preloaded images.

```sh
factory verify --repo . --json
echo "$?"
```

A passing snapshot exits 0. A failed check exits 1. Inspect the JSON status and named checks. No coding provider is needed. This says nothing about the editor or author. Managed delivery separately pins a commit, reconstructs the patch and applies operator acceptance and review. The six canonical instructions live under `.agents/skills`. Use the CLI directly if your client does not discover them. Skill installation does not prove client discovery. No native Cursor integration or Piccolo runtime is qualified here.

### Local issue review with Pi

**Compatibility only. Deprecated for new policies in v0.18.0.** Plain `pi` can only review local GitHub issue deliveries. Keep publication and merge disabled. No Pi-reviewed run can be promoted later. Repairs reuse the implementation binding. Other roles retain their own data access.

**To migrate:** Pause intake and reconcile outstanding grants. Review the replacement's runtime, model, credentials and data access. Explicitly change the reviewer binding in the private policy, including affected issue overrides. Preview the revised policy and obtain fresh authorization before new work. Factory never substitutes providers or transfers prior reviews or approvals. [Piccolo](#local-issue-roles-with-piccolo) and [external roles](github-delivery.md#connect-a-trusted-coding-harness) are distinct bindings, not automatic replacements.

**To recover an existing binding:** Restore its approved runtime and endpoint. Historical verification replay needs no running reviewer.

Use an operator-controlled Node installation on PATH (tested with Node 24.22.1) and a trusted loopback OpenAI-compatible server at `http://127.0.0.1:PORT/v1/chat/completions` that accepts an inert local key. Protect the port from other users. This recovery example assumes an absolute private FACTORY_HOME outside every checkout and an approved npm source. Use an unused directory and the previously approved port.

```sh
umask 077
mkdir -p "$FACTORY_HOME/pi"
npm install --prefix "$FACTORY_HOME/pi" --ignore-scripts --save-exact @earendil-works/pi-coding-agent@1.10.0
printf 'port = 8080\n' > "$FACTORY_HOME/pi/plain.toml"
```

Compare the existing policy with this historical example. Check the complete reviewer binding and exact approved model ID, including any `issue_agents` override.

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

Compare the attempt's candidate digest and test integrity decision with the matching review's provider, model, observed model, runtime and verdict. Replay checks deterministic outcomes without invoking any reviewer. A rollback to a previous reviewer for new work also requires fresh authorization.

### Local issue roles with Piccolo

`piccolo` selects the headless engine from an approved Piccolo 0.28.0 generation. It does not start Piccolo Web, the interactive launcher or the user's extensions. It does not reuse Codex login credentials. **Any Piccolo role prohibits publication and merging**, even with other providers in the same run. Other providers retain their own data access. This adapter does not change repository requirements for Codex.

Use a trusted, operator-owned, clean Piccolo generation with the bundled `@earendil-works/pi-coding-agent` 1.10.0 and a separate Node executable owned by the operator or root. Do not grant group or public write access to Node. Select resolved absolute paths outside all checkouts. Use trusted parent directories that other users cannot modify. Do not use a moving `current` link. Protect the generation directory with mode `0700`. Use a trusted loopback endpoint with the streaming contract above. A local port does not prove local inference. Check the endpoint's data handling independently.

In the registered private state directory, create `piccolo/plain.toml` with mode `0600`. Replace the sample values. Verify the generation's `runtime.json` bundle digest against the approved installation and independently verify the Node SHA-256.

```toml
generation = "/private/generations/approved"
node = "/private/node/bin/node"
port = 8080
bundle_sha256 = "<approved bundle digest>"
node_sha256 = "<approved Node digest>"
```

Compute the policy pin from that reviewed file with Python 3.11 or later. Set `FACTORY_HOME` to the registered state directory. This command does not invoke a provider.

```sh
python3 - "$FACTORY_HOME/piccolo/plain.toml" <<'PY'
import hashlib, json, sys, tomllib
with open(sys.argv[1], 'rb') as profile:
    print(hashlib.sha256(json.dumps(tomllib.load(profile), sort_keys=True).encode()).hexdigest())
PY
```

Add `piccolo_sha256` at the top level of the private issue policy. Replace the model IDs with exact approved IDs. Select only the roles you need. Keep `publish` and `merge` false.

```toml
piccolo_sha256 = "<profile digest>"
[agents]
planner = { agent = "piccolo", model = "local-plan" }
implementer = { agent = "piccolo", model = "local-code" }
reviewer = { agent = "piccolo", model = "local-review" }
```

Use the issue preview above before authorizing execution. Each invocation uses fresh temporary state and requests structured output without tools. Each dispatch, including a repair, consumes one managed session. A changed runtime, missing approval or unexpected model stops delivery. Pause the registration before changing the runtime or restoring the previous configuration. Renew the registration pins and issue authorization before resuming. Never promote a local result to a PR.

### Public PR descriptions

`factory draft RUN_ID` previews `body` and `description_notice` locally. When
needed, specify `--target owner/repository --base main`. Preview is not submission.
By default the original minimal body remains. To opt in, independently approve
`pr-description.json` (0600) in that private run directory before publication.
Match `candidate`, `parent`, `host`, `target` and `base` to the exact plan.
Include the integer `issue` number for linked publication only. Example:

```json
{
  "approved":true,"candidate":"<digest>","parent":"<commit>",
  "host":"github.com","target":"sample/project","base":"main",
  "change":{"audience":"queue operators","before":"Empty queues hid totals.","after":"They show zero.","why":"Operators can identify an empty queue."},
  "checks":[{"expected":"Zero jobs","check":"Inspect an empty queue","source":"local","result":"pending"}],
  "review":"A maintainer must confirm the output."
}
```

Use `internal` instead of `change` for an internal benefit. Optional fields are
`action`, `implementation`, `migration`, `risks`, `review` and `rollback`.
`links` accepts `Diagram`, `Visual` or `Benchmark` for approved revision-pinned
files in the destination's `docs` directory. For each executed result include
`observation` and `evidence`. Use `local`, `simulated`, `hosted` or `human`
as the source. Results are `passed`, `failed`, `pending` or `untested`. Earlier
hosted observations require their `head` and never report current checks.

Omit `template_sha256` to approve the standard sections. To use repository
terminology pin `.github/pull_request_template.md` from the approved base by
SHA-256. Only three plain headings and a three-column header are read. Do not
substitute an incompatible template. Use manual review instead. Never copy
private text or logs. The operator approves public facts, not proof of acceptance. The rendered verification section identifies the creation-time candidate digest. Use GitHub checks for the current head.
Preview again after changes. Changing or removing the approval stops the cached
body. A fresh attempt without approval restores minimal rendering.
Pause delivery to prevent writes. Factory never edits the existing body.

### Public command index

Each group name is also a command. The index excludes hidden and framework options.

```text
. update run draft status findings note-finding link-finding metrics inspect review replay resume worker onboard diff verify verify-image prepare doctor trace
skills install list uninstall sync
evidence evaluate readiness inspect replay
decision check replay
improvements list inspect analyze dismiss reopen confirm propose approve reproduce implement resolve export issue metrics
issues sync list draft watch run setup retry reconcile
manager onboard remove pause resume configure list inspect status serve
eval list run compare review
bundle create inspect verify
maintenance check assess status cleanup release compare
```

## Maintenance

The mapped defaults below are checked against Python declarations.
`@DEFAULT` refers to the state directory. `required` means the caller must supply the option.
`factory worker` drains the queue. `factory verify` tests a snapshot. `factory verify-image` checks a built image.
`factory onboard` previews repository settings. `factory doctor` checks verification prerequisites.
The raw `factory onboard --base` default is `null`. GitHub CI mode resolves omission to `main`.
Use `factory status`, `factory inspect` and `factory metrics` to read private evidence.

`factory maintenance check` compares a change. `factory maintenance assess` scans one revision.
`factory maintenance release` also records the proposed version and tree. Each accepts `--examples` to check approved snippets separately.
`factory maintenance status` reads the ledger. See [interpretation and exit codes](maintenance.md#interpret-results).

| Interface | Default |
| --- | --- |
| `factory worker --out` | `@DEFAULT` |
| `factory worker --jobs` | `1` |
| `factory worker --per-repo` | `1` |
| `factory verify --repo` | `"."` |
| `factory verify --task` | `null` |
| `factory verify --verification` | `null` |
| `factory verify --capability` | `null` |
| `factory verify --json` | `false` |
| `factory verify --out` | `@DEFAULT` |
| `factory onboard --project` | `"."` |
| `factory onboard --repo` | `required` |
| `factory onboard --write` | `false` |
| `factory onboard --github` | `false` |
| `factory onboard --github-remote` | `null` |
| `factory onboard --approve-drafts` | `null` |
| `factory onboard --disable-drafts` | `false` |
| `factory onboard --approve-issues` | `null` |
| `factory onboard --disable-issues` | `false` |
| `factory onboard --github-ci` | `false` |
| `factory onboard --controller` | `false` |
| `factory onboard --automerge` | `false` |
| `factory onboard --check` | `false` |
| `factory onboard --factorylight-sha` | `null` |
| `factory onboard --base` | `null` |
| `factory doctor --out` | `@DEFAULT` |
| `factory doctor --repo` | `"."` |
| `factory doctor --verification` | `null` |
| `factory doctor --operator` | `null` |
| `factory doctor --connect` | `false` |
| `factory doctor --github` | `false` |
| `factory verify-image --verification` | `required` |
| `factory verify-image --repo` | `"."` |
| `factory verify-image --out` | `@DEFAULT` |
| `factory status --out` | `@DEFAULT` |
| `factory status --json` | `false` |
| `factory inspect --out` | `@DEFAULT` |
| `factory inspect --classify` | `false` |
| `factory eval review --out` | `@DEFAULT` |
| `factory eval review --suite` | `"regression"` |
| `factory eval review --repeat` | `1` |
| `factory eval review --live` | `false` |
| `factory eval review --model` | `null` |
| `factory eval review --review-agent` | `null` |
| `factory eval review --max-calls` | `null` |
| `factory eval review --approval` | `null` |
| `factory eval review --responses` | `null` |
| `factory eval review --json` | `false` |
| `factory metrics --out` | `@DEFAULT` |
| `factory maintenance check --base` | `required` |
| `factory maintenance check --head` | `required` |
| `factory maintenance check --repo` | `"."` |
| `factory maintenance check --json` | `false` |
| `factory maintenance check --examples` | `false` |
| `factory maintenance assess --revision` | `required` |
| `factory maintenance assess --repo` | `"."` |
| `factory maintenance assess --json` | `false` |
| `factory maintenance assess --examples` | `false` |
| `factory maintenance release --revision` | `required` |
| `factory maintenance release --repo` | `"."` |
| `factory maintenance release --review-policy` | `null` |
| `factory maintenance release --json` | `false` |
| `factory maintenance release --examples` | `false` |
| `factory maintenance status --repo` | `"."` |
| `factory maintenance status --scan` | `null` |
| `factory maintenance status --offset` | `0` |
| `factory maintenance status --limit` | `20` |
| `factory maintenance status --retry` | `false` |
| `factory maintenance status --json` | `false` |
| `Runtime.cwd` | `"."` |
| `Runtime.cpus` | `1` |
| `Runtime.memory_mb` | `512` |
| `Runtime.timeout_seconds` | `30` |
| `Job.required` | `true` |
| `Job.service` | `false` |
| `Job.dependencies` | `null` |
| `Grant.execute` | `false` |
| `Grant.revalidate_stale` | `false` |
| `Grant.paused` | `false` |
| `Grant.timeout` | `600` |
| `Grant.jobs` | `1` |
| `Grant.batch` | `2` |
| `Grant.retries` | `1` |
| `Grant.merge` | `false` |
| `Grant.publish` | `false` |

### Installation and opt-in

[Configure a read-only PR check and a recurring assessment](maintenance.md#installation-and-opt-in).

### Watcher recovery

[Inspect pending merges and recover a failed scan](maintenance.md#watcher-recovery).

### Prepare an approved local cleanup

Use the [cleanup pilot guide](cleanup.md) to inspect a finding, approve an exact
operation and verify a local patch. Scanning alone never authorizes a change.
