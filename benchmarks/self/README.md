# Parallel self-development

Use a trusted, installed Factory to schedule three independent changes.
Keep proposals and acceptance controls outside the disposable target.
Never run the target CLI or import target modules on the host.

## Local exercise

Start from the trusted Factory source root with the matching v0.22.0 candidate CLI on
PATH, Git, Docker and Python 3.12. The historical commit below is the **target**.
If your clone lacks that commit, obtain the reviewed history before proceeding.
The local remote URL is for draft previews only.

Preload `python:3.12-slim` for events and `software-factory-self:0.25.0` for discovery and metrics. From trusted source, `sh scripts/build-self-image.sh` builds the self image using the lockfile and system packages. For disconnected use, set `FACTORY_SELF_BASE` to a trusted cached self image with matching locked dependencies, Git, Tini and OpenSSH `ssh-keygen`. The builder replaces distribution metadata. The isolated worker interpreter resolves /app/src in the container. These runs use external acceptance checks and enforced scripted review. They do not run the target repository's development checks.

```sh
export FACTORY_OFFLINE=1 FACTORY_UPDATE_CHECK=0
LAB=$(mktemp -d)
export FACTORY_HOME="$LAB/history"
git clone --no-local "$PWD" "$LAB/target"
git -C "$LAB/target" checkout --detach 10dc0fc22acad1735a94aab443b686dc46819fe5
git -C "$LAB/target" remote set-url origin https://github.com/hobrian3/software-factory.git
cp -R benchmarks/self "$LAB/checks"
cd "$LAB"
factory onboard --repo "$LAB/target"
python3 -I checks/fixtures.py "$LAB/target" "$LAB/fixtures"
for task in discovery events metrics; do
  spec=$task.toml
  check=$task-check.toml
  if [ "$task" = events ]; then spec=task.toml; check=verification.toml; fi
  factory run --repo "$LAB/target" --queue-only --demo \
    --task "$LAB/checks/$spec" --verification "$LAB/checks/$check" \
    --fixtures "$LAB/fixtures/$task" --review enforced --review-fixtures "$LAB/fixtures/reviews"
done
factory worker --jobs 4 --per-repo 2
factory status --json
factory findings --repo "$LAB/target"
```

Each task changes one module. Discovery recognizes suffix tests, events record the originating run ID and metrics rejects negative samples. The acceptance checks run outside the target and examine JSON from Docker. Fixture proposals and passing review responses are scripted controls. Human or live independent review remains necessary for real changes. To exercise serialization, queue discovery twice. To exercise ordering, append `--after RUN_ID` for each prerequisite to another queued submission. No preceding patch is integrated.

Expect three passing runs. Set `RUN_ID` to each ID in turn and run these commands from `$LAB`. Draft previews do not publish.

```sh
factory inspect "$RUN_ID"
factory replay "$RUN_ID"
factory draft "$RUN_ID" --target hobrian3/software-factory --base main
```

To onboard another repository, check its origin, committed revision, guidance, dependency image and CI. Write separate single-purpose task files with exact writable paths and explicit context. Place trusted checks and credentials outside the target. Verify a failing baseline and passing control for each task. See the [operator guide](../../docs/reference.md#github-draft-prs) for optional live submission. Keep scripted controls offline.

## Improvement demonstrations

Run the following isolated controls from a trusted v0.22.0 candidate development checkout with the documented Docker prerequisites. They use the real worker and private test homes. The provider and GitHub API calls in the last control are scripted. They do not establish autonomous effectiveness.

```sh
env -u UV_OFFLINE .venv/bin/pytest -q tests/test_dependencies.py::test_nexus_preparation_history
uv run --offline pytest -q tests/test_parallel.py::test_abandoned_claim_and_ambiguous_repair
uv run --offline pytest -q tests/test_improvements.py::test_benchmark_delay
uv run --offline pytest -q tests/test_improvements.py::test_unavailable_engine
uv run --offline pytest -q tests/test_improvements.py::test_migration_and_concurrency
uv run --offline pytest -q tests/test_drafts.py::test_factory_improvement_scripted_endpoint
```

The Nexus fixture exercises the historical path boundary under intentionally missing approval and then approves the sibling directory. Modern rejection is expected policy. The timing control supplies synthetic warm samples. The concurrency control supplies three synthetic project identities. The full workflow exercises the discovery module in a committed miniature checkout, including a lost draft response, recheck and recurrence.
