# Develop locally and verify in Docker

Use these commands at the root of a **trusted Software Factory development
checkout**. A project you check with Factory has its own dependencies and
verification profile. Keep unreviewed changes inside isolated verification.

| Goal | Command or guide | Docker |
|---|---|---|
| Check Factory source you trust | Ruff and host tests below | No |
| Inspect project metadata | `factory onboard --repo .` | No |
| Assess a committed revision with reviewed policy | [Maintenance](maintenance.md#check-a-change-or-a-revision) | No |
| Verify a proposed change | `factory verify --repo . --json` | Yes |
| Exercise containers, integration tests and execution replay | [Offline verification](reference.md#offline-verification) | Yes |

## Set up a laptop

Use Git, uv and Python 3.12 on a POSIX machine. On a managed laptop follow
your organization's package, proxy and certificate policies. Run the first
sync beside `pyproject.toml` and `uv.lock` with approved package access or
a populated cache. uv manages the local `.venv` without activation.

```sh
git --version
uv --version
uv sync --locked --python 3.12
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
uv run --locked --offline pytest -m 'not docker'
```

For faster documentation feedback use
`uv run --locked --offline pytest -q tests/test_documentation.py`.
If a wheel is missing, complete the initial sync from the approved source.
Preserve the lockfile. No model login is required. These commands execute
code on the laptop. The uv offline flag limits package fetching. The pytest
marker selects tests and does not provide isolation.

## Set up verification

Follow [workstation checks](reference.md#workstation-checks) and the
[shipping tutorial](getting-started.md) for a first disposable project.
Factory needs the Docker CLI and a compatible local Linux daemon. Check
mounts, engine selection and resource limits before using a desktop VM.

For Factory itself, prepare the matching image from trusted source with
`sh scripts/build-self-image.sh`. Use a separately installed trusted CLI
in the target checkout. Run `factory doctor --repo .` and check
`verification_ready` before `factory verify --repo . --json`. The
repository profile runs the non-Docker subset **inside** the container.
It does not replace the [full contributor checks](../AGENTS.md#development-checks).
For other projects, follow their own setup and [managed dependencies](managed-dependencies.md).
A host virtual environment does not populate the container.

Docker unavailability blocks configured verification. There is no native
fallback. Repeated image references share one successful lookup within a
single resolution. Each job still checks its pinned identity and later
resolutions consult the engine again. Local feedback alone cannot approve
a repair, delivery or merge.
