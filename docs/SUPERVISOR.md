# Deterministic supervisor (development preview)

## Verified historical account relationships (development-only)

Schema-2 cycle journals retain bounded `account_edges` (agent/group only) from fresh verified same-runtime provider censuses even when idle or an intent is pending. Historical holds and current verified rows form a single bipartite graph; a negative seed propagates across verified aliases even when an alias disappeared before quota exhaustion, with billing taking precedence. A ready row, rename or restart never resets the retained relation. Unverified or stale observations do not add edges. Old journals lacking the field remain readable; only newly observed edges are appended. Backups reject loss or reorder of existing history. Read-only status exposes counts, not group identities. This conservative fixture policy may hold a changed account until independent review; it cannot prove real entitlement or authorize dispatch, billing or automatic reset.

## Recover an exact retained package result (development hold)

New result publications must use the dedicated `package-result.json` in the same private directory as `request-watch.json`. This is the existing watch lock and recovery source domain, not a new runtime. Old separately stored files remain available through historical package status; never move or adopt them automatically. The recovery inventory now includes the exact immutable result and its terminal, completed, non-quarantined custody-bound watch. Register a private external source with the existing managed profile source-plan/registration mechanism to include a package directory in generations; result bytes and watch bytes are preserved, while envelopes, selectors, native specs, briefs, credentials and unknown files remain excluded. A missing/changed pair prevents new verified generations and preserves previous copies. Do not infer current worktree or provider identity from the archive.

Use `state-recovery result-review --generation <name> --archive-sha256 <retained-digest> --result-sha256 <retained-result-file-digest>` or replace `--generation` with `--archive <absolute-private-export>`. Works even if primary state, original worktree or vault were lost. Both expected digests must be retained independently, not copied from the archive currently being checked. If matching copies exist in multiple archive source groups, provide `--result-source primary` or the private registered external source ID; no automatic selection. Dashboard reports copies separately from distinct commitments and highlights overlapping evidence, never duplicate workers. With `--master-checkout <absolute-local-master> --master-sha <exact-local-descendant-SHA>`, additionally recheck the retained exact completed handoff against original master SHA and descendant append-only history. No fetch or mutation; this optional review requires a handoff digest to be present. Without the original envelope, these checks do not revalidate package contract or candidate scope. Archive result verification is historical bytes/structure only, not live authority, process exit, functional QA, settlement, release or activation.

## Fixture supervisor restart continuity (2026-12-10)

Schema-2 supervisor fixture campaigns now model active master queue regeneration by removing completed tasks while retaining their reviewed package/handoff. Excluded tasks may disappear from active queue; an unknown nonexcluded task or conflicting repository identity is still held. Settlement requires canonical latest and one exact candidate commit. Each new terminal receipt retains a canonical semantic digest; repeated identical receipt after a lost acknowledgment is acknowledged historically, without any journal write or continuation. A changed receipt or old record without digest cannot be acknowledged as an exact replay.

Each new settled record pins the complete canonical historical handoff digest. Before a subsequent fixture proposal, all prior settled records must still exist unchanged in a current canonical history; later appended records are allowed. New no-effect rejection records preserve disposition: generic rejection excludes the task, quota/billing rejection requires the direct durable provider/account hold and leaves task available for another eligible provider. Validation rejects unsupported exclusions or lost direct holds. Older fixture journals with missing handoff digest/disposition remain readable and are held for independent review; do not rewrite history or infer missing reasons from the final exclusion inventory.

These are development-only fixture paths. Neither historical acknowledgment nor canonical hash authenticates a live worker, enables real receipt settlement, clears provider billing holds, or grants dispatch, QA or release authority.

## Durable historical result recovery and completed master handoff

`reviewed-package result --result-output <private>/package-result.json` optionally retains the exact result commitment using the existing no-overwrite durable publication primitive. Output path is private outside all Git storage; candidate local revision and cleanliness, retained watch, current authority and optional cohort/reference are rechecked around publication. Retain the returned `result_file_sha256` independently. An ambiguous post-publication failure preserves evidence for review, never deletes it. No new ledger or dispatch permission.

`reviewed-package status --result-file <private>/package-result.json --expected-result-sha256 <digest>` requires both arguments in addition to the existing exact package/watch options. It validates canonical retained bytes and their binding to the exact envelope and terminal watch. No native poll or live master fetch. Historical QA, process, scope, handoff and candidate digests are retained; current QA/process/handoff are not revalidated. A matching digest does not authenticate the underlying source or authorize retry, exit, merge, dispatch or release.

Completed handoff review derives the latest record from the actual append-only history and refuses stale/missing pointers or task repository drift. A completed task may no longer exist in current active queue (normal master regeneration); original admitted task, current product admission, exact new completed handoff and any remaining queue row's identity remain required. Current app main must still be at reviewed base. All operations remain development hold.

## Unified native result and externally completed handoff (development hold)

Use existing `reviewed-package result` with explicit `--qa-run`, `--qa-workflow`, `--qa-workflow-blob` and QA obligations when reviewing a candidate already published externally. Without these options, retain the pre-publication path. Supply either repeated `--qa-job` and `--qa-step` (all jobs require all specified steps) or repeated `--qa-job-step JOB STEP` for job-specific requirements; never mix. Standalone `published-qa` uses the same policy. Native bookends now observe the exact published branch and local candidate while keeping the original package/watch identity, compare a fresh native exit after the retained exit timestamp, and optionally inspect the independent process cohort. Git and CI are rechecked through the final run attempt. The result evidence digest binds all retained evidence, not a signature or execution authority.

