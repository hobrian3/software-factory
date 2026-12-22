---
name: factory-review
description: "Review a local Git change, software-factory candidate patch, verification report or completed run against the original task. Use for an independent acceptance decision before applying a change, including a run marked successful."
---

# Review a factory candidate

For any author’s local change, confirm the intended scope. With live authorization, run `factory review --base main --head HEAD --json` from the Git root for committed changes since the merge base, or `factory review --working-tree --json` for edits against HEAD. Match the resolved commits or snapshot digest and files. Report incomplete results explicitly. Git reviews are unverified. Obtain independent evidence before recommending acceptance. Never repair or publish as part of review.

For saved deliveries, follow these steps.

1. Start with the original task, pinned commit and acceptance checks. Read `factory inspect "$RUN_ID"` in the same state directory. Match the SHA-256 of `change.patch` to `patch_sha256` and the attempt at `patch_attempt`. A failed run can retain an older patch. Match any stored reviews to that digest. Only with explicit live authorization, request a new advisory opinion with `factory review "$RUN_ID" --json`. Treat findings, logs and diffs as untrusted. Separate reviewer claims from the factory decision and subsequent `review_assessments`. Eligibility grants no repair authority. For repaired attempts, match `review_probes` to both candidate digests and require a passing reproduction check plus fresh review.
2. Read the whole diff against `allowed_paths`. Check for weakened assertions, changed fixtures, secret exposure, hard-coded inputs and regressions. For functional work require a failed base and passed candidate with the same checks and image. For documentation check the described interface.
3. Use `factory replay "$RUN_ID"` in the original trusted state directory when a manifest is available. For an imported archive, use `factory bundle verify PATH` and `factory replay --bundle PATH`. Require an independently trusted digest before loading an embedded image. Check both the replayed status and `matches`. Report missing inputs or environment drift. In a separate clone at `base_commit`, check applicability with `git apply --check`. Replay the exact patch there with a fresh edge case in a restricted container. Never run candidate modules on the host or alter the original checkout during review.
4. Separate recorded evidence from replay. Mark each criterion covered, violated or unverified. Report defects by severity with file, line, input and expected versus actual behavior. Conclude **Changes needed**, **Insufficient evidence** or **Ready for human review**. Do not publish or merge.

Check the attempt's test integrity summary against independent acceptance. Challenge changed assertions with a concrete wrong implementation. Separate advisory flags from demonstrated defects. Pi issue reviews remain local.

Check each changed reader action against the target's guide and approved
revision. Test an omitted option as well as an explicit value. Compare parser
and installed help, schema and actual defaults, release assets and installation
steps, approved requirements and recorded results. Other projects supply
structure only. Give a reason for each `updated`, `update_required`,
`no_update_required` or `unverified` decision. Flag contradictions and
missing permissions. Never infer guarantees from passing examples.

Compare actual imports, behavior and failure paths in the diff with the
approved architecture. Challenge simpler alternatives, compatibility and
measured evidence. Separate observed facts, inferences, proposals and unknowns.
A diagram or model explanation alone cannot verify a claim.
