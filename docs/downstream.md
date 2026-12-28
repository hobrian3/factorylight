# Verify ordinary pull requests

**Preview for qualification, not a live rollout.** A developer opens a normal PR.
The team keeps its tools and existing CI. One read-only job tests a synthetic
merge against the application's approved inputs. An optional controller asks
whether GitHub and the maintainer permit merging. No issue, label, agent,
local watcher, model key or service is required. A green job alone never grants permission.

## Start with read-only verification

1. Use a disposable GitHub.com repository. Keep existing protections. Require
   independent review of workflows, policy and acceptance changes. Use an
   Actions plan that permits GitHub-hosted Linux runners and pinned external
   workflows. Fork runs can require approval. Do not use self-hosted runners.
2. Commit a reviewed `.factory/ci.toml` and its JSON fixture first. Follow the
   [disposable integer example](../examples/downstream/docs/guides/double.md). Choose a
   Docker Official Image by verified Linux amd64 digest. Adapt the business
   cases, not the verifier. Only the data-only subset is supported here. Do
   not put secrets in the repository. Readers can see committed cases.
3. Use the [installed CLI](reference.md#github-ci-onboarding) from your clone.
   Preview offline. Confirm `--base` against the protected default branch.
   A local remote-tracking ref can be missing or stale. Review every existing workflow.

```sh
factory onboard --repo . --github-ci
```

4. **Wait for publication.** Resolve `PIN` using the [pin procedure](downstream-pilot.md#verify-the-published-pin).
   The release must contain both the reusable workflow and the action. A
   syntactically valid hash does not prove availability or approval. Replace
   `main` below if necessary. Review the generated diff before adoption.

```sh
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN" --check
```

5. After review, land the caller. Observe a real pass and an intentional failure.
   [Discover the exact check and workflow](downstream-pilot.md#bind-the-required-check-to-a-real-run).
   Require the observed unique context from GitHub Actions alongside native CI.
   Use strict up-to-date checks. Do not require the reconciliation job itself.
   Verification needs only `contents: read`. Stop here for verification alone.

The caller runs on PR opens, updates, reopens, edits and readiness changes.
The reusable job installs checksum-pinned v0.20.0 outside the checkout. It
checks ordered parents, clean inputs and independent case results. It reads the
profile and fixture from base Git blobs, not the proposed files. It sends the
application to Docker. It does not run scripts from the PR on the host.
Commands-only, browser, requirement coverage, integrity baselines, architecture,
documentation and external evidence are **not assessed** by this acceptance job.
Keep any mandatory assurance in independently protected, uniquely named CI.
Do not grant automation if semantic risk or missing evidence requires judgment.

## Evaluate merging without granting it

Use the [separate pilot](downstream-pilot.md) with approval. The controller
requires classic protection, enforced admins, no bypass, no force pushes,
conversation resolution, disabled deletion, merge commits and app-bound checks.
The protection response must explicitly show empty user, team and App bypass lists.
Missing fields block eligibility. Duplicate required check names across attempts
also block. Obtain a new reviewed head instead of repeatedly rerunning a check. Use a plan
supporting these features and selected deployment branches for environments.
Reject unsupported rulesets and queues. Never change a stricter rule for adoption.

```sh
factory onboard --repo . --github-ci --controller --base main --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --controller --base main --factorylight-sha "$PIN" --check
```

Review the new reconciliation workflow and `.factory/merge.toml`. The local
check tests file consistency, not eligibility. Remote permissions, workflow
activity, branch protection and run attribution remain unknown offline. Use
an explicitly commissioned `report` run for remote diagnostics, not a PAT.

| Protected input | Meaning |
| --- | --- |
| `version`, `base`, `factorylight_sha` | Schema 1, exact default branch and reviewed caller pin. Both caller files must match the packaged bytes. |
| `workflow_id`, `check_name`, `actions_app_id` | Set the observed numeric caller ID. Zero is unresolved. Confirm `verify / FactoryLight acceptance` and provider `15368` in the pilot. Hold on drift. |
| `ownership_confirmed`, `reserved_prs` | Default false. Inventory competing mergers and reserve their PR numbers, including held watcher deliveries. Exclude `factory/` branches, watcher labels and native auto-merge. Do not enable if exclusive ownership cannot be maintained. |
| `auto_paths`, `manual_paths` | Anchored, case-sensitive paths. `?` and `*` stay within a component. A whole `**` spans zero or more directories. Manual and built-in restrictions win. |
| `hold_labels` | Additional case-insensitive holds. `hold` and `factory-hold` always apply. |
| `max_files`, `max_changed_lines` | Defaults in the template: 4 files and 120 additions plus deletions. Permitted ranges 1–300 and 1–10,000. |
| `mode` | `report` initially. `merge` also requires the repository variable `FACTORYLIGHT_MODE=merge`. Unset or disabled stops new jobs. |

`docs/guides/**/*.md` includes `docs/guides/start.md`. Only modifications to
existing `100644` files with complete text hunks qualify. Add repository-specific
manual paths for contracts, auth, migrations, infrastructure and architecture.
Reject mixed or ambiguous changes. A file name cannot establish intent. Require
independent behavior checks and manual review where paths are insufficient.

Use a dedicated single-repository App. Follow the [minimum grants and secret placement](downstream-pilot.md#limit-the-github-app-and-environment).
Restrict `factorylight-merge` to the exact default branch **before** adding any secret.
A runtime diagnostic cannot protect a key already exposed by a bad environment.
Set the repository variable to `report`. Start with a new manual dispatch on
the protected branch. Compare decisions to independent human
judgments before considering narrow merge access. An explicit zero approval
requirement is necessary for unattended merges. Otherwise wait for the required
current-head approvals from people with confirmed repository write or admin access.
Never use the App as a reviewer.

## Read and recover

The PR check reports verification, not eligibility. The trusted Actions summary
reports the PR, outcome, reason, owner and next action. The JSON log adds
available revision and run identities, API calls and elapsed time. It omits
raw inputs, diffs, tokens and logs. A missing identity is not a passing result.

| Outcome | Next action |
| --- | --- |
| `eligible` | Report only. Review the two grants. |
| `waiting` | Wait for checks or current-head approvals. Scheduled reconciliation will reassess. |
| `stale` | Update the branch if necessary. Obtain new checks for the new base, head and merge. |
| `human_review` | Resolve a hold, conflict, review request, ownership or scope decision manually. |
| `failed` | Inspect the named GitHub checks. Correct the change. The controller never reruns failures. |
| `blocked` | Check permissions, protection, identity, API limits and missing evidence. |
| `merged` | Check the confirmed commit. Peers need evidence on the new base. |
| `uncertain` | Stop writes. Inspect the PR and actual merge parents and tree before any further action. |

The trigger is a hint. Verification runs independently. Repository concurrency
serializes controllers without cancelling a running job. A rotating window of
five open PRs handles coalesced events, late checks and approvals. The schedule
requests sweeps at minutes 17 and 47. GitHub may delay or drop runs. Manual
dispatch on the protected branch is available. Each run limits requests to 400
and starts no new requests after 420 seconds. More than 1,000 open PRs or
incomplete pagination can require manual operation. No polling, automatic
branch repair, rebase, force push or persistent auto-merge request occurs.

Each conditional merge uses the verified head. GitHub must still enforce
strict protection. The endpoint cannot atomically pin the base, label, policy,
review state or variable. Disabling a variable cannot recall an in-flight request.
On a lost reply, the controller reads GitHub, not runner files. It does not
retry the PUT. An uncertain result fails the controller. A per-PR hold or blocked
decision does not fail a completed sweep. Inspect the summary, not just its exit code.

Each automatic run needs a successful prior controller job on the default branch
with the same caller. The check examines at most ten predecessors in the latest
100 runs. It skips cancelled runs only when GitHub reports zero jobs. Missing
history, a rerun, cancellation during execution or an unsuccessful controller
stops the next automatic run. Inspect the previous operation first. Resume with
a **new manual dispatch in report mode** after resolving uncertainty. A successful
manual report starts a new chain. Restrict dispatch access to trusted operators.
Fresh runners assess open PRs again. Closed PRs leave the sweep. The reported
merge proves landed state, not actor identity or exactly-once transport.

For emergencies [disable and recover](downstream-pilot.md#disable-and-recover).
Remove only the generated files through review after coordinating replacement
of required checks. Preserve unrelated workflows, application fixtures and history.
See the [architecture decision](decisions/005-downstream.md) for trust boundaries.