For a task already completed by an external authorized maintainer, `--completed-handoff` on `result` (with QA policy) or `published-qa` checks the original eligible master revision, later descendant and append-only handoff history, exact task/repository/branch/single candidate SHA and completed/verified record. It does not require the task to remain ready, create a new claim, or write a handoff. The current app main must still be at the reviewed base; this is pre-merge observation, not a merged-main acceptance. No fixture authority conversion, automatic settlement, worker retry, release or dispatch. An independent provider-owned root/Job, functional QA adequacy and physical lab acceptance are still required. All results remain development hold (exit 2).

## Native checkout, independent cohort and published workflow evidence

Pinned Orca v1.4.286 (`761f5274edab678710c2a97e797de6f827b9e301`) sources: [worktree/id.ts](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/shared/worktree/id.ts), [terminal summary](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/shared/terminal/runtime/runtime-terminal-contracts.ts), [worker-show](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/rpc/methods/orchestration/worker/worker-control.ts), [fleet stage projection](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/shared/orchestration/fleet/orchestration-fleet-worker-projection.ts). The strict package observer requires a durable native worktree ID matching the isolated local Git checkout path and the exact terminal path when present. No path-derived inference of provider-owned root or Job Object. Worker-show can reconcile internal starting/stopping records; strict observer avoids unknown/transitional stages and rejects a stage change across fleet/direct readings. A race still exists: no guarantee of zero internal runtime side effects. No live observation performed in development.

Result review optionally takes all four private process inputs: `--process-selector`, `--process-journal`, `--process-reference`, `--process-reference-sha256`. Same retained dispatch/runtime, matched primary and witness, independent reference history and fresh targeted Windows census must hold across Git result review. No root attribution or full tree exit proof; no authorization.

New `reviewed-package published-qa` accepts common package options and `--candidate-sha`, `--qa-run`, `--qa-workflow`, `--qa-workflow-blob`, repeated `--qa-job` and `--qa-step`. This is a separate read-only post-publication check, not a push command. Exact local and remote candidate, direct-child scope, unchanged reviewed main base, unchanged regular workflow blob, current eligible master task, successful same-repo **push** event, exact run attempt and complete expected job matrix with every required step successful. Each job must explicitly report the same run, attempt, branch and candidate. Run creation/start/update, job creation/start/completion and required step start/completion must form a consistent timeline; required steps cannot overlap in step-number order. Both observations commit these exact timestamps in the v2 QA digest. A partial rerun which reuses earlier-attempt jobs does not satisfy this stronger evidence policy: review an already completed full attempt instead. Existing retained older digests are historical only, not silently upgraded. Use already-authenticated gh CLI; fail closed if unavailable or if PR merge-run SHA differs. GitHub API endpoint uses read-only GET. Independent review of the workflow semantics and tests, actual native exit and physical acceptance remain required; do not relabel workflow metadata as functional QA. No costs/launches or release authorization. All package actions return exit code 2 as development hold.

## Reservation-free native package observation and result review

Existing `reviewed-package` subcommands now include `spec`, `watch`, `result`, `status`. Spec creates a separate private exact inert description with the envelope SHA-256; no submission or executable instructions. Watch takes an independently retained envelope digest and explicitly selected existing Orca request, an existing isolated local worktree and private `request-watch.json`. It uses the existing bounded durable watch and keyed identity anchors, fresh source/ref/master bookends per native observation, exact native spec equality, and a complete private public-custody identity. It stops on contradiction, reported exit, or authority failure; no retry, release or dispatch. Result review requires a non-quarantined completed/exit-reported historical anchor and the same fresh request/dispatch/custody on both sides of exact independent Git candidate review. It does NOT prove physical process exit, attribution of the actual native worktree to the reviewed local path, functional QA or permission to proceed. Never relabel result diagnostics as verified fixtures. Status matches the retained private journal context without native calls or current authority fetch; dashboard exposes only redacted historical facts.

All four new subcommands reuse existing package options. `spec` additionally takes `--spec-output`; `watch`, `result`, `status` take `--selector` and `--journal`; watch supports bounded `--ticks` and `--interval`, result requires `--candidate-sha`. Every action returns exit code 2 as development hold. CI uses disposable Git and native CLI response fixtures, never real agents. Native observation commands remain lab-only; historical status is read-only. No current activation, publication, or worker control.

## Reservation-free private package review (development-only)

The `reviewed-package` CLI does not invoke Orca, create worktrees, launch agents or reserve repositories. It consumes one explicitly reviewed schema-2 contract, a current master checkout, and an **already existing** isolated linked worktree on the exact reviewed branch/base. Current main and remote branch must match the contract base; all origin fetch/push URLs are checked. Private envelope must live outside Git worktrees and metadata in an owner-private directory (Windows ACL acceptance remains physical). Prepare writes an immutable no-overwrite UTF-8 envelope; retain the returned SHA-256 separately. Verify requires that independent digest and the original master SHA; fresh changed authority requires explicit new review. Candidate mode accepts a new stable master revision if current task admission remains eligible, and requires exact remote branch still at base, local candidate as direct child, exact path/action/blob scope and syntax, clean registered worktree and independently retained envelope digest. No candidate code execution, functional QA, worker exit, conflict clearance or publication permission. Historical claim commands remain held.

Example argument shape (private paths supplied by operator; no automatic execution):
```
python -B tools/granada.py reviewed-package prepare --master-checkout <master> --source <source> --worktree <existing> --contract <contract.json> --branch granada/<reviewed> --envelope <private.json>
python -B tools/granada.py reviewed-package verify --master-checkout <master> --source <source> --worktree <existing> --envelope <private.json> --expected-envelope-sha256 <retained-digest>
python -B tools/granada.py reviewed-package candidate --master-checkout <master> --source <source> --worktree <existing> --envelope <private.json> --expected-envelope-sha256 <retained-digest> --candidate-sha <local-commit>
```

