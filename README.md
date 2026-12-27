<div align="center">

<img src="docs/images/software-factory.svg" width="104" height="104" alt="Software Factory logo">

# Software Factory

**Verify code changes against your own acceptance criteria.**

[![Factory CI](https://github.com/hobrian3/software-factory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hobrian3/software-factory/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/hobrian3/software-factory?style=flat-square&label=release)](https://github.com/hobrian3/software-factory/releases/latest)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](docs/reference.md#workstation-checks)
[![BSD 3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-187968?style=flat-square)](LICENSE)

[Quickstart](#install) · [Verify local edits](#use-your-own-repository) · [Examples](examples/README.md) · [Documentation](docs/README.md)

</div>

Software Factory is a local-first CLI that runs checks in Docker and saves a reviewable Git patch.
Check edits from Piccolo, Codex or any editor, or delegate a task with a fixed repair budget.
You can replay the checks offline without calling a model.

<a id="who-is-it-for"></a>

## Why Software Factory?

A coding agent can misunderstand a business rule and write passing tests that repeat the same mistake.
With Factory, you can keep acceptance checks outside the repository the agent can edit.

<a id="from-requirements-to-verified-software"></a>

Take a simple rule: **shipping is free on orders of $50 or more**.
This function passes tests for small and large orders but fails at exactly $50:

```python
def fee(order_total):
    return 0 if order_total > 50 else 5
```

| Order | Expected fee | Original patch | Corrected patch |
| ---: | ---: | ---: | ---: |
| $49.99 | $5 | $5 | $5 |
| **$50.00** | **Free** | **$5 — failed** | **Free** |
| $50.01 | Free | Free | Free |

The [shipping tutorial](docs/getting-started.md#5-add-independent-acceptance) shows how to catch the boundary error
and verify the fix without a model account.

<a id="quickstart"></a>
<a id="prerequisites"></a>

## Install

For the demo, you need Git, Python 3.12+, [uv](https://docs.astral.sh/uv/) and a local Docker daemon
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

Already installed? See [upgrades and rollback](docs/reference.md#upgrades-and-rollback).
For disconnected machines, download an [offline bundle](docs/reference.md#offline-installation)
and transfer the [verification images](docs/reference.md#offline-verification) separately.

## Run the demo

Try a scripted repair of an event processor. No API key or coding agent is required.
Review the [six acceptance cases](examples/events/acceptance/test_events.py), then run these commands
from the checkout root in a fresh shell:

```sh
docker image inspect python:3.12-slim >/dev/null || docker pull python:3.12-slim
sh examples/events/setup.sh
export FACTORY_HOME="$(mktemp -d)"

factory run --demo --repo examples/events/.demo \
  --task examples/events/task.toml --verification examples/events/verification.toml
```

Setup creates a sample Git repository in `examples/events/.demo`.
Factory tests two prepared patches without applying either to the sample.

| Stage | Passing checks | What changed |
| --- | ---: | --- |
| Baseline | 2/6 | The original processor keeps duplicate and invalid events. |
| First patch | 4/6 | Blank IDs and invalid fields still slip through. |
| Second patch | 6/6 | The processor validates events before removing duplicates. |

Replace `RUN_ID` with the printed ID. Use the same shell to inspect the patch and replay the checks:

```sh
factory inspect RUN_ID
factory diff RUN_ID
FACTORY_OFFLINE=1 factory replay RUN_ID
```

Replay should match the second attempt. Run `unset FACTORY_HOME` to return to your usual state directory.
The temporary evidence remains available. See the [demo guide](examples/events/README.md) for more scenarios.

## Use your own repository

After you [configure the project](docs/reference.md#project-setup) and prepare its images,
run the development checks against your working tree:

```sh
factory verify --repo . --json
```

For independent acceptance, set `PROFILE` to the absolute path of a
[trusted verification profile](docs/reference.md#portable-verification) outside the repository:

```sh
factory verify --repo . --verification "$PROFILE" --json
```

> [!IMPORTANT]
> The external profile selects a separate check. Run both commands when you need both results.
> Neither command starts an agent, processes queued tasks or authorizes publication.

<a id="built-for-controlled-autonomy"></a>

## How it works

Local edits and managed tasks use the same verification engine. For managed work,
you choose the editable files, independent checks, review requirements and repair budget.

```mermaid
flowchart LR
    Edits[Local edits] --> Snapshot[Snapshot working tree]
    Task[Approved task] --> Agent[Agent proposes patch]
    Agent --> Candidate[Reconstruct candidate]
    Snapshot --> Verify[Verify in Docker]
    Candidate --> Verify
    Verify --> Record[Save patch and results]
    Record -->|Approved task retry| Agent
    Record --> Review[Inspect and review]
```

> [!NOTE]
> Live agents receive selected context and may incur costs. A reviewer cannot override a failed required check.
> **Automatic merging is off by default.** Execution, PR creation and protected merging require separate grants.

<a id="what-this-enables"></a>
<a id="github-issue-delivery"></a>
<a id="repository-maintenance"></a>

## Choose a workflow

| Goal | Guide |
| --- | --- |
| Link business rules to independent checks | [Requirement mapping](examples/spans/README.md) · [Test integrity](docs/reference.md#pytest-integrity) |
| Delegate an approved issue | [GitHub issue delivery](docs/github-delivery.md) · [Parallel tasks and conflicts](docs/reference.md#parallel-execution) |
| Reproduce a result or recover a blocked task | [Offline replay](docs/architecture.md#replay) · [Troubleshooting](docs/reference.md#troubleshooting) |
| Check signed production evidence without deploying | [Evidence evaluation and readiness](docs/reference.md#generalized-evidence-assessment) |
| Find outdated guides or propose test cleanup | [Repository maintenance](docs/maintenance.md) · [Test retirement](docs/cleanup.md) |

[CLI reference](docs/reference.md) · [Architecture](docs/architecture.md) · [Optional skills](docs/reference.md#optional-shared-skills) · [Development guide](docs/development.md) · [Project guidelines](AGENTS.md)
