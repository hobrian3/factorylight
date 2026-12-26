---
name: factory-create-task
description: "Turn an engineering request into one software-factory task file with independently checkable acceptance criteria. Use to draft or validate a task.toml, including a self-development task, before execution."
---

# Create one verifiable task

1. Inspect the target revision and approved requirements. Choose one outcome. Flag conflicts and missing authority before drafting.
2. Write a new TOML file with non-empty `id`, `title`, `description`, `allowed_paths` (exact relative UTF-8 files), and `acceptance_criteria` (strings). Optional `context` lists extra read-only files. For functional work, reproduce the defect on the committed base. Preserve passing controls and require all mandatory checks on the candidate. Reserve `kind = "documentation"` for documentation-only edits.
3. Propose an external browser, data or legacy verification profile. For legacy pytest, use `execute(data)` to check the container's JSON response. Keep trusted tests, baselines and expected data outside the target. Never run target code on the host. Project tests supplement independent acceptance.
4. Review the profile and tests separately. Check TOML syntax with Python 3.12+ and tomllib. Report syntax and schema checks separately. Never queue a run for validation.

Return paths, proposed coverage and unresolved assumptions. Distinguish plans from executed checks.

## Agent drafts

Use only the relevant rows. These are proposals, not task fields, trusted requirements or Factory enforcement. No role may weaken acceptance.

| Draft | Include |
| --- | --- |
| Planner: acceptance rubric | Approved source and ID → observable outcome → pass and fail conditions → required evidence. |
| Test proposal for independent review | Risk → synthetic input → expected result from the spec → external assertion. Include a reproducer, passing control and edge case. |
| Architecture impact | Give a reason if unchanged. Otherwise cite the pinned decision. Diagram components, data flow and trust boundaries. Label proposed changes, invariants, failure paths, alternatives and rollback. |
| Implementer: documentation | Reader → changed action → minimal example → expected result and limits. Use the authoritative guide and its template. Request missing write scope. |

For optional version 1 data requirement mapping, keep the approved committed spec in `context` only. The operator approves the external mapping and independent cases separately.
