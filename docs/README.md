<a id="software-factory-documentation"></a>

# FactoryLight documentation

Choose one path. None requires a model account, issue policy, worker or GitHub App.

## Start with one business rule

| Your starting point | Read this guide | First result |
| --- | --- | --- |
| Ordinary pull requests (v0.25.0 incomplete) | [Preview GitHub Actions](downstream.md#start-with-read-only-verification) | Review the proposed callers and local CI hashes before [report qualification](downstream-pilot.md#built-in-token-pilot) |
| Disposable shipping example | [Create a sample](getting-started.md) | Catch a missing fee at `$49.99`, correct it and replay the failure offline |
| Existing repository | [Check one local rule](onboarding.md) | Compare project tests and [independent acceptance](onboarding.md#keep-independent-acceptance-separate) for the same edits |

Local checks need Docker but no GitHub token. Metadata previews need neither.
The hosted PR verifier uses Docker on GitHub-hosted Linux with `contents: read`. Actions usage can incur costs.
Keep existing CI and branch protections. A pass does not authorize a merge.

## Installation

- **CLI:** [Verify the published wheel](onboarding.md#installation) and check your [workstation](reference.md#workstation-checks). The latest confirmed published release is v0.23.0.
- **Source:** [Use matching reviewed source](onboarding.md#matching-source) for image scripts. The v0.24.0 tag does not confirm publication. The v0.25.0 candidate is unpublished. Source documentation can describe features absent from the installed CLI.
- **Actions:** [Check the reviewed workflow pin](downstream.md#start-with-read-only-verification) independently. A CLI upgrade does not change it.

For other environments:

- [Offline installation](reference.md#offline-installation): transfer the CLI and verify archive checksums.
- [Offline verification](reference.md#offline-verification): transfer cached images and other check inputs.
- [Managed dependencies](managed-dependencies.md): prepare locked Python or npm images, including private registries.
- [Upgrades and rollback](reference.md#upgrades-and-rollback): select compatible versions and preserve historical readers.
- [Corporate workstations](reference.md#corporate-workstations): follow proxy and certificate requirements.

## Concepts

- [Architecture](architecture.md): responsibilities, trust boundaries, execution records and design decisions.
- [Independent review](architecture.md#independent-review): separate review from required verification.
- [Requirement mapping](reference.md#requirement-mapping): connect a business rule to named checks and observations.
- [Replay](architecture.md#replay): understand preserved inputs, runtime identity and historical results.
- [Generalized evidence](reference.md#generalized-evidence-assessment): assess protected observations without granting deployment permissions.

## Choose a task

These advanced guides are optional. Review [credentials and permissions](github-delivery.md#choose-an-automation-level) before enabling automation.
Issue delivery uses a private policy. Choose at most one merge owner per repository.
[Built-in Actions](downstream-pilot.md#built-in-token-pilot) starts in report mode. The [legacy App controller](downstream-pilot.md#add-the-controller-in-report-mode) has a separate procedure.

| I want to… | Authoritative guide | What to inspect |
| --- | --- | --- |
| Check a business requirement | [Two-requirement example](../examples/spans/README.md) | The intended base failure and passing control |
| Delegate a change | [Task inputs](reference.md#task-inputs) | Editable paths, independent checks and repair limits |
| Run several tasks | [Parallel execution](reference.md#parallel-execution) | Conflicting files and ordering |
| Review a patch | [Review options](reference.md#review-options) | Advisory findings versus required checks and authorized repair |
| Manage multiple repositories on Linux | [Repository manager](github-delivery.md#linux-repository-manager) | Paused registration, budgets, status and service recovery |
| Connect issue delivery | [GitHub delivery](github-delivery.md) | Separate grants for execution, PR creation, refresh and merging |
| Test browser behavior | [Browser checks](reference.md#browser-checks) | Interaction and screenshot expectations |
| Test a built container | [Final image checks](final-image.md) | Startup behavior under the declared non-root user |
| Maintain documentation and architecture | [Maintenance](maintenance.md) | Mapped interfaces and evidence for each finding |
| Retire a test safely | [Approved cleanup](cleanup.md) | Independent evidence and retained coverage |

[Examples](../examples/README.md) provide bounded demonstrations. A scripted example is not evidence of autonomous development.

## Reference

[Operator reference](reference.md) · [Profile formats](reference.md#portable-verification) · [Pytest integrity](reference.md#pytest-integrity) · [Releases](https://github.com/hobrian3/factorylight/releases)

## Operations

- [Retries and blockers](reference.md#retries-and-blockers) and [troubleshooting](reference.md#troubleshooting): diagnose before retrying.
- [Pause and recovery](github-delivery.md#pause-and-recovery): stop dispatch and reconcile uncertain remote writes.
- [History and replay](architecture.md#replay): reproduce checks without treating a historical pass as current permission.
- [Portable bundles](reference.md#bundle-commands): transfer supported legacy verification records.
- [Operational improvements](reference.md#evidence-driven-improvements): reproduce recurring failures and verify corrections.
- [Metrics](reference.md#run-commands) and [evaluations](reference.md#evaluations): inspect recorded outcomes and comparisons.
- [Downstream pilot](downstream-pilot.md): distinguish a local rehearsal from hosted qualification.

## Contributors

[Develop locally and verify in Docker](development.md) defines source prerequisites, host checks, container checks and historical release rehearsals.
Read the [project guidelines](../AGENTS.md) before editing.
Use the [release procedure](../.github/releases/README.md) for release work.
No onboarding path requires publication, a paid model call or changes to release policy.

## Set up a verification environment

See [installation](#installation), [repository onboarding](onboarding.md) or [contributor setup](development.md#set-up-a-laptop).
Host packages cannot replace missing Docker images. There is no native fallback.

## Read the evidence

Match the [execution record](architecture.md#execution-records), saved patch and check inputs before accepting a result.
A passing suite can omit an important business rule.
Check whether the assertions catch the [specific defect](../examples/events/README.md#which-event-survived), not just whether the command passed.
Distinguish expected observations, locally executed checks, synthetic demonstrations and hosted qualification.
Return to the [project overview](../README.md).
