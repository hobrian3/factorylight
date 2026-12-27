# Docker integration evidence in Factory CI

## Problem and justification

[PR 27](https://github.com/hobrian3/factorylight/actions/runs/52129541233) spent nearly twelve minutes on Docker integration. The merged commit had the same tree and ordered parents as the tested merge.

## Current architecture

Factory CI runs the full suite on PRs and main. Prepare release calls it again on tags before packaging.

## Proposed architecture

Always test PRs in full. After verification, a local reusable workflow records the environment fingerprint in a job name. GitHub records the called workflow revision and ref. On main, compare the tested merge tree and both parents with the actual merge. Confirm the merged PR and successful Docker step. On tags, accept only a successful main push for the exact commit. Main may itself have reused the PR result. Require one matching workflow run and two successful jobs in its current attempt. Rerun Docker integration on uncertainty.

## Alternatives

A PR head alone omits the base. A PR artifact would require trusting or authenticating its contents. Always repeating Docker remains the fallback.

## Dependencies

The hosted workflow uses read-only Actions, contents and PR metadata through GitHub CLI. The receipt job has no repository permissions. No application or installer depends on this lookup.

## Invariants

Keep the `verify` check, independent PR and main gates, package audits, native installation checks and separate operator approvals. Only the Docker pytest step can reuse results. Never download or execute PR artifacts for this decision.

## Verification

`tests/test_ci_reuse.py` exercises API fixtures, including stale parents, changed trees, skipped tests, forks and incomplete metadata. Inspect the called workflow SHA, job names and prior run ID in hosted CI before claiming any savings.

## Compatibility and rollback

Older runs have no receipt and cannot qualify. Revert the workflow change to resume unconditional Docker integration. No stored application data changes.

## Limitations

This trusts the reviewed workflow and GitHub metadata. It assumes the Docker tests depend on tracked content and selected environment inputs, not merge messages or timestamps. The fingerprint is not a bitwise comparison of every installed file. Runner changes, inaccessible merge objects or different API representations can prevent reuse.