All successful review reports retain exit code 2 (development hold); inspect JSON. CI uses disposable Git and fixture remote/authority reads. No actual app work, provider, or physical lab acceptance.

## Durable multi-task continuation (schema 2 development fixture)

The existing cycle journal retains exact task/repository/contract/base/branch/head across all attempts. Quota/billing rejection may switch providers, not the package; mismatched current scope is withheld while unrelated work remains selectable. A terminal receipt plus a distinct fresh schema-2 observation can reconcile the old intent and propose at most one successor within the same writer guard, in **two** durable commits. A failure in continuation cannot erase the first successful commit. Accepted, ambiguous or stale observations hold; no historic master snapshot may reopen a settled handoff. Fresh same-runtime verified account-alias edges persist even while waiting, with no timed reset. The bounded development-only CLI below uses temporary fixture journals and fabricated receipts/readiness, never runs actual providers or app worktrees:

```text
python -B tools/granada.py supervisor-rehearsal --schema 2 --campaign-tasks 6
```

Expected synthetic scenario: six tasks, five settled, one definitive no-effect rejection, three provider rejections, nine terminal attempts, final idle and no pending intent. No real runtime authorization, dispatch, paid call or owner acceptance. The existing single-cycle CLI remains supported.

The lab is the only execution host; the EliteBook remains a remote client
and reserve. Orca is the intended runtime. This candidate does not start
providers, create schedules, mutate master claims or launch workers.

## Local observer (read-only)

New local captures include a narrow report-local pseudonymous terminal/worker census projection. Offline review recomputes the existing classifier from these rows, checks scope and counts against the observed inventory, and compares exact bucket totals and findings. Older reports lacking the projection require review rather than silent adoption. This is structural consistency only, not authentication or native process ownership. All four observation file readers require independent single-link snapshots; capture publication uses verified exact bytes without overwrite.

Use the development CLI `supervisor-local-diagnostics --output NEW.json` on the laptop or lab for a same-runtime Orca/Ollama diagnostic. `supervisor-review-local REPORT.json` independently checks scope, chronology, correlation and negative authority. Exit 2 is intentional for both: observations do not authorize execution. The existing lab-only commands retain their gate. Both scopes pin Orca CLI `--environment local` (including when a remote environment was selected previously). No real provider generation or worker launch. Public worker/terminal census counts remain advisory; no root PID/Job ownership or exit proof.

On Windows, the checked-in `tools/granada_local_diagnostics.ps1` resolves its own CLI path and saves a new redacted report under the local app-data directory, then performs offline review. This is not a production installer or scheduled task.

## Reservation-free package lifecycle (schema 2 development fixture)

The new planner uses the master reservation-free policy and an explicit reviewed
package rather than a legacy claim. The journal pins task, repository, master
SHA, contract SHA-256, source base, branch, expected branch head, request,
provider account and runtime. Version 1 journals stay historical; do not migrate
an outstanding request by changing its schema. No real adapter is authorized.

`python -B tools/granada.py supervisor-rehearsal --schema 2` exercises a temporary
synthetic journal: proposal, quota rejection with no effect, next provider,
accepted intent, independent exit and source/QA handoff, next task. It never
starts Orca or a provider. `supervisor-preview --snapshot FILE` accepts schema 2
normalized evidence. Master `reviewed_packages` rows contain the complete schema
2 contract, exact source proof, offset-aware observation time, pinned master SHA,
branch, expected head and explicit Git conflict state. Unknown/active conflicts
hold the affected package. The authority and runtime observation times bound the
source proof. Old claims are historical only. No actual concurrency clearance
is inferred from a matching remote ref.

`campaign-preflight` accepts manifest schema 2 with each entry's absolute
checkout, contract, branch and expected_head (must equal the reviewed base).
It returns sanitized source evidence and deliberately reports Git conflict
state unknown. Shared master acquisition uses one commit-pinned capture and
reports old transaction state without resetting it. For local Ollama admission,
require fresh same-runtime resource evidence, stable inventory, reviewed model
qwen3.5:4b, no loaded models and at least 6144 MB available; this still does not
prove entitlement, tool capability or an authenticated host. Account-wide quota
holds are durable; no timer, alias rename or unknown rejection clears them.

Settlement needs matching request and package identity, independently observed
stopped worker, later master handoff and exact independently reviewed candidate
head plus QA; a blocked handoff with changed source requires separate review.
Fixture source fields are not a cryptographic authentication mechanism. The
real provider-owned Job/PTY adapter, lab acceptance and owner cutover remain
mandatory.

## Decision protocol

Run `python -B tools/granada.py supervisor-preview --snapshot snapshot.json`.
The command prints JSON with `dispatch_allowed: false` in every successful
decision. It never interprets the input as shell commands. Exit 0 only means
the preview was evaluated, NOT permission to run an Orca precheck.

The normalized snapshot (schema 1) is deliberately not claimed to be Orca's
native response schema. Supply only observations obtained and verified by
the lab adapter: host, runtime_id, scope_complete, observed_at, workers,
unresolved_intents, provider health, and a fresh master snapshot with SHA,
queue, claims, registry, latest handoffs and explicitly approved/excluded IDs.
All timestamps must be offset-aware and no more than 300 seconds old.
Missing/uncertain inventory holds; silence is never proof that a worker exited.
A worker row contains dispatch_id, runtime_id, state, observed_at, and
exit_confirmed for stopped workers. Unknown or lost workers block dispatch.
The snapshot additionally requires manual_inventory_complete: true and a
manual_sessions list (session_id, runtime_id, state, observed_at, exit_confirmed
for stopped sessions). Manual Orca work is preserved even with no supervised
dispatches. The raw diagnostic cannot certify either inventory.
Existing running or waiting workers are preserved. Master claims exclude
their repository scopes; an unrelated reservation does not starve a distinct
eligible app. No automatic stale takeover.

