---
name: factory-run
description: "Execute one already specified software-factory task against a named target with the local factory CLI. Use for an explicit request to run or dogfood a task, not for drafting, diagnosis or patch review."
---

# Run one factory task

1. Read the task, trusted profile and external tests. For a legacy profile only, if the operator wants reviewed presets from .factory/config.toml, append `--project-checks` to the command below. Check `factory run --help`, timeouts and retry budget. Record the target HEAD and local changes. For self-development use [a separate snapshot](../factory-self-improve/SKILL.md).
2. Both `run` and `resume` drain queued work. For one new task use a fresh private state directory outside the target. Set absolute `TARGET_REPO`, `TASK_FILE`, `PROFILE` and the authorized live `AGENT` (`codex` or `copilot`). For an explicit test or demo only, replace `--agent "$AGENT"` with `--demo`. Never substitute fixtures for live generation.

```sh
export FACTORY_HOME="$(mktemp -d)"
factory run --repo "$TARGET_REPO" --task "$TASK_FILE" --verification "$PROFILE" --agent "$AGENT"
```

3. For an explicitly requested model-free local check use `factory verify --repo "$TARGET_REPO" --task "$TASK_FILE" --verification "$PROFILE" --json`. Never substitute generation for verification. Record the state directory, run ID and exit status. Keep the same FACTORY_HOME for `factory inspect "$RUN_ID"` and `factory status`. Exit 0 can mean queued. Check status before any resubmission. Let the harness handle retries.
4. Compare HEAD and working state. Report the agent, baseline, attempts, checks, duration, state and available artifacts under `$FACTORY_HOME/$RUN_ID`. Redact private diagnostics. Stop before integration.

For a configured working checkout, use `factory verify --repo . --json` without a coding agent. This snapshot does not authorize delivery. Pi is available only through a private issue reviewer binding. Never infer provider choice from the editor.

When reporting results, distinguish planned tests, executed checks and gaps.
Use the target's documentation templates and cite the verified revision and
environment. Keep unverified behavior explicit. Never extrapolate performance,
release availability or compatibility from another project or a single run.
