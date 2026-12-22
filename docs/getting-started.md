# Verify your first Python change

Allow 10–15 minutes with prerequisites and image access ready. You will check a shipping-fee rule, break the free-shipping boundary and fix it. The example uses no model credentials. Use one shell throughout. For your own existing project, skip the sample creation and start at its Git root.

## 1. Install and prepare the check image

**Software Factory checkout.** Run the [workstation checks](reference.md#workstation-checks) first. Start at the root of this reviewed checkout on Linux with a Git commit identity for the sample. The commands below assume a fresh installation and approved network access. For an existing CLI, see [upgrades](reference.md#upgrades-and-rollback). For a disconnected machine, follow [offline installation](reference.md#offline-installation) and [transfer the images](reference.md#offline-verification), then continue at step 2.

```sh
uv tool install .
export PATH="$(uv tool dir --bin):$PATH"
factory --help
docker image inspect python:3.12-slim >/dev/null || docker pull python:3.12-slim
sh examples/python/build-image.sh
```

The build uses Factory's lockfile to install pytest, Ruff and their dependencies in `software-factory-python:local`. The shipping example uses only the Python standard library. Your project's host virtual environment is invisible to the container. For extra libraries, follow the [src-layout invoice project](../examples/invoices/README.md) to build a locked image and select it in a versioned profile. Never mount credentials or run an untrusted setup script on the host.

## 2. Start with a committed repository

**New sample target.** Keep the target, private state and trusted checks in separate sibling directories. The following creates a scratch repository and leaves your normal history alone.

```sh
lab="$(mktemp -d)"
export FACTORY_HOME="$lab/state"
git init -q "$lab/shipping"
cd "$lab/shipping"
cat > shipping.py <<'PY'
def fee(total):
    return 0 if total >= 50 else 5
PY
cat > test_shipping.py <<'PY'
from shipping import fee

def test_threshold():
    assert fee(49) == 5
    assert fee(50) == 0
    assert fee(51) == 0
PY
git add shipping.py test_shipping.py
git commit -m "Shipping baseline"
```

## 3. Inspect and onboard

**Target repository.** Check which commit and files will be used. Discovery reads metadata without executing project scripts.

```sh
git status --short
git log -1 --oneline
factory onboard --repo .
```

Expect `"language": "python"`, `"suggested_checks": ["pytest"]` and `"configured": false` in the JSON. The test filename supplies the hint. The preview writes nothing.

```sh
factory onboard --repo . --write
cat .factory/config.toml
```

The generated configuration for this example is

```toml
checks = ["pytest"]
```

If you see `checks = []`, stop and select a supported check that actually runs your tests. Discovery cannot infer every test runner. For an existing configuration, review it in place. The write flag refuses to overwrite it.

```sh
git add .factory/config.toml
git diff --cached -- .factory/config.toml
git commit -m "Add reviewed verification settings"
factory doctor --repo .
factory verify --repo .
```

Expect `"environment_ready": true`, `"configuration": "committed"` and `"verification_ready": true`. If [doctor](reference.md#readiness) reports a problem, resolve it before running verification. Only verification runs the project tests. Look for `pytest passed (exit 0)` and `development passed`. See [troubleshooting](reference.md#troubleshooting) for failed checks.

## 4. Break the boundary and fix it

**Sample target only.** Leave both changes uncommitted. Change the comparison so a total of exactly 50 is charged a fee.

```sh
cat > shipping.py <<'PY'
def fee(total):
    return 0 if total > 50 else 5
PY
factory verify --repo .
```

Factory exits 1. Here is the terminal output from a run of this example. Your ID and state directory will differ.

```text
pytest failed (exit 1)
  test_shipping.py::test_threshold at test_shipping.py:5 — assertion failed (values hidden) · 1 failed, 0 passed
factory inspect 84162d2538454be6a54cc63a635b5b72
development failed · /tmp/tmp.uVCC1xhN3O/state/84162d2538454be6a54cc63a635b5b72 · factory replay 84162d2538454be6a54cc63a635b5b72
```

Use the ID from your own output in place of `FAILED_ID`. Inspect the recorded status, compare the candidate against HEAD and read the numbered local test while your files still match the run.

```sh
factory inspect FAILED_ID
factory diff FAILED_ID
nl -ba test_shipping.py
factory replay FAILED_ID
```

Line 5 checks `assert fee(50) == 0`. The diff changed `>=` to `>`, so exactly 50 now costs five. The terminal hint hides assertion values. The saved report retains check status. If no location can be validated, use the named check, saved diff and project tests to narrow the failure.

Replay reconstructs the saved candidate and reports `"matches": true` with exit 1 for this reproduced failure. Keep the original repository, state, Python **patch** version, matching Git, verifier, dependencies and cached image IDs. A real run with a different interpreter stopped with exit 2 and the following message.

```text
Replay unavailable: Environment mismatch: python. Python expected 3.12.15, detected 3.12.3. Use the original interpreter.
```

Use the original tool environment for replay. Run a fresh verification if it is unavailable. Never change the recorded manifest. [Replay details](architecture.md#replay)

Restore the rule with a different implementation so there is a meaningful diff to inspect.

```sh
cat > shipping.py <<'PY'
def fee(total):
    return 5 if total < 50 else 0
PY
factory verify --repo .
factory status
```

Expect `development passed`. Copy the ID from the final `factory replay` suggestion, then substitute it for `RUN_ID` in the next commands.

```sh
factory inspect RUN_ID
factory diff RUN_ID
factory replay RUN_ID
git status --short
```

The report shows a passed local verification. The diff contains the corrected return statement. Replay reports `"matches": true` and checks the saved snapshot. Git still lists only `shipping.py` as modified. You decide whether to commit it.

## 5. Add independent acceptance

**Sample target.** A project test can change with the implementation. For independent evidence, keep the trusted profile and expected values outside the repository. The following example uses the cached Python image and JSON input over stdin.

```sh
mkdir "$lab/checks"
cat > "$lab/checks/verification.toml" <<'TOML'
version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "python:3.12-slim"
cases = "cases.json"
command = ["python", "-B", "-c", "import json, sys; from shipping import fee; print(fee(json.load(sys.stdin)))"]
TOML
printf '%s\n' '[{"input":49.99,"expected":5},{"input":50,"expected":0},{"input":50.01,"expected":0}]' > "$lab/checks/cases.json"
factory doctor --repo . --verification "$lab/checks/verification.toml"
factory verify --repo . --verification "$lab/checks/verification.toml"
```

Expect `independent passed`. Keep the checks, repository and state available for replay. Command-only profiles provide development feedback. External legacy pytest profiles execute trusted acceptance Python on the host, so review those files first.

### What the three examples establish

The business rule is free shipping from 50 inclusive, with a fee of 5 below
that threshold. The project test uses 49, 50 and 51. The independent JSON cases check
the same threshold to the cent, even if someone changes the project test. The table records the sample run with
the corrected function. `SHIP-1` is a teaching label, not an automatically
generated requirement record.

| Requirement ID | Business requirement | Business risk | Acceptance criteria | Test scenario | Test category | Expected outcome | Actual test or verification reference | Coverage status | Remaining gaps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SHIP-1 | Charge below 50 | Lost fee | Below threshold | 49 and 49.99 | Negative eligibility | Fee 5 | `test_threshold` and data case 1 | Passed | Negative totals |
| SHIP-1 | Free from 50 | Overcharge | At threshold | 50 | Boundary, regression | Fee 0 | `test_threshold` and data case 2 | Passed after correction | Currency rounding |
| SHIP-1 | Keep shipping free | Overcharge | Above threshold | 51 and 50.01 | Happy path | Fee 0 | `test_threshold` and data case 3 | Passed | Very large totals |

The deliberate `>` error fails the project assertion at 50. Assertions after
that failure do not run in that test. Invalid input such as a missing total
has no approved outcome here. Agree on a rule before adding that scenario.
For a machine-readable link between cases and patches, use the
[mapped example](../examples/spans/README.md#read-the-evidence).

## Everyday workflows

| Goal | From the target Git root |
| --- | --- |
| Write manually or edit with Codex or Copilot | Review `git diff` and `git status --short`, then run `factory verify --repo .`. Use the same trusted profile before and after the change. |
| Review uncommitted changes | After verification, optionally run `factory review --working-tree --json`. |
| Review a branch | Run `factory review --base main --head HEAD --json` for the merge-base diff. Uncommitted edits are excluded. |
| Refactor without changing behavior | Verify a clean baseline, refactor, verify again, inspect the diff and request review if useful. A passing baseline is expected here. |
| Delegate a functional change | Prepare an [external task and independent tests](reference.md#task-inputs). Confirm that acceptance fails on committed HEAD for the intended reason. Then submit the task below. |
| Investigate a block | Use `factory status` and `factory inspect RUN_ID`. Fix missing prerequisites, then `factory resume RUN_ID`. Check [recovery limits](reference.md#retries-and-blockers) before retrying. |
| Authorize a P1 repair | Reproduce the finding independently on the saved candidate. Bind the finding to its failing verification run using the [authorization procedure](reference.md#authorize-a-review-repair). A review alone cannot authorize generation. |

Review is advisory and live by default. Configure a [provider](reference.md#live-agents) and approve the cost and disclosure before using it. The optional delivery below also calls a live provider. It requires a real task and matching independent acceptance files for your repository, not the already passing shipping example.

```sh
factory run --repo . --task ../tasks/task.toml \
  --verification ../checks/verification.toml --agent codex
```

Review the result with `factory inspect RUN_ID` and `factory diff RUN_ID`. A functional delivery must fail its baseline and pass on the candidate. Do not weaken assertions to manufacture a failing baseline for a refactor.

When finished, run `unset FACTORY_HOME` to restore the default state location. Keep `$lab` for future replay.
