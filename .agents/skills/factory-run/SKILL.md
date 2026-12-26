---
name: factory-run
description: "Execute one already specified software-factory task against a named target with the local factory CLI. Use for an explicit request to run or dogfood a task, not for drafting, diagnosis or patch review."
---

# Run one factory task

1. Read the approved task, trusted profile and external tests. Never substitute [agent drafts](../factory-create-task/SKILL.md#agent-drafts) for these inputs. For a legacy profile only, if the operator wants reviewed presets from .factory/config.toml, append `--project-checks` to the command below. Check `factory run --help`, timeouts and retry budget. Record the target HEAD and local changes. For self-development use [a separate snapshot](../factory-self-improve/SKILL.md).
2. Both `run` and `resume` drain queued work. For one new task use a fresh private state directory outside the target. Set absolute `TARGET_REPO`, `TASK_FILE`, `PROFILE` and the authorized live `AGENT` (`codex` or `copilot`). For an explicit test or demo only, replace `--agent "$AGENT"` with `--demo`. Never substitute fixtures for live generation.

```sh
export FACTORY_HOME="$(mktemp -d)"
factory run --repo "$TARGET_REPO" --task "$TASK_FILE" --verification "$PROFILE" --agent "$AGENT"
```

3. Record the state directory, run ID and exit status. Keep the same FACTORY_HOME for `factory inspect "$RUN_ID"` and `factory status`. Exit 0 can mean queued. Check status before any resubmission. Let the harness handle retries.
4. Compare HEAD and working state. Report the agent, baseline, attempts, checks, duration, state and available artifacts under `$FACTORY_HOME/$RUN_ID`. Redact private diagnostics. Stop before integration.

## Local verification instead of delivery

For an explicit model-free check, use `factory verify --repo "$TARGET_REPO" --task "$TASK_FILE" --verification "$PROFILE" --json` or `factory verify --repo . --json` in a configured checkout. Never infer provider choice from the editor. A snapshot does not authorize delivery.

For either workflow, cite the revision and environment. Separate executed checks from plans and gaps. Do not generalize results beyond that evidence.
