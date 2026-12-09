# Windows process continuity — development evidence, not activation

Owner hold remains in force. This guide describes the candidate's offline/review-only workflow. It is not a request to launch an experiment on the owner's equipment, run a worker, or clear a claim. Use disposable fixtures for development; actual lab acceptance is a separate approved gate.

## Why an independent process identity is needed

A native Orca dispatch can report exited while a child process remains present, a PID has been reused, or the process inventory is incomplete. The Windows collector uses Toolhelp process/parent hints and GetProcessTimes on the same opened process handle, with only query-limited-information and synchronization rights. WaitForSingleObject with zero timeout checks whether that handle was signaled. No shell, process creation, termination, or console launch occurs in the collector. The collector reads no process names into reports, command lines, environments, provider keys or runtime files.

A Windows parent PID is **not** a containment handle. Two targeted observations cannot discover every transient, detached, or previously unobserved descendant, and the PID-to-dispatch association is operator-supplied, not independently authenticated. Missing, inaccessible, or reused identities do not establish exit. All reports retain negative exit/retry/dispatch/claim/activation permissions.

## Private evidence preparation and sampling

The following are command contracts for an independently authorized lab acceptance review, **not commands executed on the owner host during development**. A previously correlated private worker selector contains only `runtime_id` and `dispatch_id`. An operator must independently identify the **existing worker process root**, not assume the Orca app/server PID is the worker PID. No worker is launched to make a sample. Keep selectors outside all Git worktrees and outside the registered evidence folder; Windows owner-private ACLs must be checked independently. All paths are absolute, non-symlink/non-junction, and directories already exist.

```text
python -B tools/granada.py supervisor-process-cohort prepare --worker-selector ABSOLUTE_PRIVATE_WORKER_SELECTOR --pid EXISTING_WORKER_PID --destination ABSOLUTE_PRIVATE_PROCESS_SELECTOR
python -B tools/granada.py supervisor-process-cohort initialize --selector ABSOLUTE_PRIVATE_PROCESS_SELECTOR --journal ABSOLUTE_PRIVATE_SOURCE/process-cohort.json
python -B tools/granada.py supervisor-process-cohort sample --selector ABSOLUTE_PRIVATE_PROCESS_SELECTOR --journal ABSOLUTE_PRIVATE_SOURCE/process-cohort.json
python -B tools/granada.py supervisor-process-cohort status --journal ABSOLUTE_PRIVATE_SOURCE/process-cohort.json
```

Prepare and initialize refuse an existing destination. Initialize is an explicit **new cohort** operation, never a recovery action. It atomically publishes the immutable `process-cohort-origin.json` first, then the initial `process-cohort.json`; a crash between them leaves unresolved evidence and no permission to initialize again. Sample requires both files, checks their binding and retained initial digest under the same OS writer guard, and appends one bounded observation. No loops, automatic retry, or scheduling. The reader refuses non-Windows for native collection, and host admission requires the configured lab identity. Status needs no process probe and may be used offline. Development supervisor commands return exit code 2 deliberately, including a diagnostic result, because none grants execution admission.

Limits: at most 8,192 snapshot rows, 128 retained identities and 60 samples per cohort. Bound exhaustion or inaccessible potential descendants remains review evidence. The journal stores salted hashes of PID and creation identity, not raw selectors/PIDs. The salt is not an authentication secret; private state is still sensitive. Two samples use independent enumerations; known children persist after the parent disappears. Ambiguous, unreadable, reused or unstable observations remain historic holds; an absent initial root cannot be retroactively certified. No complete tree proof is produced.

| Status | Meaning |
|---|---|
| known_members_observed | At least one recorded identity still observed; no claim change |
| known_members_not_observed | Previously recorded identities not observed in the bounded census; **not exit proof** |
| process_review_required | Historic ambiguity, reused/unreadable identity, unstable sample, or missing baseline |
| primary_missing_or_initialization_unresolved | Origin survived but journal is missing; preserve and inspect prior generations |
| origin_missing_review | Journal exists but immutable initial identity missing; preserve evidence |
| not_observed | Neither file visible; does not distinguish a fresh source from total loss |

## Backup, restore and dashboard boundary

The existing registered-source recovery flow recognizes both fixed names and the shared guard. Register only a reviewed private source descriptor through the existing owner-controlled configuration. Checkpoint stores both files, including an origin-only interruption if first observed. If a previously archived journal/member disappears or rolls back, continuity checks hold; an origin-only source never authorizes creation. The initial origin is a structural integrity anchor, not a signed independent freshness proof. Full rollback to an earlier pair without a retained newer generation, total loss of all evidence, Windows ACL and power-loss behavior still require independent acceptance.

