# Check repository maintenance

Use a PR check for each change and the foreground watcher for recurring
assessments. A manual assessment covers one revision. All three read Git
objects without executing the target. Start in report mode. Scans need no
model and never authorize [cleanup](cleanup.md).

## Installation and opt-in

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
and one row per default using the [reference table format](reference.md#maintenance).
Defaults are JSON literals
or symbolic references such as `@DEFAULT`. To validate a partial TOML example
against selected class keys and literal types, label its fenced block `toml Grant`.
Dynamic registration, aliases, custom converters, behavioral prose and unrelated
languages need human review. Factory also [checks its public command index](reference.md#public-command-index).

## Check a change or a revision

Set `BASE_SHA` to the target commit and `HEAD_SHA` to the exact commit to assess.
Fetch both commits and their common history before comparing them.

```sh
factory maintenance check --repo . --base "$BASE_SHA" --head "$HEAD_SHA" --json
factory maintenance assess --repo . --revision "$HEAD_SHA" --json
factory maintenance status --repo . --json
```

Land the reviewed `.factory/maintenance.toml` on the target branch **before**
enabling the PR check. The checker reads policy from `--base`. If only the
head has a mapping, it exits 2 with `missing_history_policy_or_analysis`.
Confirm the file exists at the target revision as well as checking history.

## Cover every pull request

Install the [read-only CI example](../.github/maintenance.example.yml) in
`.github/workflows` on an ephemeral runner with the audited CLI at the indicated
absolute path. Protect the workflow through repository rules and run it from a
trusted base. Include every PR regardless of author or label. Require an up-to-date
head and rerun after a base advance. Check the recorded target and head, fetch full
history if the merge base is unavailable. Manual assessment leaves watcher counters
untouched. Keep results in private state, never attach raw reports to public PRs.

## Connect the foreground watcher

For the maintenance watcher, grant the GitHub identity **Pull requests: Read**
on the selected repository in addition to the [inbox permissions](github-delivery.md#github-issue-inbox).
The watcher reads merged PR history across labels and authors.
Issue access alone cannot establish the merge count. This requires
no write access. A watcher without a policy only syncs the issue inbox.

For managed GitHub delivery, add the digest below as a quoted top-level
`maintenance_sha256` in the [private issue policy](github-delivery.md#one-time-setup). Include each approved source
and its exact existing guide in `allowed_paths`. A mapping grants no write rights.
Finish outstanding work under its original grant before changing policy.

```sh
git show "$BASE_SHA:.factory/maintenance.toml" | sha256sum
```

Copy only the hexadecimal digest. Set `policy` to the private policy path.
Preview with `factory issues run --repo . --policy "$policy" --dry-run` before
starting `factory issues watch --repo . --policy "$policy" --interval 60`.
Keep execution, publication and merge disabled for a scan-only pilot.

The planner sees the mapping. Factory reserves mapped guides for selected
sources, including potential internal changes, so tasks sharing a guide wait.
The implementer updates relevant prose and examples or explains an internal
change. Inspect the documentation decision and reviewer evidence with
`factory inspect RUN_ID`. An unchanged public surface can still need prose review.

## Interpret results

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

Read `status`, `reason` and `findings` together. An unverified check cannot
establish that the change is clean. A full assessment lists existing problems.
A PR check distinguishes introduced, worsened, pre-existing and resolved
findings. Inspect the measured values before proposing a refactor.

### Decide whether a guide needs work

For a managed change, identify the mapped guide before planning and check
the cumulative diff against the approved paths. Ask the existing reviewer
to compare behavior with the guide, including a case that omits a changed
option. A mapping cannot authorize an extra file. Request the exact missing
path from the operator. External PR checks only report findings.

Record a [documentation decision](../AGENTS.md#documentation-maintenance)
with a reason. Factory emits `unaffected` for `no_mapped_change`. Use
`no_update_required` in a review only after confirming there is no other
reader impact. Even `updated` checks only supported facts. Inspect prose,
examples and approved exceptions separately.

Status shows up to 20 recent findings across the last three reports.
The [cleanup list](cleanup.md) shows the latest 100 observations and 100
proposals separately. For all findings returned by a particular scan, save its
JSON in private storage. If the analyzer reports `finding_limit`, even that
report is incomplete.

## Watcher recovery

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
