---
name: factory-create-task
description: "Turn an engineering request into one software-factory task file with independently checkable acceptance criteria. Use to draft or validate a task.toml, including a self-development task, before execution."
---

# Create one verifiable task

1. Inspect the target revision and the current behavior. Pick one outcome, one failing case, a passing control and an edge case. Use synthetic inputs. Map each requirement to an independent assertion.
2. Follow [the example](../../../examples/events/task.toml) and [models.py](../../../src/software_factory/models.py). Supply `id`, `title`, `description`, exact relative UTF-8 file names in `allowed_paths`, and `acceptance_criteria`. Add read-only files via `context`. Functional work is the default. Reserve `kind = "documentation"` for explicit [documentation-only work](../../../docs/architecture.md#verification).
3. Keep the trusted profile and standalone pytest file outside the target. Set `image`, `command` (argument array), `tests` (relative to the profile) and optionally `timeout_seconds`. Use the [execute fixture contract](../../../examples/events/acceptance/test_events.py). Functional checks must fail on the base and pass on the candidate. If the behavior cannot be exercised, identify the smallest prerequisite and mark the draft unverified.
4. Validate both definitions from the trusted checkout with resolved paths. This checks the schema only. Review the test code, image and input locations separately.

```sh
uv run --offline python - "$TASK_FILE" "$PROFILE" <<'PYTHON'
import sys
from pathlib import Path
from software_factory.models import Task, Verification
Task.load(Path(sys.argv[1]))
profile = Path(sys.argv[2])
assert (profile.parent / Verification.load(profile).tests).is_file()
PYTHON
```

Return paths, coverage and unresolved assumptions. Drafting never queues a run.
