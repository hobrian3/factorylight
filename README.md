<div align="center">

<img src="docs/images/software-factory.svg" width="104" height="104" alt="FactoryLight logo">

<a id="software-factory"></a>

# FactoryLight

**Delegate development. Verify independently. Ship with confidence.**

FactoryLight turns business requirements and GitHub issues into independently verified software changes, with continuous assurance from development through production.

[![Factory CI](https://github.com/hobrian3/software-factory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hobrian3/software-factory/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/hobrian3/software-factory?style=flat-square&label=release)](https://github.com/hobrian3/software-factory/releases/latest)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](docs/reference.md#workstation-checks)
[![BSD 3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-187968?style=flat-square)](LICENSE)

[Install](#install) · [Repository rules](#set-up-repository-rules) · [Verify local edits](#use-your-own-repository) · [Features](#features) · [Documentation](docs/README.md)

</div>

Write code by hand or use any coding agent harness. FactoryLight’s local-first CLI checks the resulting Git diff against rules you control.
Local verification needs no agent integration or model login.

**Already use GitHub pull requests?** Keep your editor and CI. Preview a read-only check with `factory onboard --repo . --github-ci`.
Follow the [PR quickstart](docs/downstream.md#start-with-read-only-verification) to test the proposed merge against cases from the protected base.
No App or issue watcher is necessary. Optional merging stays disabled pending [live qualification](docs/downstream-pilot.md).

<a id="who-is-it-for"></a>
<a id="from-requirements-to-verified-software"></a>

<a id="why-software-factory"></a>

## Why FactoryLight?

**If my coding agent already runs tests, why use FactoryLight?**

A coding agent can change both the code and its tests. If both reflect the same mistake, the tests can pass.
With FactoryLight, you can keep [acceptance checks](docs/getting-started.md#5-add-independent-acceptance) outside the agent’s editable files.
FactoryLight runs those checks against the exact patch in Docker. Passing the project tests does not override a failed acceptance check.

<a id="built-for-controlled-autonomy"></a>

## How it works

**Run FactoryLight after you edit code and before you commit or open a PR.**
It checks a snapshot without changing your files. An optional managed task uses the same verification engine.

```mermaid
flowchart TD
    Edit[You or your agent edit files] -->|factory verify| Snapshot
    Agent[Agent proposes a patch] -->|Approved task| Rebuild
    subgraph Factory[FactoryLight verification]
        Snapshot[Snapshot local edits] --> Check[Run your checks in Docker]
        Rebuild[Reconstruct the patch] --> Check
        Check --> Save[Save patch and results]
    end
    Save -->|Local edits| You[You decide what to fix or commit]
    Save -->|Managed task| Policy[FactoryLight applies your review and repair rules]
    style Factory stroke:#0d9488,stroke-width:3px
```

For local edits, choose [project checks or independent acceptance](#use-your-own-repository).
Fix failures in your editor and run `factory verify` again.
For managed tasks, FactoryLight can request another patch only within the approved repair budget.

> [!NOTE]
> Live agents receive selected context and may incur costs. A reviewer cannot override a failed required check.
> **Automatic merging is off by default.** Execution, PR creation, [PR refresh](docs/github-delivery.md#stale-pr-refresh) and protected merging require separate grants.

Use [decision checks](docs/reference.md#action-prerequisites) to see which requirements lack trustworthy evidence. Start in report-only mode. A passing result grants no permissions. CI/CD still owns deployment and rollback.

## What you can do

**Check changes from any editor or coding agent**

- **Test uncommitted edits.** [`factory verify`](#use-your-own-repository) checks a snapshot and leaves your working tree untouched.
- **Check application behavior.** Compare actual and expected data, run Playwright browser tests and detect screenshot changes.
- **Reproduce a result.** Inspect the saved Git diff and replay the checks offline without a model login.

**Automate delivery when you choose**

- **Delegate a task.** Choose which files the agent may edit, how many repairs it may attempt and which reviews must pass.
- **Protect existing tests.** Enforce a pytest baseline to block changes that delete or skip previously passing cases.
- **Run tasks in parallel.** FactoryLight runs independent tasks together and queues tasks with conflicting file access.
- **Turn a GitHub issue into a PR.** Authorize [PR creation](docs/github-delivery.md) separately from merging. Automatic merging is off by default.

**Check a release without deploying it**

- **Check the repository.** Flag outdated documentation and changes that violate your architecture rules.
- **Test the built image.** Run the container as its declared non-root user to catch permission errors before deployment.
- **Assess release readiness.** Check signed build and deployment receipts against your policy. See which stages passed and which still need evidence.

[Explore all 16 feature areas](#features), including private registries, offline installation, benchmarks and run metrics.

<a id="quickstart"></a>
<a id="prerequisites"></a>

## Install

For local verification, you need Git, Python 3.12+, [uv](https://docs.astral.sh/uv/) and a local Docker daemon
that runs Linux containers. Check your [workstation](docs/reference.md#workstation-checks) before you start.

Clone the repository for a first installation:

```sh
git clone https://github.com/hobrian3/software-factory.git
cd software-factory
```

Review the checkout, then install the CLI:

```sh
uv tool install .
export PATH="$(uv tool dir --bin):$PATH"
factory --help
```

The published v0.21.1 CLI includes the onboarding changes. The proposed v0.21.2
[personal repository check](docs/downstream-pilot.md#prepare-branch-protection) remains unpublished.
A local upgrade does not change a workflow pin.
Already installed? See [upgrades and rollback](docs/reference.md#upgrades-and-rollback).
For disconnected machines, download an [offline bundle](docs/reference.md#offline-installation)
and transfer the [verification images](docs/reference.md#offline-verification) separately.

<a id="run-the-demo"></a>

## Set up repository rules

**Choose the checks for local edits.** From the root of your own Git repository, inspect the suggested checks:

```sh
factory onboard --repo .
```

This reads project metadata without running your code. To create a missing `.factory/config.toml`,
run `factory onboard --repo . --write`. Review the file before you commit it.
For a Python project that uses pytest and Ruff, select these checks:

```toml
checks = ["pytest", "ruff-check", "ruff-format"]
```

For these presets, run `sh scripts/build-python-image.sh` once from the reviewed **FactoryLight checkout**.
For other tools, define a [versioned profile](docs/reference.md#project-setup) and prepare its images in advance.
FactoryLight does not pull missing images during verification.

**Choose where to keep each rule.**

| Rule | Where to define it |
| --- | --- |
| What behavior must the change preserve? | Keep [acceptance cases and expected results](docs/getting-started.md#5-add-independent-acceptance) outside the editable repository. Select them with `--verification` below. |
| Which files may an agent change? | List editable paths in `allowed_paths` in the [managed task](docs/reference.md#task-inputs). Use `context` for read-only references. |
| Which guides and architecture decisions must stay current? | Map source files in [`.factory/maintenance.toml`](docs/maintenance.md#installation-and-opt-in). Run [maintenance checks](docs/maintenance.md#check-a-change-or-a-revision) separately. Rules report findings by default. |

## Use your own repository

Commit the approved `.factory/config.toml` in your project. FactoryLight rejects uncommitted changes under `.factory/`.
From your project root, run the development checks against your working tree:

```sh
factory verify --repo . --json
```

Check `attempts[].project_checks` in the JSON for each result. With the presets above, expect `pytest`,
`ruff-check` and `ruff-format`. A failed check returns exit code `1`. An uncommitted configuration returns `2`.

For independent acceptance, set `PROFILE` to the absolute path of a
[trusted verification profile](docs/reference.md#portable-verification) outside the repository:

```sh
factory verify --repo . --verification "$PROFILE" --json
```

> [!IMPORTANT]
> The external profile selects a separate check. Run both commands when you need both results.
> Neither command starts an agent, processes queued tasks or authorizes publication.

<a id="what-this-enables"></a>
<a id="github-issue-delivery"></a>
<a id="repository-maintenance"></a>

<a id="choose-a-workflow"></a>

## Features

### Verify a change

| Feature | What you can do |
| --- | --- |
| [Project setup](docs/reference.md#project-setup) | Discover project checks, diagnose Docker readiness and prepare [Python and npm dependencies](docs/managed-dependencies.md) from public or private registries. |
| [Local verification](docs/reference.md#local-verification) | Check a snapshot of your edits in isolated Docker containers. Run project checks and trusted acceptance profiles separately. |
| [Functional checks](docs/reference.md#check-configuration) | Run commands, compare structured data and test [browser behavior and screenshots](docs/reference.md#browser-checks) with Playwright. |
| [Test integrity](docs/reference.md#pytest-integrity) | Compare pytest cases against a pinned baseline. Block a change if a previously passing case disappears, skips or fails. |
| [Requirement mapping](docs/reference.md#requirement-mapping) | Link [business rules](examples/spans/README.md) to named checks. Trace each rule to [saved observations](docs/reference.md#trace-saved-observations) without rerunning the code. |
| [Container images](docs/final-image.md) | Test an existing Linux image as its declared non-root numeric user to catch runtime failures that development checks miss. |

### Deliver a task

| Feature | What you can do |
| --- | --- |
| [Managed tasks](docs/reference.md#task-inputs) | Draft a task, restrict editable files and set time and repair limits. To have FactoryLight invoke an agent directly, choose a [supported integration](docs/reference.md#live-agents). |
| [Parallel execution](docs/reference.md#parallel-execution) | Run independent tasks concurrently, serialize conflicting file access, set task order and [resume blocked runs](docs/reference.md#retries-and-blockers). |
| [Patch review](docs/reference.md#review-options) | Inspect the exact diff, request advisory or enforced review and authorize repairs for reproduced findings. [Local Pi issue review](docs/reference.md#local-issue-review-with-pi) is deprecated for new policies and cannot publish. |
| [GitHub delivery](docs/github-delivery.md) | Sync and watch issues, draft plans and open [draft PRs](docs/reference.md#github-draft-prs). Opt into [stale PR rechecks](docs/github-delivery.md#stale-base-recheck) and [protected merging](docs/github-delivery.md#protected-merging) separately. |

### Inspect results and maintain a project

| Feature | What you can do |
| --- | --- |
| [History and replay](docs/architecture.md#replay) | Inspect attempts, patches and reviews. Replay saved checks offline. Share [verification bundles](docs/reference.md#bundle-commands) for verified legacy deliveries only. |
| [Release readiness](docs/reference.md#generalized-evidence-assessment) | Evaluate candidate evidence and signed build and deployment receipts against policy. Check provenance, freshness and thresholds across stages. Your CI/CD system owns deployment and rollback. |
| [Repository maintenance](docs/maintenance.md) | Compare mapped imports with [architecture diagrams](docs/architecture.md#repository-maintenance). Find stale options and defaults. Check [approved examples in Docker](docs/development.md#prepare-the-optional-documentation-examples). Compare Python components and prepare [approved test cleanup](docs/cleanup.md). |
| [Operational improvements](docs/reference.md#evidence-driven-improvements) | Record findings, reproduce failures, link fixes and track whether problems recur. Export proposals or open approved issues. |
| [Metrics](docs/reference.md#run-commands) and [benchmarks](docs/reference.md#evaluations) | Compare outcomes, retries and reported usage. Evaluate tests and reviewers against known defects and compare one-shot, repair and review runs. |
| [Offline installation](docs/reference.md#offline-installation) | Use local archives, preloaded images and [corporate certificates](docs/reference.md#corporate-workstations). [Update or roll back](docs/reference.md#updates) the CLI and manage [optional skills](docs/reference.md#optional-shared-skills) separately. |

[CLI reference](docs/reference.md) · [Architecture](docs/architecture.md) · [Troubleshooting](docs/reference.md#troubleshooting) · [Development guide](docs/development.md) · [Project guidelines](AGENTS.md)
