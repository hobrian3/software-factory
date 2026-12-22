# Deliver GitHub issues

Start with the read-only inbox. To delegate work, [configure the runner](#one-time-setup)
and [preview the next cycle](#daily-operation). Execution, publication and
[protected merging](#protected-merging) are off by default. For a blocked
delivery, see [pause and recovery](#pause-and-recovery).

## GitHub issue inbox

The issue inbox uses the selected Git remote and existing GitHub CLI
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

For a scoped preview before delivery setup, set `policy` to the absolute path
of a separate preview file. Keep the mode-0600 policy and verification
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

This preview policy cannot authorize delivery. Use the [full policy](#one-time-setup) for a watcher that dispatches work. The preview includes untrusted issue text for local inspection and hashes of
the verification inputs. An issue edit invalidates the approval on the next
successful sync.

## GitHub issue delivery

Use one dedicated runner, one private Factory state home and one writer per
target. Coordination uses local SQLite and file locks. Independent runners or
state homes cannot coordinate issue ownership. Keep the same state home for
recovery. Start from a trusted checkout with Git, Docker, a preloaded verification
image, the selected provider CLIs and authenticated GitHub CLI. GitHub discovery uses the configured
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

## One-time setup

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

## Issue agents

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
A null model requests the default. The served model can differ from the request. Older runs may have no planner evidence.

For optional [local Pi review](reference.md#local-issue-review-with-pi), keep publication and merging disabled.

Planning, implementation and independent review use separate sessions.
Repairs retain the implementer. There is no automatic fallback. Inspect
ambiguous calls before explicitly retrying a pre-execution hold. Editing
even one override changes the whole grant and can suspend other deliveries.
To roll back, stop polling, reconcile outstanding work under its original
policy, then restore the previous settings for new work. Keep all receipts.

## Daily operation

```sh
factory issues run --repo . --policy "$policy" --dry-run
factory issues list --repo .
```

The dry run refreshes the cache and previews work. Set `execute = true` to
authorize dispatch. Add `publish = true` to open ready linked PRs for human
review. Set `merge = true` only for approved automatic integration. Review the dry run again after changing the policy.
Choose one command for the approved policy.

- One cycle — `factory issues run --repo . --policy "$policy"`
- Foreground watcher — `factory issues watch --repo . --policy "$policy" --interval 60`

Merge queues, unsupported rules, missing approval,
sensitive changes and changed bases require human handling. Inspect the
recorded reason and original run. Changes to policy or acceptance evidence
invalidate the earlier grant. A stale PR needs fresh verification and review.

## Protected merging

Keep `merge = false` for human integration. Approval to publish a draft or
linked PR grants no merge rights. Before opting in, enable merge
commits and require a PR. Require branches to be up to date,
pin each required check to its GitHub App, enforce protection for administrators
and require conversation resolution. Match `checks` to the exact job names.
Use classic protection without additional active rulesets or a merge queue.
Factory requires complete rule evidence, successful checks and a clean merge state.
Factory submits the verified head with the merge-commit method. It never
approves its own work or uses an administrator override.

With a PR review policy and no GitHub review decision, Factory requires an
explicit zero approval count and both code-owner and last-push approval
requirements disabled. A positive requirement needs an approved decision.
A pending check waits. Failed checks, a return to draft or a required human
decision leave the PR open. Inspect the hold before taking further action.

## Pause and recovery

Use Ctrl+C to stop polling. Set `paused = true` in the policy to suspend the
next authorized action, or remove the policy to revoke it. To start a paused
process set `FACTORY_ISSUES_PAUSED=1`. Use `hold` or `factory-hold` on a
request or PR. An in-flight provider call can finish. Inspect local status
and evidence before retrying.

```sh
factory issues list --repo .
factory inspect "$run_id"
FACTORY_OFFLINE=1 factory replay "$run_id"
```

Choose the recovery action for the recorded state.

- For uncertain publication, use `factory issues reconcile 42 --repo . --policy "$policy"` to check matching PR identities.
- Only for an inspected pre-execution hold, use `factory issues retry 42 --repo . --policy "$policy"` to release the reservation.

Resume the [authorized cycle](#daily-operation) only after reconciling the evidence. A fresh cycle checks prior branch and PR receipts
and can recover a confirmed remote success. Investigate ambiguous writes,
interrupted provider dispatch and failed deliveries manually. Never repeat an
uncertain write. Use a new approved request for a new attempt after terminal
failure. Retain the private state and Git mirror for replay.

## One issue-to-PR pilot

In one v0.12 qualification run, a watcher delivered a small Python event-counting
command on GitHub. The operator supplied the scope and independent checks and
approved the issue revision. GitHub recorded PR creation **102 seconds** after
issue creation. Codex ran once each for planning, implementation and independent
review. The nine checks failed on the base and passed on the first candidate.
The run needed no repair or manual code correction.

The published tree matched the reconstructed candidate. Offline replay matched,
and polling again after restart produced no duplicate delivery. Merging was
disabled. This single run established compatibility for that setup. It cannot
predict turnaround, review accuracy or savings on other tasks.
