# Event processor examples

Run the [one-time setup](../../README.md#run-the-example) from the factory root. The target is a committed copy of `repo/`. The acceptance files and mock proposals stay outside it.

## Deduplication and recovery

```sh
uv run --offline factory run --repo examples/events/.demo \
  --task examples/events/task.toml --verification examples/events/verification.toml
```

The first fixture accepts blank IDs and invalid payloads. The second validates first, so an invalid occurrence cannot suppress a later valid event. The mock selects proposals by attempt number. It receives the same feedback as Codex but does not interpret it.

- With default retries, expect a [recovered run](reports/recovered.json).
- Append `--max-retries 0` to preserve the [first failure](reports/exhausted.json) and exit 1.
- Append `--agent codex` for a live run after authentication. Generation may vary.

## Adding a file

```sh
uv run --offline factory run --repo examples/events/.demo \
  --task examples/events/count/task.toml --verification examples/events/count/verification.toml
```

This [one-attempt run](reports/success.json) adds a command that counts events by type. The original processor is read-only context. Both examples use the same starting repository and can run in either order.

Reports are snapshots of actual runs with local paths shortened. Commit timestamps, hashes, image IDs, timings and run IDs can vary locally.

## Blocked task walkthrough

Run from the project root in a fresh shell after setup. Supplying only the first mock fixture causes a block at the second proposal. The worker continues to the counting task. The original repository and acceptance suite remain untouched.

```sh
export FACTORY_HOME="$(mktemp -d)"
mkdir "$FACTORY_HOME/partial"
cp examples/events/fixtures/1.json "$FACTORY_HOME/partial/"
uv run --offline factory run --repo examples/events/.demo --task examples/events/task.toml --fixtures "$FACTORY_HOME/partial" --queue-only
uv run --offline factory run --repo examples/events/.demo --task examples/events/count/task.toml --queue-only
uv run --offline factory worker
uv run --offline factory status
id=$(uv run --offline factory status | awk '$2=="blocked" {print $1}')
uv run --offline factory inspect "$id"
cp examples/events/fixtures/2.json "$FACTORY_HOME/partial/"
uv run --offline factory resume "$id"
git -C examples/events/.demo apply --check "$FACTORY_HOME/$id/change.patch"
```

The [resumed report](reports/resumed.json) retains the failed attempt, then records six passed checks. The JSONL log retains the blocked transition. Unset `FACTORY_HOME` to return to the default queue.
