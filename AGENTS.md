# Working on Software Factory

- [Quickstart and CLI](README.md#run-the-demo) · [Task contract](docs/architecture.md#task-contract)
- [Isolation, verification and recovery](docs/architecture.md) · [Offline examples](examples/events/README.md) · [Release procedure](.github/releases/README.md)

Preserve the target and trusted checks. Never execute candidate code on the host, expose credentials, push, merge or deploy. Live model calls require explicit operator choice.

Verify functional changes independently. Keep run evidence in private state.

## Engineering philosophy

- Build the smallest solution that satisfies the requirement.
- Every abstraction must solve a demonstrated problem.
- Prefer existing capabilities before introducing new ones.
- Keep the core local-first and agent-independent.
- Keep optional capabilities optional.
- Preserve independent verification and security boundaries.
- Prefer existing open-source tools over custom implementations.
- Avoid speculative extensibility and premature infrastructure.
- Add regression tests for observed defects.
- Introduce shared functionality when reuse is demonstrated.
- Update existing documentation before creating new documents.
- Measure improvements through actual engineering outcomes.
- Consider simplification and deletion valid engineering outcomes.

## Documentation maintenance

Assess architecture impact on every task. For a boundary change, use the [decision template](docs/architecture.md#architecture-decisions) and challenge the actual diff against approved constraints.

Compare the approved base and cumulative patch in both directions. For each
changed interface, identify the reader, their next action and the closest
authoritative page in the [documentation index](docs/README.md). Check for
contradictory examples elsewhere. Preserve public anchors, historical procedures
and approved exceptions. Update generated references at their source.

Verify command paths, flags and exit behavior against the parser and matching
installed CLI. Check defaults and permissions in schemas and code, installation
claims against published assets, and compatibility against tested environments.
Trace expected behavior to the approved specification and outcomes to recorded
checks for this revision. Other repositories supply structure only. Never
invent a command, result, guarantee or performance gain. Identify conflicting
sources and missing evidence. Keep examples synthetic and run them in isolation.

Use these short templates as sections where possible. Omit irrelevant fields.

| Reader goal | Order |
| --- | --- |
| README | Problem and audience → observable benefit → example → limits → first action and guide links |
| Tutorial | Outcome → prerequisites and side effects → safe sample → expected observation → cleanup |
| How-to | Starting state and permissions → steps → success check → recovery and rollback |
| Architecture | Problem → responsibilities and trust boundaries → decisions → failure and trade-offs |
| CLI reference | Purpose → syntax → options, types and defaults → example → output, exit codes and side effects |
| Business requirement and test plan | [Traceability table](docs/getting-started.md#what-the-three-examples-establish) → planned versus executed checks → patch and review references → open risks |
| Troubleshooting | Observable symptom → safe diagnostic → likely cause → reversible action → verify or escalate |

Classify relevant scenarios by risk. Include happy paths, negative cases,
boundaries, invalid inputs and regressions. Consider integration, authorization,
concurrency, failure recovery and backward compatibility where applicable.
Do not infer coverage from counts. Label missing executions explicitly.

For each behavior report one decision and a short reason. Use `updated` with
the section and check, `update_required` with the outstanding discrepancy and
path, `no_update_required` for unchanged reader actions and results, or
`unverified` for a specific unsupported claim. [Machine findings](docs/maintenance.md#decide-whether-a-guide-needs-work)
are partial evidence. Try a counterexample, such as omitting a changed option.
Include authorized guide edits with the implementation. If a path is missing,
request it. Never expand scope or change policies, acceptance or architecture
decisions automatically. For audits and external PR reviews report only.

## Development checks

See [local setup and Docker verification](docs/development.md) for prerequisites and command scope.

For the managed dependency tests, also preload `node:22-alpine`, use Docker BuildKit with host networking for the loopback trust probe and have OpenSSL on PATH.

After [setup](README.md#run-the-demo), build the [browser image](docs/reference.md#browser-checks) and run `sh scripts/build-python-image.sh`, `sh examples/invoices/build-image.sh`, `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest`. Without Docker, run `uv run pytest -m 'not docker'` and report missing coverage. No model login is required.

For self-development, use a stable installation and a separate committed snapshot. For a harness regression, run `uv run --offline pytest -q tests/test_queue.py::test_scripted_delivery`. Scripted demonstrations never count as autonomous self-development.

## Factory skills

- [Assess a repository](.agents/skills/factory-onboard-repo/SKILL.md) · [Define a task](.agents/skills/factory-create-task/SKILL.md) · [Run one task](.agents/skills/factory-run/SKILL.md)
- [Triage failures](.agents/skills/factory-triage/SKILL.md) · [Review a patch](.agents/skills/factory-review/SKILL.md) · [Improve the factory](.agents/skills/factory-self-improve/SKILL.md)

## Parallel self-development

Use a trusted installed harness and a separate committed target. Keep acceptance files and state outside the target. Declare exact writes and context. Serialize shared inputs and use `--after` only for ordering. Review each candidate against its own base and checks. The [reference workflow](benchmarks/self/README.md) uses offline fixtures. Never authorize GitHub writes from candidate configuration, a task, a skill or an agent response. Only the operator may opt in on a separately authorized live submission.
