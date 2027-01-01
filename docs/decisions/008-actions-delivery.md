# Built-in token reconciliation for ordinary PRs (proposal)

## Problem and justification

An ordinary pull request needs independent acceptance without a separate App installation. The job token cannot request REST Administration or Variables access.

## Current architecture

A read-only job checks the synthetic merge against protected base cases. The version 1 controller uses separate App credentials.

## Proposed architecture

Generate pinned callers and a version 3 report policy offline. Keep verification separate from the default-branch controller.
Treat workflow completion as a notification. Read current evidence from GitHub before deciding.

```mermaid
flowchart LR
  PR[Synthetic merge] --> CI[Read-only acceptance]
  Base[Protected base] --> CI
  CI -->|notification| Job[Default-branch controller]
  Base -->|policy and callers| Job
  Job -->|current GitHub evidence| Gate[Decision]
  Gate --> Report[Report or hold]
  Gate -->|merge policy and write switch| GitHub[Protected merge]
```

## Alternatives

Keep the legacy App procedure separate. Do not substitute a personal token, grant bypass or weaken a required check.

## Dependencies

The installed release supplies the reviewed revision. `actions_policy` checks protected controls. `actions_rules` reads the effective classic rule.
`actions_controller` uses the job token. Verification uses the pinned reusable workflow.

## Invariants

- Match the repository, branch tip, caller bytes and run evidence. Do not trust a check name or shared bot identity alone.
- Reject active rulesets, queues, missing bypass lists and incomplete protection evidence. Require strict, app-bound checks and enforced administrators.
- Protected merge mode asserts exclusive ownership and compatible post-merge behavior. The repository variable selects the job, not live consent.
- Keep the expected head on the merge request. Reconcile an uncertain reply before another attempt.

## Verification

The [pilot](../downstream-pilot.md#built-in-token-pilot) must test the actual job token, stale evidence, denial and recovery. Local fixtures cannot prove GitHub enforcement.

## Compatibility and rollback

Preserve version 1 callers and policies. Disable and reconcile the previous owner before migration. Restore reports before removing the new caller. Preserve mandatory CI.

## Limitations

The supported merge target is a personal GitHub.com repository. GitHub conditions the request on the head, not the base, labels or administrator settings.
Final reads cannot eliminate that race. Token merges can suppress subsequent workflows. Live unattended delivery remains unproven.
