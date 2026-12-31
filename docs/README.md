<a id="software-factory-documentation"></a>

# FactoryLight documentation

Use FactoryLight to check a patch against rules you control, inspect the saved diff and reproduce its checks.
Choose one entry path. Add agents, GitHub delivery and release assessment only when you need them.

## Start with one business rule

| Your starting point | Read this guide | First result |
| --- | --- | --- |
| A disposable sample | [Shipping tutorial](getting-started.md) | Observe a project pass, independent failure and correction without a model account |
| Your existing Git repository | [Repository onboarding](onboarding.md) | Review configuration, prepare images and verify your edits |
| Ordinary GitHub pull requests | [Read-only PR verification](downstream.md#start-with-read-only-verification) | Check the proposed merge against protected base cases |

## Installation

[Install the CLI](../README.md#install), then check your [workstation](reference.md#workstation-checks).
An installed CLI and the reviewed source checkout serve different purposes. Image scripts require source.
Prepare verification images separately from the CLI.

- [Offline installation](reference.md#offline-installation): transfer the CLI and verify archive checksums.
- [Offline verification](reference.md#offline-verification): transfer cached images and other check inputs.
- [Managed dependencies](managed-dependencies.md): prepare locked Python or npm images, including private registries.
- [Upgrades and rollback](reference.md#upgrades-and-rollback): select compatible versions and preserve historical readers.
- [Corporate workstations](reference.md#corporate-workstations): follow proxy and certificate requirements.

## Concepts

- [Architecture](architecture.md): responsibilities, trust boundaries, execution records and design decisions.
- [Independent review](architecture.md#independent-review): separate review from required verification.
- [Requirement mapping](reference.md#requirement-mapping): connect a business rule to named checks and observations.
- [Replay](architecture.md#replay): understand preserved inputs, runtime identity and historical results.
- [Generalized evidence](reference.md#generalized-evidence-assessment): assess protected observations without granting deployment permissions.

## Choose a task

This compatibility section is the **guides** entry. Choose by the action you need, not by internal component names.

| I want to… | Authoritative guide | What to inspect |
| --- | --- | --- |
| Verify local edits | [Repository onboarding](onboarding.md) | The configuration, exact diff and separate acceptance result |
| Check a business requirement | [Two-requirement example](../examples/spans/README.md) | The intended base failure and passing control |
| Delegate a change | [Task inputs](reference.md#task-inputs) | Editable paths, independent checks and repair limits |
| Run several tasks | [Parallel execution](reference.md#parallel-execution) | Conflicting files and ordering |
| Review a patch | [Review options](reference.md#review-options) | Advisory findings versus required checks and authorized repair |
| Verify ordinary PRs | [Downstream setup](downstream.md) | Read-only results, not merge authorization |
| Manage multiple repositories on Linux | [Repository manager](github-delivery.md#linux-repository-manager) | Paused registration, budgets, status and service recovery |
| Connect issue delivery | [GitHub delivery](github-delivery.md) | Separate grants for execution, PR creation, refresh and merging |
| Test browser behavior | [Browser checks](reference.md#browser-checks) | Interaction and screenshot expectations |
| Test a built container | [Final image checks](final-image.md) | Startup behavior under the declared non-root user |
| Maintain documentation and architecture | [Maintenance](maintenance.md) | Mapped interfaces and evidence for each finding |
| Retire a test safely | [Approved cleanup](cleanup.md) | Independent evidence and retained coverage |

[Examples](../examples/README.md) provide bounded demonstrations. A scripted example is not evidence of autonomous development.

## Reference

Use the [Operator reference](reference.md) for command syntax, options, defaults, outputs and exit behavior.
Use [portable verification](reference.md#portable-verification) for profile formats.
Use [pytest integrity](reference.md#pytest-integrity) for baseline comparison rules.
Match the documentation and installed CLI to the reviewed [release](https://github.com/hobrian3/factorylight/releases).

## Operations

- [Retries and blockers](reference.md#retries-and-blockers) and [troubleshooting](reference.md#troubleshooting): diagnose before retrying.
- [Pause and recovery](github-delivery.md#pause-and-recovery): stop dispatch and reconcile uncertain remote writes.
- [History and replay](architecture.md#replay): reproduce checks without treating a historical pass as current permission.
- [Portable bundles](reference.md#bundle-commands): transfer supported legacy verification records.
- [Operational improvements](reference.md#evidence-driven-improvements): reproduce recurring failures and verify corrections.
- [Metrics](reference.md#run-commands) and [evaluations](reference.md#evaluations): inspect recorded outcomes and comparisons.
- [Downstream pilot](downstream-pilot.md): distinguish a local rehearsal from hosted qualification.

## Contributors

[Develop locally and verify in Docker](development.md) defines source prerequisites, host checks, container checks and historical release rehearsals.
Read the [project guidelines](../AGENTS.md) before editing.
Use the [release procedure](../.github/releases/README.md) for release work.
No onboarding path requires publication, a paid model call or changes to release policy.

## Set up a verification environment

This compatibility entry points to [installation](#installation), [repository onboarding](onboarding.md)
and the [contributor environment](development.md#set-up-a-laptop).
A host virtual environment does not populate a verification container.
Missing Docker or images blocks configured verification. There is no native fallback.

## Read the evidence

Match the [execution record](architecture.md#execution-records), saved patch and check inputs before accepting a result.
A passing suite can omit an important business rule.
Check whether the assertions catch the [specific defect](../examples/events/README.md#which-event-survived), not just whether the command passed.
Distinguish expected observations, locally executed checks, synthetic demonstrations and hosted qualification.
Return to the [project overview](../README.md).