Exports, review restoration and historical authority review preserve exact archive bytes and quarantine the result. A restored review folder cannot be sampled or used as live post-exit evidence. Existing profile-status, runtime-status and dashboard provide aggregate counts and redacted historical state; count totals across sources can overlap and are not a count of active workers. No new dashboard action is provided.

## Candidate post-exit review

The existing `supervisor-post-exit-review` accepts the paired optional flags `--process-selector ABSOLUTE_PRIVATE_PROCESS_SELECTOR --process-journal ABSOLUTE_PRIVATE_SOURCE/process-cohort.json`. Either both or neither is required; the existing unbound-to-process diagnostic remains available and reports that no process cohort was reviewed. With both, the review holds the cohort writer guard while checking the native completed request, dispatch selector, candidate worktree and master bookends. It requires a retained all-known-members-not-observed sample with no historic ambiguity and repeats a fresh targeted census before and after the candidate/authority read. Any observed, reused, unreadable, new or contradictory identity holds. Missing evidence is not a reason to retry. The native exit projection, candidate syntax review, paired published handoff and optional process evidence still do not establish authenticated runtime ownership, complete process-tree exit or functional acceptance.

Shared archive reconciliation requires both unchanged history prefixes, one correlated claim closure and handoff, original immutable claim scope, role and monotonic chronology. Active claim review rejects a regressed heartbeat even if within the freshness window. No remote claim is created or released by these observations.

## Independent acceptance still open

CI uses deterministic fixtures and real disposable Git/process fixtures. Native Windows tests observe a controlled child created by the CI test, not an Orca or owner worker. Before any operational admission, independently verify actual source-pinned Orca receipt and worker/process containment contract, durable dispatch-to-OS identity and descendant exit evidence (including detached children, PID reuse, reboots and interruption), actual lab-only authority and host admission, physical/installed recovery and authorized active restoration. A process containment mechanism cannot be assumed from Toolhelp. No production use, self-development, merge or release.

