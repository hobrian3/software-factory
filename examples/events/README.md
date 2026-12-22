# Try a scripted delivery

Start at the root of an [installed Software Factory checkout](../../docs/getting-started.md#1-install-and-prepare-the-check-image)
in a fresh shell with Docker running. Review the [trusted acceptance checks](acceptance/test_events.py)
before running them. Setup creates a committed copy of `repo/` in `.demo`.
The checks and scripted proposals stay outside it. Setup reuses an unchanged
copy. If it detects edits, move the copy aside and preserve your work.

```sh
docker image inspect python:3.12-slim >/dev/null || docker pull python:3.12-slim
sh examples/events/setup.sh
export FACTORY_HOME="$(mktemp -d)"
```

## Deduplication and recovery

```sh
factory run --demo --repo examples/events/.demo \
  --task examples/events/task.toml --verification examples/events/verification.toml
```

Expect a pass after two attempts. The target stays unchanged. The first fixture accepts blank IDs and invalid payloads. The second validates events before deduplication. The scripted agent selects proposals by attempt number and ignores diagnostics.

In the scripted run, four of six cases passed on the first attempt. The two
invalid-input cases for IDs and fields failed. All six passed after repair
and replay matched. Check the [actual assertions](acceptance/test_events.py)
and the attempt results together. A passing total alone cannot tell you
which invalid inputs were tried.

- Replace `RUN_ID` with the printed ID. Use `factory inspect RUN_ID` to compare attempts and `factory diff RUN_ID` to read the patch.
- Run `FACTORY_OFFLINE=1 factory replay RUN_ID` in the same shell. Keep the original Git history, images and [matching verification environment](../../docs/architecture.md#replay).
- When finished with the examples, use `unset FACTORY_HOME` to return to normal state. This preserves the temporary evidence.
- Append `--max-retries 0` to stop after the first failure and exit 1.
- Replace `--demo` with `--agent codex` for a live run after authentication. Generation may vary.

### Contributor check for authorized repair

The [held-out regression](../../tests/evaluation/fixtures/event_holdout.py) verifies that `A` and `a` both survive duplicate delivery. It stays outside the six visible checks. Run `uv run --offline pytest -q tests/evaluation/test_review.py::test_authorized_real_repair` from the Factory checkout to exercise the [production authorization pathway](../../tests/evaluation/test_review.py) with scripted providers and Docker. The test records a focused failing check, binds it to the P1 finding with explicit authorization, verifies the repaired candidate, repeats review and replays the retained check. See [repair authorization](../../docs/reference.md#authorize-a-review-repair).

### Optional live exercise

For an authorized live exercise, use a [fresh private state directory with `--out PATH`](../../docs/reference.md#run-commands) and replace `--demo` with `--agent codex --review enforced --max-retries 1`. Inspect the final digest and review history. A repair triggers fresh verification and review. If the first candidate passes, `factory review RUN_ID --json` requests another paid review. `factory replay RUN_ID` reruns the recorded checks and any retained independent regression checks for that attempt. It calls no model.

## Try a data profile

To compare JSON results without a host-side pytest suite, run the same
task with the [two external cases](cases.json) and an optional Ruff check.
Cache the [Python check image](../../docs/getting-started.md#1-install-and-prepare-the-check-image)
first. This profile covers fewer cases than the six-check walkthrough.

```sh
factory run --demo --repo examples/events/.demo --task examples/events/task.toml --verification examples/events/data.toml
```

Expect a pass on the second attempt. Inspect the data and lint results separately.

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

## Which event survived?

Retain the first valid event for each ID. Consider two valid records with
the same ID, carrying payloads A then B. Both a first-wins and a last-wins
implementation pass `assert len(got) == 1`. Even a precise assertion can
encode the wrong requirement.

Run this separate [paired regression](../../tests/test_integrity.py) from a
development checkout with [test prerequisites](../../AGENTS.md#development-checks)
and the Python check image ready.

```sh
uv run --offline pytest -q tests/test_integrity.py::test_paired_assertions
```

| Candidate returns | Project assertion | Project result | Independent check expects A |
| --- | --- | --- | --- |
| B | Last record | Pass | Reject |
| B | One record | Pass | Reject |
| A | One record | Pass | Pass |
| A | First record | Pass | Pass |

Each assertion first fails on a base that keeps both records. A second
independent case checks that different IDs survive in order. It passes on
both variants, ruling out a fix that always truncates the list. The weak
assertion still needs review even when the implementation is right.
These two-row fixtures isolate selection and order. The [scripted delivery](#deduplication-and-recovery)
above exercises validation and saves a patch you can replay.
