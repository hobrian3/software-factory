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

Factory's [hosted workflow](../.github/workflows/maintenance.yml) uses
`pull_request` with read-only access. It checks out the pinned base for the
checker and policy, then fetches the public PR ref anonymously as Git objects.
It verifies both SHAs without checking out candidate code or using provider
credentials. Review workflow edits separately because the PR can change the
workflow itself. Fork runs may need approval. Resolve merge conflicts before
expecting a run.

For a different repository,
install the [read-only CI example](../.github/maintenance.example.yml) in
`.github/workflows` on an ephemeral runner with the audited CLI at the indicated
absolute path. This separate self-hosted example uses `pull_request_target`
and requires an Actions policy allowing that event. Keep it on a trusted
workflow revision. Protect the workflow through repository rules and run it from a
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
DOC_LINK and DOC_INSTALL. Branch counts, complexity over ten and nesting over four stay advisory.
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

Status shows repository history with lifecycle state, newest observations first.
Read `total` and page through a stationary ledger. Restart at offset zero after
new observations arrive. Historical observations may predate source attribution.

```sh
factory maintenance status --repo . --limit 20 --offset 0 --json
factory maintenance status --repo . --limit 20 --offset 20 --json
```

The default page holds 20 rows. The maximum is 100.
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

## Investigate evidence

With `suggestions = true`, inspect unused fixture arguments, repeated calls,
duplicate helpers and tests that accept any exit 2. Compare the actual rejection
message. An unavailable Docker engine can also reject a request. Confirm fixture
side effects, dynamic references, plugin contracts and differences in retained
assertions manually. These signals never authorize deletion.

The optional [release table](../.factory/maintenance.toml) pins the last
checked version and archive templates from approved release assets. Update it
after comparing the published filenames and checksums. The installation check
compares archive names and explicit version links in one exact Markdown heading
up to the next heading. Keep historical examples in separate sections.
A missing version or archive list in that table is unverified. Without the table
this rule is off. Hardcoded versions in Python assertions need human review.

Deterministic checks use the approved policy. Review suggestions stay advisory.
In managed runs with maintenance and test integrity selected, loss of a passing
identity records a critical runtime observation. Check the run's attempt and
verification record. Only enforced integrity rejects an otherwise passing
candidate. A PR source scan cannot establish which tests ran.

## Prepare a release

Run before tagging any designated milestone. The release workflow also
rechecks stable major tags ending in `.0.0` during preparation. The command
records a private assessment without changing the watcher checkpoint or Git.

```sh
factory maintenance release v0.16.1 --repo . --revision HEAD --json
```

For an optional independent review, put the following in a private mode 600
file outside all checkouts. Substitute the repository value from status and
select only non-sensitive tracked Python or Markdown files. Check the full
contents before sharing them with the provider. Keep acceptance and operator
inputs separate. The limit is ten paths and 48,000 serialized context characters.

```toml review
repository = "replace-with-status-repository"
agent = "codex"
paths = ["docs/architecture.md"]
triggers = ["release"]
budget = 1
timeout = 90
```

Only after authorizing a potentially billable call, run
`factory maintenance release v0.16.1 --revision HEAD --review-policy "$private/review.toml" --json`.
For scheduled review add `scheduled` to the triggers and set the top-level
`maintenance_review` in the private watcher policy to that absolute file path.
Keep both options absent to disable calls. Codex and Copilot use the existing
read-only review contract. One private state home shares the call budget
across triggers for the exact permission file. Editing it creates a new budget.
A repeated request for the same trigger and revision reads saved evidence.
An interrupted request retains its reservation. Inspect provider history
before renewing permission. Check `review_status` for unverified evidence.
A reviewer cannot install rules or change a deterministic verdict.

## Live qualification plan

1. In a separately authorized public sandbox, land the mapping and protected
   workflow first. Open an unlabeled fork PR with a stale default, then correct
   it. Check the recorded base and head and the introduced and resolved counts.
2. Start the foreground watcher with a read-only grant. Check the initial
   checkpoint, 19 and 20 distinct merges and the next eligible time in status.
   Stop with Ctrl+C. Restart with the same state and verify no second scan.
