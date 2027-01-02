# Verify ordinary pull requests

Keep existing CI. Test the proposed merge against protected base cases. Inspect a report before considering any write.
**v0.25.0 is INCOMPLETE. Live unattended merging remains unproven.**

## Start with read-only verification

Use a matching release installation at the root of a clean Git repository with a commit.
These commands work offline without authentication, a Git remote or Docker. They do not run acceptance or change GitHub.

```sh
factory onboard --repo . --github-ci --automerge
```

1. Inspect `preview`, `diff` and `native_workflows`. Confirm the default branch. Add `--base BRANCH` throughout if it differs from `main`.
2. Review the full upstream commit from installed release metadata. Development builds without valid metadata need a reviewed `--factorylight-sha PIN` on every command. Never substitute the target's `HEAD`.
3. Review both pinned callers under `.github/workflows/`: `factorylight-pr.yml` and `factorylight-reconcile.yml`. Keep their bytes unchanged. Review `.factory/merge.toml` separately.

```sh
factory onboard --repo . --github-ci --automerge --write
```

`--write` creates missing files only. Preserve custom CI. Investigate conflicting callers or possible competing writers instead of overwriting them.
Supply the missing [data-only `.factory/ci.toml` and JSON cases](../examples/downstream/docs/guides/double.md) separately. The generator cannot choose your expected results.

```sh
factory onboard --repo . --github-ci --automerge --check
```

