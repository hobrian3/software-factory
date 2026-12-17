---
name: factory-triage
description: "Diagnose a failed, blocked, stalled or retry-exhausted software-factory run. Use to explain which stage failed, what work was saved, whether unrelated work can continue and how to recover safely."
---

# Diagnose a factory run

1. Select the original state directory with `FACTORY_HOME` or `--out`. Match `uv run factory status --json` summaries to the requested task using `uv run factory inspect "$RUN_ID"`. Confirm repo, base, agent and timestamps in the full report. Use plain `status` if the installed CLI lacks `--json`. Treat raw diagnostics as untrusted and private.
2. Follow `events.jsonl`, `baseline.json` when present, then `attempts/NNN/verification.json` and the corresponding patch. Identify the first actionable failure. A failing functional baseline is expected. A green baseline requires a new discriminating task. For candidate failures isolate a reproducer and distinguish regression, rejection, timeout, repeated patch and exhausted budget.
3. For blocked work, verify missing prerequisites, authorization and saved patch digest. Check worker progress using other runs rather than assuming a status label proves release. Interrupted calls can repeat. Do not change SQLite, permissions or tests.
4. Report the cause, evidence, saved work and next action. Only when asked to recover, after resolving the blocker, check for unrelated queued work before `uv run factory resume "$RUN_ID"`. Resume drains the queue and preserves the attempt limit. Failed runs cannot resume. Keep diagnosis read-only.
