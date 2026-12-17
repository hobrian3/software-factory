# Architecture

A local CLI persists tasks in SQLite and runs one at a time. The factory owns all state transitions and determines success. An agent can only propose file replacements.

```text
operator task + verification profile + committed HEAD
          |
          v
  independent Git clone <---- validated proposal <---- Codex or mock
          |                                                 ^
          v                                                 |
  read-only candidate in Docker <--- JSON ---> trusted pytest controller
          |                                    |            |
          |                              failed checks -----+
          v                                    |
  cumulative patch + report <------------------+
```

## State and recovery

Each submission captures the repository root, commit, agent choice, budgets, task, verification profile and standalone test file. The SQLite row contains the current status and full JSON report. The run directory holds the captured inputs and patches. On execution the worker checks the input hashes and pins the resolved Docker image ID. Mock proposals are read on demand so an operator can supply a missing fixture.

A Linux file lock serializes workers per state directory without keeping a database transaction open while generating or verifying code. A worker processes queued rows in order. There is no background service. A subsequent worker marks abandoned running rows blocked after obtaining the lock.

| State | Behavior |
| --- | --- |
| queued | Waiting for a worker |
| running | One active generation and verification loop |
| passed | Independent checks passed |
| failed | Retry budget spent or an unsuccessful candidate repeated |
| blocked | Missing input, agent process failure, infrastructure error, deadline or interrupted worker. Requires explicit resume |

Bad proposals, failed assertions and attempt timeouts consume the bounded retry budget. An agent process exiting unsuccessfully may indicate an authorization issue and blocks the task. A blocked run releases the worker. Resume retains completed attempts, reapplies the last recorded cumulative patch after checking its digest, and returns the last diagnostics to the agent. An unfinished attempt can run again, including a model call. Resumption renews the wall-clock budget and preserves the attempt limit. The original commit and image must still be available.

The state directory is trusted local storage. Use a private directory for each operator. SQLite is authoritative for status. Report files, logs and SQLite updates are separate writes, so a hard crash can leave partial artifacts. Reports include execution time across resumes, per-attempt and check durations, counts and failure classification.

## Ownership and flow

1. `cli.py` and `models.py` validate TOML, retry bounds and input locations. The operator owns the verification profile and test code. A task describes requirements and names files. It cannot configure execution privileges.
2. `workspace.py` resolves HEAD, clones with `--no-local` and checks out that commit detached. No worktree registration or shared Git objects are needed. The only target operations are reads. A local clone can include history, so plan for sufficient disk space.
3. `agents.py` accepts a request containing the task, current text context, attempt and previous diagnostics. The maximum source context is 256,000 bytes. Codex runs in a separate temporary directory in read-only mode with shell execution and hooks disabled. It receives a JSON schema. The mock loads the same response shape from disk.
4. The runner checks the entire edit list against the exact allowlist before writing. Only unique regular text files are supported, with up to 128,000 bytes of replacement content per proposal. Existing executable modes are preserved. Git stages blobs without content filters. Each patch includes all accumulated changes from HEAD, including new files.
5. `verification.py` resolves the local image to its ID. The runner copies the trusted test file once per run. An isolated Python invocation runs pytest with external plugin discovery and conftest loading disabled. The factory fixture starts a fresh Docker container per case. Pytest compares decoded JSON in the host process. A skipped suite or one that never runs the candidate cannot pass.
6. `runner.py` feeds at most 4 KiB of diagnostics back after failure. Rejected proposals consume attempts. Repeating a previously failed patch ends the run. Agent or infrastructure failures stop the run. A Linux alarm bounds each execution (default 900 seconds). Agent calls default to 300 seconds and verification to 60 seconds. Cleanup may extend beyond the deadline.
7. `artifacts.py` writes a private run directory with the input TOML, JSONL events, per-attempt results, cumulative patches and final JSON report. Compare the recorded commit, input hashes, test hash, image ID and patch hash when reproducing a run. Retain the matching test file and image separately. Model output can vary.

## Isolation and limits

Trust the local operator, local Git installation and repository administrative configuration, factory environment, Docker daemon, verification image and standalone acceptance file. Review these inputs before running. Treat checked-in application source, instructions, proposals and candidate output as untrusted.

The only host bind mount visible to the candidate is the disposable source tree, read-only at `/app`. A temporary mount masks Git metadata. No test directory, Docker socket, model credentials or original working tree is mounted. The runner passes no host environment variables into the container. Use a clean image and avoid secrets in committed files. Diagnostic text can contain source fragments and test data and may be sent to the model during repair. Review artifacts before sharing.

Containers run as UID/GID 65534 with a read-only root, no external network, no capabilities and no privilege escalation. Limits include one CPU, 512 MiB memory, 64 processes, a 32 MiB temporary filesystem and 64 KiB combined output per invocation. Verification uses a wall-clock timeout, kills the pytest process group on timeout and requests forced container removal. Normal exits use Docker auto-removal. There is no fallback to host execution.

These controls target a single trusted operator on Linux. Docker shares the host kernel. A daemon outage or abrupt host termination can prevent cleanup. Run directories have no automatic retention policy. Acceptance tests demonstrate observed behavior on specific inputs and cannot establish general correctness. Review the patch before applying it.

## Design influences

[Symphony](https://github.com/openai/symphony/blob/main/SPEC.md) informed workspace ownership and retry boundaries. [Pi](https://github.com/earendil-works/pi) informed the small adapter contract. [Open SWE](https://github.com/langchain-ai/open-swe) illustrates isolated implementation and feedback. [Dagger](https://github.com/dagger/dagger) inspired explicit container inputs. [Harness Engineering](https://openai.com/index/harness-engineering/) informed repository-local instructions and actionable feedback. None is a runtime dependency.
