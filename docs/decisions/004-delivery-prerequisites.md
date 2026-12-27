# Proposed decision: prerequisites are not permissions

## Problem and justification

A green check for one revision and a review of another do not prove readiness.
A passing end state cannot establish prior authorization. A PR body is not a receipt.

## Current architecture

The watcher owns live checks and serialized writes. Evidence readiness evaluates
an entire approved policy. Local stale revalidation records evidence only.

```mermaid
flowchart LR
  Run[Verified candidate] --> Review[Independent review] --> Watch[Watcher]
  Watch --> Server[Protected GitHub operation]
  Run --> Trace[Mapping report]
  Run --> Evidence[Whole policy readiness]
  Watch --> Local[Local stale check and hold]
```

## Proposed architecture

```mermaid
flowchart TD
  Base[Approved base policy] --> Check[Action prerequisites]
  Trust[Protected snapshots and current issuers] --> Check
  Run[Verified manifest and final attempt] --> Trace[Named cases and maintenance findings]
  Trace --> Check
  Run --> Signed[Stage assessments]
  Signed --> Check
  Check --> Record[Immutable conclusion and offline replay]
  Check --> Preview[Local and CI reports]
  Check -->|Optional extra veto| Watch[Watcher]
  Grant[Operator grants and live state] --> Watch
  Watch -->|One reservation| Fresh[New base, exact patch, acceptance and review]
  Fresh -->|Guarded fast-forward| PR[Existing PR]
  Watch -->|Approved public facts| Create[Linked PR]
  Create --> Hosted[Fresh hosted checks and required reviews]
  PR --> Hosted
  Hosted --> Guard[Separate merge grant and strict server protection]
  Preview --> External[External CI/CD decides rollout and rollback]
  External -->|Signed observations| Signed
```

## Alternatives

Do not make preview issue credentials, infer ordering from ingestion, or introduce
another workflow scheduler. Do not use a branch update that cannot pin the tree.

## Dependencies

The evaluator reads verified artifacts, existing traces and maintenance evidence.
It reuses evidence trust and freshness checks. Only the existing delivery code
contacts GitHub. Application CI owns sandbox provisioning and cleanup.

## Invariants

Use protected records outside the candidate. Do not trust agent statements,
command success or PR text. Missing order stays unknown. Recheck live grants
before a write. Never use historical replay to satisfy current prerequisites.

## Verification

Exercise `tests/test_decisions.py`, `tests/test_decision_stages.py`,
`tests/test_complete_trace.py`, `tests/test_issue_refresh.py`,
`tests/test_pr_description.py` and `tests/test_maintenance_decision.py`.
Compare hosted results against operators in a separately authorized pilot.

## Compatibility and rollback

Old grants do not acquire permissions. Use report-only mode first. Pause the
watcher, reconcile every pending effect and retain private tables and receipts.
Remove new settings before restoring an older reader. Never resume a refreshed
PR with an older watcher. Keep the current reader for new records.

## Limitations

Offline reports trust the operator's authentication and revocation of snapshots.
Refresh cannot transfer baseline-specific checks. A Git lease protects one ref,
not a remote base or policy. A later change requires a hold or another review.
Live qualification is separate from local tests.
