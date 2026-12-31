<div align="center">

<img src="docs/images/software-factory.svg" width="104" height="104" alt="FactoryLight logo">

<a id="software-factory"></a>

# FactoryLight

**Check the change, not the agent's confidence.**

[![Factory CI](https://github.com/hobrian3/factorylight/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hobrian3/factorylight/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/hobrian3/factorylight?style=flat-square&label=release)](https://github.com/hobrian3/factorylight/releases/latest)
[![BSD 3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-187968?style=flat-square)](LICENSE)

[Try the example](docs/getting-started.md) · [Use your repository](docs/onboarding.md) · [Check GitHub PRs](docs/downstream.md) · [Documentation](docs/README.md)

</div>

FactoryLight helps developers check local edits and coding-agent patches against rules they control.
Keep your editor, agent and CI. Inspect the saved patch and reproduce its checks before deciding what to ship.
Local verification needs no model account and does not publish a change.

<a id="who-is-it-for"></a>
<a id="from-requirements-to-verified-software"></a>
<a id="why-software-factory"></a>

## Why FactoryLight?

An agent can change the implementation and its tests together. Both can contain the same mistake.
FactoryLight can check the patch against acceptance cases outside the editable repository.
A passing project suite cannot override a failed independent check.

For example, free shipping starts at 50. A wrong threshold of 49.50 passes project assertions at 49, 50 and 51.
An independent case at 49.99 catches the lost fee.
The [shipping tutorial](docs/getting-started.md) freezes both sets of assertions before introducing that defect.

<a id="built-for-controlled-autonomy"></a>

<a id="how-it-works"></a>

## Where FactoryLight fits in your development workflow

**Start before you commit.** Run FactoryLight after your usual tests. Optionally add a read-only check to pull requests alongside your existing CI.

| Stage | What your team does | Where FactoryLight helps |
| --- | --- | --- |
| Define the requirement | Agree on the rule and expected results before coding. | An [external acceptance profile](docs/getting-started.md) keeps expected results outside the editable repository. For example, shipping costs `$5` on a `$49.99` order. |
| Write and test the change | Use your editor or coding agent. Run your project tests. | No integration is required. Your tests may pass even with the wrong shipping threshold. |
| **Before commit** | Check the actual edits against the agreed rule. | Run `factory verify` with [an external profile](docs/onboarding.md#keep-independent-acceptance-separate). It checks a snapshot in Docker without changing your working tree. |
| Investigate a failure | Inspect the saved diff, fix the threshold and verify again. | [Replay](docs/architecture.md#replay) the original failure without an agent, even after you fix the code. |
| **Pull request** | Open a PR and keep your existing CI and review process. | The optional [read-only GitHub check](docs/downstream.md) tests the proposed merge against approved data cases from the base branch. |
| Merge and release | Apply branch protections, decide what to ship and use your deployment pipeline. | [Release readiness](docs/reference.md#generalized-evidence-assessment) can assess evidence. It does not authorize a merge or deploy code. |

Local project checks and external acceptance require separate runs. The GitHub check uses its own data contract, not your local profiles.

**Automatic merging is off by default.** Live agents need explicit approval and can incur costs or disclose selected context.
Execution, PR creation, PR refresh and protected merging require separate grants.
A passing check grants no permission. Your CI/CD system still owns deployment and rollback.

## What you can do

Choose one entry path. Do not complete all three to begin.

| Your goal | First action | Result to inspect |
| --- | --- | --- |
| Learn with a disposable project | [Run the shipping example](docs/getting-started.md) | A project pass, an independent failure and corrected results |
| Check edits in an existing repository | [Follow repository onboarding](docs/onboarding.md) | Reviewed configuration and results for your own diff |
| Check ordinary GitHub pull requests | [Use read-only PR verification](docs/downstream.md#start-with-read-only-verification) | Checks of the proposed merge against the protected base |

The GitHub path needs no App or issue watcher. Optional merging remains subject to the [live pilot qualification](docs/downstream-pilot.md).

| Capability | Where it runs | Credentials, costs and writes |
| --- | --- | --- |
| Local CLI verification | Your workstation and Docker | No model or GitHub login. Writes private local evidence only. |
| Ordinary PR acceptance | GitHub-hosted read-only job | No model or repository write token. Actions usage can incur costs. Only the restricted data contract runs. |
| Issue monitoring and delivery | Persistent operator-managed worker | Monitoring needs GitHub read access. Implementation needs model access. PR publication needs separate write approval. |
| Optional merge controller | GitHub Actions | Report-only first. Writes require separate policy, permissions and qualification. A green check grants no authority. |
| Application CI/CD | Your existing pipelines | Your team owns dependencies, architecture, release approval, deployment and rollback. |

AI-assisted review is optional advice or a separately configured gate. It is not independent verification.
See the [full authority comparison](docs/github-delivery.md#choose-an-automation-level) before enabling automation.

<a id="quickstart"></a>
<a id="prerequisites"></a>

## Install

Use Git, Python 3.12+, [uv](https://docs.astral.sh/uv/) and a local Docker daemon that runs Linux containers.
See [workstation checks](docs/reference.md#workstation-checks) for supported scope and resource requirements.
Docker is required for verification, not metadata discovery. FactoryLight does not pull missing verification images automatically.

**Already installed?** Use the installed CLI and prepare images from matching, reviewed source.
Use the [v0.22.0 release](https://github.com/hobrian3/factorylight/releases/tag/v0.22.0), published on 2026-12-31.
See [installation](docs/onboarding.md#installation) for verified downloads and checksums.
A local CLI upgrade does not update a GitHub workflow pin.

**Installing from source?** Clone and review that release before installation:

```sh
git clone https://github.com/hobrian3/factorylight.git
cd factorylight
git checkout --detach fe9779866443b65efbbb77ec9b994dddcf48f7ab
```

After review, install the CLI outside any candidate repository:

```sh
uv tool install .
export PATH="$(uv tool dir --bin):$PATH"
factory --help
```

Choose an entry path above after installation.
Use [offline installation](docs/reference.md#offline-installation) for disconnected machines.
Transfer [verification images](docs/reference.md#offline-verification) separately.
See [upgrades and rollback](docs/reference.md#upgrades-and-rollback) before replacing an existing installation.

<a id="run-the-demo"></a>

## Set up repository rules

This compatibility entry now leads to [repository onboarding](docs/onboarding.md).
Preview metadata with `factory onboard --repo .` before writing configuration.
Review and commit `.factory/config.toml` before verification. Empty checks cannot verify a change.

Keep acceptance cases outside the editable repository.
Use [managed task paths](docs/reference.md#task-inputs) to restrict agent writes.
Use [maintenance mappings](docs/maintenance.md#installation-and-opt-in) for guide and architecture checks.
These rules serve different purposes and do not replace one another.

## Use your own repository

Follow the [existing-repository guide](docs/onboarding.md), including image preparation and independent acceptance.
From a configured target, `factory verify --repo . --json` checks local edits without starting an agent.
Inspect `attempts[].project_checks`. A failed check returns 1. Invalid prerequisites return 2.
An uncommitted `.factory/` configuration is invalid.

<a id="what-this-enables"></a>
<a id="github-issue-delivery"></a>
<a id="repository-maintenance"></a>
<a id="choose-a-workflow"></a>

## Features

These are optional paths after your first verification, not installation requirements.

### Verify a change

- [Project setup](docs/reference.md#project-setup) and [managed dependencies](docs/managed-dependencies.md): select checks and prepare locked images.
- [Local verification](docs/reference.md#local-verification): check a snapshot against project checks or external acceptance.
- [Functional checks](docs/reference.md#check-configuration) and [browser checks](docs/reference.md#browser-checks): compare data, interactions and screenshots.
- [Pytest integrity](docs/reference.md#pytest-integrity): detect missing, skipped or failing baseline cases.
- [Requirement mapping](docs/reference.md#requirement-mapping): connect business rules to named checks and saved observations.
- [Final image checks](docs/final-image.md): test a built image as its declared non-root numeric user.

### Deliver a task

- [Task inputs](docs/reference.md#task-inputs) and [live agents](docs/reference.md#live-agents): restrict edits, time and repair budgets.
- [Parallel execution](docs/reference.md#parallel-execution): serialize conflicting file access and order dependent work.
- [Review options](docs/reference.md#review-options): inspect patches and distinguish advice from authorized repairs.
- [GitHub delivery](docs/github-delivery.md): authorize issue execution, draft PRs, stale rechecks, refresh and merging separately.
- [Local Pi issue review](docs/reference.md#local-issue-review-with-pi): retained compatibility, deprecated for new policies and unable to publish.

### Inspect results and maintain a project

- [History and replay](docs/architecture.md#replay): inspect attempts and repeat saved checks without a model.
- [Portable bundles](docs/reference.md#bundle-commands): share verification for supported legacy deliveries only.
- [Release readiness](docs/reference.md#generalized-evidence-assessment): assess protected evidence without deploying or granting permissions.
- [Maintenance](docs/maintenance.md) and [approved cleanup](docs/cleanup.md): inspect documentation, architecture and test-retirement evidence.
- [Operational improvements](docs/reference.md#evidence-driven-improvements): record recurring findings and verify corrections.
- [Metrics](docs/reference.md#run-commands) and [benchmarks](docs/reference.md#evaluations): compare recorded outcomes, retries and usage.
- [Offline installation](docs/reference.md#offline-installation), [updates](docs/reference.md#updates) and [optional skills](docs/reference.md#optional-shared-skills): manage these independently.

[CLI reference](docs/reference.md) · [Architecture](docs/architecture.md) · [Troubleshooting](docs/reference.md#troubleshooting) · [Contributor guide](docs/development.md) · [Project guidelines](AGENTS.md)
