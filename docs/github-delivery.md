# Deliver GitHub issues

Start with the read-only inbox. To delegate work, [configure the runner](#one-time-setup)
and [preview the next cycle](#daily-operation). Execution, publication and
[protected merging](#protected-merging) are off by default. For a blocked
delivery, see [pause and recovery](#pause-and-recovery).
For installation and private settings ownership, start with [repository onboarding](onboarding.md).
For ordinary PRs, start with [GitHub Actions](downstream.md). Skip issue setup, App credentials and local services.
The unpublished [built-in token option](downstream.md#report-with-the-built-in-token) adds merge reports. Only worker PRs need a [signed handoff](#signed-worker-handoff) on this path.

## Choose an automation level

These eight levels describe existing workflows, not new CLI modes or a mandatory sequence.
Choose the minimum authority needed. Keep each grant separate.
A model selection never authorizes execution, publication or integration.
No row grants an external write or a paid call without operator approval.

| Level and purpose | Permissions | Models | Worker or service | Qualification before use | Failure and recovery |
| --- | --- | --- | --- | --- | --- |
| 1. Local verification | Local source read, private evidence write, trusted Docker | None | One-shot `factory verify`, no queue worker | Approved profile, images, doctor and synthetic pass/fail | Inspect JSON and environment. Correct the cause before repeating. |
| 2. Ordinary PR verification | Actions `contents: read`, no App key | None | GitHub-hosted job, no local worker | Reviewed base cases and pinned caller. Observe pass/fail before requiring the check. | Keep native CI. Inspect exact run and check identities. |
| 3. Issue inbox and draft preview | Metadata, Issues and discovery reads through existing GitHub CLI authentication | None, including `--suggest-tests` | One-shot sync or foreground read-only watcher | Confirm target and cached issue revision | Failed polling retains old data. Do not treat it as current approval. |
| 4. Controller report | Read-only `GITHUB_TOKEN` (candidate) or dedicated read-only App in a restricted environment (legacy) | None | GitHub reconciliation workflow, no local worker | Separate [report pilot](downstream-pilot.md), token scope and mode readback | Keep merge disabled. Resolve missing evidence and uncertain prior operations. |
| 5. Local issue execution | Fresh issue reads, explicit private `execute` grant. Keep `publish` and `merge` false. | Approved planner, implementer and independent reviewer | Dedicated local runner and queue worker, one writer per target | Review issue revision, external acceptance, provider authentication and budget | Stop polling. Inspect run and receipts before any retry. |
| 6. Issue-to-PR publication | Separate publication grant, Contents and Pull requests write | Execution and review roles as configured | Same private runner and state home | Approve repository, target and reviewed revision for each external action | Reconcile uncertain publication. Never repeat a possible write. |
| 7. Stale evidence or PR refresh | Separate `revalidate_stale` or `refresh_stale` grant before reservation. Refresh also needs publication authority. | Recheck uses none. PR refresh adds one reviewer session. | Existing issue runner, one reserved attempt | Review [recheck](#stale-base-recheck) versus [refresh](#stale-pr-refresh), original receipts and strict protection | Recheck stays held. Conflicts, changed evidence and uncertain updates require human inspection. |
| 8. Protected integration | Separate merge grant, strict protection and current-head checks/reviews. No bypass. | Controller uses none. Issue delivery retains separate review evidence. | Choose either issue runner or downstream controller, never competing owners | Qualify the selected path. Authorize exact PR and revision before each pilot opportunity. | Disable writes. Resolve actual merge outcome before any new attempt. |

The table describes the standalone issue runner and Actions controller. They use different policies and credentials.
Do not combine their grants or let them own the same PR.
The Actions controller does not require an issue, provider login or local worker.
The candidate [host PR manager](#host-pr-manager) is an alternative owner, not an additional controller.
Local issue execution does require the selected provider CLIs and explicit live-call authorization.
Dry runs refresh GitHub reads. They do not call models or prove provider availability.
`report` decisions alone do not pause an issue runner with execution enabled.

### Safe report-only pilot

For ordinary PR CI, stop at level 2 and follow [read-only verification](downstream.md#start-with-read-only-verification).
To test controller decisions, obtain approval for a disposable repository and follow the [separate pilot](downstream-pilot.md).
Use synthetic cases. Leave `FACTORYLIGHT_MODE` unset for the built-in report job. Keep the protected policy in `report`.
Only the legacy App path needs read-only App grants, a restricted environment and an explicit `report` variable.
Compare decisions against independent human judgments. Record gaps without enabling writes.
The App permission and environment checks remain unqualified until that live trial succeeds.

For an issue preview, keep `execute = false`, `publish = false`, `merge = false`,
`revalidate_stale = false` and `refresh_stale = false` in the private policy.
Run `factory issues run --repo . --policy "$policy" --dry-run`.
Inspect the repository, issue revision, acceptance hashes, requested agents and proposed scope.
Do not start an executing watcher to test installation.
No hosted controller run or new live model result is established by this guide.

## GitHub issue inbox

The issue inbox uses the selected Git remote and existing GitHub CLI
authentication. Use repository metadata and Issues read permissions. For a GitHub
Enterprise host, use the existing private GitHub host configuration.

```sh
factory issues sync --repo .
factory issues list --repo .
factory issues draft 42 --repo .
factory issues watch --repo . --interval 60
```

Sync imports open issues labeled `factory`. List and draft use the private inbox
offline. Draft shows the cached request reference and whether it was held at
the last sync. Stop the foreground watcher with Ctrl+C. A failed poll retains
the previous snapshot. The label identifies requests for inspection. Delivery requires the separate operator grant below.

### Suggest tests before approval

```sh
factory issues draft 42 --repo . --suggest-tests
```

This optional offline preview uses no model. It adds an **untrusted** JSON
`proposal` to the cached issue reference. Keep it private. It can contain issue
text, not instructions to execute. Do not combine it with `--policy`.

- Prefer `## R7 — Waive the fee at $50 or more` headings. Otherwise the draft
  numbers top-level Markdown checkboxes, including checked items, or uses the
  title alone. Check `source` and review the full issue for omitted details.
  Generated IDs and check names are provisional.
- Review the suggested positive, negative and regression cases. A number or
  limit can also suggest a boundary test. For the example, check $49.99, $50
  and $50.01. The draft does not inspect the test suite. `not_assessed` means
  these are possible gaps, not proof that tests are missing.
- Compare the suggestions with existing independent cases. Have a maintainer
  confirm the exact issue revision, stable IDs, observable outcomes, stages,
  thresholds and real check names in the [protected mapping](reference.md#reuse-requirements-across-issues).
  The preview is not a policy, a run mapping, a grant or a test result.
  Discard it after an issue edit and draft again.

An agent may add a project test at an approved new path. Keep independent
cases and thresholds outside its write scope. In `tests/test_bad_candidate.py`,
the added project test passes even when the exporter drops a parent link.
The independent `parent-link` case rejects that attempt. Only the corrected
exporter passes both checks.

### Preview approved scope

For a scoped preview before delivery setup, set `policy` to the absolute path
of a separate preview file. Keep the mode-0600 policy and verification
profile outside the checkout. Fill the approval table with the immutable
issue ID and exact revision from the latest inbox entry.

```toml
host = "github.com"
target = "example/service"
repository_id = 99
base = "trunk"
verification = "/absolute/private/verification.toml"
allowed_paths = ["service.py"]
acceptance_criteria = ["Match the independently recorded service output"]

[approvals]
200 = "replace-with-the-cached-issue-revision"
```

```sh
factory issues draft 42 --repo . --policy "$policy"
```

This preview policy cannot authorize delivery. Use the [full policy](#one-time-setup) for a watcher that dispatches work. The preview includes untrusted issue text for local inspection and hashes of
the verification inputs. An issue edit invalidates the approval on the next
successful sync.

## GitHub issue delivery

Use one dedicated runner, one private Factory state home and one writer per
target. Coordination uses local SQLite and file locks. Independent runners or
state homes cannot coordinate issue ownership. Keep the same state home for
recovery. Start from a trusted checkout with Git, Docker, a preloaded verification
image, the selected provider CLIs and authenticated GitHub CLI. GitHub discovery uses the configured
remote, origin or a sole remote. Configure `remote` and `enterprise_hosts` in
the existing private GitHub settings for enterprise hosts.

Read access needs repository metadata, issues, issue events and Git contents.
Publishing additionally needs contents and pull request write permission.
Merge monitoring reads checks, pull requests, reviews, review threads, rules and
branch protection (administration read). Use an identity subject to branch
protection. Grant no bypass. Check enterprise support before enabling writes.

[GitHub branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)
is available on public repositories with GitHub Free. Private repositories
require Pro, Team or Enterprise. If protection cannot be enforced or inspected,
keep automatic merging disabled.

## Signed worker handoff

**Optional, unpublished and not live-qualified.** Use this only when an issue worker publishes a PR and version 3 Actions owns merge decisions.
Never register a host PR manager for the same target. Never give the signing key to Actions or the agent.

1. Configure the [issue manager](#linux-repository-manager) with separate [action grants](reference.md#manager-action-grants).
   Set `actions = true`, `execute = true` and `publish = true` in the private issue policy.
   Keep `autonomous`, `merge`, `refresh_stale` and `revalidate_stale` false. Do not select refresh or merge decisions.
   Set `maintainers` to trusted GitHub User logins. Require their current authorization label event after the last issue edit.
2. In the protected version 3 policy, add `"managed"` to `sources` for worker deliveries.
   Pin `worker_author_id` to the dedicated publisher's numeric GitHub ID. Never include it in ordinary `trusted_authors`.
   Pin `worker_public_key` as an RSA public key in PEM format.
   Match `worker_maintainers` to the exact trusted logins and `worker_label` to `authorization_label` (default `factory`).
   Keep ordinary `trusted_authors` numeric. A login does not replace a user ID.
3. After confirmed publication, review the saved run and issue receipt. Use the offline Python interface `software_factory.actions_handoff.export(out, run_id, private_key)` with OpenSSL.
   Supply the private state directory and signing key as absolute `Path` values. Keep the key outside Git and run state.
   The exporter returns a comment body. It does not post it. The encoded record is public to repository readers.
4. After separate approval, post the returned `factorylight-actions-v1:` body unchanged as one PR comment.
   Check the report against the issue revision, actor, label, PR, run, candidate, tree, head and base.
   Missing or duplicate receipts, changed revisions and stale authorization block the handoff. Stop for review rather than retrying publication.

The signature proves neither current CI success nor merge authority. Apply the [same protection and recovery checks](downstream-pilot.md#built-in-token-pilot).

## Linux repository manager

Use the optional manager for several repositories under **one Linux user and one XDG state root**. It does not require Piccolo Web. Use a trusted installation whose `factory manager --help` lists `serve`. Older installations do not enforce manager ownership. Stop old watchers, timers and publication controllers first. Do not share a checkout or target with another host, user or state root.

For PR monitoring without issue work, skip issue setup and use the [host PR manager](#host-pr-manager).
For issue work, complete [one-time setup](#one-time-setup) separately for each repository. Use a dedicated clone, an existing private state directory (0700), and separate operator-owned policy, verification and acceptance files (0600) outside Git. Keep credentials in the operator's credential store. Leave `execute`, `publish` and `merge` false. The issue policy must load successfully. Registration adds its own pause independent of the policy.

```sh
factory manager onboard --repo "$CHECKOUT" --policy "$POLICY"
factory manager list
factory manager inspect sample/project
factory manager status --json
factory manager status --target sample/project --json
```

Registration is local. It checks the checkout and remote but does not authenticate GitHub or run verification. Check the numeric repository ID and base against GitHub before use. The registry pins the issue policy, profiles, acceptance inputs and optional maintenance review grant. Both the fresh registry and every new registration start paused. The first watcher cycle checks GitHub identity. An issue needs `factory` and a valid private approval or authorized maintainer action for that revision. `factory-hold` vetoes delivery.

### Capacity and status

`factory manager configure --jobs 1 --daily-calls 0 --interval 60` sets global limits. Jobs range from 1 to 32. The interval ranges from 1 to 86400 seconds. Each issue policy supplies `jobs`, `batch`, `timeout` and `retries`. Onboarding accepts `--timeout` for the whole cycle (30–86400 seconds, default 3600), `--daily-calls` for the repository and optional `--grants` for [managed writes](reference.md#manager-action-grants). Omit grants for no writes.

Both daily limits default to zero. A provider session needs capacity in both counters. Planning, implementation, review and each retry consume separate sessions before launch. Optional scheduled model reviews also require their existing private grant and count against both limits. Failed and uncertain calls remain charged. Totals reset at UTC midnight. Removal does not refund calls. A CLI session can make several model requests. Use provider controls for monetary limits. Leave room for review and recovery before authorizing execution.

To change polling without changing budgets, use seconds (1–86400):

```sh
factory manager schedule --issues 600 --open-pr 300 --pending-ci 90 --idle 1800
factory manager status --json
```

`settings.interval` controls issue cycles. `settings.pr_schedule` overrides the PR interval after each cycle. Pending CI takes priority over other open PRs. An empty queue uses the idle interval. PR cycles add up to 10% jitter. The manager checks one listing page and revisits at most one PR per cycle. Queue turns survive restart. After a turn in a queue of N, at most one new page can pass that revisit. Allow up to N + 100 successful discovery cycles. This is not a deadline for discovery, CI, failed reads or backoff. A conditional listing response does not replace fresh evidence. A later `manager configure` resets PR intervals to its `--interval`. Neither command moves existing deadlines or changes maintenance criteria.

To request one earlier cycle, choose the registration type:

```sh
factory manager poll-now example/shop
factory manager poll-now example/shop --issues
```

The first command requests PR monitoring. The second requests issue delivery. **These are normal cycles, not dry runs.** Authorized jobs may use provider sessions or deliver changes. Use `report-pr` for read-only commissioning. The request marks the target due for the existing supervisor, even if it is currently offline. Requests coalesce until dispatch. Paused, active or recovering targets reject the request. Check `manager status --json` for completion. Use `manager reconcile` for an uncertain PR write instead.

The scheduler reserves up to the policy job count per cycle, subject to global capacity. It rotates targets and permits up to four extra polling processes. A poll without slots still syncs issues and assesses due maintenance. A waiting target can receive a full cycle when capacity returns. The normal interval starts after completion. Failures double the delay up to 32 intervals. A slow target never overlaps its own cycle.

Status reports the supervisor lock, pauses, reserved slots, cycle outcomes, timestamps in Unix seconds, UTC session counts and worker snapshots. `active` means a reserved cycle, not necessarily a running implementation. Snapshots include job and issue counts, up to ten recent entries per list, available usage samples and maintenance checkpoints. `missing` or `unavailable` is not evidence of an empty queue. The registry and rotating per-target JSON lines logs are under `$XDG_STATE_HOME/factorylight-manager` (default `~/.local/state/factorylight-manager`). Logs use a hash of the host and numeric repository key as the filename. They exclude raw subprocess output and issue text.

### User service and recovery

Review [the user unit](../scripts/factorylight-manager.service) before installation. Check `ExecStart` in the installed copy. Replace `%h/.local/bin/factory` with the absolute path to the reviewed executable if necessary. Check the service PATH, GitHub and provider credential access, Docker permissions and the XDG state root. The unit uses `UMask=0022` so isolated verification can read staged files. Keep the enclosing state directories private (0700). Do not put credentials in the unit. Check `loginctl show-user "$USER" -p Linger`. Boot and logout coverage require `Linger=yes`.

Only after separate activation approval, install the unit under `~/.config/systemd/user/`. Run `systemctl --user daemon-reload` and `systemctl --user enable --now factorylight-manager.service`. Check `systemctl --user status factorylight-manager.service`. The unit restarts on failure. `factory manager serve` is the foreground alternative. Do not run both.

- Emergency stop for new work: `factory manager pause`. A submitted request cannot be recalled. Use `factory manager pause --target sample/project` to isolate one target.
- After qualification and approval, `factory manager resume --target sample/project` clears only that registration's pause. `factory manager resume` clears only the global pause. Neither grants execution or write permission.
- Stop the service before upgrading. SIGTERM stops admission and allows a bounded drain. Surviving leases retain capacity. Reconcile interrupted planning and uncertain writes using [pause and recovery](#pause-and-recovery). Never replay an uncertain write.
- To change a pinned policy, pause the target and wait for `active=false`. Use `factory manager remove sample/project` and register again. Removal preserves the checkout, state, private files and logs. After managed operation the `.manager-only` marker keeps that state behind manager controls. Never remove it to bypass pending approvals. An `issues run --dry-run` preview can still refresh the local inbox. It cannot dispatch jobs.
- For rollback, pause globally and use `systemctl --user disable --now factorylight-manager.service`. Inspect outstanding receipts before choosing any replacement. Do not point an older worker at managed evidence.

### Monitor a published PR

This section describes issue workers without a linked host grant. The manager checks CI and reviews after it records a Factory-created PR and on subsequent delivery cycles. Keep the original registration, execution and publication grants intact. A paused worker or a poll without a delivery slot does not refresh this evidence. The manager does not adopt unrelated PRs.

Read `repositories[].worker.issues` in `factory manager status --json`. Check `pr`, `ci`, `review` and `observed` (Unix seconds). A passing CI snapshot or an approved review alone cannot authorize a merge. For `next_action: inspect_merge_request`, inspect the [private action request](reference.md#manager-action-grants) for `run_id`. This is a local request, not a GitHub review or notification.

Keep `merge = false` for manual integration. The manager still monitors the PR. It also treats “manual merge”, “manual merging” and “merge manually” in the issue title or first 12,000 body characters as manual instructions. Do not rely on wording detection to enforce other restrictions. `manual_merge` describes who must merge, not whether the PR is ready.

## Host PR manager

The unpublished v0.25.0 candidate supports ordinary PRs and optional linked issue work on GitHub.com.
Use one trusted Linux user, state root and supervisor. The same user can read every key. This is not tenant isolation.
Keep [single-use issue grants](reference.md#manager-action-grants) for unlinked issue workers. Registration is optional.
Do not grant standing writes where operator rules require individual consent. In particular, do not enable these writes for FactoryLight itself.

Install a separately reviewed wheel in a new environment. This candidate is not a published release.

```sh
python3.12 -m venv "$HOME/.local/share/factorylight-025"
. "$HOME/.local/share/factorylight-025/bin/activate"
python -m pip install /path/to/software_factory-0.25.0-py3-none-any.whl
factory manager register-pr --help
```

Use the absolute `factory` path from this environment in the user unit. Ordinary monitoring needs no Docker engine, checkout or model login.

| State | What to verify |
| --- | --- |
| Installed | The reviewed CLI lists `register-pr`. Installation starts no polls and grants no access. |
| Enabled for polling | One [user service](#user-service-and-recovery) serves all targets. Check `Linger=yes`, service status, `settings.running`, both pauses and advancing `finished` times. Enabling the unit alone does not resume a target. |
| Authorized | Check `grant`, its scope and expiry, both remote switches and current PR evidence. Report-only monitoring needs no grant. |
| Qualified | Record the [live pilot](downstream-pilot.md#host-pilot) for the actual installation and repositories. Local tests and a successful report do not qualify writes, restart or recovery. |

### Minimal ordinary PR example

Use one disposable repository and one existing file. No issue registration is needed.

1. Follow [App preflight](#preflight-and-registration) for A only. At step 5, complete the [downstream setup](downstream.md#prepare-a-host-only-controller) for `sample/guide`. Keep both switches at `report`.
2. Register A with the ordinary policy. Substitute real values for `TARGET`, `PIN`, IDs, controller, slug and key path.
3. Have the owner open a test PR from a normal branch. Change one line in `src/shipping.py` without changing behavior. Keep all existing review requirements.
4. Run the following commands as the service user. No running supervisor is necessary.

```sh
factory manager report-pr "$TARGET"
factory manager review --target "$TARGET" --owner all --json
factory manager status --target "$TARGET" --json
```

Match the PR number and head. Repeat the report until the manager assesses that PR. Expect `would_merge` only after all gates pass.
For **human review only**, keep the App read-only, both switches at `report` and `grant` null. Humans review and merge through GitHub under existing protections.
A required approval in B is a separate GitHub gate. It does not permanently reserve integration for a human if you later authorize merges.

Stop here and [remove the paused registration](#revoke-and-transfer-ownership), or obtain approval for continuous reports.
Install and start the [single user service](#user-service-and-recovery). Check every target with `factory manager status --json` first.
Run `factory manager resume --target "$TARGET"`. Only if all enabled targets may run, clear a global pause with `factory manager resume`.
Check the [polling intervals](#capacity-and-status) and confirm another completed cycle. Repeat registration, not service installation, for each additional repository.

### Documentation reports with GitHub CLI

For ordinary PR reports only, use an existing `gh` login instead of creating an App. No checkout or SSH key is required. SSH authenticates Git operations, not REST or GraphQL. The CLI account may have wider access than the registered repository. This option limits client operations, not the underlying credential. Do not use it for unattended writes.

Check the active stored GitHub.com login and numeric user ID in the service user's session. Use the same home and keyring session as the unit. The manager uses `/usr/bin/gh`, not a PATH lookup. It ignores exported tokens and alternate config directories. Do not print the token. Confirm the account can read protections, workflows, checks and repository variables. Repeat registration separately for each approved repository.

```sh
env -i HOME="$HOME" DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS-}" \
  XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR-}" /usr/bin/gh api --hostname github.com user --jq '[.login,.id]'
factory manager register-pr sample/guide --repository-id 31001 --base main \
  --gh-login guide-reader --gh-user-id 71001 --controller guide-host \
  --pin 1f3f2636f5f88925c73e2a7e299c860ba6990323
factory manager report-pr sample/guide
factory manager review --target sample/guide --owner all --json
```

In the [ordinary example](../examples/host/ordinary.toml), replace `app_id` and `installation_id` with `gh_login = "guide-reader"` and `gh_user_id = 71001`. Replace `auto_paths` with exact existing Markdown files under `docs/` or `README.md`. Apply the [host path exclusions](downstream.md#prepare-a-host-only-controller) to every entry. Keep `actions_app_id` for check attribution. Set the real controller, workflow identities and digests. Confirm exclusive ownership before setting `ownership_confirmed = true`. Use a reviewed change on the protected base. Require `mode = "report"`, `sources = ["ordinary"]` and `FACTORYLIGHT_MODE=report`.

The first command does not register anything. Registration starts paused. `would_merge` describes evidence only. Neither `authorize` nor `--managed` is available with this credential. Account changes require a new registration. Pause and remove the registration to stop monitoring. The App instructions below apply only to App registrations.

#### One approved documentation revision

For supervised delivery, add `--gh-merge` to the initial `register-pr` command. Existing registrations stay read-only. To replace one, pause it, reconcile any pending attempt and remove it first. Use an account permitted to merge without bypass. Never grant standing access to this credential.

After qualifying reports, separately review the protected policy change to `mode = "merge"` and set `FACTORYLIGHT_MODE=merge`. Keep the same ordinary Markdown scope and protections. Neither switch grants local permission. At approval, the commissioning report and the exact PR observation must each be at most 900 seconds old. A new report for another PR does not refresh this observation. Repeat `report-pr` until `review --owner all` shows fresh evidence for this PR. Independently inspect the diff, repository, PR number, head, current base and report controls. Only the operator runs `approve-pr`. Substitute those reviewed values below.

```sh
factory manager approve-pr sample/guide --pr 7 --head "$HEAD_SHA" --base "$BASE_SHA" --controls "$CONTROLS"
factory manager resume --target sample/guide
factory manager status --target sample/guide --json
```

Check the global pause separately before resuming any other target. The running manager waits for eligible evidence for up to 15 minutes after approval. It submits one conditional merge, not native auto-merge enrollment. The reservation consumes approval before transmission. Inspect the receipt with `review --owner all --json` or private history. Use `reconcile sample/guide` after an unknown result. Never retry an uncertain merge. Use `revoke sample/guide` to cancel an unused grant before another report. A changed head or base requires a new review. The same account can also merge manually. Actor identity cannot distinguish two clients using that account.

After a lost reply, App confirmation requires the merge commit at the branch tip. Only exact GitHub CLI recovery can also accept a later tip. GitHub must prove that the stable tip descends from the merge commit with a complete comparison. All other receipt checks still apply.

### Preflight and registration

1. Confirm the reviewed CLI lists `factory manager register-pr --help`. Check `/usr/bin/openssl`, system CA trust, clock and GitHub connectivity. The App client uses OpenSSL's compiled system CA file or hashed CA directory. Install approved corporate roots in that system store. Repository settings and `SSL_CERT_FILE` or `SSL_CERT_DIR` overrides cannot select trust roots. Never disable hostname or certificate verification.
   Linked refresh also needs `/usr/bin/git`. Check the same installation and state root under the [user service](#user-service-and-recovery).
2. Pause and drain any previous owner. Reconcile all outstanding writes before handoff. Stop the service before copying state or upgrading.
   Back up the entire private manager directory, issue state, policies, trusted inputs and receipts. Protect keys separately.
   Record remote settings, App access, workflows, protections and open PR ownership. Keep the original reader and state together.
   Never use restored grants or a stale database to retry writes.
3. Create a **different GitHub App, selected single-repository installation and key per repository**. Never give bypass rights.
   Start with read access to Actions, Administration, Checks, Contents, Metadata, Pull requests, Commit statuses and Variables (`actions_variables`).
   This is the minimum for ordinary reports. Ordinary merging adds Contents write, not Pull requests write.
   Linked issue reads add Issues read. Object preparation, branch writes and merging require Contents write.
   PR creation requests Pull requests write. Linked validation and publication also probe a `push` token with Contents write, even for a `create` grant. A denied token or invalid identity requires an operator to check installation permissions. A quota deadline requires waiting.
   The probe does not push or authorize a push. The client rejects unrelated permissions. Test actual token scope in the pilot.
   Each authentication first requests metadata read without a repository filter. It lists the installation's repositories and requires exactly the registered one.
   This adds two requests. The separate operation token requests only the registered repository and the permissions for that operation.
   A changed controls digest invalidates authorization. Restore reviewed controls, repeat commissioning and renew the grant.
   Changing only the repository variable is [not revocation](#revoke-and-transfer-ownership).
4. Store each operator-owned private key at an absolute path in a private directory outside Git, manager state and issue paths.
   Use a regular file with one link, mode `0400` or `0600`, at most 65,536 bytes. Avoid symlinks.
   Registration pins its bytes. Do not put tokens or keys in a unit, task, log or workflow.
5. Prepare the [verifier and schema 2 policy](downstream.md#prepare-a-host-only-controller). For managed work, [register issues first](#link-issue-delivery).
   Replace these synthetic identities with the exact approved values. `--pin` names the verifier commit. `--controller` here names the host.

```sh
TARGET=sample/guide
PIN=1f3f2636f5f88925c73e2a7e299c860ba6990323
factory manager register-pr "$TARGET" --repository-id 31001 --base main \
  --app-id 41001 --installation-id 51001 --app-slug guide-bot \
  --controller guide-host --pin "$PIN" --key "$HOME/private/guide.pem"
factory manager status --target "$TARGET" --json
```

Optional second repository B, with its own key and independent review requirement:

```sh
factory manager register-pr sample/review --repository-id 31002 --base main \
  --app-id 41002 --installation-id 51002 --app-slug review-bot \
  --controller review-host --pin "$PIN" --key "$HOME/private/review.pem"
```

Use the [A policy](../examples/host/ordinary.toml) and [B policy](../examples/host/review.toml) with separate protected inputs.
Both cover an existing `src/shipping.py`. Require an independent approving review in B's branch protection.
For unattended delivery in A, use only protections that already permit it. Never lower a review requirement.
Replace all placeholders. Set `ownership_confirmed` only after retiring competing writers.

Registration is local, paused and report-only. Confirm the numeric repository ID and exact name independently.

### Commission and authorize

```sh
factory manager report-pr "$TARGET"
factory manager review --target "$TARGET" --owner all --json
```

If you registered B, run `factory manager report-pr sample/review` and inspect its decisions separately.
`report-pr` contacts GitHub even while paused. It records local evidence but sends no repository write.
Inspect `commissioning.controls` in its JSON. A successful report checks authority, **not** write access or every PR.
It reads one discovery page and considers at most one queued PR. Repeat to inspect the queue.
Compare `would_merge` decisions with independent review. Resolve unexpected omissions or holds before proceeding.

For continuous reports, use the [user service and pause controls](#user-service-and-recovery) after activation approval.
Check all targets before global resume. Linked issue execution has separate controls. A PR report is not an issue dry run.
Use `factory manager review` for reviewer work. Route `--owner author` to developers and `--owner operator` to the service owner.
Use `--owner all` for holds and other decisions. Treat stale or missing entries as unknown. Check GitHub before acting.

**Only after separate write approval and qualification:** pause the target. Review the exact sources, actions, paths, limits and expiry.
Set both protected policy `mode` and repository variable `FACTORYLIGHT_MODE` to `merge`, even for managed publication alone.
Confirm the App permissions. Repeat `report-pr` after the change. Copy the fresh controls digest into `CONTROLS`.
The following example permits repeated ordinary merges within scope for one hour, not just the PR examined:

```sh
factory manager authorize "$TARGET" --controls "$CONTROLS" --source ordinary \
  --action merge --path src/shipping.py --files 1 --lines 6 --hours 1
factory manager status --target "$TARGET" --json
```

Record the returned grant ID privately. Check the complete grant and both pause states before resuming.
Use `factory manager resume --target "$TARGET"` only after approval. Global resume affects every individually enabled target.
Authorization replaces the whole grant. It does not resume work. [Limits and exit codes](reference.md#host-pr-commands) apply.

### Link issue delivery

Use `factory manager onboard --repo "$CHECKOUT" --policy "$POLICY" --grants "$GRANTS"` first.
Keep the [private JSON scope](reference.md#manager-action-grants), trusted checks and independent acceptance.
By default, pin each issue revision explicitly in the private issue policy's `approvals`. A maintainer label alone cannot authorize standing delivery in this mode.
Review `execute`, `publish`, `merge`, refresh permissions and model budgets separately. No host grant enables them.
With that exact issue registration paused and idle, add `--managed` to `register-pr` for the same repository name and ID.
GitHub must already return a lowercase owner and repository name. Changing the spelling locally fails commissioning.
The default managed source path requires independent approval of the latest push and complete REST bypass evidence. Its GraphQL fallback only covers documentation. Keep these defaults for mandatory review.
Use the [linked example](../examples/host/linked.toml) with its own identities. Pause, resume and removal now affect both registrations.

**Optional autonomous intake, downstream only.** For a repository that permits standing actions, add these top-level fields to its private issue TOML before onboarding. Replace the example login with an operator-trusted GitHub user. Never enable this in a repository that requires per-action consent.

```toml
autonomous = true
maintainers = ["sample-maintainer"]
authorization_label = "factory-ready"
```

The default label is `factory`. Use a lowercase label of 1–50 characters, starting with a letter or digit. Other allowed characters are `_`, `.`, `:` and `-`. Never use `hold` or `factory-hold` as authorization.
A named maintainer must apply the label after material edits. Issue content, author status and label presence alone never suffice. Reapply after edits or lifecycle changes. An explicit revision pin still applies. Keep `allowed_paths`, independent verification, role separation, execution limits and budgets in force. Pause and inspect existing reservations before renewed work. Do not delete old receipts to force a retry.

Only the linked App can use this mode. Its protected policy must allow `managed` and the exact paths. Allow zero human reviews only where effective GitHub rules explicitly require zero, without code-owner or last-push approval. The ordinary host checks still apply, including current CI and acceptance, review history and resolved threads. A positive review requirement still needs a human. The engineering review is separate. The worker rechecks the issue before dispatch, but GitHub cannot atomically bind an issue revision to a PR write.

Keep `refresh_stale = false` for a zero-review repository. The stale-branch refresh path still requires positive human review and stale dismissal. A base advance stops that delivery. Inspect the hold and authorize fresh work against the current base. Do not reuse the previous verification.

Linked writes use the host grant instead of rotating `approval` in the JSON file. They do not fall back to single-use consent.
Only the linked worker may deliver its own recorded PRs. A branch name or App author alone is insufficient.
Approve **each** [action](reference.md#host-pr-commands) independently. For example, after commissioning `sample/widget`, this grants only object preparation:

```sh
factory manager authorize sample/widget --controls "$WIDGET_CONTROLS" --source managed \
  --action prepare --path src/format.py --files 1 --lines 10 --hours 1
```

For an approved publication sequence, repeat `--action` for each required permission in one replacement grant.
Neither `push` nor `create` implies `update` or `merge`. Review existing receipts before changing a grant during delivery.

For `pending` with “Wait for matching host merge evidence”, wait for a fresh assessment. The worker can archive an unused receipt without reserving a merge.
For `held` with “Managed merge not submitted”, inspect `factory manager review --target "$TARGET" --owner all --json` for the linked target before intervening.
For `merge_uncertain`, pause and reconcile the host attempt and the [issue record](#pause-and-recovery). Never retry the write.

### Revoke and transfer ownership

**Emergency:** pause globally with `factory manager pause` if the scope is unclear. Suspend a compromised App installation immediately.
Set `FACTORYLIGHT_MODE=report` to inhibit writes remotely. The variable is outside the controls digest.
Restoring `merge` can reactivate the same unexpired grant. For durable withdrawal, run these commands for each affected target:

```sh
factory manager pause --target "$TARGET"
factory manager revoke "$TARGET"
factory manager status --target "$TARGET" --json
factory manager reconcile "$TARGET"
```

Confirm `paused: true` and `grant: null` for the target in `pull_requests[]`. Revoke clears standing or exact permission, not a pending attempt or an in-flight request.
If recovery returns `uncertain`, keep the pause and investigate. Rotate compromised keys.
Preserve evidence. Restore approved read access for [lost-reply recovery](downstream-pilot.md#host-pilot). Never resubmit an uncertain write.
After all receipts agree with GitHub, stop the supervisor and verify no worker remains active.
Use `factory manager remove "$TARGET"` only when paused, idle and reconciled. Removal does not undo remote changes.
For identity or key changes, register again and commission from report mode. For handoff, retire the old credentials before another owner starts.
Do not enable the Actions controller beside a host registration. Preserve existing CI and required checks throughout rollback.

### Troubleshoot host polling

| Symptom | Check and recovery |
| --- | --- |
| No new decisions | Check `settings.running`, global and target pauses, `due`, `finished` and `failures` in `factory manager status --json`. Inspect the user service journal. Wait for backoff or quota recovery. Confirm `finished` advances. |
| PR missing from review | Use `--owner all` with `factory manager review`. Check the queue and registration. Allow several cycles for discovery and reassessment. A stale entry is not current evidence. |
| Report refused | Check `pending` first. Reconcile an outstanding attempt. Wait for an active poll or delivery to finish. For missing commissioning, check identity, protected inputs and required check providers. Repeat `report-pr` and verify `commissioning.controls`. |
| Unexpected hold or no merge | Compare the reported head, CI, independent approvals, both switches and grant scope. Resolve missing evidence with the responsible owner. Do not weaken protection or renew an uncertain write. |

## One-time setup

Choose a private directory outside every checkout. Prepare a reviewed external
verification profile and operator-owned acceptance files. The example uses
the existing independent Python profile format. Make the profile and policy
mode 0600 and remove group and other write permissions from test inputs.
Set the absolute state path before discovery.

```sh
export FACTORY_HOME="$HOME/.local/state/factory-runner"
policy="$HOME/.config/software-factory/service.toml"
factory issues setup --repo .
factory issues sync --repo .
factory issues list --repo .
```

Copy the six identity values from setup into the private policy. The following
illustrates a reusable class of work. Replace the example values. Enabling
execution authorizes live planning, implementation and independent
review. The call budget uses one planning response and at most one initial
implementation plus `retries` repairs per issue. Use provider-side billing
limits for monetary caps. `batch` limits newly reserved issues per cycle.

```toml
host = "github.com"
target = "example/service"
repository_id = 99
base = "trunk"
checkout = "opaque-checkout-identity-from-setup"
state = "/absolute/private/state"
verification = "/absolute/private/verification.toml"
allowed_paths = ["src/service.py", "src/format.py"]
acceptance_criteria = ["Match the external service contract"]
maintainers = ["approved-maintainer"]
execute = false
publish = false
merge = false
revalidate_stale = false
refresh_stale = false
paused = false
jobs = 2
batch = 2
timeout = 600
retries = 1
checks = ["verify"]
sensitive_paths = ["auth/"]
```

Each sync makes one additional GraphQL read per imported issue. Allow read access
to issue text, labels, label actors and timeline events. Verify these fields on
your Enterprise version. Each authorization check reads fresh REST and GraphQL
evidence. Size the polling interval for the issue count and API budget. More
than 100 labels or 100 filtered events, conflicting snapshots or an unknown
active label application or actor leave the issue ineligible. An empty revision
indicates unavailable evidence. A transport failure retains the prior inbox.

Comments and PR references can advance GitHub's activity timestamp without
changing approval. Text edits, renames, label changes (including a temporary
hold), closure, reopening and transfer invalidate earlier delivery evidence.
After upgrade, sync again and inspect the current request before replacing
an explicit revision. A stale explicit entry blocks maintainer fallback.
Previous receipts and held PRs stay in place for manual review. Restarting
the watcher cannot renew an approval or republish a held delivery.

A trusted maintainer applies `factory` strictly after the latest edit. Alternatively
use the exact issue ID and revision under `[approvals]`. Optional `[profiles]`
entries map immutable issue IDs to private profile paths. Optional `[after]`
entries map issue IDs to arrays of prerequisite issue numbers. Ordering waits
for a passing delivery, while integration requires a refreshed base.

Inbox eligibility does not authorize planning. Before reserving an issue, Factory
checks fresh approval, the private grant, role prerequisites and any configured
execution decision. An unauthorized issue, missing provider prerequisite or
enforced non-pass takes no `batch` slot and creates no delivery record.
Factory can consider later issues in the same cycle. Correct the prerequisite
before the next poll. No `issues retry` is necessary for an unreserved issue.
Factory checks again after reservation. Existing holds still require
[inspection and recovery](#pause-and-recovery).

Set `batch` and `jobs` above one to admit and run independent issues together.
The worker serializes overlapping writes and conflicting reads, including
repository guidance. Integration runs serially. After a merge, Factory fetches
the updated default branch into private storage. A peer verified on the old
base needs human revalidation by default. The optional [stale-base recheck](#stale-base-recheck)
records new local evidence without changing the PR. A separate [PR refresh](#stale-pr-refresh)
can update an existing Factory PR. An unclear plan or missing
acceptance requires operator clarification.

## Reuse verification for similar issues

Use `verification` for issues that share a verifier. To reuse a narrower write
scope, read-only context and additional criteria too, select one named template
for the repository. In the full private policy, **replace** the top-level
`verification` line with `default_template = "processor"`. Keep the other
repository fields, including `allowed_paths` and `acceptance_criteria`.
Append this table to the policy, never to the repository or issue body:

```toml
[templates.processor]
verification = "/private/processor/verification.toml"
allowed_paths = ["processor.py"]
context = ["README.md"]
acceptance_criteria = ["Keep the interface"]
```

Use a trusted verifier that tests the behavior across the intended class of
changes. A check for one exact patch cannot verify arbitrary new requests.
Test an incorrect result before enabling the worker. Preview with
`factory issues run --repo . --policy "$policy" --dry-run`. Check the
`verification_template` name, writable files, context and profile digest.
A preview does not prove authorization or that a change will pass.

With an authorized maintainer's fresh `factory` label, this setup needs no
per-issue policy edit. Use this route only where repository rules allow it.
Keep explicit revision approvals where required. Issue text, other labels and
planner output cannot select a different template. `factory-hold` still vetoes
execution. A missing or invalid default stops delivery instead of falling back.

For exceptions, assign a named template by immutable issue ID, not issue
number. This takes precedence over the repository default. Alternatively keep
the original `verification` field and use named templates only for selected IDs:

```toml
[issue_templates]
"81" = "processor"
"82" = "processor"
```

The template selects a verifier instead of the default. Its criteria **add to**
the repository criteria. Its writable files must be within `allowed_paths`.
Context stays outside the repository write scope. With `default_template`,
remove `[profiles]` and `[issue_context]` overrides. With `verification`, avoid
these overrides for IDs assigned a template. Unmapped issues keep their prior
settings in that mode. An unknown template rejects the policy.

A mapping never authorizes execution. Review the checks against each request.
Use a separate profile if the shared checks cannot detect a wrong result.
Keep the normal approval and hold rules. Register the reviewed policy and inputs
again after changes. The manager pins each assigned profile and its inputs.
Changing the private policy can invalidate existing deliveries, so finish or
resolve those deliveries before replacing it.

## Preview prerequisites

First complete [one-time setup](#one-time-setup). Integrate an independently reviewed
[decision policy](reference.md#action-prerequisites) on the protected base. Choose
an issue ID, not its display number. Keep the runner checkout at the approved
base for local previews. Use the checkout and state from `factory issues setup`.

To include decisions in a new grant, add these **top-level** keys before any
TOML tables. Replace the digest with the SHA-256 of the committed policy bytes.

```toml
decision_sha256 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
decision_actions = ["execute", "create", "merge"]
enforce_decisions = false
```

Run `factory issues run --repo . --policy "$policy" --dry-run`. This reads GitHub,
not providers. Use the returned `decision_context` as the execution binding.
Supply protected observations separately. When `execute` is selected, read
`execution_decision.next_step` or use the [offline report](reference.md#action-prerequisites)
with `--brief`. The watcher uses the same priority, owner and guidance for
an enforced hold. It rechecks the grant separately. A missing snapshot blocks
that report, not existing actions in report-only mode. **Report-only does not
pause delivery.** Keep execution and publication disabled during observation.

When `decision_actions` selects at least one action, a private data profile
may give **every** case a distinct `check_id`. Use 1–64 letters, digits,
underscores or hyphens, starting with a letter or digit. Avoid runtime names.
Use distinct inputs. Anonymous data profiles still work, but aggregate counts
cannot prove named coverage. Do not mix named and anonymous cases. For
`maintenance = true`, also pin `maintenance_sha256` in the grant to the
approved `.factory/maintenance.toml` bytes on the selected base.

Use [reusable requirement mappings](reference.md#reuse-requirements-across-issues)
for named coverage. The protected base owns the criteria, action selection and
issue-specific replacements. The grant pins that policy. The issue, candidate
and trace cannot change it. Review each required link, not just the totals.

Only after separate approval, use `enforce_decisions = true` for new reservations.
Add `refresh` to `decision_actions` if it needs an extra prerequisite. This does
not enable `refresh_stale`. Changing the private policy changes the grant digest.
Recreate bindings and start with new work. Never transplant a previous approval.
Apply [pause and recovery](#pause-and-recovery) before revoking a record.
An enforced non-pass prevents the selected action. Stop the watcher before
rollback. Inspect pending writes and restore only an independently approved
policy. Never remove private history to clear a hold.

## Issue agents

Append these tables to the private policy **before** starting a batch. Replace
the example ID with the immutable `issue_id` from `factory issues list`. Replace
the example model with an approved identifier or omit it for the adapter default.

```toml
[agents]
planner = { agent = "codex" }
implementer = { agent = "copilot", model = "approved-copilot-model-id" }
reviewer = { agent = "codex" }

[issue_agents."200"]
implementer = { agent = "codex" }
reviewer = { agent = "copilot" }
```

Each issue binding replaces the entire repository binding for that role.
Unspecified roles default to Codex. A legacy top-level `model` applies to all
three Codex roles. To migrate, remove it and put that model on each desired
role. Do not combine the two formats. Agent choices grant no permissions.

Install each selected CLI on the runner. Configure Codex as for ordinary
deliveries and supply `COPILOT_GITHUB_TOKEN` only through the worker environment
for Copilot. GitHub CLI authentication alone does not supply this token.
Dry runs show requested models with availability unverified. They refresh
GitHub reads without executing providers. Inspect `planner_agent`, `planner_model`,
`agent`, `agent_model`, `review_agent` and `review_model` with `factory inspect`.
A null model requests the default. The served model can differ from the request. Older runs may have no planner evidence.

For [native Piccolo roles](reference.md#local-issue-roles-with-piccolo), approve a pristine dedicated generation, Node executable, loopback endpoint and exact models. Never use the interactive installation if generated caches have changed its digest. Keep publication and merging disabled. Piccolo can plan, implement or review, but any such role makes the result local only.

[Local Pi review](reference.md#local-issue-review-with-pi) is deprecated for new policies. Keep publication and merging disabled for existing Pi policies.

Provider planning, implementation and independent review use separate sessions.
Repairs retain the implementer. There is no automatic fallback. Inspect
ambiguous calls before explicitly retrying a pre-execution hold. Editing
even one override changes the whole grant and can suspend other deliveries.
To roll back, stop polling, reconcile outstanding work under its original
policy, then restore the previous settings for new work. Keep all receipts.

For a factual change, list the supporting files in the private worker policy before you authorize the run. Use the GitHub issue ID, not the display number. For example:

```toml
[issue_context]
"123456789" = ["src/dialog.py", "src/messages.py"]
```

The planner receives the approved file names in `read_only_context`, separate from `writable_paths`. It does not receive the contents through this list. The implementer and reviewer receive these files as read-only task context. Use repository-relative paths outside `allowed_paths`. Select only files you approve for provider access. Issue text cannot add files. Omit the table for no extra context. A policy edit changes the grant digest and requires renewed manager registration. It cannot repair an existing run.

If the worker reports `needs_clarification` before it queues a run, inspect the reason:

- `planner_clarify`: clarify the request or its supporting evidence. The private `tasks.sqlite3` table `issue_plan_clarifications` records the issue ID, revision, grant, base and a fixed question when the planner selects one. Other questions become `NULL`. The worker does not include the question in status.
- `empty_paths`: the implementation plan selected no files. Check that the policy covers the intended change.
- `out_of_scope`: the plan selected at least one unapproved write target. Check the intended scope. Do not grant write access to supporting files just to clear this hold.

The initial issue review assesses local evidence before PR creation. Missing evidence for a factual claim or local acceptance criterion can block review. Future PR checks and approvals are not local evidence. The delivery gates still require them before merge.

For provider-generated plans, the private task includes the issue title and the first 12,000 characters of the body alongside the plan. The implementer and reviewer receive this text as untrusted context. It cannot authorize paths, checks or publication. Keep exact wording near the start of the issue. If the combined description exceeds 16,000 characters, the worker requests clarification instead of queuing an incomplete task.

### Supply an exact issue plan

For a fully specified issue, put the plan in the private issue policy. Use the immutable issue ID, not the issue number. Replace the synthetic revision and base with the approved issue digest and exact base commit. Add the revision to the existing `[approvals]` table only once.

```toml
[approvals]
"200" = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

[issue_plans."200"]
revision = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
base = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
summary = "Return zero for empty input. Preserve all other results."
paths = ["processor.py"]
```

The plan replaces the repository planner for this issue only. Remove any issue-level planner override and migrate a legacy top-level `model` first. Use distinct paths from `allowed_paths`. Include any required mapped guide explicitly. The manager records `operator` as planner and spends no planning session. It still requires issue approval, capacity, execution permission, independent verification and enforced review. A changed revision or base requires a new plan. Do not edit an existing claim to retry it.

### Connect a trusted coding harness

Use an operator-reviewed executable that implements the [issue adapter contract](decisions/006-repository-manager.md#proposed-architecture). A normal interactive CLI is not sufficient. Keep `publish` and `merge` false. An external adapter in any role restricts the run to local execution, verification and review. Install the adapter outside all checkouts and run state. **The adapter runs as the operator, without a sandbox.** Never use a repository script or let the harness execute candidate code. Disable tools, hooks and automatic project discovery. Review the interpreter, dependencies, provider access and data handling separately.

Create `$XDG_CONFIG_HOME/software-factory/adapters/demo.json` (default `~/.config/software-factory/adapters/demo.json`). Use mode `0700` for the adapter directory and `0600` for the manifest. Use an absolute executable path. Avoid links and group- or world-writable parent directories. Replace the example digest with the SHA-256 of the executable bytes. List only approved roles.

```json
{"executable":"/opt/factory-adapters/demo","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","roles":["planner","implementer","reviewer"]}
```

Compute the SHA-256 of the final manifest bytes, including any newline. Use `ID@digest` in the role's `model` field. This identifies the adapter configuration, not the served model. Replace any subset of role bindings in the private policy. For example:

```toml
[agents]
planner = {agent="external", model="demo@bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}
implementer = {agent="codex"}
reviewer = {agent="external", model="demo@bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}
```

Factory copies the verified executable into a private directory in `/tmp` and calls it without arguments. The environment contains only temporary `HOME`, `TMPDIR` and `PATH=/usr/bin:/bin`. The adapter must work without inherited credentials or adjacent files. It receives one JSON object on stdin: `role`, `prompt` and `schema` (the JSON Schema for that role). Treat prompt content as untrusted data. Return one matching JSON object on stdout, at most 4,000,000 bytes, then exit zero. Do not emit diagnostics on stdout. Each managed invocation costs one session. Factory cannot count provider requests inside a custom adapter.

Preview the policy before execution. A missing role or changed pin blocks dispatch. Reapprove changed bytes and register the revised policy before new work. A successful preview does not qualify a harness. Test against independent fixtures before authorizing live use. Restore the previous bindings and matching files to revert.

## Daily operation

```sh
factory issues run --repo . --policy "$policy" --dry-run
factory issues list --repo .
```

The dry run refreshes the cache and previews work. Set `execute = true` to
authorize dispatch. Add `publish = true` to open ready linked PRs for human
review. Set `merge = true` only for approved automatic integration. Review the dry run again after changing the policy.
Choose one command for the approved policy.

- One cycle — `factory issues run --repo . --policy "$policy"`
- Foreground watcher — `factory issues watch --repo . --policy "$policy" --interval 60`

Merge queues, unsupported rules, missing approval,
sensitive changes and changed bases require human handling. Inspect the
recorded reason and original run. Changes to policy or acceptance evidence
invalidate the earlier grant. A stale PR needs fresh verification and review.

## Stale-base recheck

Set `revalidate_stale = true` in the private policy **before** reserving issues.
The default is `false`. Changing this option changes the grant digest.
It cannot retroactively authorize an existing delivery under another grant.

For an eligible passing delivery, one automatic attempt applies the exact saved
patch to the refreshed base in a disposable checkout. The existing isolated
verification engine uses the original pinned image and protected checks.
No planner, implementer or reviewer runs. The original run, patch, base and
review records stay unchanged. Earlier reviews do not approve the refreshed tree.

Factory reserves `issue-revalidation.json` in the original private run directory
before fetching or checking the new base. The receipt records both bases, the
patch and manifest digests, the grant digest and the verification outcome.
A restart cannot repeat an attempt, including an interrupted reservation.
The delivery stays held even when checks pass. Factory does not update the PR,
publish a new commit or merge. Inspect the receipt and obtain fresh human review
before any manual integration. Do not delete the receipt to request another attempt.

For managed PRs, check `repositories[].worker.issues` in `factory manager status --json`.
`next_action: manual_revalidation` means the base or baseline evidence needs
human review. Do not merge on the original checks. A stale observation can
appear before the delivery enters `held`.

For `next_action: inspect_revalidation`, inspect `issue-revalidation.json` for
`run_id`. Status reads the local receipt separately from the ledger. The
`revalidation` field reports `reserved`, `passed`, `failed` or `blocked`.
Only `passed` records a successful local recheck. It still requires fresh human
review. For a missing result, an incomplete reservation or a failure, inspect
the private evidence before planning new work. Never retry the reservation.
The `ci` and `review` fields describe the last PR observation, not the local recheck.

A conflict, rewritten base, changed issue approval, changed policy or acceptance
inputs, a held or changed PR, unavailable environment, failed checks or another base advance blocks
reliance on the result. Held and uncertain deliveries do not qualify.
Requirements mapping, maintenance evidence, pytest integrity and retained review
probes depend on their original baseline or review and require human revalidation instead. No existing storage
schema, review policy or publication permission changes.

### Decision: bounded deterministic evidence only

| Section | Decision |
| --- | --- |
| Problem and justification | Record refreshed-base checks without new agent calls or inherited approvals. |
| Current architecture | Stale deliveries require human handling. Original verification and review stay bound to their base. |
| Proposed architecture | An opt-in, exclusive private receipt reserves one deterministic recheck through the existing isolated engine. |
| Alternatives | Keep the default human handoff. Do not regenerate, resolve conflicts, update PRs or merge automatically. |
| Dependencies | Original verified artifacts, pinned verification environment and current issue authorization. |
| Invariants | Preserve the original run and independent checks. Never grant refreshed-tree publication or review authority. |
| Verification | Synthetic tests exercise patch reconstruction, one-shot reservation, failure holds and unchanged publication identities. A Docker fixture uses real policy loading and isolated acceptance. GitHub reads and original review approval remain mocked. |
| Compatibility and rollback | Omit the option to retain existing behavior. Stop polling before changing policy. Keep original runs and receipts. |
| Limitations | Baseline-bound evidence and rewritten history require human handling. Passing checks do not replace fresh review. |

## Stale PR refresh

Before issue reservation, set `refresh_stale = true` only if you authorize one
additional reviewer session and one branch update per published delivery.
This option defaults to `false`. It also requires `execute = true` and
`publish = true`. It does not grant merge rights. If both stale options are
on, PR refresh takes precedence for published work. A local recheck receipt
never authorizes a branch update. Policy edits cannot upgrade an existing grant.

Use [classic branch protection](#protected-merging). Require at least one
approving review, dismiss stale reviews and require conversation resolution.
Disable force pushes and review bypasses. Pin every required check and each
configured `checks` entry to a specific GitHub App. Keep the PR open, ready,
without auto-merge or hold labels. The original Factory receipt, branch,
issue link and reviewed head must still match.

Factory reserves a separate attempt in the private `tasks.sqlite3` table
`issue_refreshes`. It applies the exact patch to a descendant base, compares
the complete diff, runs pinned acceptance and requests an independent review.
It repeats configured maintenance checks against the approved mapping on the
new base. Missing evidence or a need for fresh design rationale stops refresh.
The local-only stale recheck still excludes maintenance-bound candidates.
A refreshed candidate cannot reuse old external stage or named coverage
records. If you require these for refresh, plan for a new human-supervised run.
It never asks the planner or implementer for repairs. Sensitive paths,
conflicts, a changed patch, baseline-bound evidence or an inconclusive review
require human handling. Factory never force-pushes or reopens a PR.

GitHub's [update endpoint](https://docs.github.com/en/rest/pulls/pulls#update-a-pull-request-branch)
cannot pin the base or resulting tree. Factory does not use it. It builds an
exact merge commit locally, with the old PR head first and the reviewed base
second. It verifies the tree and both parents before an HTTPS Git push. The
[explicit lease](https://git-scm.com/docs/git-push) (`--force-with-lease=ref:old`)
prevents a concurrent ref change or deletion from authorizing the update.
The first-parent check limits the push to a fast-forward, never a rewrite.
Allow the approved GitHub CLI identity to read and update the Factory branch.
Factory checks the exact remote commit and tree even after a lost response. Inspect
`factory issues list --repo .` and the PR on GitHub. A queued execution wait can resume with the same run after the operator
restores the missing prerequisite. A completed refresh awaiting its first
dispatch can resume after reconstructing the identical candidate and commit.
It reuses the completed review. After possible dispatch, only read-only
reconciliation is safe. Never repeat the update. An interrupted reservation
without verified evidence requires human inspection. Do not delete the reservation. A second base advance
requires human handling. The original publication receipt and `issues reconcile`
refer to the original head, not the refreshed one.

With `merge = true`, wait for successful hosted checks and fresh human approvals
on the new head. Factory also checks GitHub's review decision, resolved threads,
mergeability, current base and unchanged protection. GitHub enforces strict
protection across the final race. To disable refresh, stop polling, inspect
outstanding PRs and omit the option for new grants.

### Decision: one guarded branch update

| Section | Decision |
| --- | --- |
| Problem and justification | An unrelated base advance can strand a reviewed PR. |
| Current architecture | The local recheck records evidence only. Publication binds the original tree. |
| Proposed architecture | Reserve one refresh in private state. Require new acceptance and review before an expected-head update. |
| Alternatives | Keep manual handling by default. Never regenerate or replace a human head. |
| Dependencies | Original publication evidence, private mirror, isolated verifier, approved reviewer and strict GitHub protection. |
| Invariants | Keep original evidence and separate grants. Never inherit approvals or repeat an uncertain write. |
| Verification | See `tests/test_issue_refresh.py` for local Git and scripted remote scenarios. No live GitHub assurance. |
| Compatibility and rollback | The additive table does not change earlier receipts. Stop polling before policy changes. |
| Limitations | The lease guards the PR head, not a concurrent base advance. The pinned commit cannot import that advance. Hold unexpected results instead of reverting them. |

## Protected merging

Keep `merge = false` for human integration. Approval to publish a draft or
linked PR grants no merge rights. Before opting in, enable merge
commits and require a PR. Require branches to be up to date,
pin each required check to its GitHub App, enforce protection for administrators
and require conversation resolution. Match `checks` to the exact job names.
Use classic protection without additional active rulesets or a merge queue.
Factory requires complete rule evidence, successful checks and a clean merge state.
For an `APPROVED` review decision, Factory also requires human approval records
on the exact head, including for PRs without a refresh. An older approval does
not cover a newer commit with green checks. Incomplete review lists require
human inspection.
Factory submits the verified head with the merge-commit method. It never
approves its own work or uses an administrator override.

With a PR review policy and no GitHub review decision, Factory requires an
explicit zero approval count and both code-owner and last-push approval
requirements disabled. A positive requirement needs an approved decision.
A pending check waits. Failed checks, a return to draft or a required human
decision leave the PR open. Inspect the hold before taking further action.

Manager issue workers, linked or unlinked, can wait when GitHub reports a mergeable but `blocked` PR or recalculates the test merge.
Wait for the next delivery cycle and check protections and reviews if the block persists. Do not submit a second merge.

## Pause and recovery

Use Ctrl+C to stop polling. Set `paused = true` in the policy to suspend the
next authorized action, or remove the policy to revoke it. To start a paused
process set `FACTORY_ISSUES_PAUSED=1`. Use `hold` or `factory-hold` on a
request or PR. An in-flight provider call can finish. Inspect local status
and evidence before retrying.

```sh
factory issues list --repo .
factory inspect "$run_id"
FACTORY_OFFLINE=1 factory replay "$run_id"
```

Choose the recovery action for the recorded state.

- For uncertain publication, use `factory issues reconcile 42 --repo . --policy "$policy"` to check matching PR identities.
- Only for an inspected pre-execution hold, use `factory issues retry 42 --repo . --policy "$policy"` to release the reservation.

Resume the [authorized cycle](#daily-operation) only after reconciling the evidence. A fresh cycle checks prior branch and PR receipts
and can recover a confirmed remote success. Investigate ambiguous writes,
interrupted provider dispatch and failed deliveries manually. Never repeat an
uncertain write. Use a new approved request for a new attempt after terminal
failure. Retain the private state and Git mirror for replay.

## One issue-to-PR pilot

In one v0.12 qualification run, a watcher delivered a small Python event-counting
command on GitHub. The operator supplied the scope and independent checks and
approved the issue revision. GitHub recorded PR creation **102 seconds** after
issue creation. Codex ran once each for planning, implementation and independent
review. The nine checks failed on the base and passed on the first candidate.
The run needed no repair or manual code correction.

The published tree matched the reconstructed candidate. Offline replay matched,
and polling again after restart produced no duplicate delivery. Merging was
disabled. This single run established compatibility for that setup. It cannot
predict turnaround, review accuracy or savings on other tasks.
