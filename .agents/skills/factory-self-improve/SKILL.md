---
name: factory-self-improve
description: "Analyze repeated software-factory failures or a reproducible harness defect and design one regression-backed improvement. Use to improve the harness itself, not to repair a single target application's patch."
---

# Improve the harness from evidence

1. Reproduce one limitation in the trusted checkout. Use reports to separate harness issues from target bugs, environment failures and missing requirements. Count each run once. Choose the smallest measurable change with a passing control.
2. Record HEAD, index and local changes. For a dirty target copy the reviewed current files into a private directory outside the checkout, including relevant untracked files and honoring deletions. Exclude Git metadata, credentials, environments and execution state. Initialize and commit only that disposable copy. Confirm its tree before submission. Never stash, reset or commit the user's work.
3. Use [task creation](../factory-create-task/SKILL.md) and [execution](../factory-run/SKILL.md) from a stable checkout. Keep checks and state outside the snapshot. The live agent receives selected source and diagnostics. Never change the running worker or weaken checks during repair.
4. [Diagnose](../factory-triage/SKILL.md) failures and [review](../factory-review/SKILL.md) the exact patch. Report baseline and final evidence, attempts, time, available usage, intervention and target preservation. Separate supervisor changes from generated work. Keep the patch available for review.
