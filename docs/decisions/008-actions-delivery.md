# Built-in token reconciliation for ordinary PRs (proposal)

## Problem and justification

Independent PR verification needs neither a worker nor a private key. Requiring both for every protected merge makes the worker a prerequisite for ordinary development. The job token cannot request REST Administration or Variables access. Replacing the App token in the old caller would fail.

## Current architecture

The protected base supplies independent cases. An unprivileged `pull_request` job tests the synthetic merge. Schema 1 uses a separate App controller. Schema 2 delegates integration to an operator host. Neither policy grants authority to the new controller.

## Proposed architecture

Use `--github-ci` for verification. Add `--automerge` to generate reports. After qualification, a maintainer can select the merge job and authorize its exact scope in protected schema 3. No developer enrollment is required.

```mermaid
flowchart LR
  PR[PR and synthetic merge] --> CI[Read-only hosted tests]
  Base[Protected base cases] --> CI
  CI -->|completion hint only| Job[Default-branch controller]
  Base -->|reviewed policy and callers| Job
  Worker[Optional publisher] -->|signed receipt| Job
  Job -->|current GitHub API evidence| Gate[Shared decision]
  Gate --> Report[Summary or hold]
  Gate -->|merge job only| GitHub[Strict protected merge]
```

## Alternatives

Keep App and host delivery as explicit alternatives. Native enrollment can outlive a grant. A personal token adds a long-lived secret. Neither is a fallback for a permission error. Do not remove required checks to fit the supported subset.

## Dependencies

`actions_controller` uses the bounded HTTPS transport and `downstream.assess_pr`. `actions_policy` reuses host scope, workflow digests, tree checks and proof. `actions_rules` adapts the effective GitHub rule to the same protection checks. The optional `actions_handoff` signs a verified publication with OpenSSL outside the candidate. No signing key enters Actions. Verification continues to use the pinned reusable workflow, not the controller's installed Python package.

## Invariants

| Earlier control | Built-in equivalent or stop condition |
| --- | --- |
| Repository-scoped App installation | GitHub issues a job token for this repository. Match the repository ID, protected caller bytes, job, ref, workflow run, revision and reviewed source pin. No fallback authentication. |
| REST Administration and explicit bypass readback | Require the exact classic rule at this tip, strict app-bound checks, admin enforcement, review settings and complete empty GraphQL bypass lists. Reject active rulesets, queues and unknown evidence. |
| Live Variables API | A variable selects a job, not live consent. Require a protected merge policy, active workflow and current default tip. Disable the workflow, cancel runs and reconcile before revoking policy. |
| Exclusive App identity | Pin native workflows, require an owner declaration and reject reserved or enrolled PRs. The shared bot alone proves nothing. Require the immediate successful reply, actor, landed tree, parents and branch. |
| Private operation journal | Serialize workflows. Record an attempt status on the exact head before PUT. Never use that status as acceptance. Check previous run completion. An interrupted chain needs a manually dispatched report after operator reconciliation. |
| Reserved worker branches | Require a dedicated publisher, signed receipt, reviewed revision and fresh issue authorization. Workers in this mode publish but cannot refresh, merge or enroll. |

## Verification

See [pilot evidence requirements](../downstream-pilot.md#built-in-token-pilot). Test the actual job token separately from user-token discovery. Exercise pending, failed, stale and spoofed evidence, changed grants, lost replies, growing queues and the signed handoff. Local transport fixtures cannot prove GitHub enforcement.

## Compatibility and rollback

Keep old readers and exact callers. Migrate only after disabling and reconciling the previous owner. Stop writes before removing the new caller. Preserve mandatory CI and acceptance. See [recovery](../downstream-pilot.md#disable-and-recover).

## Limitations

Personal GitHub.com repositories only. GitHub enforces strict base currency, reviews and checks at merge. The API conditions the request on head, not on base, issue text, labels or administrative settings. The final reads reduce but cannot remove that race. Stop for concurrent administrative changes. A workflow failure is not evidence that nothing landed. The job token can suppress downstream events. Keep reports if the repository needs those events. No unattended live qualification is implied.