Provider rows contain agent, quota_group, state, checked_at, runtime_id,
no_extra_cost and coordinator_verified. The priority is Grok, Antigravity,
Codex, OpenCode, Copilot, Kiro, Vibe, Ollama. Exhausted or billing-held groups
block even a different model in the same group. A timestamp or guessed reset
does not restore quota: require fresh readiness and confirmed zero additional
cost. Group IDs are non-secret labels, not account credentials. No provider
is probed or billed by this code.

The decision can be hold, preserve, idle, wait or propose_coordinator. The
last one selects the highest priority reviewed task through the existing
master bridge. It is still a preview, not a claim or launch authorization.
Granada and LouderMe cannot be assigned by this planner.

## Durable intent guard

The development-only supervisor_intent module serializes one outstanding
request with an OS lock and atomic JSON. Unresolved state survives restart.
A timeout, missing response, wrong runtime or unrelated receipt never clears
it. Accepted requests remain outstanding until a matched dispatch receipt
confirms exit and authority reconciliation. A definite rejection without
effects is the only alternative clearing path. Fixture receipts exercise
these rules; the future adapter must authenticate real receipts and ensure
live dispatch exit/ownership and master claim fencing. It is not a distributed transaction or a substitute for claims.

## Read-only lab diagnostic command

On the lab host only, run `python -B tools/granada.py supervisor-inspect-orca`.
It executes fixed read-only Orca status, host list, agent list, installed
agents, terminal list, worktree inventory, orchestration task-list and
automation list, with optional exact `--dispatch ID` worker-show queries.
It additionally observes orchestration run-list and worker-list (bounded first
pages). It samples status again at the end. A successful JSON envelope alone
is not readiness: the local runtime, graph, PID, reachability, app version
and runtime ID must agree at both bookends. Source-contract provenance is
reported separately; a different installed version is diagnostic-only.
Run pagination, bound worker scope, omitted terminal hosts and partial host
warnings are flagged, never silently treated as a complete census. Worker
summaries use the upstream fleet liveness projection rather than Task
completion; live workers are preserved, transferred/remote/unknown resources
remain unverifiable, and even a reported local exit is not authorization.
Explicit worker-show observations must match the requested dispatch identity. It outputs bounded allowlisted structural
summaries with report-local opaque aliases for IDs, permitting correlation
across responses without sharing raw session IDs, prompts or credentials.
Samples are explicitly truncated above 20 rows; they are not complete
inventories. Terminal hostScope/omittedHostIds must be reviewed. An installed
agent is not evidence of a usable quota. It stops on a failed runtime status; never reports
complete scope or authorization. The actual installed Orca version must still
be tested on the lab. A timeout or empty result does not imply worker exit.

## Orca integration gates

Official documentation: https://orca.dev/docs/cli/orchestration and
https://orca.dev/docs/cli/automations. Orca has tracked Runs/Tasks/Dispatches,
read-only worker-show and task-list, and scheduled prechecks. Its current
documentation marks orchestration experimental and warns that lost or
unverifiable workers may still be alive. Before implementing live dispatch,
capture real version-specific receipts on the lab host, verify scope and
identity, map statuses and confirmed exits, and test restart/ambiguity and
actual quota failure with authorized free accounts. Do not treat a successful
CLI status as proof of worker liveness or quota. Do not activate a schedule
from the preview or relax the existing production hold.

Offline regressions live in tools/test_granada_supervisor.py.

### Source-pinned compatibility reference

Orca v1.4.286 release source, commit
`761f5274edab678710c2a97e797de6f827b9e301`:

- [status projection](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/cli/runtime/status/status.ts)
- [terminal list contract](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/shared/terminal/runtime/runtime-terminal-contracts.ts)
- [worker list scope](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/cli/orchestration/workers/worker-list-run-scope.ts)
- [worker observation shape](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/cli/orchestration/workers/worker-view-results.ts)

This is static upstream-source verification, not a capture from the installed
lab runtime. A Run task list can be caller-bound; worker-list pagination and
partial host errors require explicit reconciliation. The collector retains
scope_complete=false and dispatch_allowed=false unconditionally.

### Real lab capture follow-up (2026-12-08)

The owner-provided diagnostic observed a ready Orca 1.4.286 runtime with stable
bookends, a live worker, and a failed task-list command. No raw capture is
committed. The pinned upstream [task-list handler](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/cli/orchestration/tasks/task-handlers.ts)
resolves a coordinator when no Run is given. The collector now derives up to
eight explicit Run selectors from the local runtime's first observed Run page;
never issues a caller-bound task-list, checks each receipt's Run and runtime
identity and count, and flags missing, partial, failed or over-budget coverage.
No automatic worker termination, no dispatch or claim changes. The root cause
of the original CLI exit remains provisional until a new lab capture confirms it.

### Settlement chronology and worker census

The synthetic supervisor journal now reserves using the cycle clock, rejects receipts observed before intent creation or after their census, and preserves the first acceptance timestamp. Settlement requires a unique matching stopped worker in a fresh complete normalized census with separately confirmed exit and correlated master handoff. Empty, duplicate, partial, live, or unknown worker evidence cannot clear the intent or trigger a backup provider. This remains fixture-only; it does not authenticate Orca or enable production.

### Durable request-to-worker correlation (pinned 1.4.286)

