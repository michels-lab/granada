# Multi-repository task ledger

## 2026-12-16 — Manual ownership replay across batched dispositions

[Lifecycle code](https://github.com/michels-lab/granada/commit/f092585acf1c0f7818a9da78dd2034811cf6d47f) validates first acquisition and its recorded clocks, release, re-acquisition and terminal ownership. The first pass assumed every finish needed the original owner and every blocked state was terminal. Valid direct closure after release and resolution after a block now pass. Reusing a departed worker, inventing a first acquisition, changing a recorded deadline or reopening a terminal event fails. Legacy event clocks are checked where present. History is bounded local evidence. It cannot prove process exit or grant runtime authority.

## Cross-inventory admission and retained lease history (2026-12-16)

The queue writer serializes both CLI lease acquisition and queue admission. A manual acquisition takes ledger then queue. Snapshot appends and transitions into pending/running read and check the ledger while holding the queue writer, without taking a nested ledger lock. A different task ID or mixed case cannot evade a manual repository reservation. A blocked mirror with unresolved exit also excludes foreign queue work. Ordinary untracked pending rows can still share a backlog. Promotion and replay use operation-local repository, ID and active fingerprint indexes. The indexes never survive publication.

Continuity compares the appended suffix of the bounded journal. A previous renewal cannot explain a new deadline. New renewals record both clocks, and a manual token change requires a release and new acquisition in order. The journal is local evidence, not an authenticated runtime receipt. Preserve unresolved history for review. No expired reservation permits takeover.

## Single-use launch and scheduled chain continuity (2026-12-16)

A fixture spawn invocation requires a durable single-use attempt before Popen; an exception or crash cannot authorize replay. A returned rejection without a handle is recorded separately and is not descendant-exit evidence. Queue admission and session creation are serialized under queue→session writers; journal first, then queue, with exact custody rechecks. A crash may leave an unresolved intent, not unjournaled authorization. Scheduled checkpoint observations and pending review use the complete retained chain and matching archive bytes; absent schedule metadata does not conceal corrupt history or invalidate an otherwise recoverable interrupted publication. No native activation or new authority follows.

## Owned launch and elapsed-time custody (2026-12-14)

Recheck exact queue and session identity and owned output destinations at the final process creation boundary, while holding cooperative queue and session writers. Reserve capacity using current durable session inventory and current memory/quota policy under the writer, not only a pre-worktree estimate. Use process-local monotonic age for owned child timeouts; retain the clock paired with its handle until settlement. An uncertain exit can only modify the observed session preimage and correlated queue scope. This does not prove descendant exit, cross-process time, or an atomic Popen/journal transaction; uncertain crash windows retain review holds. Production execution remains prohibited.

## Full-chain admission and retained ownership (2026-12-14)

Live continuity gates verify every retained recovery generation and preserve the original primary file identities through validation, without recursively locking offline checkpoint writers. All explicit live lease dispositions require the retained worker identity and most recent worker heartbeat; same-token ownership/acquisition cannot silently change. Rotation and interrupted rotation recheck the exact oldest archive and survivor chain at retirement. Managed profile verification retains both bindings and the anchor as named generations throughout live admission and projection. Non-cooperative external mutation is not an atomic filesystem CAS; no automatic activation or new live authority follows.

## Native observation continuity (2026-12-14)

Broad and targeted native readers share the exact Run task inventory; partial, legacy-only, duplicate and contradictory scope are not coverage. A negative request requires a stable source-pinned runtime. Fresh runner-only transport loss may produce an unverified sample, never a claim of absence or release; actual authority/custody contradictions remain held. A pending-accepted worker exit retains the first observation tick and continues read-only correlation of the same request until the completed receipt; return to live after this marker quarantines. Preserve the marker across bounded histories, campaign sample seals and vault generations; dashboard distinguishes awaiting receipt from terminal exit review. Existing legacy terminal records are not rewritten. No native exit, retry or activation authority follows.

## Owned execution and outcome fencing (2026-12-14)

Abort/stop/timeout signal only current correlated queue/session owned handles; an ambiguous handle stays preserved, not automatically killed or released. Record spawn against the exact launch intent. Retain a bounded ordered dispatch sweep between ticks (default 16 examinations), with fresh control and heartbeat; no hard time bound on external subprocesses. Seal bounded root-child stdout/stderr hashes and lengths before classification effects. Record outcome-application intent before verification; if no terminal settlement follows, preserve for independent recovery rather than replay effects. Schema-2 supervisor rejects invalid repository aliases and contradictory correlated manual observations. These are development fixture controls, not process-tree exit or native authority proof.

## Source-bound fixture execution and recovery continuity (2026-12-14)

Dispatch accepts only a current, unmodified, source-bound persisted decision. Interruption acknowledgment requires the retained session and exact committed queue row; unrelated append is not a conflict, ownership replacement is. New fixture launch intents bind both exclusively created output files to observed owned handles; missing, replaced or oversized logs do not authorize classification or verification. Queue exhaustion distinguishes review-held work from genuinely drained work, and unchanged transient holds do not rewrite queue snapshots. These are development-only controls; no native process-tree or authority acceptance follows.

## Fixture admission and completion boundary (2026-12-14)

A dispatch decision must use the current retained ready row, not a detached or stale item. Exhausted retry budget settles a task without calling a provider or preparing a worktree, but cannot erase an unresolved session owner. A failure receipt includes the complete pending-descendant closure of the decision snapshot; compatible appends are published unchanged and reconciled separately. Legacy interrupted session identity remains reserved across developer, RAM and local-model accounting, even if the old journal omitted the explicit flag. Finalization counts the durable post-interruption queue. These are fixture-only safeguards; no live authority or production acceptance.

## Native Orca observation contract (2026-12-11)

Targeted request and worker observers traverse at most 400 worker-list rows via pinned native v1/v2 cursors. Require complete all-Run membership, source-shaped page warnings, stable snapshot/inventory and unique dispatch identities. Native resource custody is represented in both projection.resource and row.resource; compare, never overwrite contradictory evidence. A worker-show requires a unique stable local worker stage and its returned state must agree. Partial observation never clears a pending request or permits redispatch. Public custody is not authenticated Windows process-tree ownership. No new dispatch or production path.

## Supervisor continuity and operator observation (2026-12-11)

Provider quota/billing holds are historical evidence, not reservations or proof of live quota status. Verified fresh same-runtime observations and direct receipts use the same alias-closure policy; unverified aliases cannot create durable holds. A contradictory receipt or incomplete census preserves the pending state rather than permitting duplicate dispatch. The dashboard uses the shared bounded session inventory validator and reports unknown capacity when observations are incomplete or unstable. These development paths do not establish native ownership or authorize real dispatch.

The ledger is the durable coordination layer above the engine queue. It lives at
`.michelslab/granada-engine/ledger.json` and is written atomically under a
cross-process OS lock. It never calls a provider, starts a worker or publishes
anything.

## Task model

Every task records `id`, `title`, `repository` (`owner/name`), `priority`
(`P0`-`P3`), optional `depends_on`, branch/source, attempts and a semantic
`fingerprint`.

- **Priorities** order both `ledger ready` and the engine queue: P0 first, then
  creation time and id.
- **Dependencies** hold a task out of the ready pool until every parent is
  `done`. Unknown dependencies, self-dependencies and cycles are rejected.
- **Terminal failure propagation**: when a parent fails or is cancelled, its
  pending descendants are marked `blocked` with a dependency-chain reason.
- **Duplicate prevention** hashes repository + normalized title, so the same
  work cannot bypass coordination by arriving with a new task id, issue number
  or source. Duplicate rejections are recorded in ledger history.
- **Persistence**: CLI mutations hold one cross-process lock from read through
  validation and atomic save. Direct snapshot saves use revision checks and
  reject stale copies; reload and repeat validation rather than merging them.

## Coordination snapshot and interruption boundaries (2026-12-11)

Ledger and queue writers retain the exact bytes of the validated current source until atomic publication. The queue snapshot is also source-bound; append merging never overwrites changed queue metadata. Control FIFO acknowledgement and recoverable promotion use the same exact-preimage contract under existing guards. A changed preimage preserves the live record and any promotion witness/intent; it is not permission to replay external side effects.

The session inventory has its own cooperative OS writer guard, included in the checkpoint and migration lock order after progress. New sessions cannot overwrite another identity or duplicate an unresolved task. Ordinary updates cannot create owned-child receipts. Pause, timeout and interruption of a modern dispatch retain capacity even after the root process exits and queue reconciliation completes; legacy omissions of the explicit capacity flag do not demonstrate release. This is separate from repository reservation policy and does not authorize the retired production dispatch. Actual Orca root and descendant ownership/exit remains unverified.

## Workers, hosts and leases

Workers register with an id, host, optional node/roles and capacity. Leasing a
ready task creates a time-bounded lease (`60`-`86400` seconds):

- a worker cannot exceed its capacity;
- a physical host accepts one active lease at a time (host names are
  case-insensitive; aliases still need operator validation);
- a live lease cannot be stolen by another worker;
- expired leases are quarantined by `ledger reap` or on a subsequent lease attempt; the task, host and repository remain reserved until independent exit review. Expiry never grants retry or takeover;
- Each grant includes a unique lease token, returned in CLI output. Renew, release and worker finish
  require that token and the current unexpired lease. Reissued leases cannot
  be modified by stale workers, even when the worker id is reused. Legacy
  tokenless grants cannot be renewed or finished; quarantine for independent review.
- `renew` refreshes both lease and worker heartbeat; a voluntary release of a still-live token returns the task to the pool. A quarantined token cannot be renewed, released or finished, even after clock rollback.
- Repository scope is case-insensitive and exclusive across leased and queued work. Independent repositories can still advance; promotion admits at most one task per scope.

The ledger is coordination state, not proof of correctness or release approval.

## Engine bridge

`ledger promote` mirrors dependency-ready, not-yet-queued tasks into the engine
queue with the same ids and priorities. It does not dispatch. `ledger sync`
reflects terminal queue outcomes back to the ledger exactly once and blocks
descendants of failed work. Promotion locks ledger then queue, tags the queue
item with its ledger origin and recovers an interrupted marker write on sync.
Unmarked legacy queue rows or identity conflicts require manual reconciliation;
never adopt them automatically. Queue-owned tasks cannot receive manual leases
or be reaped as ordinary worker leases. This is not a distributed two-file
transaction or proof of live provider fencing.

## Commands

```powershell
python -B tools/granada.py ledger add --id T1 --title "..." --repository owner/app --priority P0
python -B tools/granada.py ledger add --id T2 --title "..." --repository owner/app --depends-on T1
python -B tools/granada.py ledger list [--state pending] [--repository owner/app]
python -B tools/granada.py ledger ready [--limit 20]
python -B tools/granada.py ledger summary
python -B tools/granada.py ledger worker-register --worker w1 --host elitebook --capacity 1
python -B tools/granada.py ledger worker-heartbeat --worker w1
python -B tools/granada.py ledger lease --id T1 --worker w1 --ttl 900
python -B tools/granada.py ledger renew --id T1 --worker w1 --lease-token TOKEN
python -B tools/granada.py ledger release --id T1 --worker w1 --lease-token TOKEN
python -B tools/granada.py ledger complete --id T1 --worker w1 --lease-token TOKEN
# For unleased operator-owned tasks only, omit worker/token.
python -B tools/granada.py ledger reap
python -B tools/granada.py ledger promote --limit 5
python -B tools/granada.py ledger sync
```

All commands are local and available while the production execution hold
remains active. They mutate coordination metadata only.

## Regression coverage

`tools/test_granada_ledger.py` covers cross-repository priorities, dependency
readiness and blocking, cycles, semantic duplicates, persistence, host
exclusivity, capacity, lease expiry, queue promotion/synchronization and the
CLI round trip. `tools/test_granada_control.py` covers the pause/resume inbox.
`tools/test_granada_dashboard.py` covers recovery hints and the authenticated
control endpoint.

### Durable ledger structural fence and queue scope

Existing ledger snapshots are strict UTF-8 JSON with bounded size, version/revision, worker and task identity, dependency DAG, fingerprint and lease checks. Corruption or overlapping durable repository/host/token reservations fails closed before replacement; missing ledger alone starts empty. Lease operations reject rollback before acquisition/heartbeat, and worker identity/capacity cannot change with an outstanding lease. Queue promotion preserves unrelated existing work but skips its repository scope, and synchronization rejects altered task metadata or terminal regressions. The dashboard shares the same structural validator. This remains local coordination metadata, not authority to start a provider or release a claim.

The promotion limit counts actual new/adopted tasks, not the first blocked rows, so a held high-priority repository does not starve independent work. Queue metadata cannot introduce native edit targets or unrelated dependency IDs into a ledger mirror. Dashboard JSON uses strict decoding before structural validation.

### Strict durable storage and operator acknowledgement

Shared JSON reads reject duplicate keys, non-finite constants/exponents, oversize and unsafe state paths; writes reject non-finite or oversize data before replacement. The engine applies FIFO pause/resume state before acknowledging each request, with a durable last-control ID/mode to reconcile an interrupted acknowledgement. A malformed inbox blocks the next dispatch instead of silently ignoring the operator. Alternating requests preserve the final intention. Progress log emission is not an exactly-once transaction; this does not certify power-loss durability or live worker control.

### Queue snapshot fencing

Loaded queue snapshots carry an in-memory baseline. Save accepts concurrent appended IDs but refuses changed, deleted or colliding existing rows rather than restoring old ownership. Repeated saves refresh the baseline without breaking row references. Queue reads/writes validate identity, state, fingerprint and dependency DAG; legacy version-1 migration is explicit and missing dependencies are retained for blocking reconciliation. Ledger promotion validates both documents before writing the queue.

### Session inventory and pause fencing

Session paths no longer normalize ambiguous identities. Malformed or mismatched journals, duplicate unresolved task sessions and ambiguous case-folded IDs hold the inventory before recovery. Retention never prunes unresolved or tracked sessions. The inner tick rechecks control before dispatch so a pause received after the outer loop's mode read does not authorize a new worker. These are offline lifecycle guarantees, not live Orca acceptance or descendant exit proof.

### Staged queue/ledger reconciliation

Promotion and synchronization stage and validate both inventories before committing in-memory changes. A late identity conflict leaves all prior rows unchanged. Adoption requires an exact deterministic (or explicitly reviewed) branch and a pending queue item, rather than converting an already completed item back into pending work. Existing queue reservations and uncertain blocked outcomes hold the repository scope. No runtime launch or claim mutation is authorized by these local checks.

### Recoverable promotion transaction

`ledger promote` holds ledger then queue locks and writes a private `promotion-intent.json` binding logical snapshot digests and the exact next ledger revision, then queue, then ledger, then removes the intent. Ordinary ledger/queue reads and writes hold while the intent exists. `ledger recover-promotion` under both locks recognizes no queue commit, exact queue commit with missing ledger revision, or both already committed. Any other combination preserves all records for independent review. The recovery never overwrites a changed queue, releases claims or launches workers. Old queue-first gaps without an intent still fence manual leases by repository, not just task ID. This is process-interruption recovery, not a power-loss or remote transaction guarantee.

### Queue exit quarantine and terminal evidence

A blocked queue row with an attempt, session, tracked identity or explicit review outcome remains a repository reservation. Synchronization records a queue-coordinator quarantine lease without a token and preserves it even if the queue later reports a different state. No automatic exit confirmation is implied. Never-started dependency failures remain ordinary blocked rows. Terminal manual completion is idempotent and rejects replacement evidence. A queue-origin hold counts in the ledger's quarantine summary.

### Operator recovery inspection and abrupt exit regression

`ledger promotion-status` is a read-only classification under the same two locks as recovery. It returns `ledger_recoverable`, `already_committed`, `no_queue_commit`, `no_pending_promotion`, or `independent_review_required` (exit 2); it never exposes the private snapshots. The dashboard signals intent presence and withholds ledger readiness without reading its contents. A spawn-safe disposable child exits with `os._exit(23)` immediately after queue replacement; the parent verifies lock release, exact recovery stage, durable marker preservation during inspection and one reservation after recovery. This does not run a provider or touch a real project.

### Complete mirror provenance and dependency gating

The bridge rejects orphan `ledger_origin`, exact dependency projection drift, missing mirrors, conflicting manual ownership, overlapping queue reservations and progress without completed dependencies. The staged post-state is also checked before persistence. Manual completion cannot bypass unfinished parents; persisted completed ledger rows must have completed dependencies. Promotion recovery validates the same full bridge, so an intent cannot restore a target with contradictory scope. Existing legacy inconsistencies now require explicit review rather than silent adoption.

### Direct legacy engine hold and owned-child completion fence

The standalone checkout now rejects direct Engine run/tick/poll/dispatch/control/recovery/suspension before effects, in addition to the public CLI hold. Disposable legacy engine tests remain possible without the standalone marker. In the fixture lifecycle, poll requires exact queue identity, repository, branch, provider/model and owned process PID before completion. A durable child-only exit receipt is written before verification and claim closure; its immutable scope explicitly denies descendant-exit proof. Restart after interrupted verification holds the task; a missing or conflicting queue identity cannot clear recovery markers. This is not authorization for production or independent process-tree exit.

### Pre-effect holds and durable control/state fencing (2026-12-09)

The standalone engine hold precedes every direct dispatch mutation, including a disallowed repository. The legacy mode consumer treats campaign labels as metadata: only adjacent identical pending actions for the same label collapse, and an invalid consumer or acknowledgement earlier than the previous acknowledgement blocks before application. Atomic state writes reject duplicate serialized keys before replacing the old snapshot. These protections do not certify backup/restore, cache cleanup or power-loss durability; issue #4 remains open.

### Verified recovery generations (2026-12-09)

For configured private profiles, successful offline ledger CLI mutations attempt a coherent recovery checkpoint. The vault retains up to three verified generations; missing recorded files, regressed revisions, lost task identities, unresolved promotion or unsafe live state hold rather than reset. Restores are new quarantined review directories, never an active queue or claim replay. See [storage inventory and commands](STATE_RECOVERY.md). Issue #4 remains open for complete runtime/migration/physical acceptance.

### Managed offline profile fencing (2026-12-09)

A managed profile has independent, location-bound primary/vault identity and an anchored verified generation. New local ledger CLI writes serialize mutation plus checkpoint; missing generations, invalid bindings, changed inventory or a pending checkpoint stop the next mutation. A completed mutation with failed checkpoint is not safe to replay. Existing promotion review/recovery remains the only permitted reconciliation of an interrupted promotion; no worker or authority transfer. Manual execution lease tokens are rejected in managed profiles before they can create unarchivable durable state. The old ledger API and compatibility fixtures remain distinct. See [state recovery](STATE_RECOVERY.md).

### Runtime journal recovery boundary (2026-12-09)

The core generation can include fixed cluster/supervisor/request-watch/campaign journals. Existing OS writer guards and cross-member validation preserve prior attempt history, quota holds and terminal watch evidence. Managed runtime evidence holds new local ledger mutation until independently reviewed; restored review state cannot activate a writer. External source runtime staging is separate non-activating review, not authoritative queue or claim import. See [state recovery](STATE_RECOVERY.md).

### External runtime backup and authority boundary (2026-12-09)

The managed profile checkpoint includes explicitly reviewed external journal groups and immutable source identity metadata. Existing ledger mutation/checkpoint fencing is retained. New bounded checkpoint series uses the profile operation guard per sample and stops on changed configuration or ambiguous evidence. Source removal/rebinding, journal loss and cross-generation sample nonce regression block rotation. Historical master Git comparison of an archived intent is read-only and never settles local ledger or remote claims. Independent quarantine verification confirms archive bytes, not activation. See [state recovery](STATE_RECOVERY.md).

### Scheduled checkpoint debt (2026-12-09)

Managed ledger CLI mutation remains held when schedule metadata is invalid, a due checkpoint intent is pending or the schedule clock has regressed, even if core checkpoint bytes match. The archived schedule binding is immutable; ordinary generation retention cannot prune a pending baseline. The reviewed existing archive receipt is a backup acknowledgement only, not ledger task completion, authority release, worker exit or replay. See [state recovery](STATE_RECOVERY.md).

## Schedule metadata recovery boundary (2026-12-09)

Redundant schedule records and independently checked seal fence the next backup effect. Explicit missing-primary recovery and independent bundle verification preserve unresolved intent; neither authorizes ledger dispatch or master claims. Existing corrupt/divergent files and legacy unsealed records hold. See [recovery](STATE_RECOVERY.md).

## Paired authority history and cross-inventory hold (2026-12-09)

A latest handoff alone cannot clear a cluster journal: exact original claim, matching archived closure and immutable history prefixes must corroborate it. Recovered local/external cluster task conflicts block managed mutation while preserving evidence. Historical terminal page and independent exported archive review are not claim release, process exit or active recovery. See [state recovery](STATE_RECOVERY.md).

## Process cohort continuity boundary (2026-12-09)

Durable Windows process identity evidence, backed by the immutable initialization origin and generation history, cannot settle a claim or lease. The paired claim/handoff archive predicate is shared by cluster and native post-exit review. Absent/reused PIDs, incomplete parent graph or unknown handles never prove exit or allow automatic takeover. See [process continuity](PROCESS_COHORT.md).

## Cohort latest-history repair fence (2026-12-09)

The immutable first-sample origin is no longer sufficient for live cohort review: matching current primary/witness required. Explicit digest-bound recovery may advance a strict-prefix primary to the complete witness, or restore one missing reference-bound file without clobber. This is historical evidence continuity, never a lease or claim settlement. See [process continuity](PROCESS_COHORT.md).

## Capacity continuity (2026-12-09)

A durable running or recovery-pending session retains its developer and declared model capacity even if its root PID is missing. Admission does not use PID liveness as exit proof. Invalid inventory or policy holds capacity; native Windows available RAM is floored to whole MiB and a failed Windows probe is not replaced by /proc. Unknown memory holds local models and any positive declared footprint. The fixture-only scheduler considers the next configured free, non-cooled candidate when a preferred model cannot fit; it does not execute or bill a model to test eligibility. Declared free configuration is not provider entitlement, and this code does not lift any production gate.

## Interrupted-session capacity continuity (2026-12-09)

Modern or tracked ambiguous interrupted sessions retain `capacity_hold` independently of the queue reconciliation flag. A durable hold cannot be removed by an ordinary session update; it reserves declared capacity and blocks the same task/repository until independently reconciled. Immutable recorded session identity and terminal evidence survive checkpoint comparisons; active or held sessions cannot become a quiescent managed checkpoint. Managed journal membership is retained. The fixture-only scheduler considers each pending task at most once per tick, allowing another eligible task after a transient hold. No physical process exit or provider entitlement is inferred; no production execution or automated hold release is enabled.

## Independent generation chain and retained operational history (2026-12-09)

Checkpoint continuity preserves terminal queue states and attempt counters, retained FIFO control requests/receipts and the entire progress byte prefix. Full vault history and an explicitly supplied independent archive digest are checked before anchor advancement or pruning. See [state recovery](STATE_RECOVERY.md). No automatic replay or active state restoration; no physical acceptance or authority release.

## Deterministic promotion intent schema 2 (2026-12-09)

Promotion preserves the exact logical preimages of ledger and queue, a single fixed timestamp and limit, and binds the full deterministic replay (including complete history and queue fields). Recovery checks every crash classification against replay, not merely editable target digests. Legacy schema-1 intents lack preimages and remain held for independent review. A no-clobber flushed intent precedes either state write; exact marker bytes and current records are bookended before/after each effect. Adoption of a pre-existing valid pending mirror requires no queue write. A bounded intent too large to store fails before either state file changes. Structural validation does not authenticate coordinated rewriting of every local copy or authorize a worker.

The schema-2 promotion now publishes a separate byte-exact `promotion-witness.json` before the primary intent and retires the primary before the witness. Both copies must agree when present. A surviving witness alone preserves the transaction fence and allows explicit deterministic reconciliation; a primary without its witness or mismatched copies holds. Checkpoint/profile status recognize either file, so deleting the primary cannot silently enable a new transaction or erase an unfinished reservation. No automatic replay of queue creation, dispatch or worker effects.

Ledger writes now require an exact loaded, source-bound logical snapshot, not just a matching revision number. The retained generation and normal save share continuity validation for immutable scope, monotonic attempts, terminal outcome, quarantined reservation, registered workers/heartbeat and bounded exact history overlap. A same-revision replacement or a higher revision with lost evidence holds without writing. No new runtime authority is introduced.

Targeted CI recurrence prevention: an unpromoted legacy ledger task may omit `queued` entirely; that is equivalent to false. The two new fixture assertions use the same explicit default rather than indexing a missing field. The tests continue to require exact preservation and refuse both divergent copies and forged deterministic replay. No product fence changed.

## Regression compatibility (2026-12-09)

Run 48412928411 on 47c2054: both Windows full suites ran 881 cases, with one failure and two skips each. The exact stale-snapshot fence correctly rejected the write, but the diagnostic no longer matched the existing `stale ledger` error contract. Restore the diagnostic prefix without weakening the fence; add the complete ledger test module as an early Windows gate so this class of compatibility regression is caught before the full suite. Linux remained skipped; the successor requires its own CI.

## Owner migration: reservation-free development (2026-12-09)

The current master `.michelslab/task-claims.json` has `reservation_mode: disabled`; the owner removed persistent claims for human/chat development and disabled old claim-based worker launches. `granada_master_plan.py MASTER_CHECKOUT --fetch` now projects human candidates from one commit-pinned queue/registry/history snapshot. Historical claim counts are advisory, not write permission or a blocker; stale cached metadata is labelled. Every row is ineligible for automated dispatch, including Granada itself. Old pending transaction evidence remains preserved and visible rather than blocking a read-only plan. The historical claim/heartbeat/publish/verify-launch path and new cluster cycle are disabled by default, before Git writes/provider probes. Historical release/reconciliation remains scoped to existing records. The old deterministic mock/local-Git tests explicitly inject a fixture-only predicate in-process; no CLI/config/environment override exists. No production or runtime acceptance.

Legacy imported claim tooling and wrapper now refuse new claim/heartbeat effects under the standalone marker or an explicit reservation policy, even if invoked directly outside the main CLI. The retired imported orchestrator routes operators to the commit-pinned development plan. Lab preflight distinguishes historical reservation records from actual active authority under disabled mode. New tests cover advisory-only old records, unknown policy, exact history, dirty local Git, a real disposable remote and direct legacy subprocess refusal. No live provider or owner-host acceptance.

## Optimistic development branch comparison

`python -B tools/granada_development_ref.py --checkout CHECKOUT --repository OWNER/REPO --branch EXISTING_BRANCH --expected-head REMOTE_SHA --candidate-sha LOCAL_SHA` checks one existing branch and exactly one proposed single-parent successor. It reads remote and local refs twice, verifies canonical fetch/push origin (including multiple push URL rejection), literal full SHA and exact parent. It creates no claim, fetch, checkout, commit, branch or push, and makes no assertion that other writers are absent. Remote movement, local ref movement, ambiguous origin or unavailable Git holds the comparison. Actual publication still requires non-force expected-head Git transaction and re-reading the live PR; worktree, QA and release gates remain separate. Private remotes need the operator's valid Git authentication. Tests use a real disposable local bare Git remote only, never the production repository.

## Historical native binding versus new preparation

A historical claim can still be correlated read-only under the disabled mode; it cannot authorize a new private Orca spec or linked worktree. Both preparation paths request the new-work gate at every authority bookend. The actual bridge refuses unless running explicit legacy fixture injection against old disposable snapshots, and a machine-readable explicit reservation policy still refuses even under that fixture. Existing review/settlement evidence is preserved. No launch or production authorization.


### Optional exact committed development scope (2026-12-09)

The existing read-only development ref comparison accepts repeated `--expect-path` arguments. It requires exactly the committed regular-file changes from the expected single parent to the candidate, refuses ambiguous or unsafe paths, non-regular file modes/gitlinks and extra/missing paths, and returns only a count and digest of the repeated raw diff observation. Without these arguments it performs ref comparison only. This does not inspect dirty/untracked files, execute code, prove absence of other writers or authorize push/dispatch. A non-force expected-head external publication and live PR review are still required.
