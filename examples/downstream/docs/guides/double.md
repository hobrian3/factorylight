# Verify the integer processor

Use the downstream example as a disposable Git repository with `processor.py` at its root.
The processor reads one JSON integer and writes twice its value.

| Case in `.factory/cases.json` | Name | Input | Expected |
| --- | --- | --- | --- |
| 1 | `positive` | `3` | `6` |
| 2 | `zero` | `0` | `0` |
| 3 | `negative` | `-2` | `-4` |

FactoryLight 0.20.0 `verify` accepts only `input` and `expected` in each case.
The names identify the rows here, not fields in the JSON report.

Start at the trusted base commit with FactoryLight installed and Docker available on Linux amd64.
Save the checks outside the repository before you edit or switch revisions.

```sh
lab=$(mktemp -d)
git show HEAD:.factory/ci.toml > "$lab/ci.toml"
git show HEAD:.factory/cases.json > "$lab/cases.json"
docker pull --platform linux/amd64 docker.io/library/python@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd
factory verify --repo . --verification "$lab/ci.toml" --out "$lab/state" --json
```

Change `value * 2` to `value * 3` in the disposable copy of `processor.py`.
Repeat the last command. Expect exit 1 on the positive case.
Restore `value * 2` and repeat the check. Expect exit zero and three passing cases.
Never replace the saved checks with files from the proposed change.
Delete the temporary directory and disposable repository when you no longer need the evidence.