Review request: [issue #4 comment](https://github.com/michels-lab/granada/issues/4#issuecomment-7558218425). Exact code candidate [151e167](https://github.com/michels-lab/granada/commit/151e167121b545641b3662cba9ceacc6cc4ee575) and [CI](https://github.com/michels-lab/granada/actions/runs/48349425756).

## Latest-history continuity and explicit recovery (2026-12-09)

This candidate supersedes the previous two-file cohort format. A new cohort publishes the immutable origin, then `process-cohort-witness.json`, then `process-cohort.json` under the same writer guard. Each append publishes the witness first. The primary and witness must agree structurally and both bind the original first sample. An interruption leaves reviewable evidence, never a silently accepted older history. A missing witness on an old two-file source requires review; no automatic migration or silent re-anchoring is implemented.

The following are **development-only command contracts**, not commands executed on an owner machine. Existing private absolute selector and journal paths are required. The fixed inventory contains primary, origin and witness; review output includes only redacted status, counts and SHA256 digests. The journal remains outside Git worktrees; verify owner-private Windows ACLs independently.

```text
python -B tools/granada.py supervisor-process-cohort review-recovery --journal PRIVATE_SOURCE/process-cohort.json --selector PRIVATE_SELECTOR
python -B tools/granada.py supervisor-process-cohort recover-primary --journal PRIVATE_SOURCE/process-cohort.json --selector PRIVATE_SELECTOR --expected-digest REVIEW_DIGEST
```

Primary repair is allowed only when the primary is absent, or is a strict append-only prefix of the valid witness. Explicit approval is bound to the exact bytes and membership reviewed. The latter operation replaces only the old primary representation with the newer complete history; all old identities/samples remain in that history. It does not preserve the previous raw formatting unless exported before repair. An existing divergent, newer, invalid or unbound primary is never overwritten. No process observation or new sample is generated by recovery. Origin and witness remain unchanged. Cooperative writers use the same OS guard; noncooperative filesystem writers, ACLs and power-loss durability are not independently proven.

### Independent review reference

```text
python -B tools/granada.py supervisor-process-cohort export-review --journal PRIVATE_SOURCE/process-cohort.json --destination PRIVATE_OTHER_DIRECTORY/cohort-review-SUFFIX.json
python -B tools/granada.py supervisor-process-cohort verify-review --bundle PRIVATE_OTHER_DIRECTORY/cohort-review-SUFFIX.json --bundle-sha256 BUNDLE_SHA256
python -B tools/granada.py supervisor-process-cohort compare-review --journal PRIVATE_SOURCE/process-cohort.json --bundle PRIVATE_OTHER_DIRECTORY/cohort-review-SUFFIX.json --bundle-sha256 BUNDLE_SHA256
```

The bundle preserves exact bounded bytes of the fixed available files, including an interrupted pair. It never includes the selector, arbitrary files or credentials. The destination must be a new absolute private file in a directory outside the source and worktrees. Preserve its returned SHA256 separately; independent *physical* storage is an operator decision, not guaranteed by directory separation. Verify does not require the original source and never restores or activates it. Compare checks every referenced member and retained history prefix; deletion, identity change and regression/divergence are reported without mutating either source or reference. All copies rolled back together can only be detected against an actually retained later reference/generation; no signed authenticity or freshness proof is produced.

`recover-primary` optionally accepts paired `--reference-bundle PATH --reference-sha256 SHA`. When supplied, the proposed repaired inventory must retain the referenced history and the exact bundle is checked before and after repair. A stale or divergent candidate cannot be repaired against a newer reference.

```text
python -B tools/granada.py supervisor-process-cohort recover-missing-copy --journal PRIVATE_SOURCE/process-cohort.json --selector PRIVATE_SELECTOR --component witness --expected-digest REVIEW_DIGEST --reference-bundle PRIVATE_BUNDLE --reference-sha256 BUNDLE_SHA256
```

Use `--component origin` only if origin is the single missing file. Either component requires a complete reference with matching primary/witness, original selector binding, exact reviewed surviving bytes and matching bundle hash. It publishes only the missing bytes, no-clobber. An incomplete or older reference, missing second component, altered survivor or existing destination is refused. Legacy two-file data without a complete matching reference remains held; a new witness cannot be fabricated from the primary.

The existing `supervisor-post-exit-review` accepts optional paired `--process-reference PATH --process-reference-sha256 SHA` only with both process-cohort inputs. It compares retained reference history and exact current inventory bytes before and after candidate/native/master observation. Even a successful match does not authenticate the PID association, complete process-tree exit, real functional QA, remote claim release or production readiness. Restored managed/quarantined evidence cannot be used as live review or repaired in place.

Dashboard states now distinguish missing primary, missing witness, witness ahead and divergent copies. Registered recovery sources archive the witness under the same guard; previously archived members cannot disappear or regress. A real disposable CI child exits immediately after the witness publication, with an integration regression for checkpointing the interrupted pair, review export, explicit repair and re-checkpoint. CI fixtures are not owner-host or actual Orca execution.

Candidate code: [091fd68](https://github.com/michels-lab/granada/commit/091fd6843227f4ef9dd0ea414da893bcaba6419f); [exact functional CI](https://github.com/michels-lab/granada/actions/runs/48354724723). Production hold and independent acceptance gates remain.

### Source-pinned upstream boundary for the next integration

Read-only examination of Orca 1.4.286 at the existing source pin, not an installed runtime observation. [Dispatch exposure](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/rpc/methods/orchestration/worker/observation/dispatch-context-exposure.ts) includes processIncarnation, assigneePaneKey and hostScope; [worker-show custody](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/rpc/methods/orchestration/worker/observation/worker-show-custody.ts) may expose a formerly owned terminal handed to a follow-up. [PTY liveness](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/orchestration/terminal-authority/release/worker-terminal-process-liveness.ts) matches the whole ptyId:incarnationId and trusts absence only for an owner-vouched minted identity, not legacy identifiers. [In-process exit evidence](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/runtime/orchestration/terminal-authority/release/in-process-worker-exit-evidence.ts) is retained in memory only for unreleased local workers; unreadable DB vouches for nothing. [Provider PTY process info](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/main/providers/pty/process-info.ts) has optional rootProcessId only when the provider can prove ownership of that exact incarnation, and distinguishes WSL owner/guest identity and routing provenance. [Public terminal list contract](https://github.com/stablyai/orca/blob/761f5274edab678710c2a97e797de6f827b9e301/src/shared/terminal/runtime/runtime-terminal-contracts.ts) does not by itself establish that provider root PID or full OS containment. Do not infer a private provider field from a public CLI projection. Next functional integration: prove an available read-only, source-pinned export joining the exact dispatch, local owner/terminal handle, minted incarnation and provider-root identity before binding native OS creation identity; if unavailable, retain manual association and hold. No upstream code copied, no native mutation or runtime call made.

## Native public custody continuity (2026-12-09)

The existing read-only worker/request observation now compares fleet and direct resource IDs/owners, dispatch/Run/Task identity, native local host scope, release state, terminal handles and the exact minted PTY incarnation. The public diagnostic is `public_pty_matched`, `incomplete`, or `contradictory`. Missing fields are never a positive PTY match; explicit contradictions block correlation. No provider root, OS identity, release or exit permission is emitted. A WSL or remote scope, handoff or reminted conflicting handle is held rather than treated as the Windows worker.

When complete durable custody fields are observed, the existing private request watch retains a journal-salted digest, not raw handles or process IDs. Subsequent bound observations must preserve that anchor; loss/change or an explicit custody contradiction quarantines the journal. Old journals without an anchor retain their historic unverified association, not retroactive proof. Checkpoint continuity forbids removal or alteration of a retained anchor, and post-exit candidate review requires a fresh match whenever an anchor exists. The redacted runtime summary counts anchored journals, not active workers. The public report and dashboard never disclose the private digest. A matching provider root is still not exposed by public terminal contracts; an independently authenticated source-pinned provider-to-Windows creation identity and complete containment proof remain required. No actual owner runtime or provider is used in these regression fixtures.

## Owned Job Object development path (2026-12-09)

**33% → 33% (4/12).** P0 #4, draft PR #1. Windows-first. New development-only native Job Object reader duplicates caller-owned root and job handles; never opens by PID, creates or assigns a process, changes limits or terminates a job. Exact creation FILETIME/root membership, kill-on-close and no breakaway, monotonic accounting and stable bookends; root exit with active members is not drained. A changing observation requires another explicit read; identity/accounting contradiction or unavailable handle latches a hold. No claim/dispatch/exit/production permission. Nine new regression methods including native Windows controlled suspended Python root creation via JOB_LIST and descendant survival after root exit, drain after descendant finishes, and closed-handle refusal. Creation harness only in tests, no production command. Microsoft Win32 API contracts: https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects ; https://learn.microsoft.com/en-us/windows/desktop/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute ; https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_accounting_information . New exact CI pending. Actual Orca-owned root/job association, controller crash recovery, independent physical acceptance, external descendants and authority release still unverified.

The separate `windows_job.NativeJobReader` observes exact retained handles; `Witness` requires a fresh live one-member root baseline supplied before resumption by the fixture. `TotalTerminatedProcesses` means limit violations, not all exits; use `ActiveProcesses` and the signaled root handle, with stable bookends. Drained is evidence about that owned job only, not proof that arbitrary processes or an existing Orca dispatch are contained. No automatic release. The fixture uses creation-time JOB_LIST, `CREATE_SUSPENDED`, `CREATE_NO_WINDOW`, unnamed private kill-on-close job and no breakaway. No real worker launch, no owner experiment. The original caller must hold the job until observation is over; losing the last handle can trigger kill-on-close. Do not use this as a post-reboot receipt or infer adoption of an already running Orca job.

### Retained single-process handle and controller loss fixture

**33% → 33% (4/12).** Exact prior e42296d [Windows-first CI](https://github.com/michels-lab/granada/actions/runs/48374713000) 4/4 SUCCESS. The new `WindowsProcesses.retain` binds a live PID to expected creation FILETIME using a query/sync handle; subsequent same-handle observations never reopen the numeric PID, and reject changed/closed/unavailable identity. A signaled exact handle with valid exit FILETIME proves only that one process exited, not provider ownership or descendant completion. Added two regressions for private sample chronology and actual native handle retention after exit. Added disposable Windows controller-abrupt-exit fixture with creation-time private Job Object and two independently retained process handles (root/descendant), observing both signals after the creator exits without cleanup. All new tests pending exact CI; no owner-host use, no worker, no actual Orca containment or authorization. Prior candidate 7355c6c and combined successor not certified yet.

Retained process identity is not a durable reopen token: after handle loss, restart or reboot, no historical PID can recover this proof. The abrupt-exit fixture exercises a controller owning the sole unnamed job handle; independent observer handles stay open for the two known controlled processes. This is scoped CI evidence, not a guarantee for external processes, WSL, delegated services, or already-existing Orca workers. No release permission follows.
