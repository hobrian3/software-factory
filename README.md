# Software Factory

Software Factory is a local-first software delivery platform for teams using
coding agents. You choose the agent and define the acceptance checks. Factory
verifies each proposed change independently and saves the patch, results and
inputs for review and replay.

**[Try it without a model](#run-the-demo)** · [Choose a workflow](docs/README.md) · [Operator reference](docs/reference.md)

## Why Software Factory

Ask a coding agent to keep the first valid event for each ID. It might keep
the **last** event and write a passing test that checks only the count.
With two valid payloads A then B, either implementation returns one event.
An independent check expecting A catches the mistake.

[Run that experiment](examples/events/README.md#which-event-survived) to see the
wrong candidate rejected and the correction pass. The same principle applies
to pricing rules, data migrations and API contracts. Developers decide what
must stay true. Factory repeats those checks on each proposal so reviewers can
focus on missing cases and design trade-offs.

## How it works

```mermaid
flowchart TD
    R["Requirement or GitHub issue"] --> G["Operator approves scope and acceptance criteria"]
    G --> P["Plan within approved scope"]
    P --> W["Isolate tasks and run eligible work in parallel"]
    W --> B["Check the pinned baseline"]
    B -->|Defect reproduced| A["Coding agent proposes a patch"]
    B -->|Already passes| S["Stop before implementation"]
    A --> V["Factory verifies in Docker"]
    V -->|Retry allowed| A
    V -->|Stop| H["Inspect failure"]
    V -->|Passed| J["Review policy"]
    J -->|Blocker| H
    J -->|Accepted| E["Save patch and report"]
```

For a functional change, pick an example that fails on the pinned commit
for the intended reason. An independent reviewer can challenge the patch
and its assumptions. A review cannot override a failed required check.
[Follow the gates through integration](docs/architecture.md#how-a-functional-change-passes).

## Use your own repository

- **Working locally?** [Check your edits](docs/reference.md#portable-verification) from any editor without a model. For a small, exploratory change this may be all you need.
- **Delegating a backlog?** [Run independent tasks concurrently](docs/reference.md#parallel-execution). Factory schedules around declared conflicts and limits repairs.
- **Standardizing verification?** Reuse [check profiles](docs/reference.md#check-configuration) and [map requirements to cases](examples/spans/README.md). Optional [pytest integrity](docs/reference.md#pytest-integrity) detects disappearing tests even when totals stay the same.

## GitHub issue delivery

[Start with a read-only inbox](docs/github-delivery.md). Execution, PR publication
and protected merging require separate permissions. **Automatic merging is off by default.**
In [one live pilot](docs/github-delivery.md#one-issue-to-pr-pilot), a small Python
task reached a reviewable PR in 102 seconds. Timing varies with the task and environment.

## Repository maintenance

[Report documentation drift and new complexity](docs/maintenance.md) on PRs
or assess a repository after 20 merges, at most once a week automatically.
The watcher counts merges into the default branch. Scans need no model.
[Cleanup and test retirement](docs/cleanup.md) require
explicit approval and produce local patches for human review.

## Prerequisites

Use Git, Python 3.12 or later and local Docker. [Verification environments](docs/reference.md#workstation-checks)
include project commands, JSON examples and browser checks with the appropriate images.
[Codex and Copilot](docs/github-delivery.md#issue-agents) can plan, implement or
review issues. Plain Pi is a local reviewer pilot only. Live providers receive
selected context and may incur costs. Replay requires the recorded environment.

## Install

[Install from a checkout](docs/getting-started.md#1-install-and-prepare-the-check-image)
or use a [released offline bundle](docs/reference.md#offline-installation).
Check the release notes for features available in your version.

<a id="quickstart"></a>

## Run the demo

With the CLI installed and Docker ready, follow the [scripted events walkthrough](examples/events/README.md).
Watch the first attempt fail, inspect the repair and replay it offline.
No model credentials are needed.

## Choose a workflow

[Documentation and examples](docs/README.md) · [Contributing](AGENTS.md) · [Changelog](CHANGELOG.md) · [Apache 2.0 license](LICENSE)
