# Software Factory

Software Factory is a local CLI that checks a Git change before you accept it.
Use your own editor or ask a coding agent to propose a patch. Factory runs
checks in isolation and saves the patch, results and inputs for inspection
and replay.

**[Verify your first change](docs/getting-started.md)** · [Try the demo](#run-the-demo) · [Operator reference](docs/reference.md)

## Use your own repository

Start with [local verification](docs/reference.md#portable-verification) to check
your edits without a model. For managed work, define the scope and independent
acceptance checks. Factory can [run independent tasks in parallel](docs/reference.md#parallel-execution),
limit repairs and request a fresh review.

## GitHub issue delivery

[Connect a repository](docs/github-delivery.md) to inspect labeled issues or
delegate approved work. Execution, PR publication and protected merging each
require explicit permission. **Automatic merging is off by default.** You can
leave verified PRs open for human review.

## Repository maintenance

[Check documentation and code complexity](docs/maintenance.md) on pull requests
or assess a whole repository. Scans are model-free and report findings by
default. [Approved cleanup](docs/cleanup.md) prepares a local patch for human
review. A scan alone never changes the repository.

## Prerequisites

Use Git, Python 3.12 or later and a local Docker engine for verification.
See [workstation requirements](docs/reference.md#workstation-checks) for supported
platforms, container limits and optional tools.

## Install

[Install from a checkout](docs/getting-started.md#1-install-and-prepare-the-check-image)
or follow the [offline installation guide](docs/reference.md#offline-installation).

<a id="quickstart"></a>

## Run the demo

The [event processor walkthrough](examples/events/README.md) shows a failed
first attempt, a successful repair and offline replay. It uses scripted
proposals and needs no model credentials.

## Choose a workflow

- [Prepare application dependencies](docs/managed-dependencies.md) or [check a final image](docs/final-image.md)
- [Select coding agents and reviewers](docs/github-delivery.md#issue-agents) or [review a local change](docs/reference.md#standalone-review)
- [Investigate a failure](docs/reference.md#troubleshooting) or [review recurring operational problems](docs/reference.md#evidence-driven-improvements)
- [Understand the architecture](docs/architecture.md) or [compare worker performance](benchmarks/README.md)

[Upgrades](docs/reference.md#upgrades-and-rollback) · [Changelog](CHANGELOG.md) · [Contributing](AGENTS.md) · [License](LICENSE)
