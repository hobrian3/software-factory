<div align="center">

<img src="docs/images/software-factory.svg" width="104" height="104" alt="FactoryLight logo">

<a id="software-factory"></a>

# FactoryLight

**Check the change, not the agent's confidence.**

[![Factory CI](https://github.com/hobrian3/factorylight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hobrian3/factorylight/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/hobrian3/factorylight?style=flat-square&label=release)](https://github.com/hobrian3/factorylight/releases/latest)
[![BSD 3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-187968?style=flat-square)](LICENSE)

</div>

FactoryLight tests pull requests against cases from the protected base branch. Keep your CI, editor and coding agent.

<a id="who-is-it-for"></a>
<a id="from-requirements-to-verified-software"></a>
<a id="why-software-factory"></a>
<a id="why-factorylight"></a>
<a id="choose-a-workflow"></a>
<a id="what-you-can-do"></a>

Free shipping starts at `$50`. A wrong threshold of `$49.50` passes tests at `$49`, `$50` and `$51`.
An independent case at `$49.99` catches the missing `$5` fee.

## Check pull requests

**v0.25.0 is incomplete. Automatic merging is off by default.** Keep report mode. The [ruleset probe](docs/downstream-pilot.md#built-in-token-pilot) did not qualify live asynchronous merging or recovery.
Version 3 targets [direct merge requests without bypass](docs/downstream.md#recover-an-asynchronous-merge). A hold cannot cancel a submitted request.
With a matching release installation, start at the Git root:

```sh
factory onboard --repo . --github-ci --automerge
# Review the pin, both callers, CI hashes and inferred check names.
factory onboard --repo . --github-ci --automerge --write
# Supply the independent acceptance profile and JSON cases.
factory onboard --repo . --github-ci --automerge --check
```

[Onboarding](docs/downstream.md#start-with-read-only-verification) works offline without a GitHub login or remote. It preserves existing CI. A local pass leaves GitHub settings unknown.
GitHub Actions uses the built-in token for reports. Actions usage can incur costs.

<a id="run-the-demo"></a>

For local checks, [try the shipping example](docs/getting-started.md) or [check your own repository](docs/onboarding.md).

<a id="quickstart"></a>
<a id="prerequisites"></a>

## Install

[Verify the published v0.23.0 wheel](docs/onboarding.md#installation) or use [offline installation](docs/reference.md#offline-installation).
Use the documentation and source for your installed version. Older releases do not include `--automerge`.
For local verification, check [Docker requirements](docs/reference.md#workstation-checks) and [image transfer](docs/reference.md#offline-verification).
See [upgrades and rollback](docs/reference.md#upgrades-and-rollback) before replacing an installation.

<a id="built-for-controlled-autonomy"></a>
<a id="how-it-works"></a>
<a id="where-factorylight-fits-in-your-development-workflow"></a>
<a id="set-up-repository-rules"></a>
<a id="use-your-own-repository"></a>
<a id="what-this-enables"></a>
<a id="github-issue-delivery"></a>
<a id="repository-maintenance"></a>
<a id="features"></a>
<a id="verify-a-change"></a>
<a id="deliver-a-task"></a>
<a id="inspect-results-and-maintain-a-project"></a>

[Documentation](docs/README.md) · [CLI reference](docs/reference.md) · [Architecture](docs/architecture.md) · [Troubleshooting](docs/reference.md#troubleshooting) · [Contributor guide](docs/development.md) · [Project guidelines](AGENTS.md)