`supervisor-request-receipt --selector PRIVATE.json --output NEW.json` queries the caller-scoped Orca request ledger (`orchestration request-show --request UUID`), then checks exact native Run/Task/Dispatch identity in complete fleet and direct worker observations, repeats the request lookup and runtime status. Private selector has runtime_id, request_id (native hyphenated UUID), run_id and task_id; use the actual IDs from a trusted local launch record, not a master queue task ID. Explicit local environment only; absent/pruned/pending or failed/ambiguous receipt never authorizes retry. Output omits raw IDs and never confirms worker exit, original contract binding, independent authenticity or production permission. Source: [request-show handler](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/rpc/methods/orchestration/runs/mutation-request-show.ts) and [worker view](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/cli/orchestration/workers/worker-view-results.ts). No mutation or replay command invoked.

### Continuous request watch (development only)

`supervisor-request-watch --selector PRIVATE.json --journal PRIVATE-WATCH.json --ticks 20 --interval 30 --output NEW.json` is an explicit foreground, bounded observer (1–60 ticks, 15–300 s between samples). It uses full Orca request receipts, checks the nested mutation UUID, persists each sample atomically, resumes after interruption without forgetting the correlated dispatch, quarantines contradictory identity or receipt regression, and holds for reported exit. No raw IDs or prompts are stored in the watch journal; per-journal keyed hashes correlate the selected identity. Keep the journal private and use a dedicated path. This is not a scheduler or daemon; it never starts, retries, stops or releases workers, and exits 2. No automatic background activation.

### Reviewed contract ↔ master reservation ↔ native Orca task

`supervisor-bound-request --master-checkout MASTER --contract PACKAGE.json --claim CLAIM.json --selector PRIVATE.json --output NEW.json` uses the private schema-2 package, exact historical claim identity/digest, current active claim, and full native task-list for the selected Run. The private claim selector contains task_id, repository, owner, branch, claim_commit and granada_contract. `orca_task_binding.task_spec` defines a deterministic exact native task body; a manually created task is not silently treated as such a package. Full native spec and dispatch_id must match the request receipt, and master must remain stable during the observation. No raw task spec or claim owner in output. A match is structural only, not independent origin authentication, worker exit, functional QA or permission to release. No actual task creation or execution is wired into the CLI.

Native pending acceptance: the pinned [atomic worker dispatch start](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/orchestration/db/worker-dispatch/worker-dispatch-start.ts) stores accepted taskId/dispatchId before the final mutation receipt. A matching checkpoint is correlated only through the same native Run/task/worker bookends; pending_accepted may advance to completed but cannot authorize retry or release. Watch persists completion monotonically and quarantines regression.

`supervisor-prepare-spec --master-checkout MASTER --contract PACKAGE.json --claim CLAIM.json --output NEW.txt` creates the exact private task specification as a new file only after fresh historical/current claim proof and stable master bookends. It does not call Orca, create a task or launch a worker. Exit 2 remains intentional. Keep the private spec outside Git.


### Provider inventory and local model prerequisites (development)

`supervisor-provider-probe --output NEW.json` uses pinned Orca 1.4.286 status/agent installed with explicit local environment and two inventory bookends; upstream [installed agent handler](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/cli/agents/installed-agents.ts) returns enabled detected IDs, not entitlement. Map native mistral-vibe to Vibe. Ollama is queried separately via fixed loopback GET /api/version, /api/tags, /api/ps only; no external endpoint, redirect, proxy, generation or model download. Require stable version, model digest/size inventory, no loaded models, exact qwen3.5:4b tag and at least 6144 MiB available in both RAM readings to report local prerequisites. That is not a runtime idle proof or cost/coordinator authorization. Unknown remote account grouping, login, quota and free entitlement remain unresolved. Do not feed these rows into supervisor-preview as ready. `supervisor-provider-review REPORT.json` independently checks the saved sanitized report; both commands return 2. Optional combined lab capture matches the primary Orca runtime identity in memory; independent JSON review is structural only.

### Durable supervisor recovery and account alias quarantine

The fixture supervisor now validates the pending/terminal request identities, settlement history and persistent quota holds before any transition. Duplicate JSON keys, invalid records or contradictory history are preserved for operator review, never replaced with an empty journal. An observation clock earlier than a durable intent or settlement cannot create a new proposal. Definite quota/billing rejection quarantines all known provider aliases of the affected group, even if a later inventory renames an alias. This is deterministic fixture behavior only; no authentication or real quota reset is implied.

### Historical recovery entrypoints retired

The old incident PowerShell launcher, Python campaign preparer and direct recovery.run_once entrypoint are disabled before configuration, process queries, provider access, clone creation, queue writes or execution. Prior incident implementation remains available in Git history; its offline validation helpers remain for regression coverage. This closes side effects that could occur before the CLI's existing production hold. Use only the read-only lab preflight and independent review during this development phase. This is not a sandbox against arbitrary Python imports or older installed copies.

### Independent fixture journal recovery review

`python -B tools/granada.py supervisor-cycle-review --journal PRIVATE.json` reads a bounded existing fixture journal without creating files or acquiring a write lock. It shares the structural validator with the transition engine and dashboard; accepted requests are distinguished from proposals without implying worker exit. Output omits request/dispatch/account IDs and returns 2 intentionally. Corrupt journals are preserved. The regression suite includes a real Python child process exiting immediately after a durable proposal; restart must hold the same intent rather than propose again. No actual Orca, provider, application task or production launch occurs.

### Master admission reconciliation (2026-12-08)

LouderMe source development and QA were reactivated by the owner in the master; its distribution remains standby. The bounded source contract universe now includes the canonical source repo, but current registry membership, application role, active admission, explicit approved task, ready queue and unclaimed scope are required for planning. Duplicate case-folded registry identities fail closed. Standalone syntax review does not grant admission. Legacy direct dispatch still holds LouderMe without registry context. The production CLI remains held for every real app; no provider, claim or release is authorized by these changes. Granada itself remains forbidden.

### Master publication recovery and fresh planning

