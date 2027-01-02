# Verify your first Python change

Check a shipping rule without a model account or GitHub access.
You will inspect a failed check, correct the code and replay the saved failure offline.
You will also see why passing project tests does not prove independent acceptance.
Use [repository onboarding](onboarding.md) for an existing project instead.

## 1. Install and prepare the check image

Use a POSIX shell, Git with a commit identity, Python 3.12+, uv and a local Linux Docker daemon.
Complete the [workstation checks](reference.md#workstation-checks), including Docker resource limits.
Use one shell throughout. The commands create disposable files, Git commits and private run state.
Choose **one** preparation path. Keep the trusted CLI outside the sample. Stop on any preparation error.

### Disconnected preparation

Before disconnection, arrange the [CLI bundle and prerequisites](reference.md#offline-installation) and [approved image and source transfer](reference.md#connected-preparation).
On the isolated host, follow [offline installation](reference.md#offline-installation), then [load the verified images](reference.md#disconnected-image-load).
Keep that shell open. Skip connected preparation and go directly to [local checks](#local-checks).

### Connected preparation

In a dedicated shell, [verify and install the published wheel](onboarding.md#installation) unless already installed.
Use the [matching reviewed checkout](onboarding.md#matching-source) for the build script or source installation.
From the **FactoryLight source root**, with approved registry and package access, run:

```sh
(
  set -eu
  docker image inspect python:3.12-slim >/dev/null || docker pull python:3.12-slim
  sh scripts/build-python-image.sh
)
```

### Local checks

Both paths resume here. These checks use local resources only. Keep both images for replay.

```sh
export FACTORY_OFFLINE=1 UV_OFFLINE=1
unset FACTORY_HOME PYTHONPATH PYTHONHOME GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
(
  set -eu
  factory --help >/dev/null || { echo 'Restore the verified CLI and check PATH.' >&2; exit 1; }
  for image in python:3.12-slim software-factory-python:local; do
    docker image inspect "$image" >/dev/null || {
      echo "Check the local daemon or transfer $image from the connected host." >&2
      exit 1
    }
  done
  docker run --rm --pull=never --network=none --read-only --user=65534 --cap-drop=ALL \
    software-factory-python:local python -B -c 'import pytest' || {
    echo 'Rebuild the preset with pytest on the connected host and transfer it again.' >&2
    exit 1
  }
)
```

Continue to step 2 only after success. The preset runs project tests. `python:3.12-slim` runs independent acceptance.
A host virtual environment does not supply container dependencies.
For extra libraries, use a [locked dependency image](managed-dependencies.md) or the [invoice example](../examples/invoices/README.md).
Never mount credentials or execute untrusted project setup on the host.

## 2. Start with a committed repository

**New sample target.** Keep the repository, trusted checks and private state in separate sibling directories.
Create these exact project assertions. Do not change them during the exercise.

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

The approved rule charges 5 below 50 and 0 from 50 inclusive.
Negative totals, invalid input and currency rounding are outside this exercise's approved behavior.

## 3. Inspect and onboard

**Sample target root.** Discovery reads metadata without executing project scripts.

```sh
git status --short
git log -1 --oneline
factory onboard --repo .
factory onboard --repo . --write
cat .factory/config.toml
```

The preview should report Python, suggested check `pytest` and `configured: false`.
The write should create `checks = ["pytest"]`. It refuses to overwrite an existing configuration.
If checks are empty, stop. An empty list cannot verify a change.
Review and commit the configuration before verification.

```sh
git add .factory/config.toml
git diff --cached -- .factory/config.toml
git commit -m "Add reviewed verification settings"
```

Freeze independent cases **before** introducing a defect. Keep these files outside the target and leave them unchanged.
The profile calls the production function inside Docker. It does not replace the project tests.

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
factory doctor --repo .
factory doctor --repo . --verification "$lab/checks/verification.toml"
factory verify --repo .
factory verify --repo . --verification "$lab/checks/verification.toml"
```

Doctor should report `verification_ready: true`. Project configuration should be `committed`, while the external profile reports `external`.
Resolve missing Docker support, images or configuration before continuing.
Expect `development passed` and `independent passed` from the two verifications.
A local candidate rehearsal reproduced these observations with Docker.
Installation, reading time and cold prerequisites are separate from that rehearsal.

## 4. Break the boundary and fix it

**Sample target only.** Change only the implementation to the deliberately wrong threshold **49.50**.
Leave both frozen assertion sets unchanged.

```sh
cat > shipping.py <<'PY'
def fee(total):
    return 0 if total >= 49.50 else 5
PY
factory verify --repo .
factory verify --repo . --verification "$lab/checks/verification.toml"
```

Expect `development passed` with exit 0, then `independent failed` with exit 1.
The project tests at 49, 50 and 51 miss the lost fee at 49.99.
For input **49.99**, the expected fee is **5**, but the wrong implementation returns **0**.
The CLI reports an aggregate failure, not individual inputs or values.
The frozen case and saved patch identify this counterexample. A separate protected Docker probe confirmed it during review.
A report showing 0/3 does not mean all three cases failed. Verification can stop at the first mismatch.
Save the **independent failure's** run ID from its output, not the preceding project pass ID.
Replace `FAILED_ID` with that ID before running this block.

```sh
failed_id=FAILED_ID
factory inspect "$failed_id"
factory diff "$failed_id"
```

Inspection should identify the failed independent check. The saved diff changes threshold 50 to 49.50.
Keep this ID for replay after correction. Do not change a test or expected value to obtain a pass.

## 5. Add independent acceptance

This compatibility section completes the independent acceptance exercise. The cases were frozen in step 3.
Correct only the implementation, then run both checks again.

```sh
cat > shipping.py <<'PY'
def fee(total):
    return 5 if total < 50 else 0
PY
factory verify --repo .
factory verify --repo . --verification "$lab/checks/verification.toml"
git diff -- test_shipping.py
git status --short
```

Expect both checks to pass, no test diff and only `shipping.py` modified.
Copy a corrected run ID from your output and substitute it for `RUN_ID`.
Inspect the correction, then replay the **saved failure**, even though your working tree is now correct.

```sh
factory inspect RUN_ID
factory diff RUN_ID
FACTORY_OFFLINE=1 factory replay "$failed_id"
```

Expect the corrected run's report to pass and its diff to show the corrected return statement.
The failed run's offline replay should report `matches: true` **and exit 1**.
Replay reconstructs threshold 49.50 from the saved candidate, not the corrected working tree.
It should reproduce the 49.99 failure: expected fee 5, actual fee 0.
It does not call an agent or turn a historical failure into a pass.

| Implementation | Project checks | Independent cases |
| --- | --- | --- |
| Correct threshold 50 | Pass | Pass |
| Wrong threshold 49.50 | Pass | Fail at 49.99 |
| Corrected threshold 50 | Pass | Pass |

Keep the original repository, private state, matching CLI, Python patch version, Git, dependencies and image identities.
An environment mismatch returns 2. Do not edit the manifest to bypass it.
Use the original environment or perform a fresh verification. See [replay prerequisites](architecture.md#replay).
A separate installer rehearsal qualifies the explicit v0.21.2-to-v0.22.0 replay transition under matching runtime conditions.
This same-version exercise does not establish that transition or compatibility with other historical versions.

Project checks and external acceptance are separate runs. Inspect both results before deciding what to commit.
No command here starts an agent, processes queued tasks, pushes code or publishes anything.

### What the three examples establish

`SHIP-1` is a teaching label, not an automatically generated requirement record.
This table specifies the checks and the local candidate rehearsal.
Docker execution covered the stated cases. It does not establish hosted or production qualification.

| Requirement | Risk | Frozen scenario | Category | Expected outcome | Check | Execution status | Remaining gap |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SHIP-1: charge below 50 | Lost fee | 49 and 49.99 | Negative eligibility | Fee 5 | Project assertion and independent case 1 | Executed locally | Negative totals |
| SHIP-1: free from 50 | Overcharge | 50 | Boundary and regression | Fee 0 | Project assertion and independent case 2 | Executed locally | Currency rounding |
| SHIP-1: keep shipping free | Overcharge | 51 and 50.01 | Happy path | Fee 0 | Project assertion and independent case 3 | Executed locally | Very large totals |
| SHIP-1: reject the wrong threshold | Lost fee despite project pass | Threshold 49.50 at 49.99 | Independent counterexample | Project pass, independent failure | Separate verification runs | Executed locally | Other untested thresholds |

These cases do not define invalid-input behavior or prove every implementation correct.
For machine-readable links from requirements to checks and patches, continue with the [mapped example](../examples/spans/README.md#read-the-evidence).
Command-only profiles provide development feedback.
Legacy external pytest acceptance executes trusted Python on the host. Review it before use. This tutorial uses Docker data checks instead.

## Optional: assess generalized evidence

This historical entry remains available through the [authoritative evidence procedure](reference.md#generalized-evidence-assessment)
and [architecture boundary](architecture.md#generalized-evidence-boundary).
It covers fixture inspection, replay, protected ownership, policy, receipt preparation, current pointers and stage evaluation.
It also covers exit codes, revocation, recovery and retention. None is a prerequisite for this tutorial.
Follow that procedure for synthetic fixtures and real evidence. Synthetic decisions cannot approve real work.
Historical replay grants no current permission. Your CI/CD system owns deployment and rollback.

## Everyday workflows

- [Existing repository](onboarding.md): configure checks and verify edits from any editor or coding agent.
- [Standalone review](reference.md#standalone-review): distinguish working-tree review from a committed branch diff.
- [Managed tasks](reference.md#task-inputs): keep acceptance external and require the intended functional failure on the base.
- [Review repair authorization](reference.md#authorize-a-review-repair): reproduce the finding before authorizing generation.
- [Blocked runs](reference.md#retries-and-blockers): inspect prerequisites before resuming.

Live review and managed delivery require provider configuration, cost approval and approval to disclose context.
A refactor should preserve a passing baseline. Never weaken assertions to manufacture a functional baseline failure.

Keep `$lab` and the matching runtime if you want future replay. Record its path before leaving the child shell.

```sh
printf 'Replay files: %s\n' "$lab"
exit
```

The child shell restores the parent shell's previous environment, including any original `FACTORY_HOME` value.
Remove only the recorded disposable directory when you no longer need its checks or history.
