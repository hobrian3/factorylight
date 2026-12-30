# Verify the integer processor

Use the downstream example as a disposable Git repository with `processor.py` at its root.
The processor reads one JSON integer and writes twice its value.
This local exercise needs no GitHub credentials or remote repository.

## Prepare the disposable repository

Start in a reviewed FactoryLight source checkout, with `examples/downstream/processor.py` available.
Install the trusted CLI first. Use Git, a commit identity and Docker on Linux amd64.
The commands copy only synthetic files, create local commits and pull a public image.
They do not push, change GitHub settings or enable automation.
Use one child shell so previous environment settings remain unchanged.

```sh
sh
lab=$(mktemp -d)
cp -R examples/downstream "$lab/target"
cd "$lab/target"
git init -b main
git add .
git -c user.name=Example -c user.email=example@example.invalid commit -m 'Freeze integer acceptance'
export FACTORY_HOME="$lab/state"
```

The new target contains the reviewed `.factory/ci.toml`, JSON cases and processor.
Review their contents before continuing. Never use these expected results for a different application.
The [ordinary PR guide](../../../../docs/downstream.md) uses this same target for offline workflow generation.
A local commit is not a hosted approval or protected-base qualification.

| Case in `.factory/cases.json` | Name | Input | Expected |
| --- | --- | --- | --- |
| 1 | `positive` | `3` | `6` |
| 2 | `zero` | `0` | `0` |
| 3 | `negative` | `-2` | `-4` |

FactoryLight 0.20.0 `verify` accepts only `input` and `expected` in each case.
The names identify the rows here, not fields in the JSON report.

Start at the trusted base commit with FactoryLight installed and Docker available on Linux amd64.
Save the checks outside the repository before you edit or switch revisions.

## Run the frozen acceptance checks

```sh
git show HEAD:.factory/ci.toml > "$lab/ci.toml"
git show HEAD:.factory/cases.json > "$lab/cases.json"
docker pull --platform linux/amd64 docker.io/library/python@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd
factory verify --repo . --verification "$lab/ci.toml" --out "$lab/state" --json
```

Change `value * 2` to `value * 3` in the disposable copy of `processor.py`.
Repeat the last command. Expect exit 1 on the positive case.
Restore `value * 2` and repeat the check. Expect exit zero and three passing cases.
Never replace the saved checks with files from the proposed change.
If Docker or the image is unavailable, restore the approved prerequisites and repeat the original check.
Do not change the expected cases to clear a failure.
For local caller preview and generation, continue with the [ordinary PR guide](../../../../docs/downstream.md#start-with-read-only-verification).
No hosted pass, failure or correction is established by these local checks.

## Keep evidence or clean up

Record the disposable path before leaving the child shell.

```sh
printf 'Keep the disposable target and evidence at %s\n' "$lab"
exit
```

The parent environment remains unchanged.
Delete only the recorded temporary directory when you no longer need its target, checks or replay evidence.
Keep existing repositories and shared Docker images.
