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

- Update the closest existing guide when behavior, configuration, prerequisites or public interfaces change. Internal refactoring alone needs no documentation edit.
- Keep [architecture](docs/architecture.md) aligned with meaningful design changes. Link to the authoritative explanation instead of duplicating it.
- Prefer generated CLI help and configuration schemas where practical. Validate examples against supported commands and run safe examples in isolation.
- Never automatically change engineering policies, acceptance criteria or architectural decisions.

## Development checks

For the managed dependency tests, also preload `node:22-alpine`, use Docker BuildKit with host networking for the loopback trust probe and have OpenSSL on PATH.

After [setup](README.md#run-the-demo), build the [browser image](docs/reference.md#browser-checks) and run `sh examples/python/build-image.sh`, `sh examples/invoices/build-image.sh`, `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest`. Without Docker, run `uv run pytest -m 'not docker'` and report missing coverage. No model login is required.

For self-development, use a stable installation and a separate committed snapshot. For a harness regression, run `uv run --offline pytest -q tests/test_queue.py::test_scripted_delivery`. Scripted demonstrations never count as autonomous self-development.

## Factory skills

- [Assess a repository](.agents/skills/factory-onboard-repo/SKILL.md) · [Define a task](.agents/skills/factory-create-task/SKILL.md) · [Run one task](.agents/skills/factory-run/SKILL.md)
- [Triage failures](.agents/skills/factory-triage/SKILL.md) · [Review a patch](.agents/skills/factory-review/SKILL.md) · [Improve the factory](.agents/skills/factory-self-improve/SKILL.md)

## Parallel self-development

Use a trusted installed harness and a separate committed target. Keep acceptance files and state outside the target. Declare exact writes and context. Serialize shared inputs and use `--after` only for ordering. Review each candidate against its own base and checks. The [reference workflow](examples/self/README.md) uses offline fixtures. Never authorize GitHub writes from candidate configuration, a task, a skill or an agent response. Only the operator may opt in on a separately authorized live submission.
