# 007 — One registered merge owner on a Linux host (proposed)

## Problem and justification

The Actions controller in [005](005-downstream.md) evaluates one repository. The [manager in 006](006-repository-manager.md) requires a checkout and issue policy. Neither offers an installation-wide review queue for independent repositories. A retry after an unknown merge outcome could submit a second write.

## Current architecture

```mermaid
flowchart LR
  PR --> CI --> Actions[Actions controller v1]
  Issue --> Worker[Issue worker] --> Single[Single-use grants]
```

## Proposed architecture

```mermaid
flowchart LR
  Service[manager serve] --> Poll[PR polling]
  Service --> Worker[Linked issue worker]
  Worker --> Evidence[Issue approval, execution and review]
  Evidence --> Scope[Protected v2 inputs and both merge switches]
  Scope --> Action[Private issue scope and host grant for this action]
  Action --> Publish[Prepare, push, create or update]
  Publish --> Receipt[Issue action receipts]
  Receipt --> Gate
  Poll --> Gate[Protected v2 inputs, current CI and review proof]
  Gate --> Permission[Both merge switches and local merge authority]
  Permission --> Ledger[Durable pending merge reservation]
  Ledger --> PUT[Head-conditional merge]
  PUT --> Confirm[Read back and reconcile]
```

Repeat the publication checks before each linked write. A publication receipt is neither a merge reservation nor permission to merge.
The linked worker must match its own PR evidence before integration. Ordinary PRs skip publication, not the merge checks.

Each standing grant uses one GitHub.com App identity. An explicit GitHub CLI account can instead report on ordinary Markdown changes. The operator pins its login and numeric ID locally and in the protected policy. This credential is not repository-scoped. Fail closed on identity drift. Reject linked delivery, standing grants and remote Git in this mode. Only explicit `--gh-merge` registrations accept an operator approval for one observed documentation PR, head, base and control digest. Consume it atomically with the attempt. Verify the user login and numeric ID instead of a bot receipt. Shared credentials cannot prove which client acted. Keep verifier and protection requirements unchanged. The operator chooses one writer, drains the old writer and attests exclusive ownership. Version 1 does not delegate to a host. Version 2 does not activate the Actions writer. Registration starts paused without a grant. An ordinary polling lane never adopts the linked worker's branches. The worker preserves independent issue, provider and execution gates. Existing single-use paths remain the default.

Only an explicit private `autonomous` setting substitutes a trusted user's label event for a per-issue pin. A supplied pin remains mandatory. The App links the reservation to the exact revision and rechecks it before dispatch. This is not a new GitHub approval. The same protected PR assessment determines whether zero human reviews suffice. Execution, publication and merge remain separate permissions. Disable this setting where the operator must authorize each action.

## Alternatives

A webhook listener introduces inbound networking. An issue checkout per ordinary target introduces unnecessary credentials and execution. An Actions impersonation would fabricate trust. Reuse assessment instead. Do not use GitHub's deferred auto-merge: evidence could change before submission.

## Dependencies

`manager_service` schedules bounded PR cycles independently of issue work. `host_registry` extends the existing private database. `host_github` scopes App authentication per operation. `host_policy` calls the shared downstream diff, proof and protection gates. `host_pr` owns the reservation, submission and confirmation. `managed_grants` joins issue evidence to that authority. The manager does not execute ordinary PR code. CI alone executes that acceptance in isolation.

## Invariants

No discovery grants access. Resume does not issue a grant. Report has no merge path. Grant actions and sources intersect the protected policy and current remote switch. Recheck the policy, proof, branch and local generation before submission. Reserve durably before the PUT. An uncertain attempt blocks further writes for that registration. Read the PR directly even after closure. Never infer success from an absent listing or a local record. Never retry an ambiguous PUT. Preserve operator review rules for this repository and separate permissions for releases.

## Verification

`tests/test_host_policy.py` and `tests/test_host_github.py` challenge caller, scope and transport. `tests/test_host_manager.py` covers equal PR numbers, drift, pagination, peer invalidation and lost replies. `tests/test_managed_e2e.py` exercises issue delivery with simulated remote services. `tests/test_manager_e2e.py` retains single-use behavior. These tests cannot qualify GitHub. See the [live pilot gates](../downstream-pilot.md).

## Compatibility and rollback

The migration adds tables and no PR registrations. Back up the stopped registry, policies and issue stores together. Pause, revoke and reconcile before removing a target. Confirm a null grant. Changing only the repository variable inhibits writes without revoking local authority. Disable the App's write access before restoring a previous installation. Preserve the newest ledger separately. Never restore an old grant as authority or forget an outstanding write. Restore the old writer only after a new exclusive-ownership check. See [operator steps](../downstream.md).

## Limitations

The local lock is not a distributed lease. Administrative exclusion of other installations and controllers is essential. GitHub compares the head SHA, not the base, labels, policy, grant or revocation. Server protections remain mandatory. Revocation cannot recall an in-flight request. Uncertain outcomes can require external investigation. Variables permission, workflow attribution and actor evidence must pass a separate live pilot. Neither a simulated merge nor a local App mint proves compatibility.
