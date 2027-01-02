# Verify ordinary pull requests

Keep your GitHub Actions CI. Add an independent shipping check and compare a passing PR with a failing PR.
**Start in report mode.** FactoryLight reports which PRs qualify without merging them. Automatic merging is optional.
This tutorial uses unreleased v0.25.0 source.

## Start with read-only verification

Use a clean clone of a disposable personal GitHub.com repository with owner approval. Start a setup branch from current `main`.
This example assumes `.github/workflows/ci.yml` runs a unique `Application CI` job on PRs.
Keep all native workflows and protections. Never overwrite existing files with the sample.
For local practice, the [integer target](../examples/downstream/docs/guides/double.md) already has a profile. Use its paths and cases instead.

### 1. Install the reviewed source outside the target

The latest [published CLI](onboarding.md#installation) is v0.23.0. It is not the CLI for this tutorial.
Use Git, uv and Python 3.12. Start at the target root in a POSIX shell.
Fetch [PR #40](https://github.com/hobrian3/factorylight/pull/40) without running it. Compare the printed SHA with the reviewed revision.

```sh
TOOLS=$(mktemp -d)
git init -q "$TOOLS/factorylight"
git -C "$TOOLS/factorylight" fetch https://github.com/hobrian3/factorylight.git refs/pull/40/head
PIN=$(git -C "$TOOLS/factorylight" rev-parse --verify 'FETCH_HEAD^{commit}')
echo "$PIN"
```

Stop if the fetch fails or the full SHA differs. Never use the target's `HEAD` as the pin.
Review the CLI, reusable workflow and reconciliation action. Install outside the target and keep this shell open:

```sh
(cd "$TOOLS/factorylight" && git checkout --detach "$PIN" && uv sync --locked --no-dev --python 3.12)
export PATH="$TOOLS/factorylight/.venv/bin:$PATH"
factory onboard --help
```

Confirm `--github-ci` and `--automerge`. Keep `--factorylight-sha "$PIN"` on every onboarding command for this source install.

### 2. Preview the proposed files

The [onboarding commands](reference.md#github-ci-onboarding) work offline. They do not run acceptance or change GitHub.
For another default branch, add `--base BRANCH` to each command.

```sh
factory onboard --repo . --github-ci --automerge --factorylight-sha "$PIN"
```

Inspect `preview`, `diff`, `native_workflows` and `possible_ambiguous_workflows`. Confirm the base, pin and every existing CI workflow.
Stop for conflicting callers or competing writers. A workflow hash identifies bytes, not trusted behavior.
Review `native_check_warnings`. Give push and PR jobs distinct names before mapping a required check. FactoryLight leaves existing CI unchanged.
Expect `"local_ok": false` before installation. You do not need a profile yet.

### 3. Create the missing files with `--write`

Use exclusive access and a filesystem that supports hard links.

```sh
factory onboard --repo . --github-ci --automerge --write --factorylight-sha "$PIN"
```

Expect two workflows and a report policy. `--write` never overwrites files or creates acceptance cases.
Inspect partial results after an interruption. Keep both workflows exactly as generated.

<a id="2-protect-the-shipping-rule-first"></a>

### 4. Configure acceptance and the merge policy

The shop charges 500 cents below 5,000 cents and ships free at or above that threshold.
The existing `shipping.py` reads a JSON subtotal in cents and prints a JSON fee. For a disposable example, use this baseline:

```sh
test -e shipping.py || cat > shipping.py <<'PY'
import json
import sys

subtotal = json.load(sys.stdin)
print(0 if subtotal >= 5000 else 500)
PY
```

Add the independent profile and cases on the same setup branch. Confirm the Linux amd64 Docker Official Image digest before adoption.
These public examples contain no secrets. The expected fees come from the shop rule, not the implementation.

```sh
mkdir -p .factory
(
set -eC
cat > .factory/ci.toml <<'TOML'
version = 1

[harness]
capabilities = ["data"]

[harness.data]
image = "docker.io/library/python@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd"
command = ["python", "-I", "-B", "shipping.py"]
cases = "cases.json"
TOML
cat > .factory/cases.json <<'JSON'
[
  {"input": 4999, "expected": 500},
  {"input": 5000, "expected": 0},
  {"input": 5001, "expected": 0}
]
JSON
)
```

For later PRs, the verifier reads the profile and cases from **base** and tests the proposed merge in Docker.
Changing the PR's expected results cannot change that run. Three cases do not prove the rest of the application correct.

<a id="3-preview-write-and-check-the-setup-pr"></a>

#### Review the protected policy

In `.factory/merge.toml`, **replace** the corresponding fields with these values. Retain version 3, `base`, `factorylight_sha` and the generated `native_workflows` hashes.

```toml
mode = "report"
auto_paths = ["shipping.py"]
trusted_authors = ["@owner"]
native_checks = { "Application CI" = ".github/workflows/ci.yml" }
hold_labels = ["hold", "factory-hold"]
max_files = 1
max_changed_lines = 12
```

Adapt `native_checks` to every actual required native context and its workflow path. Exclude FactoryLight acceptance.
Review dependencies as well as workflow bytes. Do not enter repository or workflow IDs.
The generated path and author lists start empty. Use exact existing paths and positive numeric GitHub user IDs or `"@owner"`.
The author is the PR opener, not everyone who can write to the branch.

### 5. Validate the setup locally with `--check`

```sh
factory onboard --repo . --github-ci --automerge --check --factorylight-sha "$PIN"
```

Expect exit 0 and `"local_ok": true`. Missing cases or modified callers cause exit 2. Inspect `profile`, `files` and any `policy_error` or `native_check_warnings` before continuing.
Local validation checks file consistency, not acceptance results or eligibility. `remote` remains unknown.

### 6. Commit the generated files and acceptance inputs

Review and commit these files together on the setup branch:

- `.github/workflows/factorylight-pr.yml` and `.github/workflows/factorylight-reconcile.yml`
- `.factory/merge.toml`, `.factory/ci.toml` and `.factory/cases.json`
- `shipping.py` if you added the sample baseline

Keep `FACTORYLIGHT_MODE` unset or `report`. Land the setup PR through independent review and existing CI.
Do not require the new check yet. The setup PR cannot verify itself against cases missing from `main`.

## Report with the built-in token

<a id="4-configure-github-after-the-setup-pr-lands"></a>

### 7. Configure GitHub for reports

With owner approval, allow pinned external workflows and actions, GitHub-hosted Linux runners with Docker, and merge commits.
Hosted jobs can incur charges. Use only `GITHUB_TOKEN`. No PAT, App key, environment secret or repository-wide write default is necessary.
The verifier requests `contents: read`. Reports read Actions, checks, contents, pull requests and statuses.
Only the merge job requests write access to contents and statuses.

Avoid duplicate required checks. If both `push` and `pull_request` run on a feature branch, give their jobs distinct names.
Keep the required PR job unique. Review any workflow changes and update the policy hashes through review. Repeat step 5.

In **Settings → Rules → Rulesets**, review the proposed rules with the owner. Wait for real check names before adding required checks.
This example uses one active repository branch ruleset targeting only `main` with exactly four rules:

- Restrict deletions.
- Block force pushes.
- Require a PR, resolved conversations and an explicit approval count. Allow merge commits. Dismiss stale approvals for positive counts.
- Require status checks from GitHub Actions: `Application CI` and `verify / FactoryLight acceptance` for this example. Require an up-to-date branch. Enforce checks on creation, too.

Do not require reconciliation itself. Grant no bypass. Use zero approvals only if you trust all branch writers and require neither code-owner nor last-push approval.
Never weaken existing protections. For incompatible rules, organizations, merge queues or missing evidence, stay in report mode.
See [compatibility and classic protection](downstream-pilot.md#built-in-token-compatibility).

<a id="5-compare-a-passing-pr-with-a-blocked-change"></a>

### 8. Compare passing and failing PRs in report mode

**Passing PR.** From current `main`, have the owner open a ready, same-repository PR on `simplify-shipping`. Change only `shipping.py`:

```diff
-print(0 if subtotal >= 5000 else 500)
+print(500 if subtotal < 5000 else 0)
```

Confirm the actual job names and producers. Apply the reviewed rules from step 7 with owner approval.
Wait for native CI, acceptance and all required approvals. Have the owner dispatch a fresh **FactoryLight reconciliation** report on `main`.
Inspect the summary for this PR and current head. Expect `eligible` with no write.
Add `hold` and expect `human_review` on reassessment, even with green checks. Close the trial PR without merging.

**Failing PR.** In a separate PR from `main`, replace `>=` with `>` instead.
The 5,000-cent case must fail because the fee becomes 500. Inspect acceptance and the report, then close the failing PR.
Never edit the cases to clear it.

Completion of **FactoryLight PR** triggers reconciliation. Scheduled sweeps revisit late checks and reviews. GitHub can delay runs.
A green sweep does not mean every PR qualifies. Inspect each decision. Refresh stale branches and obtain fresh checks and approvals.
Review changed CI hashes and [duplicate check evidence](downstream-pilot.md#built-in-token-compatibility) before proceeding.

<a id="6-opt-in-only-for-an-approved-trial"></a>

### 9. Enable automatic merging only with owner approval

**Stop in report mode unless the owner approves activation.** Confirm [repository compatibility](downstream-pilot.md#built-in-token-compatibility). The maintainer guide's fault and recovery experiments are not onboarding steps.
GitHub can suppress workflows triggered by a token-generated push or PR event. Do not activate if required post-merge work depends on those events.
Exclude competing mergers, native auto-merge and watcher deliveries. Review all open PRs because the switch applies repository-wide.

Set `FACTORYLIGHT_MODE` to `report` if unset. In a separate policy PR, change only `mode = "report"` to `mode = "merge"`.
This asserts exclusive ownership and compatible post-merge behavior. Repeat step 5. Land the policy through normal review.
Only then set **Settings → Secrets and variables → Actions → Variables** → `FACTORYLIGHT_MODE` to `merge`.

### 10. Open ordinary PRs

Open a fresh owner PR from updated `main` with the passing one-line change. Use no hold label.
Obtain required checks and approvals. You need no per-PR enrollment or native auto-merge button.
Inspect the summary, PR and landed commit. Verify the tested tree and ordered base and head parents.
Do not count a submitted request as a merge. Keep changes outside the approved policy under manual review.

### Disable writes

Set `FACTORYLIGHT_MODE=report` first. Cancel active runs. Resolve any outstanding request below before restoring `mode = "report"` through review.
Keep native CI, acceptance and protection intact. Coordinate replacement checks before removing any required workflow.
For a local rehearsal, leave the shell and remove only the temporary tools directory you created.

### Recover an asynchronous merge

The version 3 design uses `merge-async` for a direct merge of the verified head with `bypass_rules: false`.
It does not enable native auto-merge or use a merge queue. The head guard does not lock the base, labels or policy.
A hold observed before submission stops the write. After submission, a hold, a mode change or job cancellation cannot recall the request.

1. Keep report mode. Inspect the run summary and the PR head's commit statuses. An attempt receipt does not prove submission or success.
2. Inspect the UUID in the head statuses. The controller indexes attempts and terminal results on the oldest commit in the protected caller’s file history. This also covers closed PRs. Preserve that history. If the history or status list exceeds the pagination limit, stop for operator review.
   Only the trusted merge job can [read the result](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps#repository-permissions-for-contents). Reports inspect receipts without polling. The job polls immediately and after 1, 2 and 4 seconds. A later run resumes unresolved requests. GitHub [expires results](https://docs.github.com/en/rest/pulls/pulls#get-the-result-of-an-asynchronous-merge) 24 hours after the last update.
3. Compare the result with the PR, ordered merge parents, tested tree and base history. Treat HTTP `200` or `409` on submission as external, not FactoryLight merge credit.
4. If the UUID is missing or the evidence conflicts, stop and ask the owner to reconcile GitHub history. Never delete receipts or resubmit blindly.
5. Only after confirming that no request remains pending and no merge occurred, consider a new reviewed head. Do not retry the reserved head.

An unresolved reservation holds that PR, not the whole repository. The summary can show `uncertain` even when the sweep succeeds. Inspect each decision. The controller can pass an interrupted merge job only after it verifies the same caller, an earlier successful run and the recovery index. If that history is missing or the caller pin changes, inspect prior writes. Start a new chain with a successful owner dispatch in report mode.

---

**Appendix — historical procedures only.** Stop here for the built-in token path.

## Historical read-only installation and legacy App

The remaining procedures cover earlier releases and this repository's rehearsal. They do not configure version 3.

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

4. [Confirm the published v0.21.0 read-only pin](downstream-pilot.md#verify-the-published-pin).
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

### Offline command contract

These options describe the historical verifier and version 1 App. See the [current CLI contract](reference.md#github-ci-onboarding) for `--automerge`.

```text
factory onboard --repo PATH --github-ci [--controller] [--base BRANCH]
    [--factorylight-sha PIN] [--write | --check]
```

| Option or result | Contract |
| --- | --- |
| `--github-ci` alone | Print a JSON preview of the PR caller. No GitHub authentication or remote write occurs. |
| `--factorylight-sha PIN` | Require a full nonzero 40-character lowercase commit ID. Without it, preview contains a placeholder. |
| `--base BRANCH` | Default `main`. Set the policy base. It does not select a branch or discover the remote default. |
| `--write` | Require the pin. Create missing files only. Preserve matching callers and valid custom policies with the same base and pin. |
| `--check` | Write nothing. Compare caller bytes and validate local profile inputs. Require the pin for a passing result. |
| `--controller` | Also select the reconciliation caller and merge policy. A new policy starts in `report`, with workflow ID `0` and ownership false. |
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
Only exact audited read-only workflow bytes bypass that scan.
Unknown actions and external integrations still need human inspection.

Use a clean checkout with exclusive access and a filesystem that supports hard links.
The CLI stages missing files before creating their final names without overwriting files.
Installation and rollback are not atomic. Inspect remaining files after an error or interruption.
Repeating the same command preserves matching files. Never erase custom restrictions to make it pass.
A missing PR caller beside a controller or policy requires `--controller` and a reviewed report policy.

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

## Evaluate merging without granting it

The following sections apply to the legacy App only. Use the [separate pilot](downstream-pilot.md) with approval. The controller
requires classic protection, enforced admins, no bypass, no force pushes,
conversation resolution, disabled deletion, merge commits and app-bound checks.
The v0.21.1 controller requires explicit empty REST user, team and App bypass lists.
The [published v0.21.2 controller](https://github.com/hobrian3/factorylight/releases/tag/v0.21.2)
can use the [exact GitHub branch rule](downstream-pilot.md#prepare-branch-protection)
only when REST omits the field on a personal repository. A null, partial or populated REST field
still blocks eligibility. A local upgrade does not change the controller pin.
In that historical controller, duplicate required check names across attempts also block. Obtain a new reviewed head instead of repeatedly rerunning a check. Use a plan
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
| Verification passes but reconciliation skips | Check the default branch and repository variable. An unset mode deliberately skips the job. Do not enable it to test installation. |
| A green PR remains blocked | Compare the [run, attempt and check identities](downstream-pilot.md#bind-the-required-check-to-a-real-run). Escalate missing evidence to the maintainer. Never weaken protections. |
| Merge result unknown | [Disable and recover](downstream-pilot.md#disable-and-recover) immediately. The repository owner must resolve the outcome before another attempt. |

The v0.21.0 read-only caller remains compatible. The v0.21.2 controller requires a coordinated pin and template change.
Published CLI, upstream workflow pin and embedded verifier version are separate identities.
The reviewed read-only pin above still installs v0.20.0. Do not silently replace any of these pins.
The CLI never overwrites an existing different caller. Keep reconciliation disabled if `--check` fails.
To change pins, disable reconciliation first. Compare freshly generated files in a disposable copy with the installed callers and policy.
Review both callers and `factorylight_sha` together. Preserve custom restrictions. Repeat qualification before enabling writes.
For rollback, restore the reviewed prior versions together or remove only the generated files after coordinating replacement of required checks.
Preserve unrelated workflows, application fixtures and history.
See the [architecture decision](decisions/005-downstream.md) for trust boundaries.
