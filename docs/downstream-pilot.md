# Qualify downstream verification and merging on GitHub

**Qualification blocked. No live cases or approvals recorded in this plan.**
For ordinary read-only PR CI, use [the downstream guide](downstream.md).
This separate pilot qualifies remote enforcement, controller permissions and recovery.
Publication of v0.21.2 does not establish those results.
A previously recorded lookup for `hobrian3/software-factory-pilot` returned HTTP 404.
That historical response does not distinguish a missing repository from restricted access.
Ask the owner to confirm its identity, access and disposable status. Do not create it or assume permission.
Obtain separate approval before substituting any repository. Do not
use FactoryLight itself, a production repository or a repository with deployments.
Use synthetic changes and no live models. The pilot tests GitHub enforcement,
not just the local decision logic.

## Built-in token pilot

**First choice for ordinary PR reports, not qualified for live use.** The version 3 candidate is unpublished.
Use a disposable personal GitHub.com repository. Follow [scope and stop conditions](#agree-on-scope-and-stop-conditions) before any change.
Do not grant an App key, a PAT or a local manager to compensate for missing job-token access.

**Live limitation:** The [read-only probe](https://github.com/hobrian3/factorylight-pilot-a/actions/runs/53181664697/job/164686560940) used `pull_request` with the report permissions.
It confirmed PR review visibility and an empty active ruleset response. It could not confirm even the classic rule ID, required check sources or empty bypass lists.
The probe did not run the default-branch controller or attempt a write. Keep verification active. Do not enable merging without affirmative evidence from the trusted job.

1. After publication, [generate and review both callers and the report policy](downstream.md#report-with-the-built-in-token).
   Leave `FACTORYLIGHT_MODE` unset. Protect the default branch, policy, verifier inputs and workflow files.
   Confirm a new default-branch dispatch selects only `report` and grants no writes. Compare the discovered IDs with repository and workflow metadata.
2. [Bind the real acceptance check](#bind-the-required-check-to-a-real-run). Keep native checks. Confirm a deliberate failure blocks integration.
   Pin the discovered IDs and [review the version 3 fields](downstream.md#review-the-protected-policy). Repeat the report with current evidence.
   Never accept a `workflow_run` conclusion as proof of a PR's current head or base. Do not import PR caches or artifacts.
3. Verify all evidence in the matrix below with the actual job token. Record actor, SHA, run, attempt, permissions, decision and reason privately.
   Test a trusted, in-scope PR and negative controls: untrusted author, held PR, changed workflow, failed native check and stale base.
   Expect no writes in reports. Require a hold for missing evidence. Stop if the token cannot read every required field.
4. Confirm that the repository permits standing authority before considering activation. Otherwise remain in report mode.
   Isolate one approved test PR. Obtain approval for the exact revision and settings. Review `mode = "merge"` on the protected base first.
   Set `vars.FACTORYLIGHT_MODE` through the repository variable `FACTORYLIGHT_MODE=merge` last. This selects a write-capable job for eligible runs across the repository.
   Confirm only the intended PR merges. Check the recorded receipt, actual merged commit and follow-up CI. [Disable and recover](#disable-and-recover) after the trial.

### Built-in token compatibility

| Evidence | Required observation or stop condition |
| --- | --- |
| [Job permissions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#permissions) | Report reads actions, checks, contents, pull requests, statuses and issues. Merge changes only contents and statuses to write. Verify effective permissions, not just YAML. |
| [Classic rule](https://docs.github.com/en/graphql/reference/branches) | Require the current repository ID, personal owner, exact branch pattern, ref and tip. Enforce admins, PR reviews, conversation resolution and strict checks. Block deletion and force pushes. |
| Review and bypass evidence | Require explicit review count and settings, including stale, code-owner and last-push rules. Require complete empty `bypassPullRequestAllowances` and `bypassForcePushAllowances`. Reject GraphQL errors, missing fields, nulls or incomplete pages. |
| Required CI | Require unique contexts bound to GitHub Actions (App ID `15368`). Match every required native check to a reviewed active workflow and its exact run. Keep unsupported providers and use manual merging instead. |
| [Rulesets](https://docs.github.com/en/rest/repos/rules) | Require no applicable branch rulesets or merge queue. Do not remove protections to qualify. |
| [REST protection](https://docs.github.com/en/rest/branches/branch-protection#get-branch-protection) | Requires Administration read, not a selectable workflow permission. The candidate requires current GraphQL evidence instead. Complete token visibility remains unverified. |
| [Merge request](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request) | `contents: write` permits a request subject to GitHub enforcement. The request guards the head SHA, not the base. Stop on concurrent retargets or uncertain outcomes. |
| [Token-generated events](https://docs.github.com/en/actions/concepts/security/github_token) | Do not expect `push` or PR `closed` workflows after a token merge. Verify a separately authorized follow-up on the exact merged SHA before confirming compatibility. Never infer release readiness from PR CI. |

## Host pilot

**Planned, not executed.** Use this track instead of the Actions controller for the unpublished v0.25.0 host candidate.
Use two separately approved disposable repositories with different Apps, installations and keys under one Linux user.
Apply the [scope and stop conditions](#agree-on-scope-and-stop-conditions). Back up private state and remote settings before changes.
Follow [host-only setup](downstream.md#prepare-a-host-only-controller) and [registration](github-delivery.md#host-pr-manager).
Do not provision an Actions merge environment, dispatch a controller or put an App secret in Actions.

| Trial | Required observation before proceeding |
| --- | --- |
| Report only | Commission both paused targets. Match real runs to the [check proof](#bind-the-required-check-to-a-real-run). Compare all decisions with independent review. Verify no remote mutation, including for an eligible PR. |
| Incorrect authority | Test a mismatched repository ID, wrong installation, missing regular `.factory/ci.toml`, acceptance alone, changed native workflow and unconfirmed ownership separately. Require refusal or a block, never fallback credentials. Restore each reviewed input. |
| Scope and evidence | Test a draft, fork, hold, reserved branch, changed base, failed native CI, duplicate check, missing review and excess line count. Require no merge. Correct one cause at a time and check fresh evidence. |
| Service and handoff | Verify startup, pause, restart, logout and reboot under the approved account. Simulate one unavailable target. Confirm the peer progresses. Transfer only after draining and reconciling the old owner. |
| Grants | With separate approval for each live action, check expiry, revocation and out-of-scope refusals. Verify a narrow ordinary merge with unchanged protections. Confirm the actual bot, head, ordered parents, tested tree and default branch tip. |
| Linked delivery | Use a separately approved pinned issue and trusted verification. Check each managed action with its permission omitted first. Verify receipts and that ordinary polling does not adopt the PR. Mark unavailable agent or delivery cases unexecuted. |
| Lost reply | First rehearse with simulated transport. Test interruption before submission and after server acceptance. Require one durable pending attempt, no repeat submission and independent readback after restart. |

For a lost merge reply, [pause and revoke](github-delivery.md#revoke-and-transfer-ownership). Save the attempt ID, grant, repository, PR, base, head and tested tree privately.
Inspect GitHub independently. Run `factory manager reconcile "$TARGET"` with approved read access. It never retries the merge.
Compare a returned commit with the PR, bot, branch tip, ordered parents and tested tree.
`closed_unmerged` and `external_merge` are distinct outcomes, not host successes. `idle` only means no pending attempt.
An open PR, inaccessible evidence or inconsistent readback can leave `uncertain`. Keep writes frozen. Escalate to the owner.
Never clear the registry, change the head or repeat a request to resolve uncertainty.
For lost object, branch or PR creation replies, inspect [issue receipts](github-delivery.md#pause-and-recovery) and remote state separately.

Record expected and actual outcomes, latency, API limits, decisions and missed or incorrect classifications privately per repository.
Stop on any unexplained write, missed veto or cross-target access. Revoke grants, restore settings through review and retire pilot credentials.
Keep the original state for rollback. Do not infer production readiness from offline tests or another repository's result.

The scope, pin and verification steps below also apply to the built-in pilot. The App-specific procedures use schema 1.

## Agree on scope and stop conditions

Record the repository ID, owner, protected default branch, starting commit,
operator, independent reviewer, time window and recovery owner in private state.
Save the original workflows, policy, required checks, protections, App grants
and environment settings without secret values. Inventory open PRs and other
mergers, including the [issue watcher](github-delivery.md).

Obtain direct operator approval for each remote change. Confirm the repository,
target and reviewed revision before each push, PR creation or update and merge.
Approve settings, App access, fault tests and rollback separately. For a controller
merge, authorize the exact test PR and current revision before enabling that
opportunity. Isolate it from other eligible PRs. Stop on any change of scope,
revision or authority. Neither a green check nor this plan grants permission.

Stop if evidence is missing, another merger could act, a secret becomes visible,
or GitHub permits a prohibited merge. [Disable the controller](#disable-and-recover)
before investigation. Keep all existing checks and reviews.

## Verify the published pin

None of the following historical pins supplies version 3. Wait for a matching release before [built-in token setup](downstream.md#report-with-the-built-in-token).

1. Confirm the selected `hobrian3/factorylight` tag against its release record and reviewed commit:
   - `v0.21.0`: `1f3f2636f5f88925c73e2a7e299c860ba6990323` (existing read-only example).
   - `v0.21.1`: `265cee690d0b55196b8fbd52437c5941bb513234` (historical published controller).
   - `v0.21.2`: `79b132eadb2edc2fb546e93b0c243078a550422c` (published 2026-12-30, requires separate approval for use).
   Publication is confirmed by the [release record](https://github.com/hobrian3/factorylight/releases/tag/v0.21.2)
   and [tag reference](https://api.github.com/repos/hobrian3/factorylight/git/ref/tags/v0.21.2).
   Preserve installed reviewed pins until a coordinated migration is approved.
2. Read `GET /repos/hobrian3/factorylight/git/ref/tags/TAG`. For each `tag`
   object, read `GET /repos/hobrian3/factorylight/git/tags/OBJECT_SHA` and
   follow its `object`. Require a final `commit` and an exact 40-hex match
   with the approved commit. Do not pin an annotated tag object.
3. Confirm that commit belongs to the upstream protected history and passed
   release checks. Inspect `.github/workflows/verify-downstream.yml`,
   `.github/actions/reconcile/action.yml` and their dependencies at that commit.
   Check the verifier archive digest against the published v0.20.0 checksum.
   Stop on a missing file or mismatch.
4. Replace `SHA` below with that lowercase commit ID. Never substitute a branch, tag, PR head,
   guessed future SHA or the commit of a different verifier release.

## Install verification first

Use a trusted CLI with reviewed caller templates in a clean local copy of the approved base. Confirm
`factory onboard --help` lists the options. Use `--base BRANCH` if the default
branch is not `main`. First establish `.factory/ci.toml` and its approved JSON
data cases on the protected base. Check the image digest and trusted command.
The caller generator does not install this profile. Preview without `--write`. Then
review the local files from this command before any publication:

```sh
factory onboard --github-ci --repo . --factorylight-sha SHA --write
```

Check that **FactoryLight PR** has job `verify` calling
`hobrian3/factorylight/.github/workflows/verify-downstream.yml@SHA`.
Keep PR permissions read-only. Never pass App credentials, inherited secrets
or a write token to verification. Never run PR code on the host. Review the
trusted base checks and confirm an intentional regression fails. Land the
caller through normal review before collecting its identity.

### Bind the required check to a real run

Use an approved same-repository test PR. Read these REST paths under
`/repos/OWNER/REPO/` in the **pilot**, not upstream. Follow pagination.

1. Read `actions/workflows/factorylight-pr.yml` by the protected caller's filename.
   Verify its path, active state, name and exact contents at the base commit.
   Record its numeric `id` as `workflow_id`. Zero is unresolved. Do not use
   the reusable workflow ID, a run ID or a check ID.
2. Read `pulls/N` and the current base ref. Record `BASE` and `HEAD`. Read
   `git/ref/pull/N/merge` and verify `git/commits/MERGE` has those parents
   in that order. `MERGE` is the temporary test commit, not the landed commit.
   Wait for fresh evidence if any ref moves or the test merge is absent.
3. Read `actions/runs/RUN_ID`. Match the repository, `pull_request` event,
   PR, head, path and `workflow_id`. Check `referenced_workflows` for the
   single object with `path` equal to
   `hobrian3/factorylight/.github/workflows/verify-downstream.yml@SHA` and
   `sha` equal to the pin. The only optional field is `ref`, also equal to the pin.
4. Read `actions/runs/RUN_ID/attempts/ATTEMPT/jobs` for the current attempt.
   Require a completed successful run with exactly one successful job. Check
   that the final non-post step is the only marker. Require success and the name
   exactly `FactoryLight verified BASE HEAD MERGE`. Substitute the three full
   40-hex IDs with single ASCII spaces. Do not accept log text or a skipped step.
5. Match the job's `check_run_url` to `check-runs/CHECK_ID` in this repository.
   Confirm the head, suite, success, exact `check_name` of
   `verify / FactoryLight acceptance` and GitHub Actions provider `app.id`
   (`actions_app_id`, expected `15368`). This is **not** the merger App ID.
   Stop on a discrepancy or duplicate identity. Do not trust a display name alone.
6. Record that context and GitHub Actions source for the enforcement step
   below. Do not require the new check before bootstrap changes are complete.
   The verifier uses the approved base inputs. The controller escalates changes
   under `.github` and `.factory`. Review these separately.
   Never bypass existing protections. Stop if no approved maintenance path exists.

### Prepare branch protection

Require PRs and **Require branches to be up to date before merging**. Enforce the
rules for administrators too. Verify no App, user or team can bypass them.
Block force pushes and deletion. Preserve other CI and review requirements.
Do not use a merge queue with the synchronous merge endpoint.

For built-in Actions, use the [version 3 evidence matrix](#built-in-token-compatibility). The following fallback applies only to the legacy App.

The v0.21.1 controller blocks eligibility if REST omits
`bypass_pull_request_allowances`, even on a personal repository.
The published v0.21.2 controller adds the GraphQL check for that omission.
This release does not qualify the pilot App's actual access.
Never use this check for a null, partial or populated REST field.
In report mode, confirm the dedicated App can read the exact base ref's
`branchProtectionRule`. Compare `branch_rule_id` with the effective rule ID.
Check the repository ID, branch, current base SHA, exact pattern and matching
review settings. Require complete empty `bypassPullRequestAllowances` and
`bypassForcePushAllowances` connections. A wildcard rule, partial response or
permission error blocks this path. A change to the rule ID, validated review
settings or required check bindings stops the final merge check.
The owner's API response cannot substitute for the App's proof. If the App
cannot read the evidence, keep merging disabled. Do not broaden its permissions.

## Add the controller in report mode

**Legacy App only.** For version 3, use the [built-in token pilot](#built-in-token-pilot) instead.
Stop before provisioning until the released controller matches the reviewed caller.
The v0.21.0 pin above is for read-only verification. It does not match the
current controller template. The published v0.21.2 pin is available for separate review.
Use an approved matching pin for both callers and policy.
A local CLI upgrade cannot change the running action.
Begin with read-only App grants and report mode only.
Do not enable merge mode as an installation test.

Preview the controller variant in a clean copy. If existing files conflict,
compare the output in a separate disposable copy. Never overwrite local edits.

```sh
factory onboard --github-ci --repo . --controller --base main --factorylight-sha SHA
factory onboard --github-ci --repo . --controller --base main --factorylight-sha SHA --write
factory onboard --github-ci --repo . --controller --base main --factorylight-sha SHA --check
```

Compare `.github/workflows/factorylight-pr.yml` and
`.github/workflows/factorylight-reconcile.yml` byte for byte with the trusted templates. **FactoryLight
reconciliation** must use `hobrian3/factorylight/.github/actions/reconcile@SHA`
and pass the same `pin`. Review `.factory/merge.toml` on the protected base:

- Use `version = 1`, `mode = "report"`, the exact `base`, `factorylight_sha`
  and observed `workflow_id`, `check_name` and `actions_app_id`.
- Restrict `auto_paths` to the synthetic low-risk case. Review `manual_paths`,
  `hold_labels`, `max_files` and `max_changed_lines`. Keep sensitive files
  outside automatic scope. Reserve unrelated and watcher-owned PR numbers
  in `reserved_prs`. Stop competing automation and native auto-merge. Set
  `ownership_confirmed = true` only after the owner verifies exclusive control.

### Limit the GitHub App and environment

With approval, register a dedicated GitHub App. Disable webhooks. Request only the report grants below.
Install it with **Only select repositories** and select only the approved pilot repository.
Restrict installation tokens to that repository. Verify the installation's
actual grants and the issued token scope without printing tokens. Do not use
an owner-wide installation, PAT, personal credentials or bypass privileges.

| Repository permission | Report | Merge | Purpose |
| --- | --- | --- | --- |
| Metadata | Read | Read | Repository identity and reviewer permission |
| Pull requests | Read | Read | PR state and file list |
| Actions | Read | Read | Caller, run, attempt, jobs, environment and deployment branch policy |
| Checks | Read | Read | Check identity and conclusion |
| Commit statuses | Read | Read | Detect required name collisions |
| Administration | Read | Read | Branch protection |
| Variables | Read | Read | Repository mode readback (`actions_variables`) |
| Contents | Read | Read and write | Trusted files, refs and merge request |
| All other permissions | None | None | No workflow, secret or settings writes |

**Unqualified permission:** the [pinned action](https://github.com/actions/create-github-app-token/blob/acaece7d8da19e4b5d04e168913c70a76932682e/lib/get-permissions-from-inputs.js)
parses `permission-actions-variables: read` as `actions_variables: read`.
Its manifest omits that key. The runner can warn. The original `permission-variables`
requested a different key. Stop unless a separately approved read-only trial
confirms the exact token scope and mode readback. Never inherit all grants or skip readback.

Contents write is broader than merge permission. Keep the App read-only until
report results and protections pass. Do not rely on a mode string to contain
a write-capable private key.

Create the `factorylight-merge` environment **before**
adding credentials. Under **Selected branches and tags**, allow only one exact
branch rule for the protected default branch. No tags, wildcards, PR refs or
other branches. Check the environment and its `deployment-branch-policies`
through the API. Restrict who can edit workflows, the environment and its rules.
A branch rule alone does not restrict which workflow can request credentials.
Review every workflow that can run on that ref. Preserve required reviewers
and prevent self-approval and administrator bypass where available.

Generate a private key for the App. Store `FACTORYLIGHT_APP_PRIVATE_KEY` only as an environment secret.
Set the repository variable `FACTORYLIGHT_APP_CLIENT_ID` to the dedicated App's client ID, not its installation ID. Set the
repository variable `FACTORYLIGHT_MODE` to `report`. Do not shadow either
variable at another scope. Never place the key in a variable, repository secret,
artifact or log. Supply the short-lived installation token as `GH_TOKEN` only
to the trusted controller. Do not consume PR code, caches or artifacts there.
Test a disallowed ref without secrets before provisioning the key. Stop if
protection is unavailable or if another workflow could obtain the key.

## Run the trial and measure it

These steps use the legacy App and version 1 policy.

1. Land report mode through review. Inspect any interrupted controller runs.
   Start with an approved new manual dispatch in report mode on the default
   branch. Never rerun an older controller attempt. Confirm
   that the controller did not change any PR or ref. Record protection gaps.
2. With separate approval, disable reconciliation and stage `mode = "merge"`
   in the reviewed policy while the App remains read-only. Keep the repository
   variable at `report`. Complete all bootstrap changes before enforcement.
3. Require the observed check from GitHub Actions with strict protection.
   Confirm that GitHub blocks the failing control. Enable reconciliation in
   report mode only. Compare decisions with independent GitHub evidence.
   If a mode mismatch blocks reporting, stop. Never bypass the check.
4. Only after a successful report trial, isolate the approved test. Obtain
   separate authorization for Contents write and `FACTORYLIGHT_MODE=merge`.
   Recheck current revisions, permissions and protections before each live
   case. Never relax a control to force progress.

| Planned case | Required observation |
| --- | --- |
| Ordinary, small allowed change | Report identifies eligibility without a write. Merge mode lands the approved head once after all checks and reviews pass. Verify the resulting base commit and actor. |
| Failed CI | Break a synthetic requirement. Confirm GitHub blocks the PR and the controller leaves it open. Require fresh success after repair. |
| Sensitive change | Change a manual-only fixture or apply a hold label. Even with green CI, require human review and no controller merge. |
| Stale concurrent work | Verify two PRs on one base. Advance the base with the approved first PR. The second must not land on old evidence. Repeat with a changed head. |
| Later progress | Leave a held PR open. Confirm a later independent approved PR can progress. Refresh the stale PR and require new evidence and approval. |
| Missing authority or evidence | Withhold access or omit the workflow ID in a disposable report test. Require no merge. Never grant bypass to repair it. |
| Lost merge response | Use an isolated fault simulation unless separately authorized and safe. Exercise both accepted and unaccepted requests. Require reconciliation before any retry and no duplicate merge. |

For each case record expected versus actual outcome, PR and run URLs, attempt,
check ID, policy revision, pin, three input SHAs, approvals, actor and resulting
commit. Record UTC times for opening, checks, eligibility, first decision and
merge or hold. Measure time to decision and merge, waiting cycles, retries,
manual interventions, runner minutes and recovery time. Compare these with a
manual baseline on equivalent changes. Count eligible, merged, held, failed,
stale, blocked and uncertain decisions separately from unique PRs. Count missed
holds, unauthorized merges and duplicates. Require zero of each. Record sample
sizes, unresolved cases and reasons. Separate simulated, live and unexecuted
cases. Never claim live qualification from fixtures or a green workflow alone.

## Disable and recover

**Version 3:** Disable **FactoryLight reconciliation** first. Cancel queued and active runs. Wait for termination.
Inspect run summaries, `factorylight/attempt-<PR>` commit statuses on the head, PR state and base history. Follow step 2 below for lost replies.
Never require the reservation status as CI. Never replay a reserved head, even after cancellation.
The operator must resolve uncertainty first. Only a new reviewed head with fresh evidence can qualify for another attempt.
Restore `mode = "report"` through protected review. Reset `FACTORYLIGHT_MODE` to `report` or remove it.
The variable alone does not revoke a running job's token. Cancellation cannot undo a merge.
Keep verification and required checks active. Preserve evidence and resolve every uncertainty before the personal repository owner dispatches a new report. A different dispatcher, incomplete reads or a blocked recovery sweep cannot reset the chain. The report checks a bounded batch, not every previous write. The owner must independently reconcile each interrupted attempt. A reset never clears the same-head reservation.
For full rollback, [restore the previous controls together](downstream.md#troubleshoot-and-migrate) with writes disabled.

**Legacy App:**

1. Disable **FactoryLight reconciliation** in Actions. Set the repository
   variable `FACTORYLIGHT_MODE` to `report`. Cancel queued and active
   runs. Suspend the App installation and revoke outstanding access. Rotate
   exposed keys. Keep verification and required checks active. Cancellation
   does not undo an accepted merge.
2. For a lost response, inspect `pulls/N`, `pulls/N/merge`, base history,
   merged commit and actor. Compare the approved head, timestamps and run
   evidence. A timeout is not a rejection. Do not replay the request. If the
   result remains uncertain, keep writes disabled and escalate to the owner.
3. If unmerged, resolve the cause and recheck current refs, CI, policy and
   approval before a fresh decision. The merge API guards the head SHA, not
   the base SHA or target branch. Prevent competing retargets during the trial.
   Never substitute a client check for strict server protection.
4. Restore read-only grants through review. After resolving every uncertain
   operation, resume with an approved **new** manual report dispatch. Automatic
   runs require a successful predecessor. Verify the protected caller, prior
   job and controller summary before considering renewed write authority.
   For full rollback,
   remove controller credentials and installation. Restore the prior policy
   and callers through an approved PR only if the maintenance path permits it.
   Otherwise leave the controller disabled and escalate. Coordinate changes first
   so no required check disappears or loses equivalent protection. Revert an
   unwanted merge through a separate reviewed PR, never a history rewrite.
5. Verify the final base, checks, environment, App access and absence of new
   controller writes against the baseline. Record residual risks. Require new
   approval before reactivation.

## GitHub references

- [Secure use](https://docs.github.com/en/actions/reference/security/secure-use), [Git references](https://docs.github.com/en/rest/git/refs) and [annotated tags](https://docs.github.com/en/rest/git/tags)
- [Workflows](https://docs.github.com/en/rest/actions/workflows), [runs](https://docs.github.com/en/rest/actions/workflow-runs), [jobs](https://docs.github.com/en/rest/actions/workflow-jobs) and [check runs](https://docs.github.com/en/rest/checks/runs)
- [App permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps), [installation token scope](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) and [environment rules](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- [Protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) and [merge API](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request)