Fresh planning now uses the same fetched, remote-bookended authority snapshot as lab observation; an unresolved publication blocks both. Cached planning remains labeled unfetched. Pending transaction JSON is bounded and strictly decoded, with legacy records held for review, and malformed markers never removed. Publication recovery checks claim policy/history as well as active rows; release recovery requires a unique matching archived claim and handoff append, preserving unrelated rows. Master-side history pruning is conservatively held for independent review rather than assumed safe. Real disposable Git tests cover dirty checkout preservation, corrupted markers and a published but invalid history change. No live GitHub claim is exercised in these tests.

### Native request journal integrity

The existing request watcher now refuses ambiguous JSON, invalid timestamps, clock rollback, inconsistent terminal markers and contradictory bound samples before any new native read. Exit and quarantine remain irreversible; no polling, retry, dispatch or release follows a terminal hold. The check preserves journal bytes and rejects symlink journals. Regression tests use private temporary files and fixture observations only.

### Campaign checkpoint accounting

The campaign validates the aggregate step/slot counters and durable slot state before adopting a checkpoint. Only the next eligible slot can be one observation ahead after interruption; another independently advanced slot is preserved for review while independent slots continue. A corrupt summary or zero-progress watcher cannot be mistaken for an observation. Independent review explicitly reports review_required for inconsistent or unreconciled slots. No release or retry is authorized.

### Closed claim and handoff correlation

Native task binding requires the original automation/app-maintainer claim, strict historical JSON and unchanged current scope. Post-exit published review now requires one matching archived completed claim, the matching handoff role, original package scope and chronological closure, not merely a completed handoff and absent active claim. Real disposable Git roundtrip records the paired closure; negative fixtures cover missing, duplicated, modified and time-inconsistent archives. It still never certifies OS exit or functional acceptance, and does not publish or mutate any real claim.

### Campaign sample ownership and interrupted checkpoints

A campaign persists one sample intent with slot, prior tick count, random token, full baseline digest and retained history-prefix digest before the bound observation. The slot observer checks the baseline under its own lock before native reads and tags the durable sample. Recovery accepts only the matching token/prefix; independent standalone advances (including the next eligible slot) become journal review, never an inferred campaign checkpoint. Legacy summaries without an intent cannot adopt an advanced slot. Dashboard exposes only pending checkpoint presence. No worker dispatch, independent exit proof or claim release is implied.

### Targeted receipt identity and bounded native reads

Both targeted worker and request observers explicitly select the local environment, reject unsafe selector paths and strict-JSON violations, and enforce the remaining total budget before each command. The direct worker projection cannot establish a correlated exit when nested dispatch/worker identity contradicts the result or carries a remote/handoff marker. A malformed expected task specification is rejected before any native call. These checks preserve observations, not independently authenticated process exit.

### Fixture settlement correlation

A synthetic supervisor settlement now requires a stopped-worker observation matching the accepted request, task, repository, runtime and dispatch, a later fresh master revision, the explicit handoff ID, unique matching handoff history and archived claim closure with owner/role/branch and chronological binding. A generic task/repository handoff or absent archive cannot settle the intent. These are synthetic adapter contracts only; the fixture helper is not a native Orca receipt or live authority proof. Journal validation also rejects unsafe paths and reversed resolution times.

### Fresh post-exit review bookends and durable liveness semantics

Post-exit candidate inspection now requires the pinned source contract, a complete ordered read sequence including the native task, no findings, an observation timestamp inside the current read window and all negative authorization flags. Even a matching dispatch cannot use an old/partial receipt. Unbound native diagnostics are persisted only as unverifiable liveness; complete retained history cannot carry a fabricated completed marker. Campaign read-only review holds whenever a sample intent remains outstanding. None of these structural checks authenticate actual process exit or grant functional QA, claim mutation or release.

### Shared positive bound projection contract (2026-12-09)

Task review, bound watch and post-exit review require the same pinned source, exact ordered native observations, a timestamp inside the current read window, matching direct/fleet liveness, no findings and explicit negative authenticity, exit, retry, claim and dispatch permissions. A malformed positive projection enters durable review hold in the bound watch; ordinary unbound pending observations remain non-authoritative. Private claim selectors must be regular non-symlink files. These checks never authenticate native exit or grant production permission.

## Durable coordination evidence and recovery (2026-12-09 candidate)

Fixed cluster, supervisor and Orca request/campaign journals are supported by the existing verified recovery generations when co-located with a private state profile. Cross-slot accounting and continuity fences retain ambiguous intents, irreversible exit/quarantine evidence and quota holds. Explicit external runtime-preview/runtime-stage creates only a quarantined review, never a running campaign. Direct journal writers refuse managed/review paths. Cluster journal mutations now publish a copied validated proposal only against the read baseline under the node guard; on storage failure after a release, reload durable evidence and preserve a released/ambiguous transaction rather than repeat the external action. See [state recovery](STATE_RECOVERY.md). No current liveness, authenticated claim or real provider failover certified.

## Registered runtime evidence and historical authority review (2026-12-09 candidate)

Explicitly reviewed external coordination folders may participate in the existing managed private generations. A bounded foreground checkpoint series preserves exact records without starting a supervisor or worker. The prior campaign sample nonce is checked across generations; higher counters cannot silently erase an unresolved sample. An archived cluster intent can be classified against explicitly pinned local master Git history, including original claim ancestry and unique correlated closure/handoff, but this is historical structural review only. No live worker/claim, fresh fetch, authority authenticity, dispatch or retry permission is inferred. Supervisor fixture and watch records still require independent proof. See [state recovery](STATE_RECOVERY.md).

## Offline checkpoint schedule boundary (2026-12-09 candidate)

