# Software Factory documentation

Use Software Factory to check a change against a business rule, review the
exact patch that passed, and reproduce a result later. You can start with
your own edits and add coding agents or GitHub delivery when you need them.

## Start with one business rule

[Verify your first Python change](getting-started.md) walks through a shipping
rule. An order totaling exactly 50 qualifies for free shipping. Changing one
comparison incorrectly charges that customer a fee. You’ll see the check fail,
correct the rule, and verify the result without a model account.

Already have a project? [Check your workstation](reference.md#workstation-checks),
[configure the repository](reference.md#project-setup), then
[verify your local changes](reference.md#local-verification).

## Choose a task

| I want to… | Start here | What to look for |
| --- | --- | --- |
| Check a business requirement | [Two-requirement example](../examples/spans/README.md) · [Requirement mapping](reference.md#requirement-mapping) | Which behavior failed on the base and whether the passing control regressed |
| Delegate a change | [Task inputs](reference.md#task-inputs) · [Run commands](reference.md#run-commands) | The files the agent may change and the checks the candidate must pass |
| Work on several issues | [Parallel execution](reference.md#parallel-execution) | Which tasks can overlap and which must wait |
| Review a proposed patch | [Review options](reference.md#review-options) · [Independent review](architecture.md#independent-review) | The review verdict, verification results and unresolved findings |
| Connect a GitHub repository | [Issue inbox](github-delivery.md#github-issue-inbox) · [Issue delivery](github-delivery.md#github-issue-delivery) | Separate permissions for running work, opening a PR and merging |
| Reproduce a result | [Replay](architecture.md#replay) · [Portable bundles](reference.md#bundle-commands) | The saved candidate, inputs and runtime needed to repeat the checks |
| Recover a blocked run | [Retries and blockers](reference.md#retries-and-blockers) · [Troubleshooting](reference.md#troubleshooting) | What blocked the run and when it is safe to resume |
| Investigate recurring Factory failures | [Operational improvements](reference.md#evidence-driven-improvements) | Which failures recur and what evidence supports a proposed fix |
| Maintain a repository | [Maintenance](maintenance.md) · [Approved cleanup](cleanup.md) | Which guides need updates and what must be proven before retiring a test |

[Choose a working example](../examples/README.md) by the behavior you want to verify.

## Set up a verification environment

- [Develop locally and verify in Docker](development.md) separates host contributor checks from managed verification.

- [Offline installation](reference.md#offline-installation) covers the CLI. [Offline verification](reference.md#offline-verification) covers the additional images and inputs needed to run checks.
- [Managed dependencies](managed-dependencies.md) explains how to prepare Python and npm dependencies.
- Use [browser checks](reference.md#browser-checks) to test interactions with a running application.
- Use [final image checks](final-image.md) to test how a built image starts.
- [Upgrades and rollback](reference.md#upgrades-and-rollback) explains how to change versions and check a saved run.

## Read the evidence

For a managed change, start with the [execution record](architecture.md#execution-records).
Match the reported checks to the patch under review. A passing test suite can
leave an important business rule untested. Check that the assertions would
catch the [specific mistake you care about](../examples/events/README.md#which-event-survived).

For the full design, read [Architecture](architecture.md). For commands and
settings, use the [Operator reference](reference.md). Match these guides to
your [release](https://github.com/hobrian3/software-factory/releases).
Return to the [project overview](../README.md).