3. In a separate approved pilot, follow the [rename procedure](cleanup.md#repair-one-moved-link).
   Verify one draft, revoke permission, confirm no further writes and leave
   integration to a person. Stop the watcher and retain private evidence.

## Architecture conformance

Follow [the decision template](architecture.md#architecture-decisions).
The [Factory mapping](../.factory/maintenance.toml) pins the Markdown bytes
and forbids named Python imports in a specific source file. Set the digest
using `sha256sum` after design approval. The example is a proposed policy.
An edited decision cannot grant itself approval on a PR. A full assessment
trusts the selected revision's reviewed policy. Keep mapping edits protected.

By default the rules report drift. To require the static checks, set
`enforce = ["ARCH_DESIGN", "ARCH_IMPORT"]` above all tables in the approved
mapping. The first checks the record digest and section structure. The second
matches exact module names and descendants, using literal relative or
absolute spelling. List both forms. Dynamic loading, transitive dependencies,
semantic contradictions and benchmark quality need independent review.

For a mapped source, include its decision in the task's read-only `context`.
For managed issues, authorize the path in the private allowed list and
exclude it from proposed writes. Pin the policy and use enforced review.
With approved provider access, a local task can use this route:

```sh
digest=$(git show HEAD:.factory/maintenance.toml | sha256sum | cut -d' ' -f1)
factory run --repo . --task "$task" --verification "$profile" --agent codex --review enforced --maintenance-sha256 "$digest" --no-draft-pr
```

The existing reviewer sees the approved record, actual diff, static findings and up to 3,000 characters of the untrusted design summary. Inspect each attempt's maintenance evidence. A static pass covers only
configured boundaries. Verification and the independent reviewer must
still check behavior. Without a pinned policy, no conformance is certified.

### Inspect a particular assessment

Use `factory maintenance status --repo . --json` to compare the checkout policy
digest with the last observed watcher policy and complete history poll (Unix
seconds). A configured file alone tells you nothing about watcher liveness.
Copy a `recent_scans` ID into `scan`. Read each page with
`factory maintenance status --repo . --scan "$scan" --offset 0 --limit 100 --json`.
Increase the offset by 100 until you reach `total`. Use the same ID throughout.
Analysis gaps such as `finding_limit` (2,000 findings per snapshot) mean
unverified even when all stored pages have been read.

With suggestions enabled, `TEST_COPY_CROSS` compares up to 10,000 distinct
bodies of simple, undecorated, parameterless Python tests. Check both locations.
Different imports, automatic fixtures and module state can give identical syntax
different meaning. Keep both until equivalence is established. Static
recommendations identify work to investigate. A null requirement means unmapped.
Only consider replacement after a measured comparison with a viable refactor.

## Compare a pure Python component locally

Use this optional experiment when a measurable bottleneck might justify
replacement. Start with a trusted checkout and characterize its supported
behavior independently. Correct known defects separately. The operator must
confirm that the module is stateless, that both patches preserve its contract
and that the first is a viable smaller refactor. Factory cannot infer those
facts or the completeness of your examples.

Outside any checkout, prepare a private directory (0700, files 0600).
Supply `refactor.patch` and `replacement.patch` as separate Git diffs from
the same committed HEAD. Each may edit only the same tracked, non-executable
Python application module. Include `decision.md` using the headings in
[the decision example](decisions/001-image-resolution.md). Compare both
alternatives, obligations, evidence, guide impact and recovery. Use a
`verification.toml` with locally available images, for example

```toml
version = 1
[harness]
capabilities = ["commands", "data"]
[[harness.commands]]
name = "unit"
image = "software-factory-python:local"
command = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
[harness.test_integrity]
mode = "enforce"
check = "unit"
[harness.data]
image = "python:3.12-slim"
command = ["python", "-B", "processor.py"]
cases = "cases.json"
```

Use distinct JSON inputs with independent expected outputs in
`cases.json`, one object per row in a single array. For the first-event
example, the interleaved row is
`{"input":[[1,"A"],[2,"B"],[1,"C"]],"expected":[[1,"A"],[2,"B"]]}`.
Name each row in order in `plan.toml`.

```toml
path = "processor.py"
component = "pure-stateless"
requirement = "EVENT-1"
cases = ["empty", "duplicate", "interleaved"]
samples = 3
minimum_percent = 15
objective = "verification_seconds"
review = "independent"
```

Run from the application root. Set `plan` to the private plan path.
Preview resolves local Docker images and applies patches to temporary copies
without executing the component. Inspect the frozen scope and copy the
`approval` digest into `id` only after approval.

```sh
factory maintenance compare preview --plan "$plan"
factory maintenance compare run --plan "$plan" --id "$id" --approve "$id"
factory maintenance compare inspect --id "$id"
factory maintenance compare replay --id "$id"
```

The experiment takes the local worker lock. Run it between deliveries.
Each revision must pass full pytest identity comparison and every data row
before ranking. The private JSON links requirement, named case and pytest
identity to each tree and outcome. Expected values live in the saved cases.
Missing checks provide no evidence. The only objective measures verification
wall time including Docker startup. After qualification, 3–10 samples per
alternative rotate order. Spread over 25% of median is inconclusive.
The slowest replacement must beat the fastest run of **both** alternatives
by the requested percentage. Otherwise prefer a qualifying refactor or keep
the base. Confirmation reverses the patch, checks the restored tree and
repeats verification. Replay reruns correctness offline with the retained
commit and images. Timings are historical.

Have a fresh reviewer inspect the actual diff, decision, measurements and
rollback. Supply a private JSON object with the exact `evidence` digest,
`reviewer`, `verdict` (passed, changes_requested or unverified),
`diff_and_design` and `limitations`. The operator attests to independence.
Factory does not authenticate the author. Set `receipt` to that file.

```sh
factory maintenance compare review --id "$id" --approve "$id" --plan "$plan" --review "$receipt"
```

A successful replay and passing review with unchanged inputs are required.
A mismatch or interrupted replay holds the experiment, even after review.
Integration is manual. Nothing enters the cleanup queue or GitHub.
Stop by withholding approval. Inspect interrupted or unverified experiments
(exit 2), preserve the directory and investigate before preparing a new
plan. Identical IDs never overwrite a prior attempt. A changed policy,
base, patch, decision or profile requires new approval.
