# Working on Software Factory

Start with [README.md](README.md) and [architecture](docs/architecture.md). Keep the runner synchronous and project logic under `examples/` or in external verification profiles.

- Preserve the target working tree, index and Git metadata. Generate patches in disposable clones.
- Keep agent credentials out of candidate execution. Fail closed if Docker or the selected image is unavailable.
- Treat proposed paths, code and output as untrusted. Never import a target module on the host.
- Keep trusted acceptance checks outside agent control. Never weaken checks to make a proposal pass.
- Keep mock runs offline after bootstrap. Live model calls require explicit operator choice.
- Never push, merge or deploy.

Run `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest`. If Docker is unavailable, run `uv run pytest -m 'not docker'` and report the missing coverage. Add a regression test for each behavior change.
