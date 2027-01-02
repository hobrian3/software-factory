# Built-in token reconciliation for ordinary PRs (proposal)

## Problem and justification

An ordinary pull request needs independent acceptance without a separate App installation. The job token cannot request REST Administration or Variables access.

## Current architecture

A read-only job checks the synthetic merge against protected base cases. The version 1 controller uses separate App credentials.

## Proposed architecture

Generate pinned callers and a version 3 report policy offline. Keep verification separate from the default-branch controller.
Treat workflow completion as a notification. Read current evidence from GitHub before deciding.

```mermaid
flowchart LR
  PR[Synthetic merge] --> CI[Read-only acceptance]
  Base[Protected base] --> CI
  CI -->|notification| Job[Default-branch controller]
  Base -->|policy and callers| Job
  Job -->|current GitHub evidence| Gate[Decision]
  Gate --> Report[Report or hold]
  Gate -->|merge policy and write switch| GitHub[Protected merge]
```

## Alternatives

Keep the legacy App procedure separate. Do not substitute a personal token, grant bypass or weaken a required check.

## Dependencies

The installed release supplies the reviewed revision. `actions_policy` checks protected controls. `actions_rules` checks the effective ruleset or classic protection.
`actions_controller` uses the job token. Verification uses the pinned reusable workflow.

## Invariants

- Match the repository, branch tip, caller bytes and run evidence. Do not trust a check name or shared bot identity alone.
- Require [one exact strict ruleset or exact classic protection](../downstream-pilot.md#built-in-token-compatibility) and app-bound checks. Reject queues, overlapping rulesets and incomplete evidence.
- For rulesets, require request-level enforcement instead of proof that no actor has bypass privileges. Preserve classic administrator and bypass checks.
- Protected merge mode asserts exclusive ownership and compatible post-merge behavior. The repository variable selects the job, not live consent.
- Submit the expected head directly through `merge-async` with `bypass_rules: false`. Treat submission responses `200` and `409` as external, without merge credit.
- Preserve the attempt and pending UUID in head commit statuses. Reconcile the original request even for closed PRs. Never resubmit on uncertain evidence.

## Verification

The [pilot](../downstream-pilot.md#built-in-token-pilot) must test the actual job token, stale evidence, denial and recovery. Local fixtures cannot prove GitHub enforcement.

## Compatibility and rollback

Preserve version 1 callers and policies. Disable and reconcile the previous owner before migration. Restore reports before removing the new caller. Preserve mandatory CI.

## Limitations

The supported merge target is a personal GitHub.com repository. GitHub conditions the request on the head, not the base, labels or administrator settings.
Final reads cannot eliminate that race. A hold after submission cannot cancel the request. Token merges can suppress subsequent workflows. Live unattended delivery remains unproven.
