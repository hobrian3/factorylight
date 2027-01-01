<div align="center">

<img src="docs/images/software-factory.svg" width="104" height="104" alt="FactoryLight logo">

<a id="software-factory"></a>

# FactoryLight

**Check the change, not the agent's confidence.**

[![Factory CI](https://github.com/hobrian3/factorylight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hobrian3/factorylight/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/hobrian3/factorylight?style=flat-square&label=release)](https://github.com/hobrian3/factorylight/releases/latest)
[![BSD 3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-187968?style=flat-square)](LICENSE)

</div>

FactoryLight checks pull requests against rules from the protected base branch. Keep your existing CI, editor and coding agent.
Start with read-only GitHub Actions or check a local patch and replay the evidence offline.

<a id="who-is-it-for"></a>
<a id="from-requirements-to-verified-software"></a>
<a id="why-software-factory"></a>

## Why FactoryLight?

Free shipping starts at `$50`. A threshold of `$49.50` passes tests at `$49`, `$50` and `$51`.
An independent case at `$49.99` catches the missing `$5` fee.
Keep expected results outside the editable repository so a patch cannot change the rule it must pass.

<a id="choose-a-workflow"></a>

## What you can do

Choose **one** path. None requires a model account, GitHub App or issue worker.

| Start here | First action | Result to inspect |
| --- | --- | --- |
| [Add read-only GitHub Actions](docs/downstream.md#start-with-read-only-verification) | Preview the caller with `factory onboard --repo . --github-ci`. | After owner approval, check the proposed merge against protected base data alongside existing CI. |
| [Assess automatic merging](docs/downstream.md#report-with-the-built-in-token) (unpublished candidate) | After publication, preview with `factory onboard --repo . --github-ci --automerge --factorylight-sha "$PIN"`. | Inspect decisions with the built-in `GITHUB_TOKEN`. No separate App key or local worker. |
| [Try disposable shipping](docs/getting-started.md) | Prepare two Docker images and create a temporary Git repository. | See the project pass and the independent check fail. Fix the threshold and replay the saved failure offline. |
| [Check one rule in your repository](docs/onboarding.md) | Preview metadata with `factory onboard --repo .`. Choose one boundary case outside the checkout. | Compare project checks and independent acceptance for the same local edits in separate runs. |

Local verification uses Docker and saves private evidence. It needs no GitHub login and does not publish.
The hosted PR verifier uses Docker on a GitHub-hosted Linux runner with `contents: read`. Actions usage can incur costs.
The job accepts only a data profile and JSON cases, not a local verification profile.

<a id="quickstart"></a>
<a id="prerequisites"></a>

## Install

Use Git, Python 3.12+, [uv](https://docs.astral.sh/uv/) and a POSIX shell.
Check [workstation requirements](docs/reference.md#workstation-checks) before local verification.
Metadata previews need no Docker. Verification requires a local Linux Docker daemon and prepared images. FactoryLight does not pull missing images automatically.

- **Disconnected:** Skip the connected commands below. Use [offline installation](docs/reference.md#offline-installation) and [verified image transfer](docs/reference.md#offline-verification). Resume at [local shipping checks](docs/getting-started.md#local-checks) or [repository inspection](docs/onboarding.md#inspect-a-committed-python-repository).
- **Connected CLI:** [Verify and install the latest confirmed published wheel](docs/onboarding.md#installation), [v0.23.0](https://github.com/hobrian3/factorylight/releases/tag/v0.23.0). For an existing installation, check its version against the installation record. Use matching documentation.
- **Source checkout:** Image scripts and examples need matching reviewed source. The v0.24.0 tag does not confirm publication. The v0.25.0 candidate is unpublished. Do not assume the published CLI includes newer source features.
- **Actions pin:** Review the [workflow commit](docs/downstream-pilot.md#verify-the-published-pin) separately. Installing a CLI does not update the caller or its verifier.

**Connected only.** For v0.23.0 scripts or a source installation, review this checkout outside the candidate repository:

```sh
git clone https://github.com/hobrian3/factorylight.git
cd factorylight
git checkout --detach 99049acfbebff3d394c6aa995bbb2283d5034273
```

If the CLI is already installed, skip installation. Otherwise, to install from this reviewed source instead of the wheel:

```sh
uv tool install .
export PATH="$(uv tool dir --bin):$PATH"
factory --help
```

See [upgrades and rollback](docs/reference.md#upgrades-and-rollback) before replacing an installation.

<a id="built-for-controlled-autonomy"></a>
<a id="how-it-works"></a>

## Where FactoryLight fits in your development workflow

<a id="run-the-demo"></a>

### Set up repository rules

Review and commit `.factory/config.toml` before using project checks. Empty checks cannot verify a change.
Have the acceptance owner approve a [separate profile](docs/onboarding.md#keep-independent-acceptance-separate) with expected results for your rule.
A passing project suite cannot override a failed independent check.

### Use your own repository

From the configured target, `factory verify --repo . --json` checks a snapshot without starting an agent.
Inspect `attempts[].project_checks`. Exit 1 indicates failed checks or hidden edits. Exit 2 indicates unavailable verification.
Use [repository onboarding](docs/onboarding.md) for image preparation, independent verification and recovery.

<a id="what-this-enables"></a>
<a id="github-issue-delivery"></a>
<a id="repository-maintenance"></a>

## Features

These advanced options are separate from onboarding. **Automatic merging is off by default.**
A passing check grants no permission. Your team owns deployment and rollback.

### Verify a change

- [Managed dependencies](docs/managed-dependencies.md), [browser checks](docs/reference.md#browser-checks) and [final image checks](docs/final-image.md).
- [Pytest integrity](docs/reference.md#pytest-integrity) and [requirement mapping](docs/reference.md#requirement-mapping).

### Deliver a task

- [Task scope](docs/reference.md#task-inputs), [parallel execution](docs/reference.md#parallel-execution) and [review options](docs/reference.md#review-options). Agent review does not replace independent verification.
- [Issue delivery](docs/github-delivery.md#choose-an-automation-level) needs private policy and GitHub access. Live agents can disclose context and incur costs. Authorize execution, PR creation, refresh and merging separately.
- Use the [Linux repository manager](docs/github-delivery.md#linux-repository-manager) only for persistent supervision. Keep each repository’s policy and state separate. Live coding roles need their approved runtime or credentials.
- [Actions reconciliation](docs/downstream-pilot.md#built-in-token-pilot) defaults to reports. Only a protected version 3 merge policy and `FACTORYLIGHT_MODE=merge` together can authorize eligible merges. Live qualification remains open. The legacy App controller is a separate option.

### Inspect results and maintain a project

- [History and replay](docs/architecture.md#replay), [legacy bundles](docs/reference.md#bundle-commands) and [release readiness](docs/reference.md#generalized-evidence-assessment).
- [Maintenance](docs/maintenance.md), [approved cleanup](docs/cleanup.md) and [operational improvements](docs/reference.md#evidence-driven-improvements).

[Documentation](docs/README.md) · [CLI reference](docs/reference.md) · [Architecture](docs/architecture.md) · [Troubleshooting](docs/reference.md#troubleshooting) · [Contributor guide](docs/development.md) · [Project guidelines](AGENTS.md)
