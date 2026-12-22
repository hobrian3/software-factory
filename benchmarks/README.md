# Offline worker benchmarks

Run from a trusted checkout on Linux with Python 3.12, Git, uv and Docker. Preload `python:3.12-slim` and the locked build tools. Only scenario I needs the [self image](self/README.md). Use a private, absolute FACTORY_HOME outside the checkout. Keep other workers, suites and image builds idle. Review all nonignored files first. The benchmark snapshots the complete local tree including untracked files with a disposable Git index.

```sh
export FACTORY_HOME="$HOME/.local/state/factory-bench"
uv run --offline python benchmarks/execution.py --quick --scenarios A
uv run --offline python benchmarks/execution.py --full
uv run --offline python benchmarks/execution.py --compare
```

Pass `--wheelhouse DIR` for a local dependency wheelhouse. Otherwise uv needs a populated offline cache. Quick mode runs A–D. Full mode runs A–I. Use `--scenarios H` to run just the draft exercise or select any combination of letters. Add `--profile` for A's CPU profiles and `--probes` for separate correctness timings on hosts with four available slots.

Only A and I build a second environment from the trusted local tag `v0.16.0`. Pass `--baseline v0.9.2` to repeat the earlier comparison. The self workloads target committed HEAD by default. Pin `--self-ref COMMIT` for historical comparisons. Use a commit whose sources match benchmarks/self. Every invocation creates private scratch space, synthetic repositories and disposable delivery databases. No models, GitHub, uploads or network downloads are required.

Results live in the `benchmarks` directory under the selected Factory home. Factory selects `FACTORY_HOME` first, then `$XDG_STATE_HOME/software-factory`, then `~/.local/state/software-factory`. To compare sessions stored under the previous default, set `FACTORY_HOME` explicitly to that directory. The versioned history.sqlite3 records machine, image, source and wheel identities plus per-sample summaries. Each session has report.md, results.json and results.csv. Use `--compare SESSION` to regenerate, or `--compare OLD NEW` for compatible histories. An interrupted sample stays marked in SQLite. Warm-up failures also make the launcher exit unsuccessfully. Remove abandoned private scratch directories only after checking for active children.
Historical samples remain in SQLite unchanged. Reports preserve diagnostic values and represent non-finite numbers with a `nonfinite_number` label in JSON. Incomplete or inconsistent outcome groups do not produce comparison ratios.

## Matrix

| Scenario | Work |
| --- | --- |
| A | Three event deliveries, including a linked worktree. Stable, default, explicit one and two. Separate serial cProfile attribution runs. |
| B | Eight tasks across four repositories. Default, two and four slots. |
| C | Eight disjoint tasks in one repository. Default and two or four slots with a per-repository cap of two. A separate bounded FIFO barrier verifies overlap and prerequisite ordering. |
| D | Four linked-worktree tasks with shared writes, context reads and an unrelated task. Separate scheduler probes use a fake image lookup and invalid proposals. |
| E | Six tasks with controlled FIFO delays of zero to two seconds. |
| F | Passing on attempts one, two or three, exhaustion and a scripted critical review finding. |
| G | Failure, unavailable input and success. Timed fault tests cover competing commands, crash recovery, timeout and interrupted authorized repair. |
| H | Real Docker verification and offline draft reconstruction. Timed component tests simulate GitHub publication and lost responses. |
| I | Discovery, event and metrics tasks on one committed Factory clone. Stable and candidate harnesses are installed outside it. |

All deliveries use scripted proposals. Full mode shuffles each round with seed 10 and runs one warm-up per pair, then ten measured A iterations and five for other scenarios. Quick mode runs one of each. cProfile has one warm-up and one measured diagnostic per serial binary. Warm cache only. Compare equal scenarios and outcomes. Probe times include setup and assertions and are excluded from speedup calculations. Four slots per repository are unsupported. Capacity checks use CPU affinity and available host memory.

## Reading the measurements

- Timings use monotonic seconds. Throughput counts verified passes per elapsed worker-hour. Speedup is reference median divided by comparison median. Efficiency divides that ratio by requested slots. Regression is the candidate-to-stable median ratio minus one, in percent.
- Queue and latency start when the prefilled batch launches. Active time runs from observed claim to terminal event. Utilization divides summed active time by elapsed time and slots. Events and process resources are sampled about every 50 ms. Workspace-to-baseline includes preflight. Outside-active time includes startup, scheduling gaps and shutdown. Tail and after-attempt times cannot isolate cleanup. Stage durations come from Factory's own records. Repairs include additional attempts and their verification.
- Linux worker-tree RSS sums resident pages, including shared pages. Child CPU includes local subprocesses and can exceed 100% across cores. Host CPU covers the machine. Docker concurrency uses observed client names and daemon start/die events. Short containers may be missed. Temporary disk is sampled logical bytes. Container CPU, memory, precise lock waits, unavailable costs and token usage are unreported. cProfile times overlap and must not be added.
- Replay checks run after the first measured delivery batch of each pair. The runner checks SQLite, reports, claims, attempts, patch scope and manifest digests. Retained records exclude source, prompts, raw output and credentials. Failure classifications or interrupted rows need investigation before comparing rates.
