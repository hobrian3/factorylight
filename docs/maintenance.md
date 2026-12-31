# Check repository maintenance

Use a PR check for each change and the foreground watcher for recurring
assessments. A manual assessment covers one revision. All three read Git
objects without executing the target. Start in report mode. Scans need no
model and never authorize [cleanup](cleanup.md).

## FactoryLight checks its own documentation

The repository uses its existing checks. No model call is required for deterministic checks.
This table separates a configured check from a guarantee about every claim.

| Check | Frequency | Existing mechanism and limit |
| --- | --- | --- |
| Internal links and anchors | Every PR | `tests/test_documentation.py` in Factory CI, plus maintenance `DOC_LINK`. |
| CLI commands, options and mapped configuration | Every PR | Parser-backed documentation tests and maintenance interface mappings. Unmapped prose still needs review. |
| Documentation impact assessment | Every PR | The read-only Maintenance workflow compares the pinned base and head. Review `interfaces` and `path_reviews`. |
| Approved executable examples | Every relevant PR | Maintenance's isolated snippet step is advisory. Factory CI also runs the Docker shipping regression. `not_run` is not a pass. |
| Architecture diagrams and boundaries | Every relevant PR | Maintenance compares mapped components and approved decisions. Semantic interpretation remains a review responsibility. |
| Stale installation and release references | Every release | `factory maintenance release` and distribution audits use the declared release mapping. Historical versions remain explicitly labeled. |
| Duplicate and obsolete documentation | Every 20 new merged PRs, with a seven-day cooldown | The existing foreground watcher schedules assessments. Deterministic duplication findings are partial evidence. Humans decide whether prose is obsolete. |

