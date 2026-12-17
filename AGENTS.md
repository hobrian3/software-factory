# Working on Software Factory

- [Quickstart and CLI](README.md#quickstart) · [Task contract](docs/architecture.md#task-contract)
- [Isolation, verification and recovery](docs/architecture.md) · [Offline examples](examples/events/README.md) · [Release procedure](.github/releases/README.md)

Preserve the target and trusted checks. Never execute candidate code on the host, expose credentials, push, merge or deploy. Live model calls require explicit operator choice.

Verify functional changes independently. Add a regression check for recurring mistakes. Update the closest existing guide for changes to contracts, constraints or procedures. Keep run evidence in private state.

## Development checks

After [setup](README.md#quickstart), run `sh examples/python/build-image.sh`, `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest`. Without Docker, run `uv run pytest -m 'not docker'` and report missing coverage. No model login is required.

For self-development, use a stable installation and a separate committed snapshot. For a harness regression, run `uv run --offline pytest -q tests/test_queue.py::test_scripted_delivery`. Scripted demonstrations never count as autonomous self-development.

## Factory skills

- [Assess a repository](.agents/skills/factory-onboard-repo/SKILL.md) · [Define a task](.agents/skills/factory-create-task/SKILL.md) · [Run one task](.agents/skills/factory-run/SKILL.md)
- [Triage failures](.agents/skills/factory-triage/SKILL.md) · [Review a patch](.agents/skills/factory-review/SKILL.md) · [Improve the factory](.agents/skills/factory-self-improve/SKILL.md)
