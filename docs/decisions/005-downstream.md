# Ordinary downstream pull requests

This v0.21.0 proposal describes the legacy App (`--controller`), not [built-in token reconciliation](008-actions-delivery.md). The v0.21.1 self-adoption plan adds no merge authority.
Adoption needs separate owner approval and live qualification.

## Problem and justification

A normal PR has no Factory issue, task, run history or agent review. Requiring
these records would force teams to change how they develop. Manufacturing the
records would invalidate the existing ownership checks.

## Current architecture

Before downstream verification:

```mermaid
flowchart LR
  PR[Ordinary PR] --> CI[Existing CI and review] --> M[Maintainer decision]
  Issue[Approved issue] --> W[Local issue watcher] --> Managed[Reserved delivery PR]
  Managed --> CI
  Edit[Local edits] --> V[Local Docker checks] --> Dev[Developer decision]
```

The local verifier checks a snapshot in isolated Docker. The issue watcher
coordinates its own grant, review, branch, recovery and protected merge. The
[delivery prerequisite decision](004-delivery-prerequisites.md) assesses those
records. It does not confer authority over an unrelated PR.

## Proposed architecture

After adoption, the read-only job complements existing CI. The controller is optional.

```mermaid
flowchart TD
  PR[Ordinary PR] --> CI[Existing CI and review] --> GitHub
  PR --> V[Read-only PR caller]
  V --> P[Pinned workflow and published verifier]
  Base[Protected base profile and cases] --> P
  P --> D[Docker acceptance on exact test merge]
  D --> J[GitHub job and attempt metadata]
  J --> R[Protected controller on default branch]
  Timer[Schedule or manual dispatch] --> R
  History[Previous controller outcome or manual report recovery] --> R
  Rules[Protected policy and repository grant] --> R
  GitHub[Current PR, protection, CI and reviews] --> R
  R --> Report[Decision and next action]
  R -->|Both grants and fresh evidence| Put[Conditional merge by head SHA]
  Put --> Confirm[Read PR, merge parents, tree and branch]
  W[Local issue watcher] --> Private[Private history, approvals and refresh]
  Private --> Owned[Reserved factory branches]
  Owned -->|Excluded from controller| R
```

The developer opens the PR and fixes failures. The application team owns policy,
acceptance, branch protections, exclusive merger assignment and CI.
Maintainers decide exceptions and investigate uncertain outcomes. The issue watcher
alone manages its reserved deliveries, including refresh and recovery. GitHub owns credentials, concurrency and the durable
PR state. The controller consumes metadata, not PR artifacts or runner caches.
It cannot see private watcher state. Owners must maintain reservations and
prevent competing mergers. CI/CD retains deployment and recovery authority.

## Alternatives

Do not use a privileged PR checkout, an inherited secret, a persistent auto-merge
request, a mutable tag or local runner state as proof. An authenticated receipt
could replace unavailable GitHub job metadata later. Until then, hold.

## Dependencies

`downstream_onboard` renders both callers from installed Python resources.
`downstream` uses the existing GitHub client, `downstream_policy` for bounded
diffs, `downstream_checks` for effective protections and the watcher's current-head
approval predicate, and `downstream_proof` for job attribution. The composite
loads the pinned action source with published, checksummed dependencies.
No new service, runtime dependency, watcher schema or agent protocol is needed.

## Invariants

Read-only verification evaluates the exact ordered parent pair. Passing a job is
not authorization. Recheck the current authority, policy, evidence and ownership
before every conditional write. Never broaden a policy with proposed inputs.
Never request administrator bypass, modify protections or merge on missing proof.
Require explicit deletion and bypass controls and verify each counted human's
write permission. Stop automatic writes after interrupted or uncertain execution.
Use the previous hosted run and job, not a local receipt. A new manual report
can restart the chain after operator inspection.

## Verification

| Requirement | Test or pilot evidence |
| --- | --- |
| Offline installation and conflict-safe callers | `tests/test_downstream_onboard.py`, installed wheel and offline kit rehearsal |
| Synthetic merge and independent case identities | `tests/test_downstream_verify.py`, [application](../../examples/downstream/docs/guides/double.md) |
| Bounded ordinary diffs, sensitive paths, modes and incomplete lists | `tests/test_downstream_policy.py` |
| Exact workflow, check suite, attempt, job and three revisions | `tests/test_downstream_proof.py`, Jobs API pilot required |
| Effective CI, reviews, threads, rules and application identities | `tests/test_downstream_checks.py`, existing issue refresh regressions |
| Two grants, rechecks, multiple PRs, cancellation, duplicate and lost replies | `tests/test_downstream.py`, [hosted pilot](../downstream-pilot.md) |

## Compatibility and rollback

Existing local verification and issue delivery do not load an ordinary PR as a
managed delivery. The hosted path is optional. Disable the controller, revoke
the App, confirm any in-flight operation and retain verification. Coordinate
replacement of required checks before removing callers. Keep historical records.

## Limitations

A default-branch environment does not authenticate every workflow on that branch.
Review all eligible workflows. Metadata availability, runner context, GitHub
plans and check naming require live confirmation. A client cannot close races
between the last read and a conditional PUT. Do not enable on unsupported
protections or repositories requiring semantic assurance beyond configured CI.