Expect `local_ok` and exit 0 only for a local match. Missing cases or changed callers fail the check. `remote` remains unknown.
Review [exit codes and recovery](reference.md#github-ci-onboarding). Repeat the check after policy changes.

## Report with the built-in token

Keep `FACTORYLIGHT_MODE` unset or set it to `report`. GitHub runs the verifier with `contents: read` and uses `GITHUB_TOKEN` for reconciliation.
The report job reads Actions, checks, contents, pull requests and statuses. Only the merge job requests contents and statuses write access.
No separate App or token fallback applies. Hosted Linux jobs need Docker and can incur charges.

### Review the protected policy

| Version 3 field | Review before adoption |
| --- | --- |
| `mode`, `base`, `factorylight_sha` | Start with `report`. Match the protected default branch and the immutable upstream commit in both callers. |
| `auto_paths` | List exact existing regular files, not patterns. Start empty. Only low-risk supported source or documentation qualifies. |
| `max_files`, `max_changed_lines` | Limit the entire change. The generated limits are 4 files and 120 changed lines. |
| `hold_labels` | Keep explicit stop labels. Defaults: `hold`, `factory-hold`. |
| `trusted_authors` | Start empty. Approve positive numeric GitHub user IDs or `"@owner"` for a personal repository. |
| `native_workflows` | The CLI hashes existing workflow bytes locally with SHA-256. Review each file and its dependencies. Discovery does not establish trust. |
| `native_checks` | New policies suggest unique static PR job names or job IDs. Confirm them against required checks. Correct missing or ambiguous mappings. For example, `native_checks = { "unit" = ".github/workflows/ci.yml" }`. Exclude FactoryLight acceptance. |

Do not enter repository or workflow IDs. GitHub supplies identity evidence at runtime.
`trusted_authors` checks the PR opener, not every contributor to its branch. Use zero required reviews only if you trust every branch writer.
Otherwise require independent approval of the current head and dismiss stale reviews.
After owner approval, observe a pass and an intentional failure. Compare actual contexts with the policy. Keep every mandatory check.
If CI changes, review the new bytes and hashes before updating the policy. Never remove controls to clear a hold.
Duplicate checks need [proof across attempts](downstream-pilot.md#built-in-token-compatibility). A newer green check alone cannot resolve a duplicate.

**Keep report mode. Automatic merging is NO GO.** On personal GitHub.com repositories, version 3 can verify [one exact branch ruleset or exact classic protection](downstream-pilot.md#built-in-token-compatibility).
Keep existing protections. A strict ruleset must qualify independently. If REST omits the merge-commit setting, the job checks `mergeCommitAllowed` through GraphQL with the same token. Missing evidence, an identity mismatch or an explicit denial blocks delivery. Version 3 targets enforcement on the individual request, not proof that nobody can bypass the rules.
Do not activate if a required follow-up depends on a token-generated push or PR event. GitHub can suppress that event.

Use the [built-in token pilot](downstream-pilot.md#built-in-token-pilot) before activation. A reviewed `mode = "merge"` asserts exclusive merge ownership and compatible post-merge behavior.
Only then may the owner set the repository Actions variable `FACTORYLIGHT_MODE=merge` to select the write job.
Set `FACTORYLIGHT_MODE=report` to disable future merge jobs. Cancel active runs and reconcile any submitted request before changing controls.

### Recover an asynchronous merge

The version 3 design uses `merge-async` for a direct merge of the verified head with `bypass_rules: false`.
It does not enable native auto-merge or use a merge queue. The head guard does not lock the base, labels or policy.
A hold observed before submission stops the write. After submission, a hold, a mode change or job cancellation cannot recall the request.

1. Keep report mode. Inspect the run summary and the PR head's commit statuses. An attempt receipt does not prove submission or success.
2. Inspect the UUID in the head statuses. The controller indexes attempts and terminal results on the oldest commit in the protected caller’s file history. This also covers closed PRs. Preserve that history. If the history or status list exceeds the pagination limit, stop for operator review.
   Only the trusted merge job can [read the result](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps#repository-permissions-for-contents). Reports inspect receipts without polling. The job polls immediately and after 1, 2 and 4 seconds. A later run resumes unresolved requests. GitHub [expires results](https://docs.github.com/en/rest/pulls/pulls#get-the-result-of-an-asynchronous-merge) 24 hours after the last update.
3. Compare the result with the PR, ordered merge parents, tested tree and base history. Treat HTTP `200` or `409` on submission as external, not FactoryLight merge credit.
4. If the UUID is missing or the evidence conflicts, stop and ask the owner to reconcile GitHub history. Never delete receipts or resubmit blindly.
5. Only after confirming that no request remains pending and no merge occurred, consider a new reviewed head. Do not retry the reserved head.

After an interrupted job, the repository owner must dispatch a successful manual report before restoring merge mode.

## Historical read-only installation and legacy App

The remaining procedures cover earlier releases and this repository's rehearsal. They do not configure version 3.

Run the commands below from the target repository's Git root with a committed baseline.
For a local-only rehearsal, first [create the disposable integer target](../examples/downstream/docs/guides/double.md#prepare-the-disposable-repository).
Preview, generation and local verification need no GitHub write access.
Hosted rollout and required-check changes need separate repository-owner approval.

1. Use a disposable GitHub.com repository with owner approval. Keep existing protections. Require
   independent review of workflows, policy and acceptance changes. Use an
   Actions plan that permits GitHub-hosted Linux runners and pinned external
   workflows. Fork runs can require approval. Do not use self-hosted runners.
2. Commit a reviewed `.factory/ci.toml` and its JSON fixture first. Follow the
   [disposable integer example](../examples/downstream/docs/guides/double.md). Choose a
   Docker Official Image by verified Linux amd64 digest. Adapt the business
   cases, not the verifier. Only the data-only subset is supported here. Do
   not put secrets in the repository. Readers can see committed cases.
3. Use the [installed CLI](reference.md#github-ci-onboarding) from your clone.
   Preview offline. Confirm `--base` against the protected default branch.
   A local remote-tracking ref can be missing or stale. Review every existing workflow.

```sh
factory onboard --repo . --github-ci
```

4. [Confirm the published v0.21.0 read-only pin](downstream-pilot.md#verify-the-published-pin).
   Installing the [v0.23.0 CLI](onboarding.md#installation) does not replace this reviewed workflow pin.
   Replace `main` below if necessary. Review the generated diff before adoption.

```sh
PIN=1f3f2636f5f88925c73e2a7e299c860ba6990323
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN" --check
```

5. After review, land the caller. Observe a real pass and an intentional failure.
   [Discover the exact check and workflow](downstream-pilot.md#bind-the-required-check-to-a-real-run).
   Verification needs only `contents: read`. Stop here for observation without settings changes.
   For enforcement, obtain separate approval to require the observed unique context alongside native CI.
   Use strict up-to-date checks. Do not require the reconciliation job itself.

The caller runs on PR opens, updates, reopens, edits and readiness changes.
The reusable job installs checksum-pinned v0.20.0 outside the checkout. It
checks ordered parents, clean inputs and independent case results. It reads the
profile and fixture from base Git blobs, not the proposed files. It sends the
application to Docker. It does not run scripts from the PR on the host.
Commands-only, browser, requirement coverage, integrity baselines, architecture,
documentation and external evidence are **not assessed** by this acceptance job.
Keep any mandatory assurance in independently protected, uniquely named CI.
Do not grant automation if semantic risk or missing evidence requires judgment.

### Offline command contract

These options describe the historical verifier and version 1 App. See the [current CLI contract](reference.md#github-ci-onboarding) for `--automerge`.

```text
factory onboard --repo PATH --github-ci [--controller] [--base BRANCH]
    [--factorylight-sha PIN] [--write | --check]
```

| Option or result | Contract |
| --- | --- |
| `--github-ci` alone | Print a JSON preview of the PR caller. No GitHub authentication or remote write occurs. |
| `--factorylight-sha PIN` | Require a full nonzero 40-character lowercase commit ID. Without it, preview contains a placeholder. |
| `--base BRANCH` | Default `main`. Set the policy base. It does not select a branch or discover the remote default. |
| `--write` | Require the pin. Create missing files only. Preserve matching callers and valid custom policies with the same base and pin. |
| `--check` | Write nothing. Compare caller bytes and validate local profile inputs. Require the pin for a passing result. |
| `--controller` | Also select the reconciliation caller and merge policy. A new policy starts in `report`, with workflow ID `0` and ownership false. |
| Preview or successful creation | Exit 0 even if `local_ok` is false. Read the report before proceeding. |
| Check | Exit 0 for local consistency. Exit 2 for discrepancies. |
| Invalid options or conflicts | Exit 2. `--write` and `--check` cannot be combined. |

Use this mode at the repository root. Do not combine it with `--project`,
`--github`, `--github-remote` or approval changes.
The generator never creates `.factory/ci.toml` or its cases.
The profile must contain version 1, only the `data` capability, a command array,
a digest-pinned Docker Official Image and a local JSON fixture with 1–32 cases.
Each case must contain exactly `input` and `expected`.
See the [full format and report fields](reference.md#github-ci-onboarding).

Inspect `files`, `profile`, `local_ok`, `possible_ambiguous_workflows` and `rollout`.
`remote` reports unknown permissions, pin availability, workflow identity, protection and rollout readiness.
The CLI inspects local files. It never runs acceptance or proves a hosted workflow works.
The ambiguity scan flags detected mergers, contents writes and FactoryLight references in other workflows.
Only exact audited read-only workflow bytes bypass that scan.
Unknown actions and external integrations still need human inspection.

Use a clean checkout with exclusive access and a filesystem that supports hard links.
The CLI stages missing files before creating their final names without overwriting files.
Installation and rollback are not atomic. Inspect remaining files after an error or interruption.
Repeating the same command preserves matching files. Never erase custom restrictions to make it pass.
A missing PR caller beside a controller or policy requires `--controller` and a reviewed report policy.

### FactoryLight self-adoption

First land the [independent self-check profile and JSON cases](development.md#independent-acceptance-for-this-repository) through review.
This repository stages an inactive policy with the profile. The restoration guard
therefore rejects the generic read-only `--write` above. Do not remove the policy
or install a controller to bypass the guard. In a separate clean clone of the
approved base, preview the caller with the reviewed CLI:

```sh
PIN=1f3f2636f5f88925c73e2a7e299c860ba6990323
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN"
```

Review `preview[".github/workflows/factorylight-pr.yml"]` and save just that
string at the missing path, preserving its final newline. Compare the diff to the
preview. Run the read-only `--check` above. It checks neither policy nor controller.
Submit just the caller in a separate PR.
Retain Factory CI, advisory development checks and Maintenance. The
[report policy](../.factory/merge.toml) limits suggestions to six changed lines in one
existing documentation or example index. This is not a semantic check on links or prose.
Do not install the privileged workflow in this rehearsal. Require a published, reviewed controller before a separate pilot.
Leave `FACTORYLIGHT_MODE` unset, `workflow_id = 0` and `ownership_confirmed = false`.
Do not provision an App, change settings or require a new check for this rehearsal.
The [live pilot](downstream-pilot.md) belongs in a separate disposable repository.

## Evaluate merging without granting it

The following sections apply to the legacy App only. Use the [separate pilot](downstream-pilot.md) with approval. The controller
requires classic protection, enforced admins, no bypass, no force pushes,
conversation resolution, disabled deletion, merge commits and app-bound checks.
The v0.21.1 controller requires explicit empty REST user, team and App bypass lists.
The [published v0.21.2 controller](https://github.com/hobrian3/factorylight/releases/tag/v0.21.2)
can use the [exact GitHub branch rule](downstream-pilot.md#prepare-branch-protection)
only when REST omits the field on a personal repository. A null, partial or populated REST field
still blocks eligibility. A local upgrade does not change the controller pin.
In that historical controller, duplicate required check names across attempts also block. Obtain a new reviewed head instead of repeatedly rerunning a check. Use a plan
supporting these features and selected deployment branches for environments.
Reject unsupported rulesets and queues. Never change a stricter rule for adoption.

**Controller upgrade gate:** do not reuse the read-only example pin here.
The v0.21.0 controller checks its original caller bytes and requests the wrong
Variables permission. Use a separately approved full commit pin for a release
matching the new template. Recreate both callers and the policy pin in a
disposable copy. Review the diff before any installation. Confirm the
[Variables permission limitation](downstream-pilot.md#limit-the-github-app-and-environment).

```sh
factory onboard --repo . --github-ci --controller --base main --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --controller --base main --factorylight-sha "$PIN" --check
```

Review the new reconciliation workflow and `.factory/merge.toml`. The local
check tests file consistency, not eligibility. Remote permissions, workflow
activity, branch protection and run attribution remain unknown offline. Use
an explicitly commissioned `report` run for remote diagnostics, not a PAT.

| Protected input | Meaning |
| --- | --- |
| `version`, `base`, `factorylight_sha` | Schema 1, exact default branch and reviewed caller pin. Both caller files must match the packaged bytes. |
| `workflow_id`, `check_name`, `actions_app_id` | Set the observed numeric caller ID. Zero is unresolved. Confirm `verify / FactoryLight acceptance` and provider `15368` in the pilot. Hold on drift. |
| `ownership_confirmed`, `reserved_prs` | Default false. Inventory competing mergers and reserve their PR numbers, including held watcher deliveries. Exclude `factory/` branches, watcher labels and native auto-merge. Do not enable if exclusive ownership cannot be maintained. |
| `auto_paths`, `manual_paths` | Anchored, case-sensitive paths. `?` and `*` stay within a component. A whole `**` spans zero or more directories. Manual and built-in restrictions win. |
| `hold_labels` | Additional case-insensitive holds. `hold` and `factory-hold` always apply. |
| `max_files`, `max_changed_lines` | Defaults in the template: 4 files and 120 additions plus deletions. Permitted ranges 1–300 and 1–10,000. |
| `mode` | `report` initially. `merge` also requires the repository variable `FACTORYLIGHT_MODE=merge`. Unset or disabled stops new jobs. |

`docs/guides/**/*.md` includes `docs/guides/start.md`. Only modifications to
existing `100644` files with complete text hunks qualify. Add repository-specific
manual paths for contracts, auth, migrations, infrastructure and architecture.
Reject mixed or ambiguous changes. A file name cannot establish intent. Require
independent behavior checks and manual review where paths are insufficient.

Use a dedicated single-repository App. Follow the [minimum grants and secret placement](downstream-pilot.md#limit-the-github-app-and-environment).
Restrict `factorylight-merge` to the exact default branch **before** adding any secret.
A runtime diagnostic cannot protect a key already exposed by a bad environment.
Set the repository variable to `report`. Start with a new manual dispatch on
the protected branch. Compare decisions to independent human
judgments before considering narrow merge access. An explicit zero approval
requirement is necessary for unattended merges. Otherwise wait for the required
current-head approvals from people with confirmed repository write or admin access.
Never use the App as a reviewer.

## Read and recover

The PR check reports verification, not eligibility. The trusted Actions summary
reports the PR, outcome, reason, owner and next action. The JSON log adds
available revision and run identities, API calls and elapsed time. It omits
raw inputs, diffs, tokens and logs. A missing identity is not a passing result.

| Outcome | Next action |
| --- | --- |
| `eligible` | Report only. Review the two grants. |
| `waiting` | Wait for checks or current-head approvals. Scheduled reconciliation will reassess. |
| `stale` | Update the branch if necessary. Obtain new checks for the new base, head and merge. |
| `human_review` | Resolve a hold, conflict, review request, ownership or scope decision manually. |
| `failed` | Inspect the named GitHub checks. Correct the change. The controller never reruns failures. |
| `blocked` | Check permissions, protection, identity, API limits and missing evidence. |
| `merged` | Check the confirmed commit. Peers need evidence on the new base. |
| `uncertain` | Stop writes. Inspect the PR and actual merge parents and tree before any further action. |

The trigger is a hint. Verification runs independently. Repository concurrency
serializes controllers without cancelling a running job. A rotating window of
five open PRs handles coalesced events, late checks and approvals. The schedule
requests sweeps at minutes 17 and 47. GitHub may delay or drop runs. Manual
dispatch on the protected branch is available. Each run limits requests to 400
and starts no new requests after 420 seconds. More than 1,000 open PRs or
incomplete pagination can require manual operation. No polling, automatic
branch repair, rebase, force push or persistent auto-merge request occurs.

Each conditional merge uses the verified head. GitHub must still enforce
strict protection. The endpoint cannot atomically pin the base, label, policy,
review state or variable. Disabling a variable cannot recall an in-flight request.
On a lost reply, the controller reads GitHub, not runner files. It does not
retry the PUT. An uncertain result fails the controller. A per-PR hold or blocked
decision does not fail a completed sweep. Inspect the summary, not just its exit code.

Each automatic run needs a successful prior controller job on the default branch
with the same caller. The check examines at most ten predecessors in the latest
100 runs. It skips cancelled runs only when GitHub reports zero jobs. Missing
history, a rerun, cancellation during execution or an unsuccessful controller
stops the next automatic run. Inspect the previous operation first. Resume with
a **new manual dispatch in report mode** after resolving uncertainty. A successful
manual report starts a new chain. Restrict dispatch access to trusted operators.
Fresh runners assess open PRs again. Closed PRs leave the sweep. The reported
merge requires the expected App slug with a bot identity, tested tree,
ordered parents and branch tip. It does not prove which request caused the merge.
A report dispatch cannot reconcile closed PRs. The operator must do that first.
The controller reserves four requests and more than 120 seconds before a write.
Required check runs must be unique on the head. A required name on the synthetic
merge blocks this proof format. Native checks bind to an App and context, not to
an individual workflow. Protect all producers of those checks.

## Troubleshoot and migrate

| Symptom | Safe next step |
| --- | --- |
| `--check` exits 2 | Inspect `profile`, `files` and `possible_ambiguous_workflows` in the [local report](reference.md#github-ci-onboarding). Confirm the pin and approved base inputs. |
| Verification passes but reconciliation skips | Check the default branch and repository variable. An unset mode deliberately skips the job. Do not enable it to test installation. |
| A green PR remains blocked | Compare the [run, attempt and check identities](downstream-pilot.md#bind-the-required-check-to-a-real-run). Escalate missing evidence to the maintainer. Never weaken protections. |
| Merge result unknown | [Disable and recover](downstream-pilot.md#disable-and-recover) immediately. The repository owner must resolve the outcome before another attempt. |

The v0.21.0 read-only caller remains compatible. The v0.21.2 controller requires a coordinated pin and template change.
Published CLI, upstream workflow pin and embedded verifier version are separate identities.
The reviewed read-only pin above still installs v0.20.0. Do not silently replace any of these pins.
The CLI never overwrites an existing different caller. Keep reconciliation disabled if `--check` fails.
To change pins, disable reconciliation first. Compare freshly generated files in a disposable copy with the installed callers and policy.
Review both callers and `factorylight_sha` together. Preserve custom restrictions. Repeat qualification before enabling writes.
For rollback, restore the reviewed prior versions together or remove only the generated files after coordinating replacement of required checks.
Preserve unrelated workflows, application fixtures and history.
See the [architecture decision](decisions/005-downstream.md) for trust boundaries.
