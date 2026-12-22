# Verify a two-requirement feature

Start at the root of the reviewed checkout after the [workstation checks](../../docs/reference.md#workstation-checks). It needs no provider account, telemetry service or OpenTelemetry SDK. A Python program reads synthetic records on stdin and writes JSON. The operator keeps the [mapping](requirements.toml), [profile](verification.toml), [cases](cases.json) and scripted proposals outside the target.

## Install and create a disposable repository

Use the same shell throughout. The following installs a wheel into a temporary environment. Each setup invocation creates a new Git repository containing only the exporter and the [committed spec](repo/specs/span-export/spec.md).

```sh
lab="$(mktemp -d)"
uv build --wheel --out-dir "$lab"
uv venv --python 3.12 "$lab/venv"
uv pip install --python "$lab/venv/bin/python" "$lab"/software_factory-*.whl
export PATH="$lab/venv/bin:$PATH"
export FACTORY_HOME="$lab/history"
docker image inspect python:3.12-slim >/dev/null || docker pull python:3.12-slim
example="$PWD/examples/spans"
target="$(sh "$example/setup.sh")"
git -C "$target" log -1 --oneline
```

## Reject a partial fix

The baseline keeps one record per trace, so R1 fails. R1 expects parent `z` followed by child `a` with its link to `z` intact. Sorting by span ID reverses this pair. The independent R2 control uses another trace and passes on the baseline. The first fixture keeps both spans but drops references to parents outside the input. Expect exit 1 and one of two requirements passing.

```sh
factory run --demo --repo "$target" --task "$example/task.toml" \
  --requirements "$example/requirements.toml" --max-retries 0
```

## Allow one retry and replay

This starts a separate run on the same commit. The first attempt still fails. The second preserves both records and the parent reference. The following ID lookup assumes the fresh, private state above with no other submissions.

```sh
factory run --demo --repo "$target" --task "$example/task.toml" \
  --requirements "$example/requirements.toml" --max-retries 1
factory status
run_id="$(factory status --json | python -c 'import json,sys; print(json.load(sys.stdin)[0]["run_id"])')"
factory inspect "$run_id"
factory diff "$run_id"
factory replay "$run_id"
git -C "$target" status --short
```

| Stage | R1 distinct-spans | R2 parent-link |
| --- | --- | --- |
| Committed baseline | failed | passed |
| First candidate | passed | failed |
| Second candidate | passed | passed |
| Model-free replay | passed | passed |

Inspect the per-attempt coverage and compare the final patch digest with replay. Expect `"matches": true` and a clean target. Keep the target, state, exact installed build and images for later replay. See the [mapping contract](../../docs/reference.md#requirement-mapping).

## Read the evidence

The [approved specification](repo/specs/span-export/spec.md) defines the
behavior. The [mapping](requirements.toml) names one independent case per
requirement. The following observations come from the scripted two-attempt
run above. The risk and category columns are reviewer annotations.

| Requirement ID | Business requirement | Business risk | Acceptance criteria | Test scenario | Test category | Expected outcome | Actual test or verification reference | Coverage status | Remaining gaps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | Preserve distinct spans | Lost work in trace | Keep input order | Two spans in one trace | Integration, regression | Parent z then child a | [distinct-spans](cases.json) | Failed on base, passed both attempts | Larger traces |
| R2 | Preserve parent links | Broken trace | Retain parent ID | Parent outside input | Boundary, regression | Original link intact | [parent-link](cases.json) | Passed on base, failed attempt 1, passed attempt 2 | Malformed links |

The baseline and first candidate each passed **one** case, but different
ones. Compare `attempts[].coverage.requirements` in `factory inspect` output
with the change to the exporter in `factory diff`. Each coverage record
binds its patch digest and points to the baseline and candidate results.
A missing result stays unverified. This run requested no independent review.
For a reviewed run, match findings to the same patch before drawing conclusions
about omissions. Replay reruns the candidate checks, not the review.

## Future pipeline trial

This example exercises only the synthetic transformer. On the pipeline machine, install the reviewed package there, use a local target checkout and prepare local, independently reviewed cases and images. Start a new run with its own approved inputs. No connection to that machine is part of this demonstration.
