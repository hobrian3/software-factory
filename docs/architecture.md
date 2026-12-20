# Architecture

The operator defines the task and acceptance checks. The agent can propose edits only to allowed files. The factory reconstructs and tests the patch before handing it back for human review.

[Quickstart](../README.md#run-the-demo) · [Operator reference](reference.md)

## How a functional change passes

```mermaid
flowchart TD
    Base["Run acceptance tests on the pinned commit"] -->|Tests fail| Agent["Agent proposes edits"]
    Base -->|Tests already pass| Stop["Stop before generation"]
    Agent --> Build["Rebuild the patch in a fresh checkout"]
    Build --> Check{"Acceptance and required checks pass?"}
    Check -->|Initial failure, retries remain| Agent
    Check -->|Review repair regression| Block["Block for investigation"]
    Check -->|Yes| Review["Apply the review policy"]
    Review -->|Authorized, reproduced P1 within budget| Agent
    Review -->|Other blockers| Block
    Review -->|Policy satisfied| Save["Save the verified patch and report"]
```

In the [events demo](../examples/events/README.md), a test for valid events alone can pass before the fix. A test for invalid events alone could reward an implementation that rejects everything. Test both cases and confirm the original commit fails for the intended reason.

## Task contract

At submission, `factory run` pins the target's committed `HEAD` and copies the task, verification profile, and acceptance checks. The worker verifies their hashes and pins the local images.

The task lists editable files in `allowed_paths` and extra read-only inputs in `context`. The agent proposes whole-file replacements. Only the factory writes them, after validating the paths and proposal.

The optional [requirements mapping](reference.md#requirement-mapping) binds committed Markdown to named external data cases. Submission hashes both approval files with the other private inputs. The data harness records each comparison under the data check, so a suite total alone cannot satisfy a requirement. Only the task and approved source context reach the coding agent. Every retry and authorized repair follows the same candidate gate. The manifest binds the historical baseline, mapping, spec, cases and verified patch. Replay compares individual outcomes as well as the overall verdict.

## Verification

For functional tasks, the independent suite must fail on the pinned commit before generation starts. A timeout or infrastructure error blocks the run. Explicit documentation tasks skip the baseline, can only change recognized documentation files, and still require independent checks.

Before testing a candidate, the factory applies the cumulative patch with `git apply --index` in a fresh checkout of the pinned commit. It compares file bytes and modes with the proposed snapshot. A mismatch blocks delivery, even on resume. This catches changes that Git cannot reproduce from the patch.

### Shared checks

| Check | What determines success |
| --- | --- |
| Data | A command's JSON output matches external examples. |
| Browser | Trusted Playwright scenarios assert behavior in Chromium. An optional reviewed PNG checks appearance. |
| Legacy pytest | A trusted host suite checks JSON responses from fresh candidate containers. |

### Project checks

Project commands can test, lint, or build the candidate. Required commands must pass, but the project can influence its own tooling. Keep independent acceptance criteria outside the target repository.

`factory verify` checks a disposable snapshot of local edits without calling an agent. It uses the working-tree contents even when the index holds a different version. See [local inputs](reference.md#local-verification) and [profiles](reference.md#project-setup).

## Independent review

Delivery review runs only after deterministic checks pass. The factory verifies the patch and candidate digests, then starts a fresh reviewer session. A reviewer cannot override failed checks or authorize a merge.

| Policy | Result |
| --- | --- |
| `off` (default) | Skip model review. |
| `advisory` | Record findings or reviewer errors. They do not change the outcome of the checks. |
| `enforced` | Require a conclusive review. Block on open P0/P1 findings. Repair requires separate authorization and independent reproduction. |

Verification and review share one retry budget. An unavailable or inconclusive enforced review blocks delivery. Evidence integrity failures block delivery under either review mode. [Review options](reference.md#review-options)

The provider recommends severity, impact and confidence. The factory records its own `decision` alongside the original findings. IDs bind the path, line, category, exact case-sensitive description, evidence, recommendation, suggested test and impact. Conflicting details for the same claim require investigation. Earlier IDs remain readable in history but cannot authorize new repairs. Start a new delivery for those findings. Exact repeats use the highest priority. Moving or rewording a finding can change its ID. An absent finding does not resolve an earlier one.

| Recommendation | Enforced decision |
| --- | --- |
| Critical (P0) | Stop for human intervention regardless of evidence |
| High (P1) | Investigate until independently confirmed. If all serious findings are confirmed P1s, require explicit authorization for each before repair |
| Medium (P2) | Report without blocking |
| Low (P3) | Advisory only |

Each repair must pass the original suite and every retained reproduction check before fresh review. A repeated candidate, unresolved defect, regression or reviewer disagreement stops repair.

## Isolation and limits

[Managed preparation](managed-dependencies.md) is a separate operator action. Only the host downloader reads package tokens. Docker handles image authentication. For [operator-pinned bases](managed-dependencies.md#approved-docker-bases), the prepared label binds project inputs to the logical base, approved digest, platform and local identity. New work checks the private receipt and any remaining preparation profile. Replay uses the original image ID and receipt without consulting current pins. A fixed network-isolated recipe installs hash-checked artifacts. The command harness checks the reconstructed manifests against the pinned image before executing any managed job. Neither the provider nor replay receives a machine profile.

The design assumes one trusted local operator. It relies on the operator's Git configuration, factory installation, Docker daemon, images, and acceptance code. Treat repository contents, proposals, and candidate output as untrusted.

Before resolving a verification image, Factory checks the Linux engine’s [reported resource limits](reference.md#readiness). The same Docker CPU, memory, swap and PID flags apply on cgroup v1 and v2.

Candidate code runs in Docker with a read-only source mount, masked Git metadata, no host credentials or Docker socket, and no external network. Services and browser checks can communicate over isolated loopback. Docker shares the host kernel. Legacy local pytest acceptance runs on the host.

### Provider boundaries

Each live agent runs in a separate process outside the checkout and receives selected text. The coding agent can receive failure diagnostics. A reviewer receives the task, criteria, diff, selected sources, guidance, and check outcomes. Private implementation messages and trusted test code stay out of the review request. [Provider](reference.md#live-agents) and [evidence details](reference.md#browser-checks)

## State and recovery

SQLite is the source of truth for run status. One worker drains each state directory's queue and exits when idle. A blocked task releases the worker. After a crash, the next worker marks abandoned delivery runs as blocked and retries interrupted report publication.

| State | Next step |
| --- | --- |
| `passed` | Inspect the saved diff and report before applying the patch. |
| `failed` | Diagnose the failure. Treat any saved patch as incomplete. Submit a new task to try again. |
| `blocked` | Fix the prerequisite and resume. The factory checks the saved patch and retries the interrupted stage. |

Only blocked runs can resume. `factory resume RUN_ID` preserves the attempt limit. It renews the deadline unless review repair is authorized. Authorized repairs share an active-time budget across resumes. Worker downtime is excluded. A hard stop can charge the unused fraction of the last reserved second. An uncertain repair dispatch stays blocked for investigation. [Recovery walkthrough](../examples/events/README.md#blocked-task-walkthrough)

## Execution records

Each run keeps events, a report, and per-attempt diagnostics. Functional runs also record the baseline. The manifest binds a verified patch to its inputs and results by digest. SQLite stores the manifest digest. Keep the state directory private.

## Replay

`factory replay RUN_ID` reconstructs the saved candidate and repeats its checks. It skips generation, repair, the baseline, and model review. A repeated failure can be reproducible and still return a failing exit code.

Keep the original repository path and reachable commit, saved state, matching Python patch version, platform, Git, verifier and dependencies, and cached image IDs. Versioned profiles also pin the harness source fingerprint. A change to that fingerprint requires the original Factory build for that replay. Browser replay also checks the Chromium version, Playwright version, and viewport. Fonts and rendering can still vary.

For a delivery with independent review probes, replay also runs the retained checks bound to the recorded attempt. It verifies each linked manifest digest, records the comparison in `review_checks` and includes the result in `matches`. Keep linked verification runs in the same private state directory for replay. Bundle export rejects deliveries with linked private checks.

## Execution bundles

Only legacy delivery runs support [portable bundles](reference.md#bundle-commands). A portable bundle carries the base source and verification inputs. Including the image allows offline replay with a compatible installation. Verify the sender's digest before importing anything.

## Review evaluation

Scripted runs test the workflow. Live agent performance, review accuracy, and cost savings remain unverified. The [review evaluation](reference.md#evaluations) measures defect detection and false positives on paired defective and reference implementations.

### Test effectiveness

A proposed test should fail on the defective implementation and pass on the reference. Passing this probe does not make it a trusted acceptance test.

### Implementation benchmark

The benchmark compares one-shot proposals, repair, and optional review under the same inputs. Hidden checks score successful deliveries without feeding results back to the agent. Check coverage alongside pass rates.

## Upgrade and rollback

Replay depends on the original verifier and environment. Preserve the matching installation and state together. Follow the [upgrade checklist](reference.md#upgrades-and-rollback) before restarting workers.

Release preparation exports the locked, non-development dependency graph. Native
runners select hash-checked binary wheels and reuse the audited standard wheel,
including its skills. The versioned manifest identifies the package, release,
Python ABI, platform, lock digest, skill names and wheel hashes. Dependencies never
come from a package index during installation or upgrade.

The updater handles discovery, consent and archive verification separately from
execution. The optional detached check caches only a version and timestamp per
source in the user cache. It has no publication or installation role. The CLI and
the standalone installer share the same standard-library installation code.

Managed commands hold a shared lock in the uv tools directory. Updates require
exclusive access and check older worker and verification locks. The installer
records a pending change, moves the existing tool aside, installs at its original
path and checks dependencies, CLI startup and skills. Keeping the original path
preserves skill links and executable paths. On success the pending environment
becomes the one rollback copy beside the uv tools directory (by default
`.tools-software-factory-offline`). Failure restores the old tool. A subsequent installer invocation
recovers an interrupted transaction. No migration touches the execution database,
verification evidence, project configuration or provider settings.

## Standalone image checks

[Final-image verification](final-image.md) shares Docker capability checks and ownership-based cleanup. It runs the image defaults without mounting a checkout. A separate trusted probe joins only the service network namespace. The private SQLite image records are outside the task queue, acceptance and bundle paths. Replay pins the original image and probe identities and checks the verifier and profile fingerprints.

## Read-only dashboard

The [local dashboard](reference.md#local-dashboard) uses a separate SQLite connection in read-only mode for each snapshot. It never calls the scheduler, a provider or the updater. Fixed routes serve bundled assets and allowlisted projections. Loopback data requests require the session bearer, the exact local host and same-origin browser context. No user-selected filenames or SQL are accepted.

[LAN viewing](reference.md#lan-viewing) uses a separate Uvicorn HTTPS listener. The operator profile selects one IPv4 address. The actual peer, host, browser origin and in-memory session gate the same projections. A single event loop consumes challenges and handles revocation. SQLite snapshots run off the event loop and access is rechecked before returning data. Only pairing and session management change viewer memory. Digest-bound change counts replace diffs on the server.

The viewer uses the selected home and run ID, attempt number and dispatch or review ID as identity boundaries. New proposals record an invocation UUID and timestamps. A saved attempt retains its checked scope and candidate hash when available. A provider activity event in the existing JSONL stream requires an invocation, attempt, event ID and owning agent ID. The viewer scopes child and call IDs to that invocation. Tool arguments and output are excluded. A cursor binds the byte offset to the run, file identity and first record. Polling resumes at complete lines and reopens retained history after replacement. A fresh viewer reconstructs the view from the retained files.

Limits include 24 active rows and 24 historical rows per page, 4 MiB per run report, 64 KiB per patch, 128 events per poll and the latest 2,000 observed events in the current tab. Active summaries sample the last 32 KiB and 128 records. Replay lookup examines up to 201 directory entries. Only a projection of retained evidence is shown. Missing evidence means unknown.

An optional check's `junit` record binds `run_id`, `attempt`, `patch_sha256`, zero-based check `index` and `sha256` to `attempts/NNN/evidence/check-INDEX.xml`. Only the selected attempt and first 16 checks are eligible. The viewer accepts UTF-8 testsuite or testsuites XML up to 128 KiB with no declarations of entities or document types. It displays at most 200 testcase identities, outcomes, times and retry labels. It ignores test output and never imports project data as a verdict.

## Delivery notification boundary

[Operator routes](reference.md#delivery-notifications) enroll new live run IDs before they become runnable. The worker collects finalized SQLite decisions after report publication and on recovery under the existing worker lock. Subscription fingerprints and observations live outside execution reports. Screens for the selected candidate also provide the bounded evidence used by the local export. An event binds run, resolution time, verdict and resume generation.

The sender independently claims each event, destination and message type in SQLite. It commits an uncertain outcome before network I/O, checks current authorization and both file digests, then records the endpoint outcome. A crash can require reconciliation. No sender path calls a worker, updates a verdict, runs a replay or spends repair budget.