The separate managed data-protection schedule has a single-shot due window, durable intent and receipt, fixed UTC cadence, exact immutable archived binding and non-replay reconciliation. It never schedules or launches the supervisor, Orca or a worker. A disabled Windows XML candidate can be generated/compared privately for independent review; no OS registration/activation. Pending schedule intent cannot be interpreted as worker exit or claim retirement. See [state recovery](STATE_RECOVERY.md).

## Metadata durability hold (2026-12-09)

Any absent, divergent or unsealed schedule metadata holds scheduled effects; only explicit reviewed missing-primary reconstruction is supported. Independent historical export verification is not active restoration, host acceptance or dispatch authority. See [recovery](STATE_RECOVERY.md).

## Authority continuity across recovery sources (2026-12-09)

Paired historical claim/closure validation is shared with the bookended remote review. Archived terminal records retain original handoff revision, even if later evidence supersedes latest. Cross-source duplicates/overlaps hold managed writes; no inference of active worker, exit, replay or authority. No Orca invocation. See [state recovery](STATE_RECOVERY.md).

## Windows process continuity and native review (2026-12-09)

The optional process selector/cohort gate in post-exit review compares durable known identities against a fresh Windows targeted census on both sides of the candidate/authority review; conflicts hold. PID-to-dispatch association is operator supplied. Neither disappearance nor native exit proves full process-tree exit; no worker termination, claim release, dispatch or retry. Native and cluster handoff review share the paired archive predicate; active heartbeat cannot regress. See [process continuity](PROCESS_COHORT.md).

## Independent cohort reference bookends (2026-12-09)

Optional process reference flags require both existing cohort inputs and exact independent bundle SHA256. Native post-exit review verifies the retained history and exact cohort bytes before and after the native, candidate and master checks. No authenticated PID association, full process-tree exit, retry or release follows. See [process continuity](PROCESS_COHORT.md).

## Exact campaign checkpoint continuity (2026-12-09)

New campaign samples bind the persisted intent nonce, exact prior snapshot, prior retained history, and the complete saved journal through `sample_baseline` and `sample_commit`. The campaign keeps a private `journal_digest` for every newly committed slot. It checks immutable salt/selector identity, previously recorded dispatch/custody anchors and monotonic completion before adopting an interrupted sample. A same-tick replacement, even if re-sealed, cannot match an unchanged committed slot. A new intent retains a compact prior identity projection; an advanced legacy nonce-only sample or legacy nonempty inflight baseline is held, never silently adopted. Old committed slots without a digest remain explicitly legacy-unanchored until a new legitimate sample, not retroactively certified.

The existing read-only campaign review reports `checkpoint_proof`: `sealed_pending`, `committed_anchor`, `legacy_unanchored`, `no_sample` or `unavailable`. Concurrent change invalidates the proof. Reports omit private digests, selectors and nonces. A native custody match now also requires exact dispatch/Run/Task and worktree identities; unknown release/ownership state or malformed exact-worker observation is held, diagnostic reasons are allowlisted. This remains public structural evidence only. No supported provider root PID is established by the public terminal contract; no complete process containment, physical recovery or operational acceptance.


### Complete fleet custody conflicts (2026-12-09)

Request and direct worker observations inspect other rows of the complete selected fleet for shared projected resource, terminal handle and worktree identity. Released/transferred/absent historical resource rows do not establish simultaneous ownership; unknown competing custody with matching identifiers is held. Conflicts are carried into contradictory custody and the durable request watch's existing quarantine, not reported as transient liveness. Worktree sharing alone is a conservative review signal, never proof of concurrent write, permission to terminate or new execution authorization. No raw IDs are returned. No live provider call added.

### Local cross-census evidence schema 4 (development-only)

Public terminal/worker matching preserves contradictions from the source-pinned fleet row and projection: dispatch/Run/task identity, durable resource owner/terminal handle, ownership and release state, malformed resource shapes and handoff. Matching handle and workspace alone no longer counts as tracked unique when these fields contradict. The schema-4 projection retains report-local aliases of both resource IDs, owner and terminal handles, workspace claims and independently observed resource shapes, plus the exact minted terminal PTY-incarnation compound alias and both worker incarnation aliases. The common fleet custody validator rejects split contradictions before native worker-show, and repeated resource IDs or competing claims to the current incarnation hold the public association. Explicit incarnation claims must match the terminal's pinned compound identity; missing legacy fields remain observations only. Offline review reconstructs the same classification, rejects inconsistent composite alias mappings and never trusts a self-reported match flag. No raw identifiers or unknown state strings are exported. Schema-1/2/3 captures remain historical evidence but do not establish this stronger correlation and require a fresh review. This is public identity correlation only, never provider-root proof, exit, permission, readiness or release.

## Partial handoff continuation (2026-12-12)

A released/blocked handoff with retained commits, validations or changed areas is not fresh work. The common reservation-free development projection classifies such tasks as human/chat continuation candidates requiring live Git evidence reconciliation, and existing package preflight and supervisor selection withhold a new package for that identity while allowing independent repositories. An empty later release does not erase earlier substantive or ambiguous evidence. An explicitly empty commit and validation inventory with no changed areas may remain a fresh advisory candidate; missing or malformed inventories and contradictory queue summary identity/effects require review. The generated queue's normalized next_owner field is advisory, not a comparison key. No persistent reservation, task closure, live dispatch or authority is inferred.

### Already-published continuation review

`tools/granada_development_ref.py --checkout PATH --repository OWNER/REPO --branch EXISTING --expected-head REVIEWED_ANCESTOR --candidate-sha OBSERVED_REMOTE_HEAD --expect-path PATH --max-commits 16 --published-continuation` reviews the exact already-published linear interval (repeat expected paths). Unlike the existing published single-successor QA input, this explicit human/chat continuation mode returns `observed_published_continuation` with bounded history commitment; no QA or package authority is inferred. Every intermediate commit must stay inside the reviewed path set; late ref/origin bookends follow the final scope/history check. The observer does not fetch or modify any Git ref/worktree. A longer campaign must be reviewed in bounded intervals from separately verified anchors, not by inventing an ancestor. It does not create a reservation or prove the absence of another writer.

