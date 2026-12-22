---
name: factory-create-task
description: "Turn an engineering request into one software-factory task file with independently checkable acceptance criteria. Use to draft or validate a task.toml, including a self-development task, before execution."
---

# Create one verifiable task

1. Inspect the target revision and the current behavior. Pick one outcome, one failing case, a passing control and an edge case. Use synthetic inputs. Map each requirement to an independent assertion.
2. Write a new TOML file with non-empty `id`, `title`, `description`, `allowed_paths` (exact relative UTF-8 files), and `acceptance_criteria` (strings). Optional `context` lists extra read-only files. Functional checks must fail on the committed base and pass on the candidate. Reserve `kind = "documentation"` for documentation-only edits.
3. Choose an external version 1 browser or data profile for isolated acceptance (see examples/annotations/verification.toml and examples/events/data.toml). Keep approved baselines, scenarios and expected data outside the target. For legacy acceptance, write a trusted verification TOML with `image` (cached Docker image), `command` (argument array), `tests` (pytest file relative to profile) and optional `timeout_seconds`. Each host assertion must use the `execute` fixture to send JSON to the container and check its JSON response. Never import target code on the host. Add optional [[checks]] tables with a unique name, command array and timeout_seconds for native project tests in the same image. These supplement independent acceptance.
4. Review the profile and tests separately. Check TOML syntax with Python 3.12+ and tomllib. Report syntax and schema checks separately. Never queue a run for validation.

Return paths, coverage and unresolved assumptions.

For public changes, name the affected reader, action and authoritative guide.
Follow the target's approved templates. Plan the smallest tutorial, procedure,
reference or explanation update in the same proposal. Map each risk to a
scenario, expected result and planned check. Distinguish plans from executions.
If the guide is outside scope, report its path and request authorization.

State architecture impact. For a meaningful change identify the pinned decision,
read-only context, alternatives, invariants, verification and rollback. Escalate
missing authority. A trivial change needs only a reason.
