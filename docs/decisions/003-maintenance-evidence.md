# 003 · Separate static impact, isolated examples and judgment

Proposed for v0.19.0. Extends [002](002-harness-boundaries.md) without transferring approval authority.

## Problem and justification

A matching decision digest cannot show that a dependency still appears in the diagram. A correct option table cannot establish what an example prints. A candidate must not select its own rules or executable checks.

## Current architecture

```mermaid
flowchart LR
  Base[Approved mapping] --> Scan[Static source and guide checks]
  Git[Git objects] --> Scan
  Scan --> Reports[Private reports]
```

## Proposed architecture

```mermaid
flowchart TD
  Base[Approved mapping] --> Scan[Compare immutable Git objects]
  Base --> Examples[Explicit example selection]
  Git[Untrusted source and guides] --> Scan
  Git -->|text only| Examples
  Examples -->|fixed commands| Docker[Trusted CLI in isolated Docker]
  Docker --> Reports[Private evidence]
  Scan --> Reports
  Reports --> Owner[Operator decision]
  Grant[Private review grant] --> Review[Independent judgment on approved files]
  Review --> Reports
```

## Alternatives

A Markdown shell runner would give arbitrary prose execution rights. A second scheduler would split checkpoint ownership. Prefer narrow, approved examples and the existing maintenance triggers.

## Dependencies

The static analyzer reads Git objects, not provider adapters or GitHub. The maintenance entry point selects isolated examples separately. Examples cannot execute the reviewed repository or publish. See the [dependency map](../architecture.md#repository-maintenance).

## Invariants

Only base rules govern a PR. The managed worker uses the pinned mapping. No check grants write permission. Preserve independent acceptance and publication gates. Missing evidence stays visible. A reviewer cannot cancel a machine finding.

## Verification

Compare a changed import with a cosmetic edit and with an updated edge and rationale. Change a documented default without changing the option table. Check a successful example with the wrong output. Reconcile delayed and duplicate merges after restart.

## Compatibility and rollback

Earlier readers do not understand the expanded policy. Keep the matching reader for historical evidence. Disable selected enforcement before reverting mappings and then the checker. Renew affected grants separately. Do not reset the watcher checkpoint.

## Limitations

Literal imports do not prove runtime dependencies. Matching graph text does not prove direction or design intent. The trusted image checks the CLI installed there, not untrusted PR code. Ask an independent reviewer to compare actual behavior with the affected prose and decisions.