## Terminal receipt census boundary

Schema-2 fixture rejection and settlement use the same runtime census as preview, with a receipt timestamp lower bound for every observed worker/manual session. A TTL-fresh observation from before the receipt cannot establish no-effect or closure. Settlement requires complete unambiguous worker/manual inventories and no active same-task, same-repository or unbound writer; known independent work remains preserved, and a successor proposal is withheld while it is active. Acceptance remains nonterminal. The journal is preserved on conflicts; no authorization for actual dispatch or capacity release is inferred.

## Admission headroom

A new fixture intent requires count and serialized-byte space for an ordinary maximal normal settlement (including package proof, retained history and exclusion). Insufficient space withholds the proposal before publication; verified account observations are still preserved where writable. This is not a guarantee against later expansion of the account graph or arbitrary future observations, and never authorizes live dispatch or deletes history to make space.

### Provider graph admission and terminal failure capacity

Schema 2 chooses from the verified current/historical account graph; a negative row from another runtime cannot impose an invented shared-account hold on an otherwise verified independent provider. The row itself remains withheld, and all verified and durable negatives remain effective. Before proposal, admission also checks the count and serialized-byte capacity of quota and billing rejection across the known graph, including escalation while retaining earlier dispositions. Future graph growth is not preauthorized; no real provider calls are performed.

### Successor evidence boundary

A schema-2 successor inherits the durable last-resolution timestamp for worker/manual census, provider readiness and local model resource evidence. A freshly packaged snapshot cannot use older evidence to authorize another fixture proposal; verified negative holds remain conservative. Master observation cannot postdate its containing census even with an empty queue. Rejection cannot reconcile when a same-task unbound identity or active same-repository/unbound worker/manual session contradicts the claimed absence of effects. Independent work remains preserved. No native authority is inferred.

### Targeted native receipt transport

Request and direct worker observation use the same bounded local command reader. The absolute monotonic deadline includes command resolution, subprocess invocation, strict JSON decoding and runtime correlation. Late successful payloads are discarded and cannot provide a private dispatch identity. The deadline is not a guarantee that an OS process creation will be interrupted instantly; it is a boundary on accepted evidence. No command starts or retries a worker.

### Targeted native chronology and final watch return

Current native receipt reports include capture start and completion, using a shared offset-aware wall-window validator in addition to monotonic deadlines. Package-bound review checks the complete reported interval inside its caller bookends. Native samples that predate the watch poll cannot advance its journal. The last watch tick and held-return path verify exact retained bytes before returning; concurrent changes are preserved. Historical injected fixture projections lacking the additional start field remain compatible, not authenticated evidence.

### Native poll evidence admission

A current native capture (including a negative custody contradiction) must belong to its caller poll, with pinned source, valid offset-aware interval and no expired monotonic budget. Positive receipts also require the exact ordered read sequence, with a native task spec mandatory for package-bound context and optional for a direct request watch. Stale or exhausted evidence is withheld without modifying the journal. Historical injected fixture reports remain compatible; native custody regressions now invoke the adapter within each poll.

### Multi-repository intake source continuity

Each first-pass source review is repeated after the entire first pass and before the closing authority read. A changed source or branch is blocked individually; the exact four authority documents and revision must remain consistent across both passes. This is bounded sequential observation, not an atomic global snapshot or proof of writer exclusion. Current source evidence never authorizes dispatch.

### Independent published QA acceptance window

One 600-second monotonic budget and non-regressing UTC wall window cover candidate/source/authority validation and the entire GitHub Actions run/attempt/job observation. Expiry prevents another API command or evidence commitment; the run's updated timestamp must not postdate its observation. Required policy, ordered required steps, exact attempt and deterministic digest remain unchanged. No instant interruption of independently running Git calls or functional/runtime acceptance is implied.


## Bounded native observation transport

All default local Orca reads (broad diagnostics, task lists, targeted request/worker receipts, closing runtime and provider observation) now share a bounded pipe transport. It reads no more than the configured byte limit plus one, discards stderr, checks monotonic time throughout, and requires both pipe EOF and direct-child exit. Windows uses PeekNamedPipe without a drain thread; Unix uses a nonblocking pipe. On failure only the direct CLI child is terminated, never an existing agent or its process tree. A timeout with inherited handles remains uncertainty. This is not OS containment or proof of the Orca provider's exit. The injected fixture interface is unchanged. Seven real disposable-subprocess regression methods enter the canonical observer gate.


### Unified direct worker observation

Broad diagnostic worker-show, targeted request and targeted worker receipts now share one fleet/direct comparison. A broad read cannot report an independently consistent exit label if its fleet member, stage, liveness or custody contradicts the direct response. Saved captures retain a report-local selected dispatch alias and redacted custody summary. Offline review checks the selected alias against the bounded fleet sample, direct dispatch and worker aliases, stage and liveness; missing legacy links are held rather than inferred. No raw identities or process-exit authority are exported.


### Native command source and launch deadline

Each broad/targeted/provider read sequence retains the exact resolved command prefix and, for native transport, named executable/shim file identity through every command. Changed resolution or equal-byte path replacement fails the sequence; this is optimistic identity evidence, not provenance/signature or validation of dependencies loaded by a shim. The recovery-process admission lock/throttle also consumes the transport deadline; an exhausted budget cannot start another CLI process after waiting. The explicit Windows shim form disables cmd AutoRun. Three new transport regressions cover resolution, file identity and launch budget. Local-only empty-census fixture is kept distinct from the correlated lab worker fixture.
