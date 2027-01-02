# Architecture

The operator defines the task and acceptance checks. The agent can propose edits only to allowed files. Factory reconstructs and tests the patch. The default handoff is local. GitHub publication and protected merging have separate authorization gates.

[Quickstart](../examples/events/README.md) · [Operator reference](reference.md)

## How a functional change passes

```mermaid
flowchart TD
    Base["Check pinned base"] -->|Reproduced| Agent["Agent proposes edits"]
    Base -->|Already passes| Stop["Stop"]
    Agent --> Build["Rebuild in isolation"]
    Build --> Check{"Checks pass?"}
    Check -->|Retry allowed| Agent
    Check -->|Repair regresses| Block["Block for investigation"]
    Check -->|Yes| Review["Apply the review policy"]
    Review -->|Approved P1 repair| Agent
    Review -->|Other blockers| Block
    Review -->|Policy satisfied| Save["Save patch and report"]
```

In the [events demo](../examples/events/README.md), a test for valid events alone can pass before the fix. A test for invalid events alone could reward an implementation that rejects everything. Test both cases and confirm the original commit fails for the intended reason.

### After verification

For [issue delivery](github-delivery.md), an agent proposes a plan within an
approved task class. The operator controls acceptance and permissions.
Disjoint scopes can run concurrently. A failed check can stop work before
review. Each passing issue candidate needs fresh enforced review before
publication. Optional [pytest integrity](reference.md#pytest-integrity)
compares test identities before review. Missing required evidence stops delivery.

```mermaid
flowchart TD
    E["Verified head"] --> P{"May publish?"}
    P -->|No| L["Local result"]
    P -->|Yes| R["Open linked PR"]
    R --> C{"CI and reviews"}
    C -->|Pending| W["Wait"]
    C -->|Failed or stale| H["Leave open"]
    C -->|Satisfied| M{"May merge?"}
    M -->|No| H
    M -->|Yes| I["Merge head"]
```

A changed base needs fresh evidence. The watcher can take later work from
the updated branch. Two optional feedback paths keep analysis separate
from permission to act.

```mermaid
flowchart TD
    PR["Check each PR"] --> F["Repository findings"]
    N["Assess after 20 merges and cooldown"] --> F
    F -->|Operator approval| T["Local cleanup and review"]
```

```mermaid
flowchart TD
    O["Operational observations"] --> D["Identify recurring Factory problems"]
    D --> S["Propose improvement for approval"]
```

See [repository maintenance](#repository-maintenance) and
[operational learning](#operational-learning) for the separate histories.

## Task contract

At submission, `factory run` pins the target's committed `HEAD` and copies the task, verification profile, and acceptance checks. The worker verifies their hashes and pins the local images.

The task lists editable files in `allowed_paths` and extra read-only inputs in `context`. The agent proposes whole-file replacements. Only the factory writes them, after validating the paths and proposal.

The optional [requirements mapping](reference.md#requirement-mapping) binds committed Markdown to named external data cases. A version 2 run records each approved requirement-to-check link but counts distinct requirements and checks separately. Sharing a check never excuses an omitted link. Submission hashes both approval files with the other private inputs. The data harness records each comparison under the data check, so a suite total alone cannot satisfy a requirement. The initial proposal uses the task and approved source context. Retries can include bounded failure feedback. Every retry and authorized repair follows the same candidate gate. The manifest binds the historical baseline, mapping, spec, cases and verified patch. Replay compares individual outcomes as well as the overall verdict.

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

### What verification evidence establishes

The [classification view](reference.md#evidence-classification) describes existing evidence. It is not another acceptance engine. Properties can overlap.

| Property | Authority and limit |
| --- | --- |
| `deterministic_execution` | Apply the approved checks or policy to the bound candidate or recorded inputs. This does not guarantee repeatable application output. |
| `deterministic_static` | Check the configured maintenance rules against snapshots. Unknown relationships still need review. |
| `measured_runtime` | A producer supplied measurements. Inspect units, samples, windows and freshness for each required observation. |
| `authenticated_external` | A verified signature bound the producer receipt to the evidence digest. This is not a guarantee of accuracy. |
| `probabilistic_ai` | A live opinion can veto under enforced review. It cannot excuse missing or failed checks. A `scripted` fixture tests the path only. |
| `human_reviewed` | The cleanup record describes explicit operator approval of a particular plan, not independent acceptance of its implementation. |

For probabilistic applications, require trusted observations of the relevant tool calls, state transitions, authorization, output schema, retries, side effects and resource limits. Evaluate the recorded values at the stated clock. Replay cannot establish the current deployment or predict another response.

[Maintenance rubrics](maintenance.md#calibrate-a-maintenance-reviewer) separate citation checks and held-out scoring from judgment. The operator must independently adjudicate live claims. High-risk findings and unsupported conclusions remain for humans. No score authorizes a repair, release or deployment.

## Generalized evidence boundary

The optional [evidence assessment](reference.md#generalized-evidence-assessment) evaluates one approved stage without changing existing verification or action permissions. Stages cover candidates, artifacts and deployments.

The trusted operator or CI owns policy, receipt approval and current pointers under a private state home outside checkouts. Its OS identity must differ from candidate and agent identities. The trusted identity independently authenticates the producer, current subject, artifact provenance and active deployment before installing approval files. Candidates and agents supply no approval authority.

Factory validates protected files and receipt bindings, then evaluates observations. It retains decisions and inputs in private SQLite history. Invalid prerequisites block before decision storage. Fixture records occupy a separate simulated namespace. Scripted runs cannot produce real approvals. An absent or mismatched current pointer blocks assessment. Hashes bind exact bytes but provide no signatures or independent identity authentication.

Each designated stage needs fresh evaluation and a current-state recheck. Revocation or a changed deployment invalidates continued reliance on the earlier approval. Historical inspection and replay establish only the retained decision. They grant no delivery, publication, merge or deployment permission.

### Decision: local opt-in assessment

This decision uses the [architecture decision template](#architecture-decisions).

| Section | Decision |
| --- | --- |
| Problem and justification | Assess externally produced observations against explicit thresholds without granting agents new authority. |
| Current architecture | Independent verification and separately authorized external actions retain their existing gates. |
| Proposed architecture | Require a producer signature on each real artifact or deployment receipt in addition to protected operator approval. Compare all stages against one verified run and build in a read-only readiness report. |
| Alternatives | A digest alone does not authenticate an issuer. Reuse OpenSSH instead of introducing a signing service or a release controller. |
| Dependencies | Evidence rules validate records and thresholds. Evidence storage binds runs, protected files and history. Signed assessments need system `ssh-keygen -Y verify` and an independently pinned Ed25519 public key. |
| Invariants | No candidate-written approvals, cross-namespace fixture use, historical permissions or replacement of independent verification. |
| Verification | Check wrong signers, altered receipts, mismatched builds, missing or expired stages, revocation, precedence and replay without live inputs. |
| Compatibility and rollback | Existing workflows remain opt-in and unchanged. Stop evaluation and revoke protected current pointers. Preserve historical records. |
| Limitations | The trusted identity must authenticate real-world provenance and deployment state. Digests and historical replay cannot establish current truth. |

A conclusive required failure overrides incomplete required evidence. Optional observations never determine the result. Missing or insufficient required measurements remain inconclusive. Structural or trust prerequisites block evaluation. Concurrent subject changes require another current-state check, not reliance on an earlier pass.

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

Each live agent runs in a separate process outside the checkout and receives selected text. The coding agent can receive failure diagnostics. A reviewer receives the task, criteria, diff, selected sources, guidance, and check outcomes. For maintenance version 3, the managed review includes dependency details only for selected sources. The complete static report stays in private state. Private implementation messages and trusted test code stay out of the review request. [Provider](reference.md#live-agents) and [evidence details](reference.md#browser-checks)

## State and recovery

SQLite is the source of truth for run status. One coordinator holds the state directory's worker lock until the queue drains. By default tasks run serially. With [parallel execution](reference.md#parallel-execution), the coordinator identifies a repository by the device and inode of its Git common directory. The scheduler checks persisted prerequisites and compares verified task scopes against active and earlier waiting scopes. Each candidate starts from its own immutable base. It claims a queued report using the existing conditional SQLite write, commits and then launches a fresh Python process with its own connection and signal timers. A task releases its slot only after that process exits. Children inherit the worker lock and any installation reader lock so a surviving task still excludes competing workers and updates. After a crash, the next worker marks abandoned delivery runs as blocked and retries interrupted report publication.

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

Keep the original repository path and reachable commit, saved state, matching Python patch version, platform, Git, verifier and dependencies, and cached image IDs. Versioned profiles also pin the harness source fingerprint. Use the original Factory build for a changed fingerprint unless `replay.matching_harness` explicitly qualifies the transition. Package compatibility alone never waives the fingerprint check. Browser replay also checks the Chromium version, Playwright version, and viewport. Fonts and rendering can still vary.

The 0.20.0, 0.21.0, 0.21.1, 0.21.2 and 0.22.0 mapping readers accept only direct transitions from listed releases with their audited harness fingerprints to their shared exact fingerprint. The source groups cover 0.9.2 through 0.13.0 (without test integrity), 0.14.0 through 0.15.1 (before the resolver change), and 0.16.0 through 0.19.0. Unlisted patch versions do not qualify. The exception accepts no mapping or a version 1 mapping. It does not convert historical evidence into version 2 coverage or qualify reverse replay.

The environment check remains a separate gate. The direct package transitions 0.21.2 to 0.22.0, 0.22.0 to 0.23.0, 0.23.0 to 0.24.0, 0.23.0 to 0.25.0 and 0.24.0 to 0.25.0 do not compose. Version 0.23.0 does not inherit the legacy mapping exception. Mapping-reader recognition does not qualify other packages, older sources, reverse transitions or changed dependencies.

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
path and checks dependencies and CLI startup. Keeping the original path
preserves skill links and executable paths. Packaging still validates the skill
inventory. Only explicit `factory skills install` and `factory skills sync`
create links. A compatibility hook lets older updaters finish without linking. On success the pending environment
becomes the one rollback copy beside the uv tools directory (by default
`.tools-software-factory-offline`). Failure restores the old tool. A subsequent installer invocation
recovers an interrupted transaction. No migration touches the execution database,
verification evidence, project configuration or provider settings.

## Standalone image checks

[Final-image verification](final-image.md) shares Docker capability checks and ownership-based cleanup. It runs the image defaults without mounting a checkout. A separate trusted probe joins only the service network namespace. The private SQLite image records are outside the task queue, acceptance and bundle paths. Replay pins the original image and probe identities and checks the verifier and profile fingerprints.


### Optional publication

A delivery can carry an operator-supplied GitHub destination. After a final pass the trusted worker reconstructs the saved patch in a separate clone, verifies the manifest and review artifact and compares the local index tree with the GitHub Git data API result. A separate file lock serializes publication in this state home. Atomic per-run state records the plan and uncertain writes before sending them. The publisher cannot change the delivery verdict. See [draft PR operations](reference.md#github-draft-prs).

## Operational learning

[Improvement triage](reference.md#evidence-driven-improvements) projects bounded facts after existing decisions into additive SQLite tables. Observations carry a unique source hash. An additive table links that hash to a known Git repository independently of the project. Missing links stay unattributed. See [repository counting](reference.md#effectiveness). Component, reason and a behavior-specific discriminator identify a candidate. Immutable lifecycle rows retain approvals, reproduction, implementation and resolution evidence. Issue authorization binds the checkout and state home independently of standing draft approval. An issue reservation is committed before sending and survives an uncertain response. See [operator controls](reference.md#optional-external-actions). Operational writes are best effort. Delivery, findings, review, repair and replay retain their original authority.

An explicit implementation reservation and the new queued task commit in one SQLite transaction. The ordinary worker uses the frozen base, externally approved checks and enforced review. Reconciliation reads the saved verdict and draft receipt. Only a separate recheck of the integrated tree resolves a finding. Scripted exercises demonstrate orchestration only.

## GitHub issue intake

The [Linux supervisor decision](decisions/006-repository-manager.md) separates global capacity and dispatch controls from each repository's private grants. See [operation and recovery](github-delivery.md#linux-repository-manager).

The issue inbox stores remote repository identity and observed issue revisions in private SQLite. It is separate from outbound improvement publication and the execution queue. A poll reserves a generation before reading pages. A superseded poll cannot replace newer state. Delivery requires a private grant bound to the Git checkout family, state directory, immutable repository ID, default branch, request and verification inputs.

Inbox and delivery use the same revision over the issue identity, complete request, normalized labels, last edit and filtered timeline event identities. Cross-references and comments are excluded. See [approval renewal and read limits](github-delivery.md#one-time-setup).

The coordinator takes a per-target lock in the selected state home. A unique issue record reserves planning and saves the resolved [role bindings](github-delivery.md#issue-agents) before calling a provider. The original policy bytes and trusted inputs still determine the grant digest. The worker gate compares the claim with the run before dispatch. Publication checks those roles and the enforced review against the verified candidate. Pre-v0.13 claims have no role snapshot and retain their legacy Codex contract without inventing planner evidence. Recording the run ID and inserting its queued task share one SQLite transaction. The scheduler filters claims by issue ownership and policy, then applies its existing workspace, conflict, prerequisite, deadline, verification, repair and review rules. A worker restart preserves ambiguous dispatch evidence.

The [approved issue mapping](reference.md#reuse-requirements-across-issues) selects obligations by action. Only the pinned base policy can replace a row for an exact issue ID and revision. The trace supplies links, not criteria or permission. Independent verification and current external stage records remain distinct sources. Historical decisions do not authorize delivery.

Factory fetches an exact base into a private repository and retains old commit references for replay. Each accepted candidate is reconstructed against that base. The GitHub publisher records intermediate writes and the watcher reserves a merge before submission. Hold decisions retain the original run. GitHub enforces branch policy and the expected head SHA. Strict current-base checks and serialized integration reject stale work. A base change hands the outstanding PR to a human. The next eligible task fetches the new branch tip.

### Project test evidence

[Optional pytest integrity](reference.md#pytest-integrity) instruments one existing Docker command. The container returns hashed node IDs and phase outcomes. Factory reconciles process completion, compares each reconstructed attempt with the same pinned baseline and records the decision before review. The private manifest binds the baseline and verification artifacts. Replay recomputes the candidate projection without model calls. Project observations cannot replace operator acceptance. The existing reviewer sees counts, advisory flags and requirement links alongside the diff.

### Portable agent roles

Issue plans, implementation proposals and reviews use separate capability maps. The scheduler owns budgets and workspaces. Approval pins the entire role selection. Editor integrations can invoke verification without entering this pipeline.

[Piccolo](reference.md#local-issue-roles-with-piccolo) and the deprecated [plain Pi reviewer](reference.md#local-issue-review-with-pi) have separate private runtime bindings. Both use `agents/loopback.py` for tool-free requests and model checks. That transport and [external adapters](github-delivery.md#connect-a-trusted-coding-harness) use `agents/process.py` for subprocess execution. Sharing code does not make these roles interchangeable. Any such role blocks publication and merging.

## Repository maintenance

[Maintenance](maintenance.md) reads Git objects with the base mapping.
The bounded Python and Markdown analyzer runs in an isolated interpreter with
no project imports. It compares the unique merge base and head or the pinned
delivery base and reconstructed index. Each evaluated attempt records the
policy digest, rule version, identities and findings for review and offline replay.
Independent acceptance, scope, budgets and publication permissions remain separate.

Private SQLite tables store repository reports, merge IDs and the automatic
checkpoint separately from Factory improvement observations. A per-target file
lock covers history reconciliation and analysis. No write transaction spans
GitHub or parsing. Commit the scan result, exact covered IDs and timestamp
together. Incomplete history or analysis cannot advance the checkpoint.

The [assurance decision](decisions/003-maintenance-evidence.md) separates
static comparison, isolated examples and independent judgment. These arrows
represent selected **direct Python imports**, not calls, approval or data flow.
The [mapping](../.factory/maintenance.toml) names each source and module prefix.

```mermaid
flowchart LR
  Profile --> Engine
  Worker --> Adapters
  Worker --> Checks
  Worker --> Maintenance
  Reviewer --> Verdict
  Checks --> CheckTypes
  Drafts --> ReviewGate
  Drafts --> GitHub
  Evidence --> Provenance
  Evidence --> Evaluation
  Analyzer --> Boundaries
  Analyzer --> Guides
```

Profile -> Engine: Resolve the local image identity before execution.

Worker -> Adapters: Obtain bounded proposals without delegating acceptance.

Worker -> Checks: Verify the reconstructed candidate independently.

Worker -> Maintenance: Compare the candidate under its approved mapping.

Reviewer -> Verdict: Parse structured advice without granting publication.

Checks -> CheckTypes: Share check and verification contracts.

Drafts -> ReviewGate: Require a matching review before publication.

Drafts -> GitHub: Submit only after separate authorization and identity checks.

Evidence -> Provenance: Bind the approved receipt to a verified candidate.

Evidence -> Evaluation: Apply stage rules without controlling deployment.

Analyzer -> Boundaries: Compare selected imports with decision and diagram evidence.

Analyzer -> Guides: Explain the reader impact of interface changes.

### Approved maintenance

[Cleanup](cleanup.md) uses repository-scoped
SQLite findings and content-bound operator requests. Only an approved request
can reserve its single run in the existing queue. The normal functional path
still requires a failing baseline and protects existing checks. The local cleanup
path derives one edit twice from a pinned blob, rechecks the grant and
reconstructs the staged patch in isolation. Passing Docker controls and a complete
pytest manifest are required before and after. Only the explicitly bound
retirement identities may disappear. The immutable original observations remain
in the run. The reviewer sees a summary and the scoped diff. Only the [separate link-repair draft](cleanup.md#repair-one-moved-link) can publish with explicit permission. Reconciliation checks the integrated tree separately.

## Architecture decisions

For each engineering task, identify affected boundaries or give a short reason
for no impact. Factory records an inferred scope in the run report. It cannot
infer intent from filenames. Keep trivial changes lightweight. For a meaningful
change, have the implementer propose the design and an independent reviewer
challenge the actual patch, observed checks and missing evidence. Resolve
contradictions with the operator before proceeding.

Use [the image resolution decision](decisions/001-image-resolution.md) as a
template. Keep these level-two headings in a durable Markdown record.

| Section | What to record |
|---|---|
| Problem and justification | User impact and observed evidence |
| Current architecture | Owners and data flow before the change |
| Proposed architecture | Smallest change and diagrams where useful |
| Alternatives | Existing components, simpler choices and reasons |
| Dependencies | Affected modules, allowed edges and boundaries |
| Invariants | Guarantees and prohibited behavior |
| Verification | Deterministic checks, measured benchmarks for performance claims |
| Compatibility and rollback | Migration, old evidence and reversal |
| Limitations | Inferences, unverified assumptions and qualification gaps |

Approve design changes separately. Preserve old decisions and link a superseding
record. A digest and section check establish identity and structure only.
Use [maintenance rules](maintenance.md#architecture-conformance) to catch drift.

The [v0.18 simplification proposal](decisions/002-harness-boundaries.md) compares role selection, installation and benchmarks before and after the change. It preserves the separate delivery and production approval boundaries.

The [v0.20 prerequisite proposal](decisions/004-delivery-prerequisites.md) separates protected reports from live grants. It illustrates the refresh, verification and production evidence paths.

The [ordinary PR decision and before/after diagrams](decisions/005-downstream.md) separate read-only verification from protected GitHub reconciliation. Watcher deliveries remain reserved. See [downstream adoption](downstream.md) for the supported subset and [self-adoption](downstream.md#factorylight-self-adoption) for the disabled controller setup.

The [built-in token proposal](decisions/008-actions-delivery.md) keeps verification independent. It separates version 3 report policy from the repository write switch. The legacy App uses version 1.

### Local alternatives

A comparison owns no delivery rights. It holds the existing worker lock
while evaluating independent Git snapshots sequentially. This trades
throughput for comparable resource use and keeps overlapping proposals out
of the cleanup queue. SQLite binds the private evidence digest and external
review to the repository. The approved experiment preserves behavioral
checks across all three trees and a rollback. A [local comparison](maintenance.md#compare-a-pure-python-component-locally)
cannot retire tests or establish a new baseline.
