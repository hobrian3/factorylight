# Software Factory

A patch can pass its own tests and still charge a customer the wrong fee.
Software Factory checks changes against **your independent acceptance criteria**.
Keep coding in Piccolo, Codex or another editor. Factory runs locally.

[Try one business rule](docs/getting-started.md) · [Explore working examples](examples/README.md) · [Documentation](docs/README.md)

## Why Software Factory?

Choose the workflow that matches your next decision:

- **Check existing edits.** In a [configured project](docs/getting-started.md), run
  `factory verify --repo . --json`. This needs no coding agent or model login.
  It does not start queued work or authorize delivery.
- **Delegate a task.** Use [managed execution](docs/reference.md#run-commands)
  for a bounded repair cycle or [approve an issue](docs/github-delivery.md).
  An agent proposes changes. Factory enforces scope, verification and review.
- **Assess a deployment.** Use [evidence evaluation](docs/reference.md#generalized-evidence-assessment)
  to check signed observations against your policy. CI still owns deployment and rollback.

## What this enables

| Engineering challenge | What Factory provides |
| --- | --- |
| Growing backlog | [Parallel tasks](docs/reference.md#parallel-execution) with isolated workspaces and conflict checks on declared scope |
| Misleading tests | Independent acceptance cases and optional [pytest integrity](docs/reference.md#pytest-integrity) to spot disappearing tests |
| Repeated debugging | Bounded repairs with fresh verification |
| Inconsistent standards across agents | Reusable checks, scope limits and review requirements |
| Manual handoffs | Approved GitHub issue-to-PR delivery |
| Regressions discovered later | Saved patches and [replayable evidence](docs/architecture.md#replay) |
| Growing maintenance work | Documentation drift checks and recurring assessments |

## From requirements to verified software

> Customers receive free shipping on orders of $50 or more.

An agent could write this function and pass tests for small and large orders.

```python
def fee(order_total):
    return 0 if order_total > 50 else 5
```

At exactly $50, the customer still pays. We ran three independent
[shipping checks](docs/getting-started.md#5-add-independent-acceptance) in Docker.

| Order | Expected fee | Initial fee | Corrected fee |
| --- | --- | --- | --- |
| $49.99 | $5 | $5 | $5 |
| **$50.00** | **Free** | **$5 — failed** | **Free** |
| $50.01 | Free | Free | Free |

The tutorial fixes the rule by charging only when `order_total < 50`. In managed delivery, Factory can
request a correction within your retry budget and verify the new patch.
The [event example](examples/events/README.md#which-event-survived) shows how a
wrong result can survive a passing test.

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

[Follow the delivery gates](docs/architecture.md#how-a-functional-change-passes)
through review, CI and optional protected merging.

## Built for controlled autonomy

You choose the files, checks, agents, repair budget and permissions.
Reviewers challenge missing cases. They cannot override failed required checks.

## Who is it for?

Developers managing multiple projects, teams delegating a backlog and platform
engineers setting standards across repositories.

## Use your own repository

To run a [separate acceptance profile](docs/reference.md#portable-verification),
set `PROFILE` to its trusted absolute path outside the repository.
Run both commands when you need both results:

```sh
factory verify --repo . --json
factory verify --repo . --verification "$PROFILE" --json
```

When delegating, [map requirements to independent cases](examples/spans/README.md).

## GitHub issue delivery

[Start read-only](docs/github-delivery.md). Execution, publication and protected
merging need separate grants. **Automatic merging is off by default.**
[One small Python pilot](docs/github-delivery.md#one-issue-to-pr-pilot) took
102 seconds from issue to PR. This is a single observation.

## Repository maintenance

[Model-free scans](docs/maintenance.md) can check each PR and assess the repository
after 20 default-branch merges, at most weekly. [Cleanup and test retirement](docs/cleanup.md)
require explicit approval and produce local patches for human review.

## Prerequisites

[Git, Python 3.12+ and Docker](docs/reference.md#workstation-checks).
[Codex and Copilot](docs/github-delivery.md#issue-agents) support managed issue
roles. Pi supports local review only. Claude Code has no managed adapter.
Live providers receive selected context and may incur costs.

## Install

[Install from source](docs/getting-started.md#1-install-and-prepare-the-check-image)
or use a [released offline bundle](docs/reference.md#offline-installation).
[Shared skills](docs/reference.md#optional-shared-skills) are optional. Install them explicitly with `factory skills install`.

<a id="quickstart"></a>

## Run the demo

[Watch a scripted repair](examples/events/README.md) and replay it offline
in the same environment. No model account required.

## Choose a workflow

[Documentation and examples](docs/README.md) · [Contributing](AGENTS.md) · [Changelog](CHANGELOG.md) · [Apache 2.0 license](LICENSE)
