# Deliver GitHub issues

Start with the read-only inbox. To delegate work, [configure the runner](#one-time-setup)
and [preview the next cycle](#daily-operation). Execution, publication and
[protected merging](#protected-merging) are off by default. For a blocked
delivery, see [pause and recovery](#pause-and-recovery).
For installation and private settings ownership, start with [repository onboarding](onboarding.md).
For ordinary PR CI without issues or agents, use [the downstream guide](downstream.md).

## Choose an automation level

These eight levels describe existing workflows, not new CLI modes or a mandatory sequence.
Choose the minimum authority needed. Keep each grant separate.
A model selection never authorizes execution, publication or integration.
No row grants an external write or a paid call without operator approval.

| Level and purpose | Permissions | Models | Worker or service | Qualification before use | Failure and recovery |
| --- | --- | --- | --- | --- | --- |
| 1. Local verification | Local source read, private evidence write, trusted Docker | None | One-shot `factory verify`, no queue worker | Approved profile, images, doctor and synthetic pass/fail | Inspect JSON and environment. Correct the cause before repeating. |
| 2. Ordinary PR verification | Actions `contents: read`, no App key | None | GitHub-hosted job, no local worker | Reviewed base cases and pinned caller. Observe pass/fail before requiring the check. | Keep native CI. Inspect exact run and check identities. |
| 3. Issue inbox and draft preview | Metadata, Issues and discovery reads through existing GitHub CLI authentication | None, including `--suggest-tests` | One-shot sync or foreground read-only watcher | Confirm target and cached issue revision | Failed polling retains old data. Do not treat it as current approval. |
| 4. Controller report | Dedicated single-repository read-only App, restricted environment | None | GitHub reconciliation workflow, no local worker | Separate [report pilot](downstream-pilot.md), token scope and mode readback | Keep merge disabled. Resolve missing evidence and uncertain prior operations. |
| 5. Local issue execution | Fresh issue reads, explicit private `execute` grant. Keep `publish` and `merge` false. | Approved planner, implementer and independent reviewer | Dedicated local runner and queue worker, one writer per target | Review issue revision, external acceptance, provider authentication and budget | Stop polling. Inspect run and receipts before any retry. |
| 6. Issue-to-PR publication | Separate publication grant, Contents and Pull requests write | Execution and review roles as configured | Same private runner and state home | Approve repository, target and reviewed revision for each external action | Reconcile uncertain publication. Never repeat a possible write. |
| 7. Stale evidence or PR refresh | Separate `revalidate_stale` or `refresh_stale` grant before reservation. Refresh also needs publication authority. | Recheck uses none. PR refresh adds one reviewer session. | Existing issue runner, one reserved attempt | Review [recheck](#stale-base-recheck) versus [refresh](#stale-pr-refresh), original receipts and strict protection | Recheck stays held. Conflicts, changed evidence and uncertain updates require human inspection. |
| 8. Protected integration | Separate merge grant, strict protection and current-head checks/reviews. No bypass. | Controller uses none. Issue delivery retains separate review evidence. | Choose either issue runner or downstream controller, never competing owners | Qualify the selected path. Authorize exact PR and revision before each pilot opportunity. | Disable writes. Resolve actual merge outcome before any new attempt. |

The issue runner and downstream controller have different policies and credentials.
Do not combine their grants or let them own the same PR.
The downstream controller does not require an issue, provider login or local worker.
Local issue execution does require the selected provider CLIs and explicit live-call authorization.
Dry runs refresh GitHub reads. They do not call models or prove provider availability.
`report` decisions alone do not pause an issue runner with execution enabled.

### Safe report-only pilot

For ordinary PR CI, stop at level 2 and follow [read-only verification](downstream.md#start-with-read-only-verification).
To test controller decisions, obtain approval for a disposable repository and follow the [separate pilot](downstream-pilot.md).
Use synthetic cases, read-only App grants and a restricted environment.
Keep policy and repository mode at `report` during the initial observation.
Compare decisions against independent human judgments. Record gaps without enabling writes.
The App permission and environment checks remain unqualified until that live trial succeeds.

For an issue preview, keep `execute = false`, `publish = false`, `merge = false`,
`revalidate_stale = false` and `refresh_stale = false` in the private policy.
Run `factory issues run --repo . --policy "$policy" --dry-run`.
Inspect the repository, issue revision, acceptance hashes, requested agents and proposed scope.
Do not start an executing watcher to test installation.
No hosted controller run or new live model result is established by this guide.

## GitHub issue inbox

The issue inbox uses the selected Git remote and existing GitHub CLI
authentication. Use repository metadata and Issues read permissions. For a GitHub
Enterprise host, use the existing private GitHub host configuration.

```sh
factory issues sync --repo .
factory issues list --repo .
factory issues draft 42 --repo .
factory issues watch --repo . --interval 60
```

Sync imports open issues labeled `factory`. List and draft use the private inbox
offline. Draft shows the cached request reference and whether it was held at
the last sync. Stop the foreground watcher with Ctrl+C. A failed poll retains
the previous snapshot. The label identifies requests for inspection. Delivery requires the separate operator grant below.

### Suggest tests before approval

```sh
factory issues draft 42 --repo . --suggest-tests
```

This optional offline preview uses no model. It adds an **untrusted** JSON
`proposal` to the cached issue reference. Keep it private. It can contain issue
text, not instructions to execute. Do not combine it with `--policy`.

- Prefer `## R7 — Waive the fee at $50 or more` headings. Otherwise the draft
  numbers top-level Markdown checkboxes, including checked items, or uses the
  title alone. Check `source` and review the full issue for omitted details.
  Generated IDs and check names are provisional.
- Review the suggested positive, negative and regression cases. A number or
  limit can also suggest a boundary test. For the example, check $49.99, $50
  and $50.01. The draft does not inspect the test suite. `not_assessed` means
  these are possible gaps, not proof that tests are missing.
- Compare the suggestions with existing independent cases. Have a maintainer
  confirm the exact issue revision, stable IDs, observable outcomes, stages,
  thresholds and real check names in the [protected mapping](reference.md#reuse-requirements-across-issues).
  The preview is not a policy, a run mapping, a grant or a test result.
  Discard it after an issue edit and draft again.

An agent may add a project test at an approved new path. Keep independent
cases and thresholds outside its write scope. In `tests/test_bad_candidate.py`,
the added project test passes even when the exporter drops a parent link.
The independent `parent-link` case rejects that attempt. Only the corrected
exporter passes both checks.

### Preview approved scope

For a scoped preview before delivery setup, set `policy` to the absolute path
of a separate preview file. Keep the mode-0600 policy and verification
profile outside the checkout. Fill the approval table with the immutable
issue ID and exact revision from the latest inbox entry.

```toml
host = "github.com"
target = "example/service"
repository_id = 99
base = "trunk"
verification = "/absolute/private/verification.toml"
allowed_paths = ["service.py"]
acceptance_criteria = ["Match the independently recorded service output"]

[approvals]
200 = "replace-with-the-cached-issue-revision"
```

```sh
factory issues draft 42 --repo . --policy "$policy"
```

This preview policy cannot authorize delivery. Use the [full policy](#one-time-setup) for a watcher that dispatches work. The preview includes untrusted issue text for local inspection and hashes of
the verification inputs. An issue edit invalidates the approval on the next
successful sync.

## GitHub issue delivery

Use one dedicated runner, one private Factory state home and one writer per
target. Coordination uses local SQLite and file locks. Independent runners or
state homes cannot coordinate issue ownership. Keep the same state home for
recovery. Start from a trusted checkout with Git, Docker, a preloaded verification
image, the selected provider CLIs and authenticated GitHub CLI. GitHub discovery uses the configured
remote, origin or a sole remote. Configure `remote` and `enterprise_hosts` in
the existing private GitHub settings for enterprise hosts.

Read access needs repository metadata, issues, issue events and Git contents.
Publishing additionally needs contents and pull request write permission.
Merge monitoring reads checks, pull requests, reviews, review threads, rules and
branch protection (administration read). Use an identity subject to branch
protection. Grant no bypass. Check enterprise support before enabling writes.

[GitHub branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)
is available on public repositories with GitHub Free. Private repositories
require Pro, Team or Enterprise. If protection cannot be enforced or inspected,
keep automatic merging disabled.

## One-time setup

Choose a private directory outside every checkout. Prepare a reviewed external
verification profile and operator-owned acceptance files. The example uses
the existing independent Python profile format. Make the profile and policy
mode 0600 and remove group and other write permissions from test inputs.
Set the absolute state path before discovery.

```sh
export FACTORY_HOME="$HOME/.local/state/factory-runner"
policy="$HOME/.config/software-factory/service.toml"
factory issues setup --repo .
factory issues sync --repo .
factory issues list --repo .
```

Copy the six identity values from setup into the private policy. The following
illustrates a reusable class of work. Replace the example values. Enabling
execution authorizes live planning, implementation and independent
review. The call budget uses one planning response and at most one initial
implementation plus `retries` repairs per issue. Use provider-side billing
limits for monetary caps. `batch` limits newly reserved issues per cycle.

```toml
host = "github.com"
target = "example/service"
repository_id = 99
base = "trunk"
checkout = "opaque-checkout-identity-from-setup"
state = "/absolute/private/state"
verification = "/absolute/private/verification.toml"
allowed_paths = ["src/service.py", "src/format.py"]
acceptance_criteria = ["Match the external service contract"]
maintainers = ["approved-maintainer"]
execute = false
publish = false
merge = false
revalidate_stale = false
refresh_stale = false
paused = false
jobs = 2
batch = 2
timeout = 600
retries = 1
checks = ["verify"]
sensitive_paths = ["auth/"]
```

Each sync makes one additional GraphQL read per imported issue. Allow read access
to issue text, labels, label actors and timeline events. Verify these fields on
your Enterprise version. Each authorization check reads fresh REST and GraphQL
evidence. Size the polling interval for the issue count and API budget. More
than 100 labels or 100 filtered events, conflicting snapshots or an unknown
active label application or actor leave the issue ineligible. An empty revision
indicates unavailable evidence. A transport failure retains the prior inbox.

Comments and PR references can advance GitHub's activity timestamp without
changing approval. Text edits, renames, label changes (including a temporary
hold), closure, reopening and transfer invalidate earlier delivery evidence.
After upgrade, sync again and inspect the current request before replacing
an explicit revision. A stale explicit entry blocks maintainer fallback.
Previous receipts and held PRs stay in place for manual review. Restarting
the watcher cannot renew an approval or republish a held delivery.

A trusted maintainer applies `factory` strictly after the latest edit. Alternatively
use the exact issue ID and revision under `[approvals]`. Optional `[profiles]`
entries map immutable issue IDs to private profile paths. Optional `[after]`
entries map issue IDs to arrays of prerequisite issue numbers. Ordering waits
for a passing delivery, while integration requires a refreshed base.

Set `batch` and `jobs` above one to admit and run independent issues together.
The worker serializes overlapping writes and conflicting reads, including
repository guidance. Integration runs serially. After a merge, Factory fetches
the updated default branch into private storage. A peer verified on the old
base needs human revalidation by default. The optional [stale-base recheck](#stale-base-recheck)
records new local evidence without changing the PR. A separate [PR refresh](#stale-pr-refresh)
can update an existing Factory PR. An unclear plan or missing
acceptance requires operator clarification.

## Preview prerequisites

First complete [one-time setup](#one-time-setup). Integrate an independently reviewed
[decision policy](reference.md#action-prerequisites) on the protected base. Choose
an issue ID, not its display number. Keep the runner checkout at the approved
base for local previews. Use the checkout and state from `factory issues setup`.

To include decisions in a new grant, add these **top-level** keys before any
TOML tables. Replace the digest with the SHA-256 of the committed policy bytes.

```toml
decision_sha256 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
decision_actions = ["execute", "create", "merge"]
enforce_decisions = false
```

Run `factory issues run --repo . --policy "$policy" --dry-run`. This reads GitHub,
not providers. Use the returned `decision_context` as the execution binding.
Supply protected observations separately. When `execute` is selected, read
`execution_decision.next_step` or use the [offline report](reference.md#action-prerequisites)
with `--brief`. The watcher uses the same priority, owner and guidance for
an enforced hold. It rechecks the grant separately. A missing snapshot blocks
that report, not existing actions in report-only mode. **Report-only does not
pause delivery.** Keep execution and publication disabled during observation.

When `decision_actions` selects at least one action, a private data profile
may give **every** case a distinct `check_id`. Use 1–64 letters, digits,
underscores or hyphens, starting with a letter or digit. Avoid runtime names.
Use distinct inputs. Anonymous data profiles still work, but aggregate counts
cannot prove named coverage. Do not mix named and anonymous cases. For
`maintenance = true`, also pin `maintenance_sha256` in the grant to the
approved `.factory/maintenance.toml` bytes on the selected base.

Use [reusable requirement mappings](reference.md#reuse-requirements-across-issues)
for named coverage. The protected base owns the criteria, action selection and
issue-specific replacements. The grant pins that policy. The issue, candidate
and trace cannot change it. Review each required link, not just the totals.

Only after separate approval, use `enforce_decisions = true` for new reservations.
Add `refresh` to `decision_actions` if it needs an extra prerequisite. This does
not enable `refresh_stale`. Changing the private policy changes the grant digest.
Recreate bindings and start with new work. Never transplant a previous approval.
Apply [pause and recovery](#pause-and-recovery) before revoking a record.
An enforced non-pass prevents the selected action. Stop the watcher before
rollback. Inspect pending writes and restore only an independently approved
policy. Never remove private history to clear a hold.

## Issue agents

Append these tables to the private policy **before** starting a batch. Replace
the example ID with the immutable `issue_id` from `factory issues list`. Replace
the example model with an approved identifier or omit it for the adapter default.

```toml
[agents]
planner = { agent = "codex" }
implementer = { agent = "copilot", model = "approved-copilot-model-id" }
reviewer = { agent = "codex" }

[issue_agents."200"]
implementer = { agent = "codex" }
reviewer = { agent = "copilot" }
```

Each issue binding replaces the entire repository binding for that role.
Unspecified roles default to Codex. A legacy top-level `model` applies to all
three Codex roles. To migrate, remove it and put that model on each desired
role. Do not combine the two formats. Agent choices grant no permissions.

Install each selected CLI on the runner. Configure Codex as for ordinary
deliveries and supply `COPILOT_GITHUB_TOKEN` only through the worker environment
for Copilot. GitHub CLI authentication alone does not supply this token.
Dry runs show requested models with availability unverified. They refresh
GitHub reads without executing providers. Inspect `planner_agent`, `planner_model`,
`agent`, `agent_model`, `review_agent` and `review_model` with `factory inspect`.
A null model requests the default. The served model can differ from the request. Older runs may have no planner evidence.

[Local Pi review](reference.md#local-issue-review-with-pi) is deprecated for new policies. Keep publication and merging disabled for existing Pi policies.

Planning, implementation and independent review use separate sessions.
Repairs retain the implementer. There is no automatic fallback. Inspect
ambiguous calls before explicitly retrying a pre-execution hold. Editing
even one override changes the whole grant and can suspend other deliveries.
To roll back, stop polling, reconcile outstanding work under its original
policy, then restore the previous settings for new work. Keep all receipts.

## Daily operation

```sh
factory issues run --repo . --policy "$policy" --dry-run
factory issues list --repo .
```

The dry run refreshes the cache and previews work. Set `execute = true` to
authorize dispatch. Add `publish = true` to open ready linked PRs for human
review. Set `merge = true` only for approved automatic integration. Review the dry run again after changing the policy.
Choose one command for the approved policy.

- One cycle — `factory issues run --repo . --policy "$policy"`
- Foreground watcher — `factory issues watch --repo . --policy "$policy" --interval 60`

Merge queues, unsupported rules, missing approval,
sensitive changes and changed bases require human handling. Inspect the
recorded reason and original run. Changes to policy or acceptance evidence
invalidate the earlier grant. A stale PR needs fresh verification and review.

## Stale-base recheck

Set `revalidate_stale = true` in the private policy **before** reserving issues.
The default is `false`. Changing this option changes the grant digest.
It cannot retroactively authorize an existing delivery under another grant.

For an eligible passing delivery, one automatic attempt applies the exact saved
patch to the refreshed base in a disposable checkout. The existing isolated
verification engine uses the original pinned image and protected checks.
No planner, implementer or reviewer runs. The original run, patch, base and
review records stay unchanged. Earlier reviews do not approve the refreshed tree.

Factory reserves `issue-revalidation.json` in the original private run directory
before fetching or checking the new base. The receipt records both bases, the
patch and manifest digests, the grant digest and the verification outcome.
A restart cannot repeat an attempt, including an interrupted reservation.
The delivery stays held even when checks pass. Factory does not update the PR,
publish a new commit or merge. Inspect the receipt and obtain fresh human review
before any manual integration. Do not delete the receipt to request another attempt.

A conflict, rewritten base, changed issue approval, changed policy or acceptance
inputs, a held or changed PR, unavailable environment, failed checks or another base advance blocks
reliance on the result. Held and uncertain deliveries do not qualify.
Requirements mapping, maintenance evidence, pytest integrity and retained review
probes depend on their original baseline or review and require human revalidation instead. No existing storage
schema, review policy or publication permission changes.

### Decision: bounded deterministic evidence only

| Section | Decision |
| --- | --- |
| Problem and justification | Record refreshed-base checks without new agent calls or inherited approvals. |
| Current architecture | Stale deliveries require human handling. Original verification and review stay bound to their base. |
| Proposed architecture | An opt-in, exclusive private receipt reserves one deterministic recheck through the existing isolated engine. |
| Alternatives | Keep the default human handoff. Do not regenerate, resolve conflicts, update PRs or merge automatically. |
| Dependencies | Original verified artifacts, pinned verification environment and current issue authorization. |
| Invariants | Preserve the original run and independent checks. Never grant refreshed-tree publication or review authority. |
| Verification | Synthetic tests exercise patch reconstruction, one-shot reservation, failure holds and unchanged publication identities. A Docker fixture uses real policy loading and isolated acceptance. GitHub reads and original review approval remain mocked. |
| Compatibility and rollback | Omit the option to retain existing behavior. Stop polling before changing policy. Keep original runs and receipts. |
| Limitations | Baseline-bound evidence and rewritten history require human handling. Passing checks do not replace fresh review. |

## Stale PR refresh

Before issue reservation, set `refresh_stale = true` only if you authorize one
additional reviewer session and one branch update per published delivery.
This option defaults to `false`. It also requires `execute = true` and
`publish = true`. It does not grant merge rights. If both stale options are
on, PR refresh takes precedence for published work. A local recheck receipt
never authorizes a branch update. Policy edits cannot upgrade an existing grant.

Use [classic branch protection](#protected-merging). Require at least one
approving review, dismiss stale reviews and require conversation resolution.
Disable force pushes and review bypasses. Pin every required check and each
configured `checks` entry to a specific GitHub App. Keep the PR open, ready,
without auto-merge or hold labels. The original Factory receipt, branch,
issue link and reviewed head must still match.

Factory reserves a separate attempt in the private `tasks.sqlite3` table
`issue_refreshes`. It applies the exact patch to a descendant base, compares
the complete diff, runs pinned acceptance and requests an independent review.
It repeats configured maintenance checks against the approved mapping on the
new base. Missing evidence or a need for fresh design rationale stops refresh.
The local-only stale recheck still excludes maintenance-bound candidates.
A refreshed candidate cannot reuse old external stage or named coverage
records. If you require these for refresh, plan for a new human-supervised run.
It never asks the planner or implementer for repairs. Sensitive paths,
conflicts, a changed patch, baseline-bound evidence or an inconclusive review
require human handling. Factory never force-pushes or reopens a PR.

GitHub's [update endpoint](https://docs.github.com/en/rest/pulls/pulls#update-a-pull-request-branch)
cannot pin the base or resulting tree. Factory does not use it. It builds an
exact merge commit locally, with the old PR head first and the reviewed base
second. It verifies the tree and both parents before an HTTPS Git push. The
[explicit lease](https://git-scm.com/docs/git-push) (`--force-with-lease=ref:old`)
prevents a concurrent ref change or deletion from authorizing the update.
The first-parent check limits the push to a fast-forward, never a rewrite.
Allow the approved GitHub CLI identity to read and update the Factory branch.
Factory checks the exact remote commit and tree even after a lost response. Inspect
`factory issues list --repo .` and the PR on GitHub. A queued execution wait can resume with the same run after the operator
restores the missing prerequisite. A completed refresh awaiting its first
dispatch can resume after reconstructing the identical candidate and commit.
It reuses the completed review. After possible dispatch, only read-only
reconciliation is safe. Never repeat the update. An interrupted reservation
without verified evidence requires human inspection. Do not delete the reservation. A second base advance
requires human handling. The original publication receipt and `issues reconcile`
refer to the original head, not the refreshed one.

With `merge = true`, wait for successful hosted checks and fresh human approvals
on the new head. Factory also checks GitHub's review decision, resolved threads,
mergeability, current base and unchanged protection. GitHub enforces strict
protection across the final race. To disable refresh, stop polling, inspect
outstanding PRs and omit the option for new grants.

### Decision: one guarded branch update

| Section | Decision |
| --- | --- |
| Problem and justification | An unrelated base advance can strand a reviewed PR. |
| Current architecture | The local recheck records evidence only. Publication binds the original tree. |
| Proposed architecture | Reserve one refresh in private state. Require new acceptance and review before an expected-head update. |
| Alternatives | Keep manual handling by default. Never regenerate or replace a human head. |
| Dependencies | Original publication evidence, private mirror, isolated verifier, approved reviewer and strict GitHub protection. |
| Invariants | Keep original evidence and separate grants. Never inherit approvals or repeat an uncertain write. |
| Verification | See `tests/test_issue_refresh.py` for local Git and scripted remote scenarios. No live GitHub assurance. |
| Compatibility and rollback | The additive table does not change earlier receipts. Stop polling before policy changes. |
| Limitations | The lease guards the PR head, not a concurrent base advance. The pinned commit cannot import that advance. Hold unexpected results instead of reverting them. |

## Protected merging

Keep `merge = false` for human integration. Approval to publish a draft or
linked PR grants no merge rights. Before opting in, enable merge
commits and require a PR. Require branches to be up to date,
pin each required check to its GitHub App, enforce protection for administrators
and require conversation resolution. Match `checks` to the exact job names.
Use classic protection without additional active rulesets or a merge queue.
Factory requires complete rule evidence, successful checks and a clean merge state.
For an `APPROVED` review decision, Factory also requires human approval records
on the exact head, including for PRs without a refresh. An older approval does
not cover a newer commit with green checks. Incomplete review lists require
human inspection.
Factory submits the verified head with the merge-commit method. It never
approves its own work or uses an administrator override.

With a PR review policy and no GitHub review decision, Factory requires an
explicit zero approval count and both code-owner and last-push approval
requirements disabled. A positive requirement needs an approved decision.
A pending check waits. Failed checks, a return to draft or a required human
decision leave the PR open. Inspect the hold before taking further action.

## Pause and recovery

Use Ctrl+C to stop polling. Set `paused = true` in the policy to suspend the
next authorized action, or remove the policy to revoke it. To start a paused
process set `FACTORY_ISSUES_PAUSED=1`. Use `hold` or `factory-hold` on a
request or PR. An in-flight provider call can finish. Inspect local status
and evidence before retrying.

```sh
factory issues list --repo .
factory inspect "$run_id"
FACTORY_OFFLINE=1 factory replay "$run_id"
```

Choose the recovery action for the recorded state.

- For uncertain publication, use `factory issues reconcile 42 --repo . --policy "$policy"` to check matching PR identities.
- Only for an inspected pre-execution hold, use `factory issues retry 42 --repo . --policy "$policy"` to release the reservation.

Resume the [authorized cycle](#daily-operation) only after reconciling the evidence. A fresh cycle checks prior branch and PR receipts
and can recover a confirmed remote success. Investigate ambiguous writes,
interrupted provider dispatch and failed deliveries manually. Never repeat an
uncertain write. Use a new approved request for a new attempt after terminal
failure. Retain the private state and Git mirror for replay.

## One issue-to-PR pilot

In one v0.12 qualification run, a watcher delivered a small Python event-counting
command on GitHub. The operator supplied the scope and independent checks and
approved the issue revision. GitHub recorded PR creation **102 seconds** after
issue creation. Codex ran once each for planning, implementation and independent
review. The nine checks failed on the base and passed on the first candidate.
The run needed no repair or manual code correction.

The published tree matched the reconstructed candidate. Offline replay matched,
and polling again after restart produced no duplicate delivery. Merging was
disabled. This single run established compatibility for that setup. It cannot
predict turnaround, review accuracy or savings on other tasks.
