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

<a id="check-pull-requests"></a>

## Choose your workflow

**[GitHub Actions (default)](docs/downstream.md)** — Start here. Keep your tools and workflow. FactoryLight independently checks pull requests alongside your CI and can automatically merge changes that meet your repository policy. You need no worker, dedicated server or extra GitHub login. Actions usage can incur costs.

**[Autonomous worker (optional)](docs/github-delivery.md#one-time-setup)** — Turn approved GitHub issues into verified pull requests. The worker can plan, implement, test, repair and independently review changes unattended. You can also [manage multiple repositories on Linux](docs/github-delivery.md#linux-repository-manager).

| | GitHub Actions | Autonomous worker |
| --- | --- | --- |
| Starting point | Existing pull request | Approved GitHub issue |
| Code generation | You use your own tools | A coding agent writes the change |
| Automatic repair | No | Yes, within your retry limit |
| Independent verification | Cases from the protected base branch | Checks you provide outside the checkout |
| PR creation | You open the PR | The worker opens it if you authorize publication |
| Policy-driven merging | Repository policy and Actions switch | Separate private worker merge permission and any required action grant |
| Infrastructure | GitHub-hosted runner | Your computer or a dedicated Linux machine with Docker |
| Authentication | Built-in `GITHUB_TOKEN` | Existing GitHub CLI and supported coding agent credentials |

**Automatic merging is off by default**, even with `--automerge`. Both workflows respect branch protection. Choose one merge owner per PR. Enabling Actions does not authorize the worker to merge.

[Start with read-only verification](docs/downstream.md#start-with-read-only-verification). Keep the unpublished v0.25.0 candidate in report mode outside approved trials.
In [Pilot A #18](docs/downstream-pilot.md#built-in-token-pilot), GitHub Actions merged a verified source change without a manual trigger or extra credentials.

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
