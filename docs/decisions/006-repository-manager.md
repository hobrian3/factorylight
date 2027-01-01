# 006: Local repository supervisor

## Problem and justification

One watcher owns one target. Separate state homes cannot share capacity. A shared state home serializes unrelated workers. The former planning loop could reserve an unapproved issue before validation.

## Current architecture

Issue delivery owns repository identity, approvals, claims, pinned inputs and reconciliation. The execution worker owns conflicts, verification and recovery. Maintenance records its own checkpoints. The downstream ordinary-PR controller is a separate owner.

## Proposed architecture

A systemd user service runs one supervisor. SQLite transactions reserve per-cycle capacity in a private registry. A child inherits a file lease and invokes one watcher cycle with a dedicated state home. Poll-only cycles retain scheduled assessments. The manager admits claims after fresh validation. Provider adapters charge daily session counters before dispatch. The issue publisher requires additional operator consent for each managed write.

The private policy can assign a [shared verification template](../github-delivery.md#reuse-verification-for-similar-issues) as the repository default or by issue ID. Only a private assignment can override the default. Issue text and provider output cannot select a verifier. The assignment selects checks and narrows the task before planning. It never grants authority. The registry pins the assigned inputs just like an individual profile. The supervisor records alert transitions with the cycle result. Local journal delivery is best effort. It cannot change worker decisions.

For personal repositories with mandatory independent review, a missing REST bypass list otherwise blocks documentation delivery. Only the documentation-only manager path may substitute the exact GraphQL rule for this missing evidence. It compares the current base, repository identity and review requirements, proves both bypass lists empty and binds the rule ID to the merge grant. Missing or conflicting evidence stops delivery. This does not replace review or authorize a merge.

For a sole operator, a separate documentation-only grant may bind an organization repository to its exact zero-review branch rule. The manager compares REST settings and GraphQL evidence at the current base. It checks both bypass lists and requires the original Factory PR submission and creation consent. This exception replaces no required GitHub review. It retains independent Factory review and separate operator approval of the exact merge. The ordinary-PR controller retains its personal-repository fallback restriction.

The [native Piccolo roles](../reference.md#local-issue-roles-with-piccolo) use the approved generation's headless engine, not the interactive launcher or Web service. The issue policy pins a private runtime profile. Factory checks the bundle and Node digests and starts each role with fresh state. The [shared loopback transport](../architecture.md#portable-agent-roles) permits one tool-free request. It does not sandbox the runtime or attest the server's weights. Any Piccolo role restricts the entire run to local review, including mixed configurations. Runtime changes require new approval. Repeated bundle verification costs time but detects changes between dispatches.

The [issue adapter contract](../github-delivery.md#connect-a-trusted-coding-harness) extends existing role registrations. A private manifest pins executable bytes and roles. The private grant pins the manifest. Each invocation receives a role, prompt and JSON Schema and returns one structured object. No external role permits publication. An exact private plan can instead replace one planner call. It requires explicit issue revision approval and a fixed base. The worker still verifies and reviews the resulting candidate.

### Proposed exception: unattended PR creation (not implemented)

A future policy could let an operator authorize one new `factory/` branch and one new PR for an individually approved issue. This would require a separate policy decision and explicit opt-in for each repository. Neither registration nor `publish = true` grants this authority today.

The proposed worker would check the issue revision, base, allowed paths, independent verification and enforced review before each write. It would stop on a hold, changed evidence, existing branch or PR, or uncertain submission. It would never update an existing PR, merge, tag, publish a release or deploy under that grant.

This proposal does not change the [current action grants](../reference.md#manager-action-grants). Each managed write still requires separate operator consent.

## Alternatives

Repository-defined commands would let the target choose host code. Interactive CLIs do not necessarily implement a structured role contract. Use a reviewed adapter rather than a shell template or automatic provider fallback.

Independent timers have no shared admission decision. A common worker database couples failures and mixes evidence. A network queue adds another service and trust boundary without a second host requirement.

## Dependencies

The CLI owns registration. The supervisor calls existing issue delivery, not Piccolo Web. Provider adapters depend on the small dispatch guard, not on the supervisor. Status reads local evidence. The manager uses Linux file locks, process groups, SQLite and the existing verifier.

## Invariants

Registration grants no execution, provider spend or publication. The issue policy remains authoritative. Pause blocks new dispatch. One target has one cycle lease. Unknown write outcomes require reconciliation. Approval cannot override path exclusions, failed verification or branch protection. Never run another merger for the same PR.

## Verification

Exercise manifest drift, linked checkouts, scope restrictions and both planning paths with `tests/test_external*.py` and `tests/test_issue_plans.py`. Use `tests/test_manager*.py` and the issue, parallel worker, delivery guard and scheduling regressions. Exercise duplicate registrations, interrupted leases, cross-process budgets, stale approvals, conflicting reservations, pause, timeouts and redacted status. Use synthetic GitHub responses for action receipts and merge rejection. A simulated successful merge does not qualify a live repository.

Run `uv run --offline pytest -q tests/test_manager_e2e.py` with the development environment, Docker and `python:3.12-slim` available. This test uses a temporary registry, a synthetic provider and GitHub responses. It exercises template selection, rejection and correction in Docker, action grants, protected merge and repeat polling. It invokes the worker in process, not through systemd.

## Compatibility and rollback

Unregistered repositories keep their single-target interface. Stop old watchers before registration. Pause and drain before removal. Keep private evidence and ownership markers. Follow [service recovery](../github-delivery.md#user-service-and-recovery) before changing the installation.

## Limitations

The adapter executes with operator privileges. Its digest does not cover interpreters, dependencies or remote services. Synthetic tests do not qualify a real harness. Restore matching policy and adapter bytes before resuming earlier work.

One user and registry coordinate one host. The manager does not revoke a submitted request or enforce a dollar cap. Repository isolation is operational, not a separate OS principal. GitHub cannot atomically pin the base, reviews and policy with the expected head. Live restart, reboot, provider and publication qualification require separate approval.