The watcher records existing merges on its first complete poll. It counts later merges across authors and labels.
It requires both 20 pending merges and an expired cooldown after a completed scan.
It persists counters in private state. A short-lived GitHub runner does not provide this persistent watcher.
Incomplete history blocks the assessment. Three failed scan attempts stop automatic retries for that checkpoint.
No watcher is enabled by this documentation change. Use the [scan-only pilot](#connect-the-foreground-watcher) before requesting writes.
Optional semantic review requires separately configured credentials and can incur provider costs.
A static scan cannot prove that all documentation is current or authorize deletion.

## Installation and opt-in

Use a trusted installation outside the checkout. Review the repository's
[policy](../.factory/maintenance.toml) at the approved base. A second application
could commit this mapping in the same location.

```toml
version = 1
exclude = ["vendor", "generated"]
[[interfaces]]
source = "app.py"
symbol = "run"
command = "demo run"
guide = "Guide.md"
```

Map one top-level Python function per command. Use literal defaults and conventional
long flags derived from parameter names. For a settings class, replace `command`
with `settings = ["jobs"]` listing public fields. Add a backticked command name
and one row per default using the [reference table format](reference.md#maintenance).
Use JSON strings, booleans, null and nonnegative scalar numbers for literal
defaults. A name such as `@DEFAULT` checks the reference, not its value.
Use `required` for a required option. Computed and container defaults need review. To validate a partial TOML example
against selected class keys and literal types, label its fenced block `toml Grant`.
Add `related = ["README.md"]` to check other guides for stale literal rows
and flags without duplicating the table. Literal long option aliases are supported.
For an implicit `bool` option, examples can use `--classify` or `--no-classify`.
Document the default once under `--classify`. An explicit `--classify` declaration
does not imply a negative flag.
The checker ignores HTML comments in mapped guides. It does not render Markdown.
Changed required positional parameters, option types and bounds need review.
A change to a mapped setting's type or `Field` constraints also needs review,
even if its default stays the same.
A matching default does not prove an explicit example value remains valid.
A function alone cannot prove CLI registration in a full scan. Dynamic registration, short flags, custom
converters, behavioral prose and unrelated languages need human review. Factory also [checks its public command index](reference.md#public-command-index).

## Check a change or a revision

Set `BASE_SHA` to the target commit and `HEAD_SHA` to the exact commit to assess.
Fetch both commits and their common history before comparing them.

```sh
factory maintenance check --repo . --base "$BASE_SHA" --head "$HEAD_SHA" --json
factory maintenance assess --repo . --revision "$HEAD_SHA" --json
factory maintenance status --repo . --json
```

Land the reviewed `.factory/maintenance.toml` on the target branch **before**
enabling the PR check. The checker reads policy from `--base`. If only the
head has a mapping, it exits 2 with `missing_history_policy_or_analysis`.
Confirm the file exists at the target revision as well as checking history.
`policy_changed` signals a proposed edit, not authorization. A full `assess`
uses that revision's own mapping. Use it for previews, not as the PR gate.

## Cover every pull request

Factory's [hosted workflow](../.github/workflows/maintenance.yml) uses
`pull_request` with read-only access. It checks out the pinned base for the
checker and policy, then fetches the public PR ref anonymously as Git objects.
It verifies both SHAs without checking out candidate code or using provider
credentials. Review workflow edits separately because the PR can change the
workflow itself. Check `Base enforcement` and `Policy changed` in the static
step. A policy-only change can pass without an approval. Protect the workflow
and policy separately. Fork runs may need approval. Resolve merge conflicts
before expecting a run.

The separate advisory step runs `check --examples` against the approved base
CLI. For local use, [prepare the image](development.md#prepare-the-optional-documentation-examples)
from trusted source. Each `[[examples]]` record pins a file, heading, identity
and expected JSON. Only `empty-metrics` and `empty-status` are supported.
The checker matches the complete snippet before executing fixed arguments in
a fresh, networkless container without host mounts. It never evaluates Markdown
as shell input. Check `examples_status` and each `examples` entry separately:
`not_run` is not a pass. An explicit run returns 1 on mismatch and 2 if
unavailable, unless a static failure takes precedence. Rebuild the trusted
image after an approved CLI change. A base run does not test the PR binary.

For a different repository,
copy the [read-only CI example](../examples/github-actions/maintenance.yml) into
`.github/workflows` on an ephemeral runner with the audited CLI at the indicated
absolute path. This separate self-hosted example uses `pull_request_target`
and requires an Actions policy allowing that event. It checks out the trusted
base and fetches only Git objects for the PR head. The fetch assumes public
read access. Stop on a missing or changed ref. Never check out the PR head
in this job. Protect the workflow through repository rules and run it from a
trusted base. Include every PR regardless of author or label. Require an up-to-date
head and rerun after a base advance. Check the recorded target and head, fetch full
history if the merge base is unavailable. Manual assessment leaves watcher counters
untouched. Keep results in private state, never attach raw reports to public PRs.

## Connect the foreground watcher

For the maintenance watcher, grant the GitHub identity **Pull requests: Read**
on the selected repository in addition to the [inbox permissions](github-delivery.md#github-issue-inbox).
The watcher reads merged PR history across labels and authors.
Issue access alone cannot establish the merge count. This requires
no write access. A watcher without a policy only syncs the issue inbox.

For managed GitHub delivery, add the digest below as a quoted top-level
`maintenance_sha256` in the [private issue policy](github-delivery.md#one-time-setup). Include each approved source
and its exact existing guide in `allowed_paths`. A mapping grants no write rights.
Finish outstanding work under its original grant before changing policy.

```sh
git show "$BASE_SHA:.factory/maintenance.toml" | sha256sum
```

Copy only the hexadecimal digest. Set `policy` to the private policy path.
Preview with `factory issues run --repo . --policy "$policy" --dry-run` before
starting `factory issues watch --repo . --policy "$policy" --interval 60`.
Keep execution, publication and merge disabled for a scan-only pilot.

The planner sees the mapping. Factory reserves mapped guides for selected
sources, including potential internal changes, so tasks sharing a guide wait.
The implementer updates relevant prose and examples or explains an internal
change. Inspect the documentation decision and reviewer evidence with
`factory inspect RUN_ID`. An unchanged public surface can still need prose review.

## Interpret results

Report mode adds no rejection. Qualify rules on a disposable approved base.
Check a clean change, a violation, its correction and missing evidence. For
example, set `enforce = ["DOC_DEFAULT", "DOC_GUIDE"]` before the first table,
including `[review_paths]` and `[release]`. Check both an incorrect default
and a deleted guide. `DOC_DEFAULT` alone does not require guide presence.
After approval, apply the tested selection on the target and renew the digest.
Remove the selection through the same review process to return to report mode.

A selected violation fails the candidate. Missing required evidence holds it.
`DOC_COMMAND` and `DOC_OPTION` need a command mapping. `DOC_CONFIG` needs a
settings mapping. `DOC_INSTALL` needs release metadata. `DOC_LINK` checks
local links without an interface mapping. Branch counts, complexity over ten
and nesting over four stay advisory.
Only byte-identical unique moves retain complexity history. Edited moves can
look like new functions. List generated and vendor paths explicitly in exclude.
Check output for omitted files, gaps and inherited debt. Exit 1 indicates
enforced violations, 2 unavailable required inputs. Report-only gaps appear
as unverified in JSON.

Read `status`, `reason` and `findings` together. An unverified check cannot
establish that the change is clean. A full assessment lists existing problems.
A PR check distinguishes introduced, worsened, pre-existing and resolved
findings. Inspect the measured values before proposing a refactor.

Read `interfaces` for each affected symbol, source lines, guide decision and
evidence. An unmapped Python command or new field of a mapped settings class
needs review. Use a top-level `[review_paths]` table to map an exact file or
directory to a guide, for example `".github/workflows" = "docs/development.md"`.
Inspect `path_reviews` for the first 32 changed files per mapping and the total.
These are unverified impacts, not findings of architectural drift. Check runtime
behavior, infrastructure, external services and claims against separate evidence.
A `reported` static scan does not mean examples or review passed.

For a completed comparison, read `assessment` in the maintenance JSON output.
It summarizes existing evidence without changing recorded reports or exit codes.
Inspect guides, decisions, diagrams, examples and relationship rationale together.
`evidence.static` describes the scan. `evidence.executed` lists examples with
an image identity and a completed result. A snippet mismatch can fail before
execution. `evidence.reviewer` separates the verdict from semantic qualification.
A pass cannot clear a static failure or replace required human review.

Check `unresolved` for unmapped interfaces, import changes outside the relationship
map and incomplete evidence. Review dynamic loading and cross-service links
independently for affected boundaries and mapped paths. The scan cannot discover
all such links. An empty list does not establish complete coverage. The summary
requires matching interface evidence for `updated`. A cosmetic edit alone or
missing historical mapping cannot prove that the reader has correct instructions.

### Confirm a finding and verify a correction

Use the same private state and repository as the scan. Select an active
`observed` ID from `observations` and set `finding` to that ID.

```sh
factory maintenance cleanup list --repo .
factory maintenance cleanup confirm "$finding" --repo .
```

Confirmation repeats the deterministic check at committed HEAD under the same
policy. It records a local improvement proposal with its revision, path, finding
and verification step. Repeated confirmations reuse the open proposal for that
repository, rule, path, symbol, policy, observed value and retained reference.
Inspect `improvements` in `list` for up to 100 entries and their observation states.
These IDs cannot approve, queue or publish repairs. Use the separate
[cleanup procedure](cleanup.md) for an authorized change. Preserve replacement
coverage and obtain separate approval before retiring a test. `rescan` refuses
both test-copy rules because disappearance cannot establish replacement coverage.

For other rules, check the same ID at a descendant HEAD after a reviewed correction:

```sh
factory maintenance cleanup rescan "$finding" --repo .
```

Expect `resolved` and the checked commit. This records only the disappearance
of that finding. It does not verify behavior or resolve a cleanup request.
If the check fails, inspect current findings, policy, file presence and ancestry.
Do not treat removal, dismissal, a changed measurement or an incomplete scan
as a verified correction. Confirm a new observation separately if needed.

### Decide whether a guide needs work

For a managed change, identify the mapped guide before planning and check
the cumulative diff against the approved paths. Ask the existing reviewer
to compare behavior with the guide, including a case that omits a changed
option. A mapping cannot authorize an extra file. Request the exact missing
path from the operator. External PR checks only report findings.

Record a [documentation decision](../AGENTS.md#documentation-maintenance)
with a reason. Factory emits `unaffected` for `no_mapped_change`. Use
`no_update_required` in a review only after confirming there is no other
reader impact. Even `updated` checks only supported facts. Inspect prose,
examples and approved exceptions separately.

Status shows repository history with lifecycle state, newest observations first.
Read `total` and page through a stationary ledger. Restart at offset zero after
new observations arrive. Historical observations may predate source attribution.

```sh
factory maintenance status --repo . --limit 20 --offset 0 --json
factory maintenance status --repo . --limit 20 --offset 20 --json
```

The default page holds 20 rows. The maximum is 100.
The [cleanup list](cleanup.md) shows the latest 100 observations and 100
proposals separately. For all findings returned by a particular scan, save its
JSON in private storage. If the analyzer reports `finding_limit`, even that
report is incomplete.

## Watcher recovery

The first complete watch poll checkpoints existing merged PR IDs. Each cycle
reconciles all default-branch merges, including unlabeled and rebased PRs.
One assessment becomes due after 20 new IDs and waits until seven days after
the previous successful automatic assessment. Additional IDs join that batch.
Use one runner and private state home per target. Separate homes cannot coordinate.
Manual scans never satisfy the automatic checkpoint.

If status shows incomplete_history, check read permissions, pagination and
target identity. The limit is ten pages of 100 merged PRs. The approved pinned commit
is fetched by enabled delivery before assessment. For a read-only watcher,
the checkout must already contain it. Failed scans keep their pending IDs.

Check `factory maintenance status --repo . --json`. After three failed or
interrupted attempts, wait for the next eligible poll to report `retry_limit`.
Fix the cause and run `factory maintenance status --repo . --retry` only in
that state. It resets the attempt counter and reports `retry_requested`.
Earlier states such as `scan_failed` and `scanning` are unchanged by `--retry`.
The watcher retries on its next eligible cycle. The command itself runs no scan.

To roll back, stop the watcher, reconcile pending deliveries under the original
grant, remove the digest for new work and disable the CI example. Preserve state.

## Investigate evidence

With `suggestions = true`, inspect unused fixture arguments, repeated calls,
duplicate helpers and tests that accept any exit 2. Compare the actual rejection
message. An unavailable Docker engine can also reject a request. Confirm fixture
side effects, dynamic references, plugin contracts and differences in retained
assertions manually. These signals never authorize deletion.

The optional [release table](../.factory/maintenance.toml) pins the last
checked version and archive templates from approved release assets. Update it
after comparing the published filenames and checksums. The installation check
compares archive names and explicit version links in one exact Markdown heading
up to the next heading. Keep historical examples in separate sections.
A missing version or archive list in that table is unverified. Without the table
this rule is off. Hardcoded versions in Python assertions need human review.

Deterministic checks use the approved policy. Review suggestions stay advisory.
In managed runs with maintenance and test integrity selected, loss of a passing
identity records a critical runtime observation. Check the run's attempt and
verification record. Only enforced integrity rejects an otherwise passing
candidate. A PR source scan cannot establish which tests ran.

## Prepare a release

Run before tagging any designated milestone. The release workflow also
rechecks stable major tags ending in `.0.0` during preparation. The command
records a private assessment without changing the watcher checkpoint or Git.

```sh
factory maintenance release v0.21.2 --repo . --revision HEAD --examples --json
```

For a designated release, verify the example image against the reviewed build.
Record an independent engineering review of the exact diff, reports and diagrams.
The optional provider review covers selected snapshot files, not the diff.
If unavailable, mark that review outstanding. Never infer approval from exit zero.
For Factory or any policy with a rubric, [calibrate the reviewer](#calibrate-a-maintenance-reviewer) first.
Only **without a rubric**, use this shorter grant in a private mode 600
file outside all checkouts. Substitute the repository value from status and
select only non-sensitive tracked Python or Markdown files. Check the full
contents before sharing them with the provider. Keep acceptance and operator
inputs separate. The limit is ten paths and 48,000 serialized context characters.

```toml review
repository = "replace-with-status-repository"
agent = "codex"
paths = ["docs/architecture.md"]
triggers = ["release"]
budget = 1
timeout = 90
```

Only after authorizing a potentially billable call, run
`factory maintenance release v0.21.2 --revision HEAD --examples --review-policy "$private/review.toml" --json`.
For scheduled review add `scheduled` to the triggers and set the top-level
`maintenance_review` in the private watcher policy to that absolute file path.
Keep both options absent to disable calls. Codex and Copilot use the existing
read-only review contract. One private state home shares the call budget
across triggers for the exact permission file. Editing it creates a new budget.
A repeated request for the same trigger and revision reads saved evidence.
An interrupted request retains its reservation. Inspect provider history
before renewing permission. Check `review_status` for unverified evidence.
A reviewer cannot install rules or change a deterministic verdict.

## Calibrate a maintenance reviewer

Start at the repository root with a reviewed, committed `HEAD`. The
[Factory policy](../.factory/maintenance.toml) defines `boundaries`, `diagrams`,
`guides` and `examples`. For another application, add one table per criterion
(up to 16) to `.factory/maintenance.toml`. For example:

```toml rubric
[rubric.boundaries]
domain = "architecture"
risk = "high"
requirement = "Keep stdout writes outside run."
```

Choose `architecture` or `documentation` and `normal` or `high` before testing.
A rubric grants no calls. PR checks do not request a reviewer.

### Prepare private inputs

Set `private` to an absolute directory outside all worktrees and Git metadata.
Use mode 0700 and operator-owned regular files (0600, no symlinks, UTF-8 with
LF, at most 16,384 bytes each). Keep labels independent of the reviewer.
Reserve unseen examples for evaluation, separate from prompt development.

Create `cases.json` as an array of 4–20 distinct file maps wrapped as below.
Include at least one clean control and one single-defect case per criterion.
Use nonempty text and relative paths. These two rows illustrate the example
criterion, not a complete corpus:

```json
[
  {"files":{"app.py":"def run():\n    print(0)"},"expected":{"file":"app.py","line":2,"rule":"boundaries","severity":"high","mechanism":"print","consequence":"stdout"}},
  {"files":{"app.py":"def run():\n    return 0"},"expected":null}
]
```

Label a nonblank line from 1. Choose `critical`, `high`, `medium` or `low`.
Use short, specific mechanism and consequence phrases (each at most 160 characters).
Inspect **every** case before disclosure. Live evaluation sends the case files
and rubric, not the labels. The grant's `paths` restrict snapshot review, not cases.

Copy `repository` and `checkout_policy` from `factory maintenance status --repo . --json`
into `repository` and `policy_sha256`. Use `sha256sum "$private/cases.json"`
for `corpus_sha256`. Replace all placeholders in `$private/eval.toml`, including
absolute paths and the approved model ID. The thresholds shown are the defaults.

```toml review
repository = "REPOSITORY"
triggers = ["evaluation"]
agent = "codex"
model = "MODEL_ID"
paths = ["app.py"]
budget = 1
timeout = 90
policy_sha256 = "POLICY_SHA256"
corpus = "/private/path/cases.json"
corpus_sha256 = "CORPUS_SHA256"

[thresholds]
precision = 0.90
recall = 0.90
false_positive_rate = 0.05
severity_accuracy = 0.90
consistency = 0.90
```

### Evaluate and inspect evidence

First test scoring without a provider. Omit `--responses` for an all-pass
control. For replay, supply a private JSON array with one response per case
in corpus order. Each repeat reuses those responses.

```sh
factory eval review --suite maintenance --approval "$private/eval.toml" --repeat 2 --responses "$private/responses.json" --json
```

Example response for the first row:

```json
{"schema_version":1,"verdict":"changes_requested","summary":"Unexpected output",
 "findings":[{"rule":"boundaries","category":"architecture","severity":"high",
 "file":"app.py","line":2,"evidence":"print(0)","expected":"Return without output",
 "observed":"Direct print call","impact":"The caller gets unexpected stdout",
 "description":"run writes output","recommendation":"Return the value",
 "suggested_test":"Capture stdout during run and check that it is empty"}]}
```

Use `architecture` for architecture and `requirements` for documentation.
Evidence must match the complete source line after trimming whitespace.
A detection requires `changes_requested`, the exact file, line and rule,
plus case-insensitive matches for both phrases in `observed` and `impact`, respectively.
A clean `passed` response has no findings. A citation does not prove the claim.
Literal scoring can miss paraphrases or reward misleading text.

Only after explicit approval for billable calls, set `model` to the grant's
model ID. Match the agent too. For five cases and two repeats:

```sh
factory eval review --suite maintenance --approval "$private/eval.toml" --repeat 2 --live --review-agent codex --model "$model" --max-calls 10 --json
```

Set `--max-calls` to cases × repeats (at most 40 per invocation).
Use 2–10 repeats to measure consistency. `budget` (1–10) covers snapshot
reviews only. `timeout` is 10–120 seconds per request.

For live evaluation, use an absolute `--out` path outside all worktrees and
Git metadata. Avoid symbolic links in the state path. Factory checks the
destination before the first call and before it writes private evidence.
Inspect `report.json` and `calibration.json` under the returned `directory`.
Compare case outcomes, failures, abstentions, latency and available usage.
Do not infer costs from missing usage. Check finding precision, candidate
recall, severity accuracy among detections and repeat consistency against
the minima. Extra findings reduce precision. Consistency compares outcomes,
verdicts and finding locations, categories, rules and severities, not prose.
The control false-positive rate must not exceed its maximum.
Any high-risk criterion requires **100% overall recall** and human snapshot
review. Factory's rubric therefore keeps `review_status` unverified even on a pass.

Failures, abstentions, undefined rates or missing repeats leave qualification
`unverified`. Scripted results never qualify, even with `quality = met`.
Execution failures or `below_threshold` quality return 1. Otherwise an
unverified qualification returns 2. A live `met` result returns 0, not approval.
A small corpus cannot establish general accuracy or provider stability.

### Authorize a snapshot or withdraw approval

Verify the provenance of the live receipt and inspect the held-out results.
Live evaluation saves `claims.json` beside `calibration.json`. Keep both in the
original private directory. Claims include calibration identity, case, iteration,
verdict, location, source line, rule, category, severity, expected and observed
behavior and impact. Treat these as sensitive source data. The generated claims
file has a separate 8 MiB input limit. Do not link it or edit the results.
An independent reviewer must compare each claim with its case and label.
Check negations, spurious matches and missed paraphrases. Withhold approval if a
literal score misrepresents the findings. Compare `sha256sum` of that file with
`metrics.claims_sha256`. Pin this digest as `adjudicated_sha256` only after review.
Hashes do not authenticate the evaluator. Require `execution_type = live`
and both `quality` and `qualification` equal to `met`. Nothing installs the
receipt automatically. After independent approval, copy `eval.toml` to
`review.toml` with mode 0600. Replace the trigger with `triggers = ["release"]`.
Select the actual files needed to judge every rule. Add these top-level fields
**before** `[thresholds]`, using the absolute receipt path and its `sha256sum`:

```toml review
calibration = "/private/path/evaluations/ID/calibration.json"
calibration_sha256 = "CALIBRATION_SHA256"
adjudicated_sha256 = "REVIEWED_CLAIMS_SHA256"
```

Follow [the release procedure](#prepare-a-release) for release or scheduled use.
Inspect `semantic`, `review_status` and advisory findings separately from static
results. History distinguishes different rubric criteria on the same source line.
Use the full scan for individual claims about the same criterion and line.
Factory checks the private claims before it reserves a call, before dispatch
and after the response. It checks case order and citations, then recomputes
counts, rates and consistency against the pinned labels. A missing file, stale
pin or score mismatch leaves review unverified. Restore the original approved
files or obtain fresh calibration. Do not lower thresholds to clear a failure.
A matching score does not prove intent, authorship or human approval.
Older receipts without bound verdicts and citations remain historical only.
Recalibrate when repository identity, agent, model, policy, rubric, corpus,
thresholds, timeout, scorer, reviewer or adapter source, prompt or schema changes. Reassess representativeness if
scope or provider behavior changes. Use fresh held-out cases after tuning.

To withdraw approval, stop the watcher and remove `maintenance_review` from
its private policy. Omit `--review-policy` and retire the grants. Preserve
private evidence and reservations. Continue static checks without a reviewer.

## Live qualification plan

1. In a separately authorized public sandbox, land the mapping and protected
   workflow first. Open an unlabeled fork PR with a stale default, then correct
   it. Check the recorded base and head and the introduced and resolved counts.
2. Start the foreground watcher with a read-only grant. Check the initial
   checkpoint, 19 and 20 distinct merges and the next eligible time in status.
   Stop with Ctrl+C. Restart with the same state and verify no second scan.
3. In a separate approved pilot, follow the [rename procedure](cleanup.md#repair-one-moved-link).
   Verify one draft, revoke permission, confirm no further writes and leave
   integration to a person. Stop the watcher and retain private evidence.

## Architecture conformance

Follow [the decision template](architecture.md#architecture-decisions).
The [Factory mapping](../.factory/maintenance.toml) pins the Markdown bytes
and uses `forbidden` to restrict named Python imports in a specific source file. Set the digest
using `sha256sum` after design approval. The example is a proposed policy.
An edited decision cannot grant itself approval on a PR. A full assessment
trusts the selected revision's reviewed policy. Keep mapping edits protected.

By default the rules report drift. To require the static checks, set
`enforce = ["ARCH_DESIGN", "ARCH_IMPORT"]` above all tables in the approved
mapping. The first checks the record digest and section structure. The second
requires a nonempty `forbidden` list on at least one boundary. It matches
exact module names and descendants, using literal relative or absolute spelling. List both forms. Dynamic loading, transitive dependencies,
semantic contradictions and benchmark quality need independent review.

For each documented boundary, map `component`, `diagram` and `relationships`
as in the [policy](../.factory/maintenance.toml). Multiple import prefixes can
identify one target. Inspect `architecture.relationships` for before and after
locations and `architecture.imports` for other direct changes. A refactor within
one group needs no diagram change. `no_update_required` covers imports only.

Use one directed `A --> B` per line in a fenced Mermaid flowchart in the
mapped guide. Explain it outside fences and HTML comments: `A -> B: reason in plain words`.
For removal, delete that edge and retain the flowchart.
Write `A -/-> B: reason in plain words` on one line. A changed relationship requires an edge change
and changed reasoning with at least three distinct words. `ARCH_DIAGRAM` and
`ARCH_RATIONALE` check that structure, not rendering or truth. Review the
actual design against the [decision](decisions/003-maintenance-evidence.md).

1. Keep the approved record intact. Propose a new decision if the design changes.
2. Review the new record and its digest separately. Preview the new mapping
   on a trusted revision in report mode. Map future relationships before use.
3. Land the approved mapping on the base first. Renew affected private grants.
   Compare the implementation and diagram against that base, not its own policy.
4. Test a real violation and its correction before enabling each rule. Revert
   enforcement first for rollback. Retain approved history and watcher state.

For a mapped source, include its decision in the task's read-only `context`.
For managed issues, authorize the path in the private allowed list and
exclude it from proposed writes. Pin the policy and use enforced review.
With approved provider access, a local task can use this route:

```sh
digest=$(git show HEAD:.factory/maintenance.toml | sha256sum | cut -d' ' -f1)
factory run --repo . --task "$task" --verification "$profile" --agent codex --review enforced --maintenance-sha256 "$digest" --no-draft-pr
```

The existing reviewer sees the approved record, actual diff, static findings and up to 3,000 characters of the untrusted design summary. Inspect each attempt's maintenance evidence. A static pass covers only
configured boundaries. Verification and the independent reviewer must
still check behavior. Without a pinned policy, no conformance is certified.

### Inspect a particular assessment

Use `factory maintenance status --repo . --json` to compare the checkout policy
digest with the last observed watcher policy and complete history poll (Unix
seconds). A configured file alone tells you nothing about watcher liveness.
Copy a `recent_scans` ID into `scan`. Read each page with
`factory maintenance status --repo . --scan "$scan" --offset 0 --limit 100 --json`.
Increase the offset by 100 until you reach `total`. Use the same ID throughout.
Analysis gaps such as `finding_limit` (2,000 findings per snapshot) mean
unverified even when all stored pages have been read.

With suggestions enabled, `TEST_COPY_CROSS` compares up to 10,000 distinct
bodies of simple, undecorated, parameterless Python tests. Check both locations.
Different imports, automatic fixtures and module state can give identical syntax
different meaning. Keep both until equivalence is established. Static
recommendations identify work to investigate. A null requirement means unmapped.
Only consider replacement after a measured comparison with a viable refactor.

## Compare a pure Python component locally

Use this optional experiment when a measurable bottleneck might justify
replacement. Start with a trusted checkout and characterize its supported
behavior independently. Correct known defects separately. The operator must
confirm that the module is stateless, that both patches preserve its contract
and that the first is a viable smaller refactor. Factory cannot infer those
facts or the completeness of your examples.

Outside any checkout, prepare a private directory (0700, files 0600).
Supply `refactor.patch` and `replacement.patch` as separate Git diffs from
the same committed HEAD. Each may edit only the same tracked, non-executable
Python application module. Include `decision.md` using the headings in
[the decision example](decisions/001-image-resolution.md). Compare both
alternatives, obligations, evidence, guide impact and recovery. Use a
`verification.toml` with locally available images, for example

```toml
version = 1
[harness]
capabilities = ["commands", "data"]
[[harness.commands]]
name = "unit"
image = "software-factory-python:local"
command = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
[harness.test_integrity]
mode = "enforce"
check = "unit"
[harness.data]
image = "python:3.12-slim"
command = ["python", "-B", "processor.py"]
cases = "cases.json"
```

Use distinct JSON inputs with independent expected outputs in
`cases.json`, one object per row in a single array. For the first-event
example, the interleaved row is
`{"input":[[1,"A"],[2,"B"],[1,"C"]],"expected":[[1,"A"],[2,"B"]]}`.
Name each row in order in `plan.toml`.

```toml
path = "processor.py"
component = "pure-stateless"
requirement = "EVENT-1"
cases = ["empty", "duplicate", "interleaved"]
samples = 3
minimum_percent = 15
objective = "verification_seconds"
review = "independent"
```

Run from the application root. Set `plan` to the private plan path.
Preview resolves local Docker images and applies patches to temporary copies
without executing the component. Inspect the frozen scope and copy the
`approval` digest into `id` only after approval.

```sh
factory maintenance compare preview --plan "$plan"
factory maintenance compare run --plan "$plan" --id "$id" --approve "$id"
factory maintenance compare inspect --id "$id"
factory maintenance compare replay --id "$id"
```

The experiment takes the local worker lock. Run it between deliveries.
Each revision must pass full pytest identity comparison and every data row
before ranking. The private JSON links requirement, named case and pytest
identity to each tree and outcome. Expected values live in the saved cases.
Missing checks provide no evidence. The only objective measures verification
wall time including Docker startup. After qualification, 3–10 samples per
alternative rotate order. Spread over 25% of median is inconclusive.
The slowest replacement must beat the fastest run of **both** alternatives
by the requested percentage. Otherwise prefer a qualifying refactor or keep
the base. Confirmation reverses the patch, checks the restored tree and
repeats verification. Replay reruns correctness offline with the retained
commit and images. Timings are historical.

Have a fresh reviewer inspect the actual diff, decision, measurements and
rollback. Supply a private JSON object with the exact `evidence` digest,
`reviewer`, `verdict` (passed, changes_requested or unverified),
`diff_and_design` and `limitations`. The operator attests to independence.
Factory does not authenticate the author. Set `receipt` to that file.

```sh
factory maintenance compare review --id "$id" --approve "$id" --plan "$plan" --review "$receipt"
```

A successful replay and passing review with unchanged inputs are required.
A mismatch or interrupted replay holds the experiment, even after review.
Integration is manual. Nothing enters the cleanup queue or GitHub.
Stop by withholding approval. Inspect interrupted or unverified experiments
(exit 2), preserve the directory and investigate before preparing a new
plan. Identical IDs never overwrite a prior attempt. A changed policy,
base, patch, decision or profile requires new approval.
