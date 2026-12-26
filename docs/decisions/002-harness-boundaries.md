# 002 · Separate coding tools from verification and delivery

Proposed for v0.18.0. No change to production or publication authority.

## Problem and justification

A developer who only needs verification should not have to configure a coding agent. The managed installer tried to create global skill links. Evaluation letters coupled eight provider pairs and retry modes. Codex and Copilot repeated proposal parsing and review prompts.

## Current architecture

```mermaid
flowchart TD
  Installer[Managed install or update] --> Links[Global skill links]
  Pair[Evaluation letter A to H] --> Adapters[Provider-specific role wrappers]
  Policy[External issue policy] --> Adapters
  Adapters --> Queue[Delivery scheduler]
  Editor[Developer edits] --> Check[Isolated checks]
  Queue --> Check
  Check --> Records[Recorded candidate and evidence]
  Records --> Gate[Review and delivery authorization]
  CI[External CI and monitoring] --> Assess[Evidence evaluation]
  Records --> Assess
  Git[Git revisions] --> Maintenance[Maintenance findings]
```

## Proposed architecture

```mermaid
flowchart TD
  Install[Install or update] --> CLI[Factory CLI]
  Owner[Operator] -->|explicit skills command| Links[Optional links]
  Harness[Coding harness and its subagents] -->|working tree| Verify[Verify snapshot]
  CLI --> Verify
  Owner -->|approved issue policy| Plan[Bound planner proposes a task]
  Plan --> Scope[Validate task and role grants]
  Owner -->|managed task| Scope
  Scope --> Queue[Delivery scheduler and conflict checks]
  Modes[Evaluation mode and role selections] --> Contracts[Registered role contracts]
  Contracts --> Run[Worker builds a bounded request]
  Queue --> Run
  Run --> Adapter[Approved implementation adapter]
  Adapter -->|proposal only| Candidate[Reconstruct candidate]
  Candidate --> Checks[Isolated development and independent checks]
  Verify --> Checks
  Checks --> Evidence[Run records and replay]
  Evidence -->|managed run| Review[Enforce required review and repair limits]
  Review -->|authorized in-run retry| Run
  Review -->|blocked| Resume[Check resume eligibility and repair authority]
  Resume -->|explicit eligible resume| Queue
  Review -->|eligible delivery only| Gate[Recheck authorization and patch identity]
  Gate -->|explicit grants| GitHub[PR or conditional merge]
  Git[Git revisions] --> Maintenance[Architecture and documentation findings]
  Maintenance -->|proposal only| Owner
  External[External build, deployment and monitoring] -->|signed statements| Assess[Check policy and approved receipts]
  Evidence --> Assess
  Assess --> Ready[Readiness report only]
```

The interactive coding harness manages exploration, planning, tools, permissions, context, model selection and its own subagents. It can draft rubrics, tests, diagrams and documentation. Project owners approve independent criteria outside the candidate. Snapshot verification needs neither a coding harness nor skills. It does not enter the delivery queue.

For managed delivery, Factory binds approved roles and models, limits context and requests proposals without tool use. It schedules tasks, not agent conversations. A retry within the current budget stays in the worker. A separate resume can requeue an eligible blocked task. Issue intake uses watcher reconciliation instead. Existing CI and release systems deploy and roll back.

## Alternatives

- A new router would duplicate harness responsibilities. Keep explicit per-role registrations. A new adapter need not implement every role.
- A global skill preference would add persistent state. Explicit commands leave existing links intact but require users to request missing links.
- Retiring Pi would strand local-only policies. Deprecate it for new work. Keep the pinned runtime and observed-model checks until a replacement qualifies. The adapter assumes Pi's CLI flags and JSON events, a Node fetch guard and a loopback OpenAI-compatible chat stream. It checks the model reported by the endpoint, not the underlying model weights.
- A provider matrix is convenient for one experiment but hard to extend. Compare one role pair per invocation. Keep old reports in their original format.

## Dependencies

`agents` owns structured proposal and review methods. Each adapter owns its subprocess environment, wire format and usage extraction. Issue delivery resolves planner, implementer and reviewer separately. The worker owns timing, attempts and budgets. Benchmarks use the same contracts and score hidden cases separately. `skills` owns link operations. `distribution` owns installation and interrupted-update recovery.

## Invariants

Registration grants no approval. Repair reuses the approved implementation binding. A Pi-reviewed issue cannot publish. Separate authorization checks remain at submission and publication. A verification, maintenance finding or readiness report cannot approve delivery. Fresh evidence still requires trusted inputs. Replay never renews authority.

## Verification

Check role isolation and grants in `tests/test_issue_delivery.py`, runtime binding in `tests/test_pi.py` and historical compatibility in `tests/test_replay.py`. Exercise missing links, conflicts and recovery with `tests/test_skills.py`, `tests/test_updates.py` and `scripts/verify_offline.py`. Compare evaluation plans, call ceilings and holdout results in `tests/evaluation/test_benchmark.py`. Verify an external edit and replay it without a provider executable.

## Compatibility and rollback

See [mode migration](../reference.md#evaluations), [optional skills](../reference.md#optional-shared-skills) and [local Pi policies](../reference.md#local-issue-review-with-pi). Keep the previous installation, state, reports and pinned images. [Restore the matching reader](../reference.md#upgrades-and-rollback) for older workflows. Older installers can still create links. Remove only owned links with explicit consent. Do not reinterpret a report or substitute a provider.

## Limitations

Scripted tests do not measure live provider quality or confirm client skill discovery. A producer signature authenticates a statement, not deployment behavior. A second deployment controller is outside this design.
