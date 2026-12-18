# Event processor examples

Run the [reusable setup](../../README.md#run-the-demo) from the factory root. The target is a committed copy of `repo/`. The acceptance files and scripted proposals stay outside it.

## Deduplication and recovery

```sh
factory run --demo --repo examples/events/.demo \
  --task examples/events/task.toml --verification examples/events/verification.toml
```

The first fixture accepts blank IDs and invalid payloads. The second validates events before deduplication. The scripted agent selects proposals by attempt number and ignores diagnostics.

- With default retries, inspect the failed attempt and successful repair using `factory inspect RUN_ID`.
- Append `--max-retries 0` to stop after the first failure and exit 1.
- Replace `--demo` with `--agent codex` for a live run after authentication. Generation may vary.

The [held-out regression](acceptance/holdout.py) verifies that `A` and `a` both survive duplicate delivery. It stays outside the six visible checks. Run `uv run --offline pytest -q tests/evaluation/test_review.py::test_authorized_real_repair` from the Factory checkout to exercise the [production authorization pathway](../../tests/evaluation/test_review.py) with scripted providers and Docker. The test records a focused failing check, binds it to the P1 finding with explicit authorization, verifies the repaired candidate, repeats review and replays the retained check. See [repair authorization](../../docs/reference.md#authorize-a-review-repair).

For an authorized live exercise, use a [fresh private state directory with `--out PATH`](../../docs/reference.md#run-commands) and replace `--demo` with `--agent codex --review enforced --max-retries 1`. Inspect the final digest and review history. A repair triggers fresh verification and review. If the first candidate passes, `factory review RUN_ID --json` requests another paid review. `factory replay RUN_ID` reruns the recorded checks and any retained independent regression checks for that attempt. It calls no model.

## Adding a file

```sh
factory run --demo --repo examples/events/.demo \
  --task examples/events/count/task.toml --verification examples/events/count/verification.toml
```

This task adds a command that counts events by type. The original processor is read-only context. Both examples use the same starting repository and can run in either order.

## Blocked task walkthrough

Run from the project root in a fresh shell after setup. Supplying only the first scripted fixture causes a block at the second proposal. The worker continues to the counting task. The original repository and acceptance suite remain untouched.

```sh
export FACTORY_HOME="$(mktemp -d)"
mkdir "$FACTORY_HOME/partial"
cp examples/events/fixtures/1.json "$FACTORY_HOME/partial/"
factory run --demo --repo examples/events/.demo --task examples/events/task.toml --fixtures "$FACTORY_HOME/partial" --queue-only
factory run --demo --repo examples/events/.demo --task examples/events/count/task.toml --queue-only
factory worker
factory status
id=$(factory status | awk '$2=="blocked" {print $1}')
factory inspect "$id"
cp examples/events/fixtures/2.json "$FACTORY_HOME/partial/"
factory resume "$id"
git -C examples/events/.demo apply --check "$FACTORY_HOME/$id/change.patch"
```

The resumed report retains the failed attempt, then records six passed checks. The JSONL log retains the blocked transition. Unset `FACTORY_HOME` to return to the default queue.
