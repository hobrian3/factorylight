# Develop locally and verify in Docker

This is the contributor path, not the first-use installation guide.
For a sample, use the [shipping tutorial](getting-started.md).
For an existing project, use [repository onboarding](onboarding.md).
For ordinary GitHub PR checks, use [downstream verification](downstream.md).

Use these commands at the root of a **trusted FactoryLight development checkout**.
A target project has separate dependencies and a verification profile.
Keep candidate code inside isolated verification. Do not run it on the host.
An installed CLI alone does not provide source files, build scripts or contributor dependencies.
Install a trusted CLI separately before self-verification. Do not install the candidate as its own verifier.
The confirmed published release is v0.21.2 at `79b132eadb2edc2fb546e93b0c243078a550422c`, published on 2026-12-30.
These v0.22 documentation edits do not establish a new release.

| Goal | Command or guide | Docker |
|---|---|---|
| Check Factory source you trust | Ruff and host tests below | No |
| Inspect project metadata | `factory onboard --repo .` | No |
| Assess a committed revision with reviewed policy | [Maintenance](maintenance.md#check-a-change-or-a-revision) | No |
| Verify a proposed change | `factory verify --repo . --json` | Yes |
| Exercise containers, integration tests and execution replay | [Offline verification](reference.md#offline-verification) | Yes |

## Set up a laptop

Use Git, uv and Python 3.12 on a POSIX machine. The signed evidence tests
also require OpenSSH `ssh-keygen` with Ed25519 and `-Y sign` and `-Y verify` support. On a managed laptop follow
your organization's package, proxy and certificate policies. Run the first
sync beside `pyproject.toml` and `uv.lock` with approved package access or
a populated cache. uv manages the local `.venv` without activation.

Use a child shell to isolate temporary environment changes.
Remove inherited Python, Git and pytest overrides before checking trusted source.

```sh
sh
unset FACTORY_HOME FACTORY_OFFLINE UV_OFFLINE PYTHONPATH PYTHONHOME PYTEST_ADDOPTS
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
git --version
uv --version
uv sync --locked --python 3.12
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
uv run --locked --offline pytest -m 'not docker'
```

For faster documentation feedback use
`uv run --locked --offline pytest -q tests/test_documentation.py`.
If a wheel is missing, complete the initial sync from the approved source.
Preserve the lockfile. No model login is required. These commands execute
code on the laptop. The uv offline flag limits package fetching. The pytest
marker selects tests and does not provide isolation.
When finished, use `exit` to restore the parent shell's environment.
Keep any private run state needed for replay before removing disposable files.

### Verify the full contributor environment

The non-Docker subset is partial coverage, not a substitute for container checks.
Follow [development checks](../AGENTS.md#development-checks) for the authoritative preparation requirements.
Preload `python:3.12-slim` and `node:22-alpine` with approved image access.
Have OpenSSL and Docker available. Build the browser image as described in [browser checks](reference.md#browser-checks).
The managed dependency loopback trust probe requires BuildKit with host networking.

From reviewed source, prepare the remaining images and run the suite:

```sh
sh scripts/build-python-image.sh
sh scripts/build-examples-image.sh
sh examples/invoices/build-image.sh
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
DOCKER_BUILDKIT=1 uv run --locked --offline pytest
```

Missing Docker, images, cached wheels or other prerequisites leaves the affected checks unverified.
Report the subset and revision you actually checked. Do not infer full coverage from a passing count.
For a harness regression, also run `uv run --offline pytest -q tests/test_queue.py::test_scripted_delivery`.
That scripted check does not prove autonomous self-development.

## Rehearse v0.20.0 delivery and rollback

These historical procedures do not establish v0.22 upgrade compatibility.
The separate installer gate qualifies the explicit v0.21.2-to-v0.22.0 replay transition with unchanged verification fingerprints.
It checks historical state, matching replay and rollback. Earlier versions do not gain a transitive transition to v0.22.0.
Keep original installations and images for other historical runs. Installation alone does not qualify replay.

These increments ship together. None requires a new service or a live model.
Use a disposable, isolated checkout with the dependencies above and no credentials.
From its root, run this command with the locked source environment:

```sh
uv run --locked --offline pytest -v -m 'not docker' \
  tests/test_decisions.py tests/test_delivery_guards.py \
  tests/test_complete_trace.py tests/test_named_issue.py \
  tests/test_decision_stages.py tests/test_sandbox_example.py \
  tests/test_issue_refresh.py tests/test_maintenance_decision.py \
  tests/test_pr_description.py \
  tests/test_replay.py::test_replay_pairs_are_explicit_and_directional
```

Each test file below demonstrates one part of the release. To repeat just one,
keep its `tests/` path and remove the other paths. Expect passing assertions,
including cases that require a refusal. GitHub, provider and deployment inputs
are synthetic. These tests do not qualify hosted delivery or the Docker suite.
Discard the disposable checkout and test state after inspection.

Before any operational rollback, [pause delivery](github-delivery.md#pause-and-recovery).
Reconcile pending writes against remote identities. Keep receipts and history.
Restore only independently approved settings for **new** work. A policy change
requires a fresh grant. Report-only mode is not a pause.

| Increment and demo | What to observe | How to stop using it |
| --- | --- | --- |
| Prerequisites and replay — `test_decisions.py`, `test_delivery_guards.py` | A historical pass survives withdrawal but cannot authorize dispatch. A pause during evaluation stops dispatch. | Restore the prior grant without the decision settings. Keep a compatible reader for recorded decisions. |
| Coverage — `test_complete_trace.py`, `test_named_issue.py` | Another requirement using a check cannot cover a missing link. | Restore the prior profile and mapping together. Do not relabel aggregate results as named checks. |
| Signed stages — `test_decision_stages.py` | Release checks can precede deployment. Mixed artifact identities block assessment. | Stop the new stage consumer. Use the previous whole-policy readiness check only for its original purpose. |
| External sandbox — `test_sandbox_example.py` | Cancellation and expiry cleanup leave unrelated resources intact. | Stop the example job. Reconcile only its own leases and resources in application CI. |
| Stale PR refresh — `test_issue_refresh.py` | Refresh is off by default. A restart cannot repeat an uncertain push. | Disable `refresh_stale`. Reconcile refreshed PRs manually. Never resume them with an older watcher. |
| Maintenance — `test_maintenance_decision.py` | Confirming a finding does not authorize repair. A rescan must show resolution. | Stop new proposals and restore the prior assessment policy. Preserve unresolved findings. |
| PR descriptions — `test_pr_description.py` | Preview preserves human edits and the unconfigured route uses the minimal body. | Withdraw the description approval. Preview a fresh attempt without it. Do not overwrite an existing PR. |
| Historical compatibility — `test_replay.py::test_replay_pairs_are_explicit_and_directional` | Compatibility is directional, not permission to downgrade active state. | Follow [installation rollback](reference.md#upgrades-and-rollback). Retain the newer reader for newer records. |

## Run the full suite in parallel (optional)

Use a clean, trusted, committed checkout. Complete the [development checks](../AGENTS.md#development-checks)
image preparation first. Reserve the local Docker daemon for the run. The workers
share its images, tags and resources. Unset `PYTEST_ADDOPTS`, `FACTORY_OFFLINE`
and Git repository overrides such as `GIT_DIR`, `GIT_WORK_TREE` and `GIT_INDEX_FILE`.

```sh
DOCKER_BUILDKIT=1 python3 scripts/parallel_tests.py --workers 4
```

Choose 2, 3 or 4 workers (default 4). The script clones the local commit into
temporary directories and uses `uv run --locked --offline` in each clone.
It runs tests that change shared Docker state first. New test files also run
serially until reviewed. Workers then split the review cases and run the
other approved test files. No worker shares a test checkout.

Success prints the distinct pass count and commit. A failed check, skipped
case, inconsistent collection or missing or duplicate result gives a nonzero exit.
Temporary clones are removed on normal exit. For diagnosis, run the failing
case directly with pytest. Use `uv run --locked --offline pytest` for local
edits or a sequential run. This command does not change CI or Factory verification.

## Set up verification

Follow [workstation checks](reference.md#workstation-checks) and the
[shipping tutorial](getting-started.md) for a first disposable project.
Factory needs the Docker CLI and a compatible local Linux daemon. Check
mounts, engine selection and resource limits before using a desktop VM.

For Factory itself, prepare the matching image from trusted source with
`sh scripts/build-self-image.sh`. The default build installs `openssh-client`.
If you set `FACTORY_SELF_BASE`, the trusted preloaded image must already include
`ssh-keygen`, Git, Tini and the locked dependencies. Rebuild without this variable
if the image lacks a prerequisite. Use a separately installed trusted CLI
in the target checkout. Run `factory doctor --repo .` and check
`verification_ready` before `factory verify --repo . --json`. The
repository profile runs the non-Docker subset **inside** the container.
It does not replace the [full contributor checks](../AGENTS.md#development-checks).
For other projects, follow their own setup and [managed dependencies](managed-dependencies.md).
A host virtual environment does not populate the container.

Docker unavailability blocks configured verification. There is no native
fallback. Repeated image references share one successful lookup within a
single resolution. Each job still checks its pinned identity and later
resolutions consult the engine again. Local feedback alone cannot approve
a repair, delivery or merge.

## Prepare the optional documentation examples

Use a trusted checkout and a preloaded `software-factory-python:local` image
with matching dependencies. Build the wheel from reviewed source, never from
the revision under inspection. The self image provides distribution metadata,
not the installed CLI. Use a local Linux Docker daemon at `/var/run/docker.sock`.
The [offline build](../scripts/build-examples-image.sh) requires cached wheel
build dependencies. It replaces the local `software-factory-examples:local` tag.

```sh
sh scripts/build-examples-image.sh
```

Use [maintenance](maintenance.md) with `--examples` only after you verify
this local tag. The check compares committed snippets with fixed commands.
It resolves the tag once and records the immutable `image_id` for each execution.
It runs the installed CLI in offline mode with a fresh temporary state directory,
no network and no host mounts. It does not test the candidate executable. Missing Docker
or a missing image leaves execution unverified. Restore the prerequisite and
repeat the check. Remove the image with `docker image rm software-factory-examples:local`
when you no longer need it.

## Check empty queue metrics

In the isolated empty queue, request JSON metrics:

```sh
factory metrics
```

Expect exit 0 and zero runs for live, scripted and unknown agents.
Each group has empty status counts and a null success rate.
Replay reports zero executions and zero agent calls.

## Check empty queue status

In a separate isolated empty queue, list all runs:

```sh
factory status --json
```

Expect exit 0 and the JSON array `[]`. A populated queue has different results.

## Describe a pull request

Use the [repository template](../.github/pull_request_template.md).
Name the affected users, the old and new behavior, and the reason for the change.
For an internal change, explain the maintenance benefit instead.
Describe the implementation briefly. Include required actions, migration and rollback when applicable.
Remove unused sections and instructions.

Give one reproducible check for a small change. For larger changes, map each
material requirement to a check, an observation and public evidence.
Distinguish local, simulated, hosted and human checks. Mark failed, pending and
untested work explicitly. Identify the revision for earlier results.
Do not present them as checks on the current head. State risks and review decisions.
Link only approved public diagrams, visuals or benchmarks. Keep logs and private evidence local.

## PR self-verification

The [advisory job](../.github/workflows/self-verify.yml) runs for changes to
source, tests, scripts, examples, benchmarks, `.factory/`, GitHub workflows,
`pyproject.toml` or `uv.lock`. Markdown-only changes do not trigger it.

The job checks GitHub’s proposed merge commit, not just the branch tip.
It checks both parents against the PR event. A changed merge ref stops the job.
Use the run for the latest revision.

The job checks the published v0.21.0 Linux archive digest before installing Factory.
It builds the Docker image from the base commit and passes the base
`.factory/config.toml` to `factory verify --verification` outside the target.
Before writing the summary, the job checks the reported commit and profile
digest. With this workflow, edits to the PR’s profile cannot replace the base checks.
The job runs the merge’s non-Docker tests, Ruff checks and isolated worker import
inside Docker. It needs no model credentials. The summary lists check outcomes,
not the private run files.

These are development checks, not independent acceptance. A PR can change its
tests or workflow. Keep Factory CI and Maintenance separate. Inspect any failed,
cancelled or timed-out job, even without a warning. When changing the pinned verifier, check the
published archive name and SHA-256 digest together.

### Independent acceptance for this repository

The [data profile](../.factory/ci.toml) calls production functions inside Docker.
The [cases](../.factory/integrity.json) use synthetic labels instead of real project data.

| Requirement | Independent cases | Regression evidence |
| --- | --- | --- |
| A new skip is advisory. A replacement cannot offset a missing or skipped pass. Runtime drift or a missing report stays unverified. | 1–5: [pytest integrity](reference.md#pytest-integrity) comparator | `tests/test_integrity.py` |
| Only the successful current marker passes. A changed head or merge invalidates the marker. | 6–8: `_verify_steps` | `tests/test_downstream_proof.py` |
| Failed, running, unknown and missing results cannot authorize delivery. | 9–12: same production check | `tests/test_downstream_checks.py`, `tests/test_downstream_proof.py` |
| Withhold writes on missing grants, protected changes or unresolved outcomes. | Not assessed by the data profile | `tests/test_downstream.py`, `tests/test_downstream_policy.py` |

These checks do not audit the PR test inventory, authenticate a GitHub response
or prove that arbitrary candidate code is honest. Keep the protected project
checks, architecture and documentation assessment, and maintainer review.

Review both files separately from the [read-only caller](downstream.md#start-with-read-only-verification).
Land the profile and cases first. The caller reads both from the PR base.
Changes to them affect subsequent PRs. Keep the existing checks in place.
