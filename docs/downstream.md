# Verify ordinary pull requests

A developer opens a normal PR. The team keeps its tools and existing CI.
One read-only job tests a synthetic merge against the application's approved inputs.
No issue, label, agent, local worker, model key or GitHub App is required.
[Install the CLI](onboarding.md#installation) for local preview and generation. Skip local project onboarding.
The preview needs no Docker or GitHub credentials. The hosted job needs Docker and `contents: read`.
The [separate qualification pilot](downstream-pilot.md) covers GitHub enforcement and the optional controller.
A green job alone never grants merge permission. No live downstream qualification is claimed here.

```text
PR → FactoryLight PR (read only) → proposed merge tested against protected base cases
                                 + existing required CI and reviews
                                        ↓ GitHub evidence, not PR artifacts
protected default branch → FactoryLight reconciliation (optional, version 3)
                             ├─ report job → decisions and missing evidence
                             └─ merge job → policy and current evidence → guarded request or hold
```

Choose [verification alone](#start-with-read-only-verification) or [built-in token reports](#report-with-the-built-in-token).
The [legacy App](#evaluate-merging-without-granting-it) and [host manager](#prepare-a-host-only-controller) are alternatives, not prerequisites.

## Start with read-only verification

Run the commands below from the target repository's Git root with a committed baseline.
For a local-only rehearsal, first [create the disposable integer target](../examples/downstream/docs/guides/double.md#prepare-the-disposable-repository).
Preview, generation and local verification need no GitHub write access.
Hosted rollout and required-check changes need separate repository-owner approval.

1. Use a disposable GitHub.com repository with owner approval. Keep existing protections. Require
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

4. For the unpublished Actions option, continue at [built-in token setup](#report-with-the-built-in-token) instead of using this historical pin.
   For verification alone, [confirm the published v0.21.0 read-only pin](downstream-pilot.md#verify-the-published-pin).
   Installing the [v0.23.0 CLI](onboarding.md#installation) does not replace this reviewed workflow pin.
   Replace `main` below if necessary. Review the generated diff before adoption.

```sh
PIN=1f3f2636f5f88925c73e2a7e299c860ba6990323
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN" --check
```

5. After review, land the caller. Observe a real pass and an intentional failure.
   [Discover the exact check and workflow](downstream-pilot.md#bind-the-required-check-to-a-real-run).
   Verification needs only `contents: read`. Stop here for observation without settings changes.
   For enforcement, obtain separate approval to require the observed unique context alongside native CI.
   Use strict up-to-date checks. Do not require the reconciliation job itself.

The caller runs on PR opens, updates, reopens, edits and readiness changes.
The reusable job installs checksum-pinned v0.20.0 outside the checkout. It
checks ordered parents, clean inputs and independent case results. It reads the
profile and fixture from base Git blobs, not the proposed files. It sends the
application to Docker. It does not run scripts from the PR on the host.
Commands-only, browser, requirement coverage, integrity baselines, architecture,
documentation and external evidence are **not assessed** by this acceptance job.
Keep any mandatory assurance in independently protected, uniquely named CI.
Do not grant automation if semantic risk or missing evidence requires judgment.

## Report with the built-in token

**Unpublished v0.25.0 candidate.** `--automerge` generates a report-first controller, not permission to merge.
Use a personal GitHub.com repository with strict classic protection and only GitHub Actions as the required check provider.
Keep other protections and use manual merging if the repository is incompatible. Complete steps 1–3 above. Check that the matching trusted CLI lists `--automerge` in `factory onboard --help`.
Do not use historical verifier or App pins for this controller.

1. Wait for publication. In a separate reviewed `hobrian3/factorylight` checkout, confirm the exact commit against the [release record](downstream-pilot.md#verify-the-published-pin).
   Inspect the reusable verifier, `.github/actions/reconcile` and dependencies. Only then capture the pin there:

```sh
PIN=$(git rev-parse HEAD)
```

2. Return to the downstream Git root in the same shell. Never derive `PIN` from the downstream checkout.
   Replace `main` with the protected default branch. Preview without GitHub access:

```sh
factory onboard --repo . --github-ci --automerge --base main --factorylight-sha "$PIN"
```

3. Inspect `preview`, `diff` and `possible_ambiguous_workflows`. The diff contains only missing files.
   If native CI exists, copy the report policy from `preview` to `.factory/merge.toml` in a clean staging copy.
   Replace the empty mappings as described below. Review all other workflows. Do not remove native CI to pass the scan.
4. Create missing controls and check them locally. A passing check does not establish remote readiness.

```sh
factory onboard --repo . --github-ci --automerge --base main --factorylight-sha "$PIN" --write
factory onboard --repo . --github-ci --automerge --base main --factorylight-sha "$PIN" --check
```

5. Review these controls together. Protect changes to all three, the data profile, cases and native CI.

| Generated path | What to verify |
| --- | --- |
| `.github/workflows/factorylight-pr.yml` | **FactoryLight PR** calls `verify-downstream.yml` at the pin with `contents: read`. |
| `.github/workflows/factorylight-reconcile.yml` | **FactoryLight reconciliation** calls the pinned `reconcile` action with `builtin: 'true'` and `github.token`. No App key, environment or PR checkout. |
| `.factory/merge.toml` | `version = 3`, `controller = "actions"`, `sources = ["ordinary"]`, `mode = "report"`. Both IDs start at zero. No trusted authors or confirmations. |

Reconciliation listens for completed **FactoryLight PR** runs, scheduled runs at minutes 17 and 47 UTC and manual dispatch.
It serializes runs per repository without cancelling an active run. Both jobs require the default branch and attempt 1.
Each job uses `ubuntu-24.04` with a ten-minute timeout. Workflow permissions start empty.
The `report` job reads actions, checks, contents, pull requests, statuses and issues. It runs when `vars.FACTORYLIGHT_MODE != 'merge'`, including when unset.
The `merge` job runs when `vars.FACTORYLIGHT_MODE == 'merge'`. It requests writes to contents and statuses, with the other four grants unchanged.
**The variable selects token permissions before the action reads policy.** Leave it unset or at `report` during qualification.

### Review the protected policy

Use the [built-in token pilot](downstream-pilot.md#built-in-token-pilot) before activation. Record independent evidence for each setting:

- Compare the hosted report's discovered `repository_id` and `workflow_id` with GitHub. Pin both numeric IDs, the exact acceptance check and its provider.
  Use the **FactoryLight PR** workflow ID, not a run ID or the reconciliation workflow ID.
- Populate `trusted_authors` with explicitly trusted numeric GitHub User IDs, not names, teams or App IDs.
  Replace `auto_paths = ["docs/guide.md"]` with exact reviewed paths, not globs. Retain manual exclusions and hold labels.
  The generated limits are four files and 120 changed lines. Reserve excluded PR numbers in `reserved_prs`.
  Keep `hold` and `factory-hold`. Review ordinary PRs with Factory delivery markers manually.
- Map up to 16 other workflow paths to the lowercase SHA-256 of their reviewed bytes in `native_workflows`.
  Map every required native Actions check name to its exact workflow path in `native_checks` (up to 64 entries). Use the observed name, including any matrix suffix.
  Keep the FactoryLight callers out of these maps. Missing or ambiguous provenance requires manual review.
- Set `ownership_confirmed = true` only after removing competing merge owners. The [signed worker handoff](github-delivery.md#signed-worker-handoff) is optional and separate.
- Set `followup_confirmed = true` only after proving how required post-merge checks run on the actual merged commit.
  A token merge can suppress `push` and PR `closed` workflows. If required follow-up cannot run, keep reports only.

Only after qualification and approval, review `mode = "merge"` on the protected base. Set the repository variable `FACTORYLIGHT_MODE=merge` last.
Both controls and current eligibility evidence are necessary. The active reconciliation caller must match the template on the current protected default branch.
This is not GitHub native auto-merge enrollment.

Before a merge request, the controller reserves the PR head with a durable commit status `factorylight/attempt-<PR>`.
Do not require that status in branch protection. A reservation does not prove a merge. Never retry the reserved head, even after interruption.
If the result is unknown, investigate GitHub state before considering a new, independently verified head.
To revoke, [disable reconciliation and inspect outstanding requests](downstream-pilot.md#disable-and-recover). Changing the variable alone is insufficient.

### Offline command contract

```text
factory onboard --repo PATH --github-ci [--automerge | --controller] [--base BRANCH]
    [--factorylight-sha PIN] [--write | --check]
```

| Option or result | Contract |
| --- | --- |
| `--github-ci` alone | Print a JSON preview of the PR caller. No GitHub authentication or remote write occurs. |
| `--factorylight-sha PIN` | Require a full nonzero 40-character lowercase commit ID. Without it, only non-`--automerge` previews can use a placeholder. |
| `--base BRANCH` | Default `main`. Set the policy base. It does not select a branch or discover the remote default. |
| `--write` | Require the pin. Create missing files only. Preserve matching callers and valid custom policies with the same base and pin. |
| `--check` | Write nothing. Compare caller bytes and validate local profile inputs. Require the pin for a passing result. |
| `--automerge` | Select built-in token reconciliation and version 3 policy. Require the pin even for preview. Reject `--controller`. |
| `--controller` | Legacy App only. Also select the reconciliation caller and merge policy. A new policy starts in `report`, with workflow ID `0` and ownership false. |
| Preview or successful creation | Exit 0 even if `local_ok` is false. Read the report before proceeding. |
| Check | Exit 0 for local consistency. Exit 2 for discrepancies. |
| Invalid options or conflicts | Exit 2. `--write` and `--check` cannot be combined. |

Use this mode at the repository root. Do not combine it with `--project`,
`--github`, `--github-remote` or approval changes.
The generator never creates `.factory/ci.toml` or its cases.
The profile must contain version 1, only the `data` capability, a command array,
a digest-pinned Docker Official Image and a local JSON fixture with 1–32 cases.
Each case must contain exactly `input` and `expected`.
See the [full format and report fields](reference.md#github-ci-onboarding).

Inspect `files`, `profile`, `local_ok`, `possible_ambiguous_workflows` and `rollout`.
`remote` reports unknown permissions, pin availability, workflow identity, protection and rollout readiness.
The CLI inspects local files. It never runs acceptance or proves a hosted workflow works.
The ambiguity scan flags detected mergers, contents writes and FactoryLight references in other workflows.
Legacy exceptions for audited read-only workflows do not apply to `--automerge`. It also flags detected status or check writers.
Unknown actions and external integrations still need human inspection.

Use a clean checkout with exclusive access and a filesystem that supports hard links.
The CLI stages missing files before creating their final names without overwriting files.
Installation and rollback are not atomic. Inspect remaining files after an error or interruption.
Repeating the same command preserves matching files. Never erase custom restrictions to make it pass.
Restore missing callers only in report mode. Select `--automerge` for version 3 or `--controller` for version 1.
For a host policy, use the preview procedure below instead.

### FactoryLight self-adoption

First land the [independent self-check profile and JSON cases](development.md#independent-acceptance-for-this-repository) through review.
This repository stages an inactive policy with the profile. The restoration guard
therefore rejects the generic read-only `--write` above. Do not remove the policy
or install a controller to bypass the guard. In a separate clean clone of the
approved base, preview the caller with the reviewed CLI:

```sh
PIN=1f3f2636f5f88925c73e2a7e299c860ba6990323
factory onboard --repo . --github-ci --base main --factorylight-sha "$PIN"
```

Review `preview[".github/workflows/factorylight-pr.yml"]` and save just that
string at the missing path, preserving its final newline. Compare the diff to the
preview. Run the read-only `--check` above. It checks neither policy nor controller.
Submit just the caller in a separate PR.
Retain Factory CI, advisory development checks and Maintenance. The
[report policy](../.factory/merge.toml) limits suggestions to six changed lines in one
existing documentation or example index. This is not a semantic check on links or prose.
Do not install the privileged workflow in this rehearsal. Require a published, reviewed controller before a separate pilot.
Leave `FACTORYLIGHT_MODE` unset, `workflow_id = 0` and `ownership_confirmed = false`.
Do not provision an App, change settings or require a new check for this rehearsal.
The [live pilot](downstream-pilot.md) belongs in a separate disposable repository.

## Prepare a host-only controller

The unpublished v0.25.0 candidate adds an alternative to the Actions controller.
GitHub Actions still verifies the proposed merge. One Linux manager polls GitHub.com and owns any authorized writes.
No local checkout, issue worker, model or Docker daemon is necessary for ordinary PR polling.
Do not combine controllers. Keep the host App key off GitHub Actions and out of the repository.

For a [minimal ordinary PR](github-delivery.md#minimal-ordinary-pr-example), prepare one repository at a time. Reuse the same persistent Linux service, not its credentials.
For human review only, use read-only App permissions and no local grant. Keep both remote switches at `report`.
If you need only the acceptance check, stop after [read-only verification](#start-with-read-only-verification). You need no manager or host policy.

1. Obtain owner approval for the [host pilot](downstream-pilot.md#host-pilot). Inventory existing writers and required checks first.
2. Follow [read-only verification](#start-with-read-only-verification) **before** installing a policy. Use the reviewed verifier pin, not a local version number.
   Generate only `.github/workflows/factorylight-pr.yml`. Omit both `--controller` and `--automerge` from `factory onboard`.
   If a policy already exists, use the [preview and byte comparison](#factorylight-self-adoption) instead of forcing restoration.
   Require regular `100644` base blobs for `.factory/ci.toml` and its JSON fixture in `.factory/`.
   The verifier-only `--check` does not validate schema 2. Never install `factorylight-reconcile.yml` here.
3. Observe the [workflow ID and check provider](downstream-pilot.md#bind-the-required-check-to-a-real-run).
   Keep strict classic protection, enforced admins, conversation resolution, required reviews and native CI.
   Require the acceptance check **and at least one native CI check** on the head. Bind each unique context to its provider App.
   Permit merge commits. Prohibit bypass, force pushes and branch deletion.
   Stop for unsupported rulesets or merge queues. Do not relax protection.
4. Adapt [ordinary.toml](../examples/host/ordinary.toml), [review.toml](../examples/host/review.toml) or [linked.toml](../examples/host/linked.toml) as `.factory/merge.toml` on the protected default branch.
   These are synthetic, inactive schema 2 examples. Replace every identity, path, reservation and digest.
   Use the [App minimum](github-delivery.md#preflight-and-registration) for each repository. For the review example, require independent approval in branch protection, not just in the policy.
   Match `controller` to the local registration. Use the dedicated App and installation IDs, not the Actions provider ID.
   Permit `ordinary` for normal PRs and `managed` only for [linked issue delivery](github-delivery.md#link-issue-delivery).
5. List **every** other workflow under `native_workflows` (up to 16). Quote each exact path.
   Use the lowercase SHA-256 of the reviewed Git blob, including its final newline.
   Map each required GitHub Actions context except FactoryLight acceptance to its approved `pull_request` workflow.
   For example, place `native_checks = { "Application CI" = ".github/workflows/native.yml" }` before `[native_workflows]`.
   Do not map checks from other Apps. Recommission after a workflow identity changes.
   For example, in a clean clone with the approved base checked out:

```sh
git show HEAD:.github/workflows/native.yml | sha256sum
```

   Confirm the blob exists before trusting the digest. Inspect all triggers, permissions and dependencies independently.
   A digest does not make CI required or prove its behavior. Keep its unique required contexts bound to their Apps.
   Missing, extra, changed or competing workflows block commissioning. The scan also rejects FactoryLight references and detected contents writes in native files.
6. Set `auto_paths` to unique exact paths, not globs. Only edits to existing regular `100644` files qualify.
   Commissioning checks **every** entry, even if the PR does not touch it. Use only `.md`, `.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.css`, `.html`, `.go`, `.rs` or `.java`.
   The [host scope rule](../src/software_factory/host_policy.py) also rejects sensitive names anywhere in the path, including `auth`, `secret` and `worker`, regardless of case.
   For example, neither `src/math.rb` nor `docs/auth.md` qualifies. Remove ineligible entries from the proposed scope, not from the repository.
   Use small limits on file count and additions plus deletions. Manual exclusions and protected paths always win.
   Keep sensitive behavior manual even in allowed files. Reserve externally owned PR numbers in `reserved_prs`.
   The ordinary lane excludes `factory/` branches, delivery markers and PRs from the registered App. Holds and native auto-merge prevent adoption.
7. Stop competing writers. Confirm exclusive ownership before setting `ownership_confirmed = true` through review.
   Keep `mode = "report"` and set the repository variable `FACTORYLIGHT_MODE` to `report`.
   Follow [host registration and commissioning](github-delivery.md#host-pr-manager). Missing remote evidence is not approval.

## Evaluate merging without granting it

This section and [Read and recover](#read-and-recover) describe the **legacy App and schema 1**, not built-in token reconciliation or host management.

Use the [separate pilot](downstream-pilot.md) with approval. The controller
requires classic protection, enforced admins, no bypass, no force pushes,
conversation resolution, disabled deletion, merge commits and app-bound checks.
The v0.21.1 controller requires explicit empty REST user, team and App bypass lists.
The [published v0.21.2 controller](https://github.com/hobrian3/factorylight/releases/tag/v0.21.2)
can use the [exact GitHub branch rule](downstream-pilot.md#prepare-branch-protection)
only when REST omits the field on a personal repository. A null, partial or populated REST field
still blocks eligibility. A local upgrade does not change the controller pin.
Duplicate required check names across attempts
also block. Obtain a new reviewed head instead of repeatedly rerunning a check. Use a plan
supporting these features and selected deployment branches for environments.
Reject unsupported rulesets and queues. Never change a stricter rule for adoption.

**Controller upgrade gate:** do not reuse the read-only example pin here.
The v0.21.0 controller checks its original caller bytes and requests the wrong
Variables permission. Use a separately approved full commit pin for a release
matching the new template. Recreate both callers and the policy pin in a
disposable copy. Review the diff before any installation. Confirm the
[Variables permission limitation](downstream-pilot.md#limit-the-github-app-and-environment).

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
merge requires the expected App slug with a bot identity, tested tree,
ordered parents and branch tip. It does not prove which request caused the merge.
A report dispatch cannot reconcile closed PRs. The operator must do that first.
The controller reserves four requests and more than 120 seconds before a write.
Required check runs must be unique on the head. A required name on the synthetic
merge blocks this proof format. Native checks bind to an App and context, not to
an individual workflow. Protect all producers of those checks.

## Troubleshoot and migrate

| Symptom | Safe next step |
| --- | --- |
| `--check` exits 2 | Inspect `profile`, `files` and `possible_ambiguous_workflows` in the [local report](reference.md#github-ci-onboarding). Confirm the pin and approved base inputs. |
| Verification passes but reconciliation skips | Check the default branch and attempt. An unset mode selects version 3 reports but skips legacy App reconciliation. |
| A green PR remains blocked | Compare the [run, attempt and check identities](downstream-pilot.md#bind-the-required-check-to-a-real-run). Escalate missing evidence to the maintainer. Never weaken protections. |
| Merge result unknown | [Disable and recover](downstream-pilot.md#disable-and-recover) immediately. The repository owner must resolve the outcome before another attempt. |

To migrate to version 3, [disable and reconcile](downstream-pilot.md#disable-and-recover) the previous owner first. Pause host registrations and resolve outstanding grants.
Generate fresh report controls in a disposable copy. Do not change only the policy version or reuse a legacy merge variable.
Retain the old controls and settings for rollback. Restore them together under review with writes disabled. Requalify before transferring ownership.

The v0.21.0 read-only caller remains compatible. The v0.21.2 controller requires a coordinated pin and template change.
Published CLI, upstream workflow pin and embedded verifier version are separate identities.
The reviewed read-only pin above still installs v0.20.0. Do not silently replace any of these pins.
The CLI never overwrites an existing different caller. Keep reconciliation disabled if `--check` fails.
To change pins, disable reconciliation first. Compare freshly generated files in a disposable copy with the installed callers and policy.
Review both callers and `factorylight_sha` together. Preserve custom restrictions. Repeat qualification before enabling writes.
For rollback, restore the reviewed prior versions together or remove only the generated files after coordinating replacement of required checks.
Preserve unrelated workflows, application fixtures and history.
See the [architecture decision](decisions/005-downstream.md) for trust boundaries.
