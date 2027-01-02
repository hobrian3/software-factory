# Qualify downstream verification and merging on GitHub

**Qualification blocked. No live cases or approvals recorded in this plan.**
For ordinary read-only PR CI, use [the downstream guide](downstream.md).
This separate pilot qualifies remote enforcement, controller permissions and recovery.
Publication of v0.21.2 does not establish those results.
A previously recorded lookup for `hobrian3/software-factory-pilot` returned HTTP 404.
That historical response does not distinguish a missing repository from restricted access.
Ask the owner to confirm its identity, access and disposable status. Do not create it or assume permission.
Obtain separate approval before substituting any repository. Do not
use FactoryLight itself, a production repository or a repository with deployments.
Use synthetic changes and no live models. The pilot tests GitHub enforcement,
not just the local decision logic.

## Built-in token pilot

**v0.25.0 is incomplete. NO GO for merging. Keep report mode.** The [first probe](https://github.com/hobrian3/factorylight-pilot-a/actions/runs/53196071083) could not read classic protection.
[Pilot A on protected `main`](https://github.com/hobrian3/factorylight-pilot-a/actions/runs/53262705773) tested isolated controls. REST hid bypass actors. GraphQL returned `totalCount`/`nodeCount` of `0/0` without bypass and `1/1` with bypass. Both had `hasNextPage: false`.
The probe failed because the actor entry did not match the expected shape. These controls do not prove live merging on `main`.

Obtain separate approval for every remote action in a disposable personal GitHub.com repository.
Record the original settings, branches, caller revisions, checks and recovery owner. Begin with [version 3 reports](downstream.md#report-with-the-built-in-token).

### Built-in token compatibility

Use the actual job token. Match the personal repository, exact branch and current tip. Keep all existing protections.

- **Ruleset:** Require one active repository ruleset targeting only the exact base branch. REST active rules must match its detail. Require exactly `deletion`, `non_fast_forward`, `pull_request` with resolved threads and strict `required_status_checks` enforced on creation.
- Match the GraphQL ruleset identity and active enforcement with REST. Never use classic protection to fill gaps. The async design requires `merge_action: direct_merge` and `bypass_rules: false` on the request. It does not require a globally empty ruleset bypass list. Do not grant bypass privileges.
- **Classic protection:** Optional with a qualifying ruleset. For the classic path, read the exact effective rule through GraphQL. Require enforced administrators, strict up-to-date checks, resolved conversations, no force pushes and no deletion. Both bypass lists must be complete and empty.

For either path:
- Require the PR review rule and an explicit count from 0 to 6. Positive counts require stale approval dismissal. Zero excludes required code-owner and last-push approval. Never reduce existing requirements.
- Require unique GitHub Actions-bound contexts, including `verify / FactoryLight acceptance` and at least one reviewed native check. Confirm the actual workflow producing each context.
- Reject unsupported or overlapping rulesets, merge queues, wildcard rules, organizations and missing or contradictory evidence. Keep reports if any requirement fails. Do not substitute another token.

Observe an intentional failure, a pass and a held PR. Test stale heads, changed bases, duplicate checks, pending reviews and unavailable rule evidence.
For duplicate checks, inspect `actions/runs/{id}/jobs?filter=all`. Match each check URL to one job per attempt in the same suite, run and head.
Only completed earlier attempts of the same run can be excluded. Version 3 verifies every separate suite on the same head.
Require the same PR, base, head and reviewed workflow for every current run. Pending runs wait. Contradictions, duplicate jobs or missing proof cannot pass.
The current attempt must still pass the exact workflow, job and verification marker checks. Recheck the run after reading the attempt jobs.

Check that the report job cannot write. Confirm that a token merge will not suppress required follow-up automation.
Use only the [protected policy and repository switch](downstream.md#report-with-the-built-in-token) for an approved merge trial.
For the proposed direct `merge-async` path, verify that GitHub enforces the rules with `bypass_rules: false`. Do not infer enforcement from the payload.
Test [recovery](downstream.md#recover-an-asynchronous-merge) from a pending UUID in the head commit statuses, including after PR closure. Verify the landed head, parents, tree and base branch.
Test lost replies, missing UUIDs and interrupted polling. Require no blind resubmission. Require external attribution without merge credit for submission responses `200` and `409`.
Test a hold before submission separately from a late hold. Neither a late hold nor job cancellation can recall a submitted request.
Return the variable to `report`, cancel runs and inspect GitHub before restoring the protected report policy.
After reconciling interrupted writes, have the personal repository owner dispatch a fresh manual report. Do not rerun the interrupted job.
Retain private evidence for every result. No fixture proves unattended operation.

## Historical verification and version 1 App pilot

The remaining instructions apply to the earlier verifier and legacy App. They do not grant version 3 access.

## Agree on scope and stop conditions

Record the repository ID, owner, protected default branch, starting commit,
operator, independent reviewer, time window and recovery owner in private state.
Save the original workflows, policy, required checks, protections, App grants
and environment settings without secret values. Inventory open PRs and other
mergers, including the [issue watcher](github-delivery.md).

Obtain direct operator approval for each remote change. Confirm the repository,
target and reviewed revision before each push, PR creation or update and merge.
Approve settings, App access, fault tests and rollback separately. For a controller
merge, authorize the exact test PR and current revision before enabling that
opportunity. Isolate it from other eligible PRs. Stop on any change of scope,
revision or authority. Neither a green check nor this plan grants permission.

Stop if evidence is missing, another merger could act, a secret becomes visible,
or GitHub permits a prohibited merge. [Disable the controller](#disable-and-recover)
before investigation. Keep all existing checks and reviews.

## Verify the published pin

1. Confirm the selected `hobrian3/factorylight` tag against its release record and reviewed commit:
   - `v0.21.0`: `1f3f2636f5f88925c73e2a7e299c860ba6990323` (existing read-only example).
   - `v0.21.1`: `265cee690d0b55196b8fbd52437c5941bb513234` (historical published controller).
   - `v0.21.2`: `79b132eadb2edc2fb546e93b0c243078a550422c` (published 2026-12-30, requires separate approval for use).
   Publication is confirmed by the [release record](https://github.com/hobrian3/factorylight/releases/tag/v0.21.2)
   and [tag reference](https://api.github.com/repos/hobrian3/factorylight/git/ref/tags/v0.21.2).
   Preserve installed reviewed pins until a coordinated migration is approved.
2. Read `GET /repos/hobrian3/factorylight/git/ref/tags/TAG`. For each `tag`
   object, read `GET /repos/hobrian3/factorylight/git/tags/OBJECT_SHA` and
   follow its `object`. Require a final `commit` and an exact 40-hex match
   with the approved commit. Do not pin an annotated tag object.
3. Confirm that commit belongs to the upstream protected history and passed
   release checks. Inspect `.github/workflows/verify-downstream.yml`,
   `.github/actions/reconcile/action.yml` and their dependencies at that commit.
   Check the verifier archive digest against the published v0.20.0 checksum.
   Stop on a missing file or mismatch.
4. Replace `SHA` below with that lowercase commit ID. Never substitute a branch, tag, PR head,
   guessed future SHA or the commit of a different verifier release.

## Install verification first

Use a trusted CLI with reviewed caller templates in a clean local copy of the approved base. Confirm
`factory onboard --help` lists the options. Use `--base BRANCH` if the default
branch is not `main`. First establish `.factory/ci.toml` and its approved JSON
data cases on the protected base. Check the image digest and trusted command.
The caller generator does not install this profile. Preview without `--write`. Then
review the local files from this command before any publication:

```sh
factory onboard --github-ci --repo . --factorylight-sha SHA --write
```

Check that **FactoryLight PR** has job `verify` calling
`hobrian3/factorylight/.github/workflows/verify-downstream.yml@SHA`.
Keep PR permissions read-only. Never pass App credentials, inherited secrets
or a write token to verification. Never run PR code on the host. Review the
trusted base checks and confirm an intentional regression fails. Land the
caller through normal review before collecting its identity.

### Bind the required check to a real run

Use an approved same-repository test PR. Read these REST paths under
`/repos/OWNER/REPO/` in the **pilot**, not upstream. Follow pagination.

1. Read `actions/workflows/factorylight-pr.yml` by the protected caller's filename.
   Verify its path, active state, name and exact contents at the base commit.
   Record its numeric `id` as `workflow_id`. Zero is unresolved. Do not use
   the reusable workflow ID, a run ID or a check ID.
2. Read `pulls/N` and the current base ref. Record `BASE` and `HEAD`. Read
   `git/ref/pull/N/merge` and verify `git/commits/MERGE` has those parents
   in that order. `MERGE` is the temporary test commit, not the landed commit.
   Wait for fresh evidence if any ref moves or the test merge is absent.
3. Read `actions/runs/RUN_ID`. Match the repository, `pull_request` event,
   PR, head, path and `workflow_id`. Check `referenced_workflows` for the
   single object with `path` equal to
   `hobrian3/factorylight/.github/workflows/verify-downstream.yml@SHA` and
   `sha` equal to the pin. The only optional field is `ref`, also equal to the pin.
4. Read `actions/runs/RUN_ID/attempts/ATTEMPT/jobs` for the current attempt.
   Require a completed successful run with exactly one successful job. Check
   that the final non-post step is the only marker. Require success and the name
   exactly `FactoryLight verified BASE HEAD MERGE`. Substitute the three full
   40-hex IDs with single ASCII spaces. Do not accept log text or a skipped step.
5. Match the job's `check_run_url` to `check-runs/CHECK_ID` in this repository.
   Confirm the head, suite, success, exact `check_name` of
   `verify / FactoryLight acceptance` and GitHub Actions provider `app.id`
   (`actions_app_id`, expected `15368`). This is **not** the merger App ID.
   Stop on a discrepancy or duplicate identity. Do not trust a display name alone.
6. Record that context and GitHub Actions source for the enforcement step
   below. Do not require the new check before bootstrap changes are complete.
   The verifier uses the approved base inputs. The controller escalates changes
   under `.github` and `.factory`. Review these separately.
   Never bypass existing protections. Stop if no approved maintenance path exists.

### Prepare branch protection

Require PRs and **Require branches to be up to date before merging**. Enforce the
rules for administrators too. Verify no App, user or team can bypass them.
Block force pushes and deletion. Preserve other CI and review requirements.
Do not use a merge queue with the synchronous merge endpoint.

The v0.21.1 controller blocks eligibility if REST omits
`bypass_pull_request_allowances`, even on a personal repository.
The published v0.21.2 controller adds the GraphQL check for that omission.
This release does not qualify the pilot App's actual access.
Never use this check for a null, partial or populated REST field.
In report mode, confirm the dedicated App can read the exact base ref's
`branchProtectionRule`. Compare `branch_rule_id` with the effective rule ID.
Check the repository ID, branch, current base SHA, exact pattern and matching
review settings. Require complete empty `bypassPullRequestAllowances` and
`bypassForcePushAllowances` connections. A wildcard rule, partial response or
permission error blocks this path. A change to the rule ID, validated review
settings or required check bindings stops the final merge check.
The owner's API response cannot substitute for the App's proof. If the App
cannot read the evidence, keep merging disabled. Do not broaden its permissions.

## Add the controller in report mode

Stop before provisioning until the released controller matches the reviewed caller.
The v0.21.0 pin above is for read-only verification. It does not match the
current controller template. The published v0.21.2 pin is available for separate review.
Use an approved matching pin for both callers and policy.
A local CLI upgrade cannot change the running action.
Begin with read-only App grants and report mode only.
Do not enable merge mode as an installation test.

Preview the controller variant in a clean copy. If existing files conflict,
compare the output in a separate disposable copy. Never overwrite local edits.

```sh
factory onboard --github-ci --repo . --controller --base main --factorylight-sha SHA
factory onboard --github-ci --repo . --controller --base main --factorylight-sha SHA --write
factory onboard --github-ci --repo . --controller --base main --factorylight-sha SHA --check
```

Compare `.github/workflows/factorylight-pr.yml` and
`.github/workflows/factorylight-reconcile.yml` byte for byte with the trusted templates. **FactoryLight
reconciliation** must use `hobrian3/factorylight/.github/actions/reconcile@SHA`
and pass the same `pin`. Review `.factory/merge.toml` on the protected base:

- Use `version = 1`, `mode = "report"`, the exact `base`, `factorylight_sha`
  and observed `workflow_id`, `check_name` and `actions_app_id`.
- Restrict `auto_paths` to the synthetic low-risk case. Review `manual_paths`,
  `hold_labels`, `max_files` and `max_changed_lines`. Keep sensitive files
  outside automatic scope. Reserve unrelated and watcher-owned PR numbers
  in `reserved_prs`. Stop competing automation and native auto-merge. Set
  `ownership_confirmed = true` only after the owner verifies exclusive control.

### Limit the GitHub App and environment

With approval, register a dedicated GitHub App. Disable webhooks. Request only the report grants below.
Install it with **Only select repositories** and select only the approved pilot repository.
Restrict installation tokens to that repository. Verify the installation's
actual grants and the issued token scope without printing tokens. Do not use
an owner-wide installation, PAT, personal credentials or bypass privileges.

| Repository permission | Report | Merge | Purpose |
| --- | --- | --- | --- |
| Metadata | Read | Read | Repository identity and reviewer permission |
| Pull requests | Read | Read | PR state and file list |
| Actions | Read | Read | Caller, run, attempt, jobs, environment and deployment branch policy |
| Checks | Read | Read | Check identity and conclusion |
| Commit statuses | Read | Read | Detect required name collisions |
| Administration | Read | Read | Branch protection |
| Variables | Read | Read | Repository mode readback (`actions_variables`) |
| Contents | Read | Read and write | Trusted files, refs and merge request |
| All other permissions | None | None | No workflow, secret or settings writes |

**Unqualified permission:** the [pinned action](https://github.com/actions/create-github-app-token/blob/acaece7d8da19e4b5d04e168913c70a76932682e/lib/get-permissions-from-inputs.js)
parses `permission-actions-variables: read` as `actions_variables: read`.
Its manifest omits that key. The runner can warn. The original `permission-variables`
requested a different key. Stop unless a separately approved read-only trial
confirms the exact token scope and mode readback. Never inherit all grants or skip readback.

Contents write is broader than merge permission. Keep the App read-only until
report results and protections pass. Do not rely on a mode string to contain
a write-capable private key.

Create the `factorylight-merge` environment **before**
adding credentials. Under **Selected branches and tags**, allow only one exact
branch rule for the protected default branch. No tags, wildcards, PR refs or
other branches. Check the environment and its `deployment-branch-policies`
through the API. Restrict who can edit workflows, the environment and its rules.
A branch rule alone does not restrict which workflow can request credentials.
Review every workflow that can run on that ref. Preserve required reviewers
and prevent self-approval and administrator bypass where available.

Generate a private key for the App. Store `FACTORYLIGHT_APP_PRIVATE_KEY` only as an environment secret.
Set the repository variable `FACTORYLIGHT_APP_CLIENT_ID` to the dedicated App's client ID, not its installation ID. Set the
repository variable `FACTORYLIGHT_MODE` to `report`. Do not shadow either
variable at another scope. Never place the key in a variable, repository secret,
artifact or log. Supply the short-lived installation token as `GH_TOKEN` only
to the trusted controller. Do not consume PR code, caches or artifacts there.
Test a disallowed ref without secrets before provisioning the key. Stop if
protection is unavailable or if another workflow could obtain the key.

## Run the trial and measure it

1. Land report mode through review. Inspect any interrupted controller runs.
   Start with an approved new manual dispatch in report mode on the default
   branch. Never rerun an older controller attempt. Confirm
   that the controller did not change any PR or ref. Record protection gaps.
2. With separate approval, disable reconciliation and stage `mode = "merge"`
   in the reviewed policy while the App remains read-only. Keep the repository
   variable at `report`. Complete all bootstrap changes before enforcement.
3. Require the observed check from GitHub Actions with strict protection.
   Confirm that GitHub blocks the failing control. Enable reconciliation in
   report mode only. Compare decisions with independent GitHub evidence.
   If a mode mismatch blocks reporting, stop. Never bypass the check.
4. Only after a successful report trial, isolate the approved test. Obtain
   separate authorization for Contents write and `FACTORYLIGHT_MODE=merge`.
   Recheck current revisions, permissions and protections before each live
   case. Never relax a control to force progress.

| Planned case | Required observation |
| --- | --- |
| Ordinary, small allowed change | Report identifies eligibility without a write. Merge mode lands the approved head once after all checks and reviews pass. Verify the resulting base commit and actor. |
| Failed CI | Break a synthetic requirement. Confirm GitHub blocks the PR and the controller leaves it open. Require fresh success after repair. |
| Sensitive change | Change a manual-only fixture or apply a hold label. Even with green CI, require human review and no controller merge. |
| Stale concurrent work | Verify two PRs on one base. Advance the base with the approved first PR. The second must not land on old evidence. Repeat with a changed head. |
| Later progress | Leave a held PR open. Confirm a later independent approved PR can progress. Refresh the stale PR and require new evidence and approval. |
| Missing authority or evidence | Withhold access or omit the workflow ID in a disposable report test. Require no merge. Never grant bypass to repair it. |
| Lost merge response | Use an isolated fault simulation unless separately authorized and safe. Exercise both accepted and unaccepted requests. Require reconciliation before any retry and no duplicate merge. |

For each case record expected versus actual outcome, PR and run URLs, attempt,
check ID, policy revision, pin, three input SHAs, approvals, actor and resulting
commit. Record UTC times for opening, checks, eligibility, first decision and
merge or hold. Measure time to decision and merge, waiting cycles, retries,
manual interventions, runner minutes and recovery time. Compare these with a
manual baseline on equivalent changes. Count eligible, merged, held, failed,
stale, blocked and uncertain decisions separately from unique PRs. Count missed
holds, unauthorized merges and duplicates. Require zero of each. Record sample
sizes, unresolved cases and reasons. Separate simulated, live and unexecuted
cases. Never claim live qualification from fixtures or a green workflow alone.

## Disable and recover

1. Disable **FactoryLight reconciliation** in Actions. Set the repository
   variable `FACTORYLIGHT_MODE` to `report`. Cancel queued and active
   runs. Suspend the App installation and revoke outstanding access. Rotate
   exposed keys. Keep verification and required checks active. Cancellation
   does not undo an accepted merge.
2. For a lost response, inspect `pulls/N`, `pulls/N/merge`, base history,
   merged commit and actor. Compare the approved head, timestamps and run
   evidence. A timeout is not a rejection. Do not replay the request. If the
   result remains uncertain, keep writes disabled and escalate to the owner.
3. If unmerged, resolve the cause and recheck current refs, CI, policy and
   approval before a fresh decision. The merge API guards the head SHA, not
   the base SHA or target branch. Prevent competing retargets during the trial.
   Never substitute a client check for strict server protection.
4. Restore read-only grants through review. After resolving every uncertain
   operation, resume with an approved **new** manual report dispatch. Automatic
   runs require a successful predecessor. Verify the protected caller, prior
   job and controller summary before considering renewed write authority.
   For full rollback,
   remove controller credentials and installation. Restore the prior policy
   and callers through an approved PR only if the maintenance path permits it.
   Otherwise leave the controller disabled and escalate. Coordinate changes first
   so no required check disappears or loses equivalent protection. Revert an
   unwanted merge through a separate reviewed PR, never a history rewrite.
5. Verify the final base, checks, environment, App access and absence of new
   controller writes against the baseline. Record residual risks. Require new
   approval before reactivation.

## GitHub references

- [Secure use](https://docs.github.com/en/actions/reference/security/secure-use), [Git references](https://docs.github.com/en/rest/git/refs) and [annotated tags](https://docs.github.com/en/rest/git/tags)
- [Workflows](https://docs.github.com/en/rest/actions/workflows), [runs](https://docs.github.com/en/rest/actions/workflow-runs), [jobs](https://docs.github.com/en/rest/actions/workflow-jobs) and [check runs](https://docs.github.com/en/rest/checks/runs)
- [App permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps), [installation token scope](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) and [environment rules](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- [Protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) and [merge API](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request)
