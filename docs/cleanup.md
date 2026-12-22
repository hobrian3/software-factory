# Prepare an approved local cleanup

Use this local pilot for one approved change at a time. Scans never delete
anything. Only a worker can turn an approved request into a verified local
patch. A person reviews and integrates it separately.

Use retirement only when a requirement was withdrawn or a surviving check
provides equivalent coverage. A flaky, slow or failing test needs investigation.
Retirement cannot rescue a failed delivery or change its recorded verdict.
See [supported edits](#supported-edits) before preparing a plan.

## Find a candidate

Follow the [maintenance setup](maintenance.md#installation-and-opt-in). Set `suggestions = true` next to `version = 1` in the approved
maintenance mapping to surface possible private symbols, duplicate Python tests,
repeated prose, compatibility notes and imports worth investigating. An unused
import is not proof an installed dependency is unused. Package and compatibility
migrations remain unsupported until version obligations and clean installation
can be checked. Renew any pinned policy digest before using a changed mapping.

Use a clean checkout of the integrated branch. Keep state, operator plans,
verification inputs and reviewer fixtures outside all linked checkouts. Use
private directories and mode 600 files. The shell examples use Bash and
`jq` to read JSON. Use a fresh private state home for a disposable pilot and
keep it for every subsequent command. The worker drains other eligible tasks
in that home.

Start with a read-only assessment.

```sh
factory maintenance assess --repo . --revision HEAD --json
factory maintenance cleanup list --repo .
```

The list shows at most 100 observations and 100 proposals. Check the full
[assessment output and limits](maintenance.md#interpret-results) before choosing
an entry. Inspect its path, symbol, evidence and status. Copy the `id` of an
`observed` finding from `observations`. This is different from a proposal ID.

## Prepare the private inputs

For example, to retire two
independent functions in a synthetic application, save this private plan as
`retire.toml`. Replace the decision and branch with independently verified facts.
A citation is an operator attestation. Factory cannot determine support policy.

```toml
branch = "main"
operation = "retire"
path = "test_events.py"
reason = "Approved retirement of private preview and duplicate check"
preserve = "Keep the first valid event for each ID in input order"
risk = "Check that no preview migration or supported caller remains"
[[removals]]
name = "test_duplicate"
reason = "Same ordered inputs, assertions and payloads, no parameters or state"
retained = "test_first"
[[removals]]
name = "test_preview"
reason = "Private preview retired without a migration obligation"
withdrawn = "Approved release decision 7"
```

Use a versioned external data profile with one required
`python -m pytest -p no:cacheprovider -q` command and enforced
[pytest integrity](reference.md#pytest-integrity). Preload both images.
Supply independent golden examples covering the surviving contract.
A normal commands-only development profile cannot authorize retirement.

## Inspect the exact proposal

For this synthetic exercise, set `private` to the absolute directory holding
`retire.toml`, `verification.toml` and the private cases file. Set `fixtures`
to a separate private directory with a scripted review in `1.json`.
Use the [regression fixture](../tests/test_cleanup.py) for the example inputs.
A scripted review demonstrates workflow compatibility only.

```sh
read -r -p "Observed finding ID: " finding
proposal=$(factory maintenance cleanup propose "$finding" --repo . \
  --plan "$private/retire.toml" --verification "$private/verification.toml" \
  --reviewer scripted --fixtures "$fixtures") &&
id=$(jq -er '.id' <<<"$proposal") &&
factory maintenance cleanup inspect "$id" --repo .
```

For a manually identified problem, omit the finding ID after `propose`.
Read the exact patch, original blob, base tree, verification hashes, reviewer
and rationale. Stop on errors or unexpected changes. An authorized live
review requires selecting `codex` or `copilot` without fixtures. Queueing then
permits a billable review call. Keep sensitive details out of descriptions.

## Approve only the reviewed identities

Display the exact identity and content digest for each proposed removal.

```sh
jq -r '.proposal.proof.removed[] | .id + "=" + .sha256' <<<"$proposal"
```

After reviewing the diff and obligations, enter each approved pair separately.
A general approval cannot retire tests. For other operations omit both
`--retire` options.

```sh
read -r -p "Approved duplicate NODEID=SHA256: " duplicate_pair
read -r -p "Approved withdrawn NODEID=SHA256: " withdrawn_pair
factory maintenance cleanup approve "$id" --repo . \
  --retire "$duplicate_pair" --retire "$withdrawn_pair"
```

## Verify and inspect

Queue only after confirming the status is `approved`. Save the returned `run`
field for inspection. If queueing is interrupted, inspect the proposal for
the existing run before trying again.

```sh
queued=$(factory maintenance cleanup queue "$id" --repo .) &&
run_id=$(jq -er '.run' <<<"$queued") &&
factory worker --jobs 2 --per-repo 2
```

```sh
factory inspect "$run_id"
FACTORY_OFFLINE=1 factory replay "$run_id"
```

Expect passing baseline and candidate checks, a passing independent review
and a matching replay. Inspect the saved `change.patch` before applying anything.
There is no coding model or automatic repair. Each changed diff needs a new decision.

## Supported edits

Only standalone, undecorated, synchronous test functions with no
fixtures or parameters in a simple pytest module are eligible. Duplicate bodies
must have identical assertion statements. Verify side effects separately.
Shared or dynamic collection, flaky tests and failing baselines need investigation.
Migrate an incorrect assertion separately and demonstrate regression protection
before retiring its predecessor.

Use separate plans after integrating each preceding change. Keep the same
common fields and omit removals and retirement flags for these operations.

| Operation | Additional plan fields | Scope |
|---|---|---|
| `helper` | `symbol = "_preview"` | Unreferenced private function within a Python file |
| `import` | `symbol = "_math"` | Single private alias of a supported standard library import |
| `consolidate` | `symbol = "_choose"` | Combine adjacent guards with identical returns and a final fallback |
| `simplify` | `symbol = "_choose"` | Flatten one private function with two guarded returns |
| `delete` | `symbol = "_preview"` | Tracked regular private module containing just that helper |
| `guide` | `obsolete = ["Run preview first."]`, `duplicate = ["Keep the first valid event."]` or `links = {"old.md"="new.md"}` | Exact Markdown paragraphs and local references |

Investigate plugin registration, external callers, dynamic use, inbound links,
version support and examples before approval. Fenced or indented examples
need manual editing. Static analysis cannot prove
semantic equivalence. Keep historical decisions and migrations. Never treat
an empty file as deletion. Portable cleanup bundles remain unsupported. Only an [approved link repair](#repair-one-moved-link) can use the separate draft command. Human review and separate integration are mandatory.

## Stop or resolve a request

Dismiss an unchanged finding or proposal with `factory maintenance cleanup dismiss ID`.
Stop pending work with `factory maintenance cleanup revoke ID`. A revoked
approval cannot retract an already inspected copy of the patch. A changed
base, verification input or operation requires a fresh proposal. Inspect a
blocked worker before `factory resume RUN_ID`. Only a pre-verification interruption
can resume. Once verification starts, preserve the original attempt and
investigate the hold. Do not retry a model call blindly.

After human integration,
`factory maintenance cleanup resolve ID` requires the exact reviewed tree on
the approved local branch, structural reassessment and successful offline replay.
A closed PR, passing worker or proposed patch alone never changes the baseline.

## Repair one moved link

Use this opt-in pilot for one broken Markdown link after an exact rename in
the latest single-parent commit. Both targets must be unique regular files
with the same blob. Use a simple relative path below the guide directory.
Anchors, parent traversal, ambiguous copies and edited moves require inspection.
Run an assessment on the integrated branch. Read the DOC_LINK finding ID
and repository identity from status. Create a private mode 600 plan outside
the checkout, using the actual branch and guide.

```toml repair
repository = "replace-with-status-repository"
branch = "main"
operation = "repair_link"
path = "Guide.md"
limit = 1
```

Use the same external verification profile and reviewer fixtures as above.

```sh
proposal=$(factory maintenance cleanup repair-link "$finding" --repo . \
  --plan "$private/move.toml" --verification "$private/verification.toml" \
  --reviewer scripted --fixtures "$fixtures") &&
id=$(jq -er '.id' <<<"$proposal") &&
factory maintenance cleanup inspect "$id" --repo .
```

Inspect the generated diff. Only after authorization run
`factory maintenance cleanup approve "$id"`, then [queue and verify](#verify-and-inspect).
Stop pending work with `factory maintenance cleanup revoke "$id"`.
No worker publishes automatically.

A separate draft pilot requires the [GitHub draft grant](reference.md),
`draft_host`, `draft_target` (lowercase owner/name) and numeric `draft_repository_id` in the move plan **before approval**, and
a live independent reviewer. Select `--reviewer codex` or `--reviewer copilot`
without fixtures when proposing. Only with permission to publish, run
`factory maintenance cleanup draft "$id"`. This sends the changed guide
and a short verification summary. Check the entire file for sensitive content.
Repeat the same command to reconcile a lost PR response under unchanged
authority. If the remote outcome cannot be confirmed, inspect GitHub and
preserve the reservation. Never delete the receipt to force another submission.
No automatic merging or publication of retirement and deletion patches.
