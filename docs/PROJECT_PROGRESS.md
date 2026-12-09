# Granada - Project Progress

## 2026-12-09 — GRANADA: Windows regression convergence, session custody and scheduling continuity

**33% → 33% (4/12).** P0 #4, existing draft PR #1. Exact previous [dd3c83d Windows-first CI](https://github.com/michels-lab/granada/actions/runs/48371760126) failed on both Windows Python 3.12 and 3.14: 798 tests, one error and one skip per job, eight new resource tests passed, Linux skipped. Same missing `spec` in the old SimpleNamespace rotation fixture. Corrected fixture declaration; missing cost contract now rejects rather than raises, never defaults to free. Prior verified [0bcedd5 CI](https://github.com/michels-lab/granada/actions/runs/48369032414) 4/4 success.

- [fa51799](https://github.com/michels-lab/granada/commit/fa51799a3dbbbf9301fccb750357e5e94c700d70): distinct immutable capacity hold for modern/tracked ambiguous interrupted sessions, even after queue reconciliation; identity and terminal-transition guard, unsafe session-path refusal, same-task and interrupted-repository fence, one attempt per eligible task per tick, historical session continuity across checkpoint/read and no managed session pruning. Nine new regression methods and existing rotation fixture corrected.
- Integrated successor: dashboard reads bounded strict session inventory, reports observed/held reservations separately from running sessions, refuses totals for incomplete inventory or unknown resource fields, no live idle/dispatch permission. Three new regression methods.

**Limits:** 12 new tests pending final exact-head CI; fixture-only legacy engine, no actual worker, provider billing or host mutation. A retained capacity hold has no automatic release path: independent root/containment, authority and physical acceptance remain missing. Legacy untracked fixture semantics retained, not permission for real workers. Structural checkpoint evidence is not process exit proof. No merge/release/activation. Child AGENTS/analyst log absent at previous verified inspection; master rules apply. Independent review brief: https://github.com/michels-lab/granada/issues/4#issuecomment-7560598350. No reviewer invocation claimed.

## 2026-12-09 — GRANADA: resource reservations, native RAM and free-model rotation

**33% → 33% (4/12).** P0 #4, existing draft PR #1. Previous exact [0bcedd5 Windows-first CI](https://github.com/michels-lab/granada/actions/runs/48369032414) passed 4/4. Four related changes: keep durable running/recovery-pending reservations even if PID is absent; enforce typed capacity and memory policy; use conservative native Windows memory only, never /proc fallback; iterate free non-cooled provider/model candidates before blocking on RAM or local slot. Eight new offline test methods, including a disposable Git/worker fixture. No real worker launched, no owner host, no paid service or activation. New exact candidate CI pending. The legacy engine remains fixture-only; configured free flags are not live entitlement proof. Provider-root Windows identity/containment and physical acceptance remain pending.

## 2026-12-09 — GRANADA: exact campaign checkpoint and committed slot continuity

**33% → 33% (4/12).** P0 [#4](https://github.com/michels-lab/granada/issues/4), draft PR #1. Windows-first. Previous exact verified [894c2f3](https://github.com/michels-lab/granada/actions/runs/48358085506) 4/4 success; subsequent 804ccd0 and 1354272 Windows runs cancelled by supersession, no pass claimed. Current combined exact-head CI pending.

- [1354272](https://github.com/michels-lab/granada/commit/1354272221e355d3db921d64321189b22cbad8ec): exact baseline/result sample seal, private committed slot digest and managed/external continuity; legacy advanced nonce-only evidence held.
- [598d726](https://github.com/michels-lab/granada/commit/598d726b97c9038353d9b1de69446b06546e2263): prior identity/dispatch/custody/completion projection and monotonic checkpoint transitions; strict source-pinned native custody scope, release/ownership enum and redacted finding codes.
- Integrated successor: redacted proof state and anchored/legacy counts, actual disposable child exit after slot publication fixture, recovery tests moved before module main guard so unittest discovery includes them (two prior custody tests and three new recovery tests had been placed after the guard).

**Scope and QA:** 15 new test methods across the campaign, with two earlier custody tests restored to discovery. No new full acceptance milestone. Exact combined candidate Windows-first CI pending; no local Linux tests, actual owner host, live Orca/Ollama, paid service, merge, release or production use. Digest seals are structural, not authentication; legacy nonempty inflight samples without prior projection hold. Complete coordinated rollback/tamper without independent retained evidence remains unresolved. Child AGENTS and analyst logs returned 404, master rules applied. Independent reviewer brief remains [here](https://github.com/michels-lab/granada/issues/4#issuecomment-7560598350); no reviewer invoked. Reentry: verify exact Windows CI first; independent upstream provider-owned root/OS creation identity and full containment contract, physical recovery and lab operational acceptance.

## 2026-12-09 — GRANADA: public Orca custody continuity and native Windows review

**33% → 33% (4/12).** P0 [#4](https://github.com/michels-lab/granada/issues/4), existing draft PR #1, Windows first. Previous exact [894c2f3 CI](https://github.com/michels-lab/granada/actions/runs/48358085506) 4/4 SUCCESS: both Windows PowerShell/Python jobs completed before both secondary Linux jobs. No new integral milestone.

- [403cab5](https://github.com/michels-lab/granada/commit/403cab58a02eb3e067e71946fdb58ed04827d751): compare source-pinned public dispatch, fleet projection, resource owner, release state, native scope, terminal handles and exact minted PTY incarnation. Redacted diagnostic, contradictions block request correlation. Nine new regression methods.
- [3a3ae5b](https://github.com/michels-lab/granada/commit/3a3ae5b064e41ef93aeba85a9131a1d671fee025): private durable custody identity digest, journal-salted anchor, quarantine on changed/missing previously observed custody or explicit contradiction; reject regressed anchors during recovery. Five new regression methods.
- Final integrated block: post-exit review requires fresh exact custody match when a durable anchor exists; preserves historic absence as unknown, adds redacted anchor status/count, three regression methods including linked disposable Git candidate and managed checkpoint retention.

**QA and limitations:** intermediate 403cab5 Windows CI was cancelled on supersession, no result claimed; 3a3ae5b Windows CI observed running; final combined exact-head Windows matrix pending, Linux waits. 17 regression methods added, not claimed passed. Source-pinned Orca 1.4.286 public worker-show exposes terminal/resource/observation and processIncarnation, but provider-owned rootProcessId belongs to a different provider-internal contract. Do not infer the root PID from app PID, terminal handle, worktree or manual process selector. Exact public custody is structural evidence, not authentication or complete containment; reminted handles, WSL/remote/legacy, custody transfer and unavailable evidence hold instead of silently adopting. Private digest anchors only known fields, not physical durability or actual worker exit. No real agent, owner host, production, self-development, paid service, merge or release. Reentry: Windows exact CI, source-pinned authenticated provider root and process creation identity, full containment exit and actual lab authority/Orca/Ollama acceptance. Independent read-only review remains requested; no reviewer invocation claimed.

## 2026-12-09 — Owner correction: native Windows first

**33% → 33% (4/12).** P0 [#4](https://github.com/michels-lab/granada/issues/4), existing draft PR #1. **Windows-first QA (owner decision 2026-12-09):** Granada targets native Windows on the authorized lab host. GitHub Actions must run the full Windows regression matrix (Python 3.12/3.14, PowerShell) first. Linux compatibility runs only after both Windows jobs succeed; it is still checked and never substitutes for Windows. Report native Windows results first, with exact SHA and job status. Linux/WSL results, skipped or cancelled Windows jobs, or fixture success cannot establish native or physical acceptance. Prioritize Windows defects, Orca/Ollama integration and lab acceptance; do not launch live workers or bypass the development hold.

Root cause: previous OS matrix started both platforms simultaneously; the preceding handoff records cancellation of Windows jobs at 091fd68 while Ubuntu results were available. Split into a required Windows stage and dependent Linux compatibility stage, retained all four Python/OS combinations and test commands, and separated the two smoke commands to make individual failure explicit. No skipped Linux/Windows check can be reported as a pass. Exact new workflow CI pending; prior source evidence is historical, not this change. No lab machine, live Orca/Ollama, production, self-development, merge or release. Next: verify both Windows jobs on the exact new head, then secondary Linux; retain all physical acceptance gates.

## 2026-12-09 — GRANADA GRANDE: latest cohort continuity and explicit independent recovery

**33% → 33% (4/12).** P0 [#4](https://github.com/michels-lab/granada/issues/4), existing draft PR #1; exclusive master claim 89d8b1e, heartbeat e763ef3. Backlog unchanged: one open issue, one open draft PR targeting main, zero stacked PRs, zero releases; no issue closed, no new PR, no merge.

- [cc608af](https://github.com/michels-lab/granada/commit/cc608af7c9e6f79ce4b3b2a962f96b1dc3c259a0): latest witness published before primary, exact pair read required, missing/divergent/legacy evidence held and fixed external inventory extended; 3 new tests.
- [a4b60c0](https://github.com/michels-lab/granada/commit/a4b60c06adb65423f15fe6e01621dc92e2c89bdc): exact digest-bound explicit missing/strict-prefix primary repair, no divergent overwrite, shared writer guard, diagnostic dashboard labels; 5 tests.
- [84b6c73](https://github.com/michels-lab/granada/commit/84b6c73e8845cf926a5ed33dea35595b658feed9): independent exact bounded review bundle, verification after source loss, reference comparison and optional reference fence for repair; 7 tests.
- [ec7d13e](https://github.com/michels-lab/granada/commit/ec7d13ed102ed5391665edc25c45467f3ffaa6f6): optional independent reference and exact byte bookends in native candidate review; actual disposable process terminates immediately after witness write, then checkpoint, export, repair, re-checkpoint; 4 tests.
- [091fd68](https://github.com/michels-lab/granada/commit/091fd6843227f4ef9dd0ea414da893bcaba6419f): no-clobber exact missing origin/witness recovery only from complete matching independently retained bundle, surviving bytes and reviewed digest; 4 tests.

**QA:** Prior exact c94eac8 CI 4/4 SUCCESS (735 cases), correcting the previous native fixture cardinality failure. Intermediate a4b60c0 Ubuntu 3.12: 743 cases (740 pass, 3 skips). Exact functional 091fd68 CI 2/4 successful at documentation checkpoint (offline-regression (ubuntu-latest, 3.12): success; offline-regression (windows-latest, 3.12): in_progress; offline-regression (windows-latest, 3.14): in_progress; offline-regression (ubuntu-latest, 3.14): success); Linux both 758 cases (755 pass, 3 platform skips). 23 additional regression methods, including actual disposable child exit after witness publication; no owner/Orca runtime or physical acceptance. [Functional run](https://github.com/michels-lab/granada/actions/runs/48354724723). Documentary successor separately checked.

**Decision/limitations:** explicit repair can advance a strict-prefix primary to the newer complete witness, retaining all semantic history but not old byte formatting unless exported first. The source and reference remain diagnostic, not authentication; cooperative guard and flushed writes do not prove Windows ACL, hardlink/noncooperative writer or power-loss guarantees. Complete simultaneous rollback without a later retained reference remains undetectable. Legacy two-file cohort without matching complete reference is held, not silently adopted. No worker/provider launch, paid service, actual lab/owner host, production, self-development, merge or release. Child AGENTS and analyst log paths returned 404; applied master rules. [Independent review request](https://github.com/michels-lab/granada/issues/4#issuecomment-7559090551), no reviewer execution claimed. Source-pinned upstream investigation in [PROCESS_COHORT.md](PROCESS_COHORT.md): dispatch processIncarnation/terminal custody and provider optional rootProcessId do not establish public CLI root binding or complete OS containment. Next: prove read-only exact dispatch→local owner/handle→minted PTY incarnation→provider root→OS creation identity, or hold; independent physical recovery/active restoration and lab acceptance.

## 2026-12-09 — GRANADA GRANDE: Windows process continuity and native review

**33% → 33% (4/12).** [P0 #4](https://github.com/michels-lab/granada/issues/4), draft PR #1. Exclusive master claim 38e9f5f; heartbeat db713a2. Prior exact [8ad8acc CI](https://github.com/michels-lab/granada/actions/runs/48341226210) 4/4 SUCCESS, 704 cases.

- [99bce13](https://github.com/michels-lab/granada/commit/99bce135a7ef27e744e4c228f08abd26538eadbc): bounded native Windows Toolhelp process parent hints, same-handle creation FILETIME and zero-wait liveness; 3 tests, including a real disposable CI child and non-Windows refusal.
- [354ef81](https://github.com/michels-lab/granada/commit/354ef81572085bff8223169ef200e10b9aa5bd43): append-only salted known-process identity cohort, descendants retained after parent loss, PID reuse/ambiguous/unreadable/stale/clock/lock holds; 8 methods.
- [f9fc85c](https://github.com/michels-lab/granada/commit/f9fc85c58f89a9172afdcf1eec64ab06978c475b): fixed runtime and external backup inventory, guard/continuity/quarantine, private CLI and projection; 5 methods.
- [3b961c2](https://github.com/michels-lab/granada/commit/3b961c2bb060a74a8624590bc5f8e410a6db5236): optional native post-exit review checks exact supplied process selector and durable plus fresh targeted census under writer guard around candidate/master bookends. Snapshot failure retained as unknown, real Windows child fixture; 6 methods.
- [81d2928](https://github.com/michels-lab/granada/commit/81d29282ad72693bf7014c92804ac5e83656d659): immutable initial origin published before primary, explicit initialize vs sample, missing/changed origin/primary and interrupted publication holds; 5 methods.
- [74cdec8](https://github.com/michels-lab/granada/commit/74cdec84a09081748c7d36973b0944da053cec17): shared paired native/cluster archive, retained history prefix and monotonic active heartbeat; redacted dashboard aggregate state/counts; 4 methods.
- [151e167](https://github.com/michels-lab/granada/commit/151e167121b545641b3662cba9ceacc6cc4ee575): preserve public supervisor held-input exception contract after shared closure predicate; no relaxation. [Operator/reviewer guide](PROCESS_COHORT.md).

**QA:** 31 additional methods; 17 code/test files. [81d2928](https://github.com/michels-lab/granada/actions/runs/48348406126) Linux 731 cases each, 728 pass and 3 skips. [74cdec8](https://github.com/michels-lab/granada/actions/runs/48348855843) negative exception boundary corrected in 151e167. [151e167 exact run](https://github.com/michels-lab/granada/actions/runs/48349425756): 31 additional methods; prior exact 8ad8acc CI 4/4 success (704 cases). Exact 151e167 Linux jobs both passed 735 cases (732 pass, 3 skips); Windows 3.14 ran 735 cases (733 pass, 1 failure, 1 skip), with the real disposable-process fixture observing two identities instead of one; Windows 3.12 cancelled on supersession. f5446cc corrects the fixture to assert the actual root identity, preserve descendants, and forbid exit/retry inference; final exact-head CI not yet accepted. [Corrected fixture](https://github.com/michels-lab/granada/commit/f5446ccf3f6b03ac99a9b2b4ab26c0fccc204e48), [CI](https://github.com/michels-lab/granada/actions/runs/48351075443). Documentary successor has identical functional tree and must pass its own matrix; no final success claimed.

**Scope/limitations:** PID-to-dispatch binding is operator-selected and not authenticated; parent hints and two censuses cannot prove complete process-tree exit, detached/transient descendants, reboot continuity or containment. Origin anchors the first sample, retained backup anchors later continuity; full rollback/loss without newer independent generation, actual Windows ACL/power loss/installed recovery and active restoration remain open. No stop, worker launch, real campaign, paid service, remote runtime claim effect, self-development, merge or release. Child AGENTS and Claude analyst paths unavailable (404); master rules applied. Local git clone DNS unavailable. Independent read-only review brief [issue #4](https://github.com/michels-lab/granada/issues/4#issuecomment-7558218425), not invoked. Reentry: actual source-pinned Orca receipt and durable dispatch-to-OS/containment exit proof, lab authority and independent physical/operational acceptance.

## 2026-12-09 — GRANADA GRANDE: paired authority closure and archived runtime continuity

**33% → 33% (4/12).** P0 [issue #4](https://github.com/michels-lab/granada/issues/4), existing draft PR #1; master exclusive claim `granada-engine-cleanup-recovery` at 5ce1393, heartbeat 75fa08b. Prior exact [4c7b6b3 CI](https://github.com/michels-lab/granada/actions/runs/48337044130) 4/4 success, 688 cases.

- [3f33974](https://github.com/michels-lab/granada/commit/3f33974e5f4ef922d866b49f6ab731192efe4db8): shared paired claim/handoff closure and history prefix, immutable reservation identity and chronology. Historical claim heartbeat/contract fence, real local Git negative tests. 4 added methods.
- [46e8a19](https://github.com/michels-lab/granada/commit/46e8a19bfd17e36d3de0ae55229a97bde5189b9f): terminal historical records verified at recorded closure SHA and selected descendant; superseding/latest vs retained history, reacquired repository, bounded pagination and snapshot cache. 5 methods.
- [4c0a141](https://github.com/michels-lab/granada/commit/4c0a14184ae7f7571a5c48f781266a12d5e18a53): fix incomplete seed fixture (handoff history missing), no relaxation of closure predicate.
- [924a4d7](https://github.com/michels-lab/granada/commit/924a4d7f4f798e22c0127fe5b11231be21377e79): SHA256-bound independent export review after primary/vault loss, stable page selector and before/after archive digest, CLI process fixture; 5 methods plus stronger export test.
- [a7650d9](https://github.com/michels-lab/granada/commit/a7650d94b94e8ce4db6a08b1d0848f245ab8a8d3): cross-source task identity/repository/terminal overlap counts shared by profile/runtime and archive review. Preserve bytes but hold managed writes on ambiguity. 2 methods.

**QA:** 16 added regression methods; 12 code/test files. Prior candidate 46e8a19 [run 48339360443](https://github.com/michels-lab/granada/actions/runs/48339360443) Linux both failed: three existing positive external handoff fixtures lacked historical handoff array at the reservation commit; production correctly held. Corrected seed at 4c0a141, regression gate unchanged. Intermediate [924a4d7 CI](https://github.com/michels-lab/granada/actions/runs/48340075501) Linux 3.12/3.14 both 702 cases (701 pass, one skip); superseded Windows jobs not claimed. [Exact functional matrix](https://github.com/michels-lab/granada/actions/runs/48340358713) at documentation checkpoint: 2/4 successful (offline-regression (windows-latest, 3.14): in_progress; offline-regression (ubuntu-latest, 3.12): success; offline-regression (windows-latest, 3.12): in_progress; offline-regression (ubuntu-latest, 3.14): success); both Linux 704 cases each, 703 pass, one Windows-only skip. Documentation descendant CI separate.

**Root cause/detection gap:** live-oriented handoff check accepted a latest record without requiring a corresponding archived closure; historical review ignored finished journal rows and required the original vault; group-local validation could miss duplicate identities across different source folders. Shared paired evidence, historical terminal page and private archive selector address these gaps; cross-inventory duplicates preserved, not interpreted as multiple workers. Existing master is still sole authority. Prefix truncation/legacy incomplete histories hold; independent migration/review required.

**Reentry and limits:** actual lab Orca receipt/exit evidence, actual authority freshness and physical/installed recovery, complete runtime inventory, total-copy loss or rollback, owner-authorized active restore and production remain open. No worker/provider invocation or actual claims by engine. No local Git clone (DNS unavailable); real disposable Git and process fixtures in CI, no live integration. Child AGENTS/analyst paths unavailable, master rules applied. Independent read-only reviewer recommended for process-tree exit and total-copy/authority acceptance; no agent execution claimed. Verify master progress row and paired handoff after publication.

## 2026-12-09 — GRANADA GRANDE: schedule metadata durability, independent recovery and operator diagnosis

**33% → 33% (4/12).** P0 [issue #4](https://github.com/michels-lab/granada/issues/4), existing draft PR #1; exclusive master claim `granada-engine-cleanup-recovery`, reserved at 86b4995, heartbeat c068ab8. Previous exact baseline [6160d40 CI](https://github.com/michels-lab/granada/actions/runs/48318808330) 4/4, 668 cases.

- [6f13757](https://github.com/michels-lab/granada/commit/6f13757b8a97147c8b780bc495580654d5a87cad): state-side witness, exact missing-primary review/recovery; no overwrite, no replay; 7 regression methods.
- [acf351a](https://github.com/michels-lab/granada/commit/acf351a84cdbeba2a6ed85266ddefe22d56464b2): independently checked seal, interrupted publication and rollback fences, isolated subprocess exit before seal; 5 methods.
- [05c47e7](https://github.com/michels-lab/granada/commit/05c47e751838ea228fdba19e775ac4046768dc85): independent export of metadata and selected retained generations, verification without original state/vault, pending intent preservation; 5 methods. Corrected a test-only mock scope so ordinary checkpoint runs outside the mocked writer.
- [a8d858e](https://github.com/michels-lab/granada/commit/a8d858ef18c6269375d410f166240f8705ad63c7): redacted dashboard diagnosis, export path indirection hold, bounded selection and archive continuity; 3 methods.

**Evidence:** 20 new regression methods. Earlier runs 48334081743 and 48334323179 superseded/cancelled. Intermediate [48334748079](https://github.com/michels-lab/granada/actions/runs/48334748079) Ubuntu 3.12: 685 cases, 684 passed, 1 skip. [Exact functional matrix](https://github.com/michels-lab/granada/actions/runs/48335455476) at documentation checkpoint: 3/4 successful (offline-regression (ubuntu-latest, 3.14): success; offline-regression (windows-latest, 3.12): success; offline-regression (ubuntu-latest, 3.12): success; offline-regression (windows-latest, 3.14): in_progress); Linux 3.12/3.14 each 688 cases, 687 pass, 1 Windows-only skip. Documentation-only successor CI is separate; never transfer exact-SHA acceptance.

**Root cause and scope:** former mutable schedule record had no independently retained witness/seal. Divergence, interrupted writes and single-copy loss now hold or recover through explicit evidence comparison. Legacy metadata without witness/seal is held, not silently adopted. Only missing primary may be reconstructed from verified witness/seal, matching identity/anchor/baseline; existing corrupt or divergent files are preserved. Complete rollback/loss of all copies, power-loss durability, Windows ACLs and install/update/uninstall remain unproved. Export uses an independent directory and expected digest, original profile identity required; receipts whose archives were pruned are not certified. No activation or live restore.

**Reentry:** issue #4 remains open; independent review of durability and actual owner-authorized Windows/Orca acceptance remains necessary. No master authority from fixture, real worker, provider, owner machine mutation, scheduler registration, production or release. Child AGENTS and analyst bitácora paths checked were absent; master rules applied; no independent agent attributed. No local clone (DNS unavailable); exact GitHub Actions evidence used. Master progress/paired closure to be verified after this checkpoint.

## 2026-12-09 — GRANADA GRANDE: durable checkpoint scheduling, Windows review definition and recovery receipts

**33% → 33% (4/12).** Canonical P0 claim `granada-engine-cleanup-recovery` reserved on master 934f854, existing draft PR #1, [issue #4](https://github.com/michels-lab/granada/issues/4). Prior exact [a87e757 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48312991542), 645 tests; prior master governance [48313171004](https://github.com/michels-lab/Michel-Software-Standards/actions/runs/48313171004) success.

Six coherent functional deliveries over seven code commits, followed by an independent regression-fixture correction:
- [faaac85](https://github.com/michels-lab/granada/commit/faaac85e4ea31da32411fdbcf48b86e15f9dbd89): single-shot managed schedule, strict record, fixed scope/config, durable intent before checkpoint and receipt after verified result, shared checkpoint lock path, no automatic retry. Seven regressions; [652 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48314409537); Windows superseded.
- [6eb8727](https://github.com/michels-lab/granada/commit/6eb872776a1a13e8b90486804ac4e2c5e5e85c7b): review/reconcile exact pending baseline and anchored current inventory, explicit generation/digest confirmation; actual disposable subprocess exits after checkpoint before receipt, then review without invoking checkpoint. Three regressions; [655 tests Linux 3.12 PASS](https://github.com/michels-lab/granada/actions/runs/48314718276); other jobs superseded.
- [a609902](https://github.com/michels-lab/granada/commit/a60990243a4352d8a86c6083cbaec6f9813ee0e1): archive immutable state-side schedule binding, preserve partial creation, refuse missing/rebound identity, pin pending baseline against ordinary retention. Two new regressions and strengthened rotation regression; [657 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48315082095); Windows superseded.
- [9cfdf1e](https://github.com/michels-lab/granada/commit/9cfdf1ea6cc294e057d2a0b613d4657f5838ef82): pure deterministic disabled Windows task XML, restricted absolute local paths/SID, single pythonw.exe isolated command, no overlap/restart/on-demand, explicit new file export and exact comparison. Four regressions, one Windows-only; [661 cases Linux 3.14, OK (1 skipped)](https://github.com/michels-lab/granada/actions/runs/48315519048); others superseded. Microsoft Task Scheduler schema reviewed; no import/registration/activation.
- [8ec9c5c](https://github.com/michels-lab/granada/commit/8ec9c5c748c44ddf3e291f05ddd59a77adffb10d): validate archived binding before tick and retained receipt hash, surface schedule review hold/clock/due/receipt in profile status/dashboard without paths/IDs, refuse plan if current binding unanchored. Three regressions; [664 cases both Linux OK (1 skipped)](https://github.com/michels-lab/granada/actions/runs/48315974027); Windows superseded.
- [f39660e](https://github.com/michels-lab/granada/commit/f39660e38cab736a297f4a7798b52cab75469148): align next due to original UTC cadence, no catch-up, real isolated CLI subprocess using the intended Windows command arguments. Two regressions; [666 cases Linux 3.14 OK (1 skipped)](https://github.com/michels-lab/granada/actions/runs/48316213873); other jobs superseded.
- [40f4bc1](https://github.com/michels-lab/granada/commit/40f4bc1e6c97fbf7c10d3d647a7ca19132433707): bind immutable creation time/interval to archived schedule identity, negative regression for internally consistent cadence alteration. [Functional matrix](https://github.com/michels-lab/granada/actions/runs/48316449353) 3/4 PASS: Windows 3.14 667 OK, Linux 3.12/3.14 667 cases each (1 Windows-only skip); Windows 3.12 ran 667 and failed exactly one earlier test, test_exact_spec_every_tick_and_private_scope (expected 2 observations, got 1). No new schedule test failed.
- [3c7fd5e](https://github.com/michels-lab/granada/commit/3c7fd5ef9698b0653c1906061f6134631bae5c5b): correct positive bound-watch fixtures to generate timestamps inside each observer invocation instead of constructing/reusing a timestamp before the read window. Add deterministic cross-second stale-reuse negative regression; production freshness window is unchanged. [Exact final matrix](https://github.com/michels-lab/granada/actions/runs/48317545153) 4/4 PASS: 668 cases each; Windows 668 OK, Linux 667 passed and one platform-specific skip each.

Root causes/detection gap: a bounded foreground backup series had no durable one-shot schedule receipt, a crash between publication and acknowledgement could be ambiguous, ordinary rotation could erase the baseline of an unresolved schedule, a partial plan could be mistaken for a ready one, and an interval calculated from completion would drift against a fixed Task Scheduler trigger. CI root-cause prevention: the old positive fixture reused a precomputed observed_at; the real freshness predicate correctly rejects a timestamp before the new opening bookend. Windows crossed the second boundary. Positive fixtures now produce new timestamps inside the callback; the new negative fixture controls both bookends and rejects reuse. No freshness gate was relaxed. Existing managed vault, guard and generation system extended; no second authority or background service. 23 new regression methods (22 schedule/Windows and one bound-watch freshness), 10 functional/test files. Windows definition is disabled and no OS action is performed. The actual isolated CLI and disposable interruption are offline process tests, not owner machine or provider execution.

Decisions/limits: one explicit managed plan per vault, fixed interval 15..1440 minutes, no automatic reset/reconfiguration/catch-up/retry, no registration or activation, existing profile identity includes immutable plan binding. The independent archive contains the binding but not the mutable schedule record, to avoid recursive checkpoint receipts. Valid rollback of all mutable schedule metadata or physical power loss is not proven detectable; independent metadata recovery, actual OS XML import/registration compatibility, physical ACL/console behavior, installed update/reinstall, complete runtime inventory, active restoration and authority/Orca/process-tree acceptance remain open. Issue #4 remains open, no real worker, remote claim, owner data, actual scheduler or release.

Analyst intake: root/docs BITACORA_CLAUDE_ES.md and child AGENTS.md at prior exact a87e757 returned 404. Master AGENTS and eight Sources v2.0 reviewed; no analyst recommendation or execution attributed. Master synchronization receipt must be checked on live main, not inferred from this pre-sync record.

## 2026-12-09 — GRANADA GRANDE: external runtime continuity, historical authority and restore verification

**33% → 33% (4/12).** Canonical curated P0 claim `granada-engine-cleanup-recovery` reserved on master d2f841b, existing draft PR #1, [issue #4](https://github.com/michels-lab/granada/issues/4). Prior exact [8536eb1 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48307812572), 622 tests; previous functional Windows 3.12 cancellation is superseded by the fully passed exact documentary descendant, not retroactively marked successful. Prior master governance [48307922775](https://github.com/michels-lab/Michel-Software-Standards/actions/runs/48307922775) success.

Five coherent functional blocks:
- [f1fdbfa](https://github.com/michels-lab/granada/commit/f1fdbfa9b39231a55afd54d9180c1e30211f7601): explicit managed external source descriptors, disjoint private path checks, first reviewed digest, namespaced archive members and location-bound identity, known journal preservation and inter-generation fences, matching restore/preview. Seven new regression methods; [629 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48310264590); Windows superseded.
- [a4b5f82](https://github.com/michels-lab/granada/commit/a4b5f82b38bcb0320ebb11d2d32f16d37067078f): read-only source registration plan, bounded non-overlapping foreground checkpoint series (1..12 samples), first-hold stop and historical status/dashboard counts. Four new regressions; [633 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48310542681); Windows superseded.
- [1f67457](https://github.com/michels-lab/granada/commit/1f6745762159cc23eaef2bb69483e6bcdc4a8fe9): historical authority review via restricted local Git objects at explicit SHA, original claim ancestry and correlated archived closure/handoff checks, shared pure handoff predicate separate from freshness and live authority. Five new real disposable Git regression methods; [638 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48310973728); Windows superseded.
- [dfa42d1](https://github.com/michels-lab/granada/commit/dfa42d1235a34e145239781869ab068d6da912d4): independent quarantine byte verification against selected generation or exported archive even after original source/vault loss; explicit excluded-name inventory metadata and partial coverage projection; strict member paths and group location uniqueness. Three new regressions; [641 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48311299009); Windows superseded.
- [25f46cf](https://github.com/michels-lab/granada/commit/25f46cf9605b97f336490d62cc61e0b895948fbd): previously backed-up inflight sample nonce must survive across campaign advancement; exact baseline/prefix checks, config bookend per series sample, disposable subprocess exit after verified generation publication and before anchoring. Four new regressions. [Exact functional CI](https://github.com/michels-lab/granada/actions/runs/48311754781) 4/4 PASS; 645 tests in each Windows/Linux Python 3.12/3.14 job.

Root causes/detection gaps: external watch folders formerly required manually staged copies, a later profile omission could leave source inventory outside automatic generation checks, a ready review marker alone could not prove restored bytes remained intact, and historical claim evidence was not comparable without a live-oriented bridge. A higher campaign counter could hide a prior inflight nonce if only per-generation structure was checked. Existing vault, runtime guard and cluster handoff mechanisms extended rather than creating another authority. 23 new regression methods, 11 functional/test files. The new actual child process interruption and disposable local Git fixtures do not execute AI, Orca, real claims or actual owner data.

Explicit source plan/config is operator-reviewed; source paths stay local, only hashes and bounded counts are in private archives. Unknown manifest/credential/input bytes excluded; status shows partial coverage. Foreground series is bounded and stops at ambiguity/config changes, not an installed or unattended scheduler. Historical local master comparison is neither fresh fetch nor authenticity, worker exit, live claim or dispatch proof. No actual registration, owner host run, data change, active restore/cutover, source retirement, live provider, release, production or self-development. Remaining gates: automatic scheduler integration under later authorization, full runtime/provider journal inventory, live authority retirement/transfer and process-tree exit proof, independent installed/physical recovery and owner acceptance. Issue #4 stays open.

Analyst intake: root and docs/BITACORA_CLAUDE_ES.md at prior exact 8536eb1, and child AGENTS.md returned 404; master AGENTS and eight Sources v2.0 reviewed. No analyst recommendation or execution attributed. Source repo visibility verified public; no real owner configuration or capture was published. Master synchronization receipt must be checked on live main, not inferred from pre-sync child record.

## 2026-12-09 — GRANADA GRANDE: runtime evidence continuity and transactional cluster recovery

**33% → 33% (4/12).** Canonical curated P0 claim `granada-engine-cleanup-recovery` reserved on master 26cb076, scoped to existing draft PR #1 and [issue #4](https://github.com/michels-lab/granada/issues/4). Prior exact [b3e6eab CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48301326173), 604 tests. Four coherent functional blocks:
- [9cce097](https://github.com/michels-lab/granada/commit/9cce0976975b824d03c2b8382fde6f166f50c67b): fixed cluster/supervisor/watch/campaign/slot inventory in the same recovery generations, shared strict cluster validator, cross-member nonce/slot checks, real nonblocking writer guards, inter-generation preservation of attempts/holds/identity/exit markers. Eight regressions. [Initial CI](https://github.com/michels-lab/granada/actions/runs/48305490290) Linux 3.14 ran 612 tests with two failures and one error: older unknown-file fixtures used newly supported request-watch.json, and dashboard fixture lacked node_id. No pass claimed for that revision.
- [aefbdac](https://github.com/michels-lab/granada/commit/aefbdac01876e2b115d24f88310079ee1309a6cf): update those fixture semantics, preserve quarantined/managed writer boundary before effects, read-only runtime status and managed runtime-review hold, validate current coordination inventory before interpreting primary. Two new regressions. [CI](https://github.com/michels-lab/granada/actions/runs/48305810695) both Linux PASS, 614 tests observed; Windows superseded.
- [a38790c](https://github.com/michels-lab/granada/commit/a38790c28ddb41fe7d09e686ff1e5c60cb7d79b8): explicit external private runtime preview and source-digest-bound quarantined staging, unclassified count without reading unknown content, schema-specific bounds, runtime-status compares prior generation, phase/clock regression fencing. Four new regressions. [CI](https://github.com/michels-lab/granada/actions/runs/48306158098) Linux 3.14 PASS, 618 tests; remaining jobs superseded.
- [765a045](https://github.com/michels-lab/granada/commit/765a0458ffa894c6990881d155e0b527c8ffa6eb): cluster journal copy-before-publication, stale snapshot rejection and durable reload after errors, preserve released record if finish fails, no duplicate remote release or worker call in mocked disposable fixture. Four new regressions. [Exact functional matrix](https://github.com/michels-lab/granada/actions/runs/48306532621) 3/4 PASS at this checkpoint, 622 tests observed both Linux and 1 Windows job(s); Windows test counts observed ["622"].

Root causes/detection gap: previously core backup omitted recognized coordination journals; summary/slot relationships and older attempt history could be lost, and restored raw journals could be passed to direct writers. An external coordinator folder needed an explicit private source and digest boundary, not arbitrary path scanning. Cluster Journal previously advanced in-memory state before durable write; a failed finish after release could leave an empty in-memory active record and error handling could itself fail. New tests exercise failure and stale snapshots, not actual provider/claim execution. 18 new regression methods; 15 functional/test files. See [state recovery](STATE_RECOVERY.md) and [supervisor](SUPERVISOR.md).

Runtime coverage is fixed names only; explicit external staging is not automatic backup of every separate runtime folder. No complete host/provider inventory, live authority retirement, active migration/restore, installed update/reinstall, independent physical ACL/power-loss, owner acceptance or release. A random local sample nonce (not authentication or execution lease token) and private watch identity salt are retained only in owner-private exact journal bytes; unknown manifests/selectors/credentials are excluded. No real worker, provider, task, user data, remote release or production activation. Production hold remains.

Analyst intake: root and docs/BITACORA_CLAUDE_ES.md at exact prior b3e6eab returned 404; no available analyst recommendation attributed or executed. Eight Sources v2.0 and live master contract reviewed. Master synchronization receipt must be checked on live main; this pre-sync child source does not itself establish synchronization.

## 2026-12-09 — GRANADA GRANDE: managed private profiles, safe migration and recovery debt

**33% → 33% (4/12).** Canonical curated P0 claim `granada-engine-cleanup-recovery` reserved on master 1e58c39, scoped to existing draft PR #1 and [issue #4](https://github.com/michels-lab/granada/issues/4). Prior exact [6b0b97a CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48294196539), 580 tests. Five coherent functional blocks:
- [9242c74](https://github.com/michels-lab/granada/commit/9242c749e2ef7dcdb81f9aa5fa44f5ebe585888a): create explicitly selected private managed profile, immutable state/vault bindings and generation anchor, initialization quarantine, strict config parsing, bounded legacy preview and exact source-digest staging. Nine added tests; [589 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48298697629), Windows superseded.
- [5c222c3](https://github.com/michels-lab/granada/commit/5c222c3bcb1164dafbaeaaa794fbeb3287716fc1): serialize managed ledger mutation + checkpoint, reject additional mutations while checkpoint debt/inventory review exists, preserve promotion recovery, reject credential-shaped state and execution lease tokens before managed writes, disable providers/publication. Six added tests; [595 tests both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48299396007), Windows superseded.
- [2cebf54](https://github.com/michels-lab/granada/commit/2cebf54ad64c0b1428a2fc926346205b012d8a7e): factor pure queue schema projection; preserve raw v1 source and produce separately verified v2 candidate only in quarantine; incompatible version and interrupted normalization hold. Three added tests; [intermediate CI superseded](https://github.com/michels-lab/granada/actions/runs/48299737536).
- [4afab26](https://github.com/michels-lab/granada/commit/4afab2673e9fe8f6074e7dd80371f50c0f5b77f9): profile-status exit semantics, explicit startup-selected managed dashboard projection, 15s timestamped cache, no HTTP path selector, no restored/managed legacy control access. Four added tests; [intermediate CI superseded](https://github.com/michels-lab/granada/actions/runs/48299965830).
- [5142a52](https://github.com/michels-lab/granada/commit/5142a5203e0a44b1769c2e39a1559cabc6fcce61): direct managed runtime/control hold, bounded inventory scanning and real disposable child exit after committed ledger mutation before checkpoint; two added regressions. [Exact functional matrix](https://github.com/michels-lab/granada/actions/runs/48300252488) 4/4 PASS, 604 tests observed on both Linux and 2 Windows job(s); Windows logs observed ["604","604"].

Root causes/detection gap: a configured vault could lose all generations or the newest generation without an independent anchor; a successful ledger write followed by failed checkpoint could admit another mutation; legacy queue v1 was not accepted by byte-exact recovery inventory validation; dashboard could not project explicit external profile health and legacy discovery needed quarantine fencing. These are offline development protections, not proof of physical durability. 24 added regression methods, 13 functional/test files. No real app, worker, provider, owner state, migration cutover, release or production. Existing profile config remains opt-in; active restore, full coordinator journal coverage, installed upgrade/reinstall, physical ACL/power-loss and actual lab acceptance remain open.

Analyst intake (owner mandate 2026-12-09): child AGENTS.md and BITACORA_CLAUDE_ES.md at root/docs returned 404 at prior exact SHA 6b0b97a; default branch search for BITACORA_CLAUDE_ES returned no result. Master project-notes/GRANADA.md also returned 404. No analyst recommendation was available to attribute or execute; this campaign is independent review of issue #4, prior candidate and master persistence standard. Preserve any analyst source if subsequently accessible.

Source 00–07 v2.0 and live master AGENTS/standards reviewed; Windows-first and development-only holds preserved. The master report and structured handoff provide current synchronization receipt; verify main, not this pre-sync source commit. Issue #4 remains open.

## 2026-12-09 — cierre verificado de recuperación

Functional SHA [15573e0](https://github.com/michels-lab/granada/commit/15573e0f0d9950675c4465169ba4bf12c7515961) [CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48293010990), 580 tests observed on both Ubuntu and Windows Python 3.12/3.14. Master [#149](https://github.com/michels-lab/Michel-Software-Standards/pull/149) governance [PASS](https://github.com/michels-lab/Michel-Software-Standards/actions/runs/48293864110), merged [d78af3d](https://github.com/michels-lab/Michel-Software-Standards/commit/d78af3d6cda1002626a4b5c9c9f60781936bd026); live master row verified at 33% (4/12), functional SHA exact and documentation checkpoint e885be4. Supersedes earlier MASTER_SYNC_BLOCKED for this campaign. Documentation-only descendant CI distinct. Issue #4, migration/adoption, active recovery and physical runtime gates remain open. No release, real agent or production.

## 2026-12-09 — GRANADA GRANDE: durable state generations, independent recovery and continuity

**33% → 33% (4/12).** Owner [issue #4](https://github.com/michels-lab/granada/issues/4), master [#153](https://github.com/michels-lab/Michel-Software-Standards/pull/153) integrated. Exclusive development claim recorded in master c11166f. Prior exact [e9727cd matrix 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48289753661), 562 tests. Four functional commits:
- [681e47f](https://github.com/michels-lab/granada/commit/681e47f691cc370d8a169d31870e6a6d6efcb0e0): independent private vault, bounded verified generations, automatic checkpoint after successful local ledger mutation when configured, preview and new quarantined restore directory; nine new tests including disposable abrupt process exit. [CI Linux 571 tests PASS](https://github.com/michels-lab/granada/actions/runs/48291655787).
- [a551846](https://github.com/michels-lab/granada/commit/a5518468af44d93660002b1ad2f1282be43400fc): complete manifest integrity, immutable external export/import, invalid generation inventory, guards for missing state/control/session/progress, bounded interrupted staging. [CI Linux 574 tests PASS](https://github.com/michels-lab/granada/actions/runs/48292204082).
- [a353db3](https://github.com/michels-lab/granada/commit/a353db395eed81cbdd557a9e97643664db526a58): stable profile binding, ledger revision rollback fence, aggregate read budget, independent export usable after vault loss, exact retention recovery after actual disposable child exits after publication. [CI both Linux 577 tests PASS](https://github.com/michels-lab/granada/actions/runs/48292569082).
- [15573e0](https://github.com/michels-lab/granada/commit/15573e0f0d9950675c4465169ba4bf12c7515961): preserve durable task identities even on higher revision, queue identity fence, integrated promotion interruption/recovery plus checkpoint, explicit committed-but-backup-held exit. [Functional CI](https://github.com/michels-lab/granada/actions/runs/48293010990) 2/4 PASS at checkpoint; 580 tests observed Linux.

18 new regression methods in the candidate. Root causes: missing operational state could be read as defaults; atomic single-file writes alone did not provide independent recovery; per-file integrity could miss an omitted member; a rolled-back revision or changed inventory could masquerade as current; interrupted retention could leave an extra valid generation. See [state recovery inventory and limits](STATE_RECOVERY.md). Checkpoints are opt-in, local quiescent snapshots, not automatic activation or comprehensive runtime backup. No production, paid service, provider invocation, real user-data cleanup, physical test, release, or active restore. Existing PR #1 remains draft. Issue #4 remains open for adoption/migration, complete runtime storage scope, installed update/reinstall, independent Windows ACL/power-loss/physical recovery evidence. The master sync PR #149 must preserve concurrent progress and claims; MASTER_SYNC_BLOCKED until exact governance and master main verify.

## 2026-12-09 — GRANADA GRANDE: pre-effect hold, durable controls and bound evidence

**33% → 33% (4/12).** Exact prior [27749cc CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48286078856), 555 tests. Current [51db36d CI](https://github.com/michels-lab/granada/actions/runs/48289239530) 2/4 PASS at checkpoint; 562 tests observed Ubuntu 3.12. Existing PR #1 remains draft.
- [dcb0b41](https://github.com/michels-lab/granada/commit/dcb0b41a8c2137bfeacbeab802b3a091089210ab): hold before any direct dispatch mutation, adjacent-only FIFO dedup across campaign labels, prevalidated acknowledgement consumer and monotonic prior ack, strict serialization round-trip before replacing durable state, regular private claim selector. Five added regression methods and expanded direct-hold cases.
- [82c0e91](https://github.com/michels-lab/granada/commit/82c0e916f14fa1cc9b3a42ac9927fb79b1e2785f): shared pinned-source, freshness, observation order, consistent liveness and negative-permission validation for positive bound task/watch/post-exit evidence. Two added regression methods plus expanded post-exit cases.
- [51db36d](https://github.com/michels-lab/granada/commit/51db36d5c3a7a8a4c02a18518ccea20d5c0bf509): fixed the private selector regression fixture to use exactly the six contract fields. Intermediate [560-test run](https://github.com/michels-lab/granada/actions/runs/48288887432) and [562-test run](https://github.com/michels-lab/granada/actions/runs/48289134215) failed on that same extra-field fixture, not an authorization relaxation. Current run above supersedes those attempts.

Root causes: product-policy mutation preceded the standalone hold, non-adjacent dedup dropped the last global mode, invalid consumer/ack chronology could be discovered after effect, serialization could produce duplicate keys rejected by the reader, selector opened non-regular inputs, and bound projection consumers trusted different subsets of the native report. Seven new test methods; structural correlation remains distinct from authenticity, independent exit and functional QA. No live worker, release, paid provider or production. The new owner [issue #4](https://github.com/michels-lab/granada/issues/4) requires separate full cache cleanup, bounded backups and interrupted restore validation; this campaign only fixes self-invalid state writes, not that entire issue. MASTER_SYNC_BLOCKED at checkpoint until existing master #149 is reconciled, exact governance passes and main is verified. No claim mutation.

## 2026-12-09 — GRANADA GRANDE: observation ownership, child exit and settlement correlation

**33% → 33% (4/12).** Previous exact [f23498d CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48282750780), 538 tests. Prior master #149 governance passed but main moved again; preserve current concurrent claims.
- [d3f8436](https://github.com/michels-lab/granada/commit/d3f84367c7d8017f1da96f3d96bbd7c443736115): durable sample token, baseline digest and retained history prefix before bound read; standalone next-slot advances are not campaign checkpoints. Three regressions; [Linux matrix PASS](https://github.com/michels-lab/granada/actions/runs/48284540673).
- [997c21b](https://github.com/michels-lab/granada/commit/997c21bad79f3da1b5f66fdc72e874d5d429d3fa): explicit local environment, remaining native-command budget, strict JSON, safe selectors, nested task/run/remote/handoff identity. Six regressions; [547 tests Linux PASS](https://github.com/michels-lab/granada/actions/runs/48284899201).
- [785bf6a](https://github.com/michels-lab/granada/commit/785bf6aa53682e78e867b68b6719a20e132aa09d): direct standalone engine hold; exact owned handle/queue scope, immutable child-only exit receipt before verification, missing recovery identity preserves marker. Four regressions including actual disposable child processes; [551 tests Linux PASS](https://github.com/michels-lab/granada/actions/runs/48285187808).
- [d901f09](https://github.com/michels-lab/granada/commit/d901f09c6efebe2d3c4e87222e1d07d0496a93b5): synthetic supervisor settlement requires request/task/repo identity, fresh later master, unique archived handoff and claim closure with chronology; intent journal path/time checks. One regression with six negative scenarios; [both Linux PASS](https://github.com/michels-lab/granada/actions/runs/48285496816).
- [968674d](https://github.com/michels-lab/granada/commit/968674d5bd9349dffa96167d623412a2a0764018): fresh post-exit native projection requires pinned source, complete sequence and negative authorization flags; unbound liveness persisted as unverifiable, full history completion marker consistency. Three regressions; [functional CI](https://github.com/michels-lab/granada/actions/runs/48285725274) 2/4 PASS at checkpoint, 555 tests observed in Linux 3.12.

Root causes: an advanced next-slot journal was not uniquely attributed; targeted worker reads did not pin local environment/strict total budget or all nested identities; legacy direct methods bypassed CLI hold and completion preceded durable child exit; synthetic closure was too generic; stale or partial native projection could match a dispatch. Seventeen new regression methods. Child receipt explicitly denies descendant exit; source-pinned observation and fixture settlement do not authenticate native exit or functional QA. No real provider, live claim, worker launch on owner's machine, release or production. Existing PR remains draft. Next: exact matrix, reconcile master #149 including both Dec 9 campaigns, authorized physical observation and independent acceptance. A legacy journal without a sample intent or with unbound liveness needs review rather than silent adoption.

## 2026-12-09 — GRANADA GRANDE: recoverable queue/ledger promotion and dependency integrity

**33% → 33% (4/12).** Prior exact [782b831 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48201866421), 521 tests. Previous master [PR #135](https://github.com/michels-lab/Michel-Software-Standards/pull/135) merged [7cdab29](https://github.com/michels-lab/Michel-Software-Standards/commit/7cdab292b7bf449a38871e0b5271ede9fc9248b4), live row verified at session start.
- [c136fa5](https://github.com/michels-lab/granada/commit/c136fa50821f667d8870d4d8df08f06322821c36): stage both inventories before committing changes; exact default branch, pending-only adoption and existing queue scope.
- [2963290](https://github.com/michels-lab/granada/commit/29632908f4104bc128ef6a96d2e0b97b38d5e5f2): local intent binds both snapshots, queue-first write with exact recovery stages, manual lease guard covers a different task in same repo. First [CI](https://github.com/michels-lab/granada/actions/runs/48280997764) and [second CI](https://github.com/michels-lab/granada/actions/runs/48281287700) failed because new fixtures indexed optional absent queued fields; corrected assertions to use documented false default.
- [5c14eb5](https://github.com/michels-lab/granada/commit/5c14eb57fe879e0e6adfa06a3199c1967413866c): uncertain blocked attempt retains queue-origin quarantine lease; terminal manual completion idempotent, no evidence replacement. [Both Linux PASS, 532 tests](https://github.com/michels-lab/granada/actions/runs/48281577687).
- [715c729](https://github.com/michels-lab/granada/commit/715c72914c88d7967e78f5b924fd6d50c73a13c4): promotion-status and recover-promotion share classification, dashboard holds readiness when intent present; actual disposable spawned process exits after queue replacement, exact reservation recovered. [Both Linux PASS, 535 tests](https://github.com/michels-lab/granada/actions/runs/48281970451).
- [2056561](https://github.com/michels-lab/granada/commit/20565614c99d6b3780258c251422232d6cdde962): complete mirror origin and exact dependency projection validation, blocked premature completion, common bridge validation on recovery. [Functional CI](https://github.com/michels-lab/granada/actions/runs/48282336173) 2/4 PASS at checkpoint, 538 tests observed Linux 3.14. Seventeen new regression methods.

Root causes: partial mutation in memory, queue-first crash gap, uncertain blocked exit mistaken for release, missing whole-inventory correlation and dependency completion guard. New intent is local and private; manual recovery preserves conflicts. No automatic release from quarantine, no power-loss guarantee, no real Orca worker or provider, no live claim mutation, no release or deployment. Existing PR remains draft. Next: exact closing matrix, current master sync, fresh authorized lab observation and independent acceptance of actual runtime dispatch/recovery.

## 2026-12-08 — GRANADA GRANDE: durable execution state, operator recovery and session fencing

**33% → 33% (4/12).** Previous exact [443e681 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48199095135), 508 tests.
- [edbc5a5](https://github.com/michels-lab/granada/commit/edbc5a5d6625557bbb4f28bb11254abb16664b0c): incorporated the ten archived Sources files from main a6f8d92 without rewriting either branch.
- [64373c5](https://github.com/michels-lab/granada/commit/64373c584ea08f0f6bfc12997cd58e70dc1d3356): strict bounded JSON including exponent overflow; FIFO operator control stores durable mode/ID before acknowledgement, preserves alternating requests and holds on corruption. Six new tests; [514 tests Ubuntu 3.12 PASS](https://github.com/michels-lab/granada/actions/runs/48201158120).
- [6f5388c5](https://github.com/michels-lab/granada/commit/6f5388c5226affac99481118fce5b073a4e81916): queue baseline prevents stale ownership overwrite, accepts concurrent append, validates inventory and dependency DAG. Three tests; [517 tests Ubuntu 3.14 PASS](https://github.com/michels-lab/granada/actions/runs/48201405796).
- [6c7035d](https://github.com/michels-lab/granada/commit/6c7035d3fc77c2300d353eb57354a03fd63ef3ff): session identity/path and inventory validation, ambiguous unresolved sessions held, unresolved/tracked records excluded from pruning, inner tick checks pause before dispatch. Four tests; [functional CI](https://github.com/michels-lab/granada/actions/runs/48201559676) Ubuntu 3.14 PASS 521 tests, remaining matrix pending at checkpoint.

Root causes: permissive JSON and drain-before-apply window, stale queue replacement, ambiguous session inventory and outer-loop-only pause check. 13 new regression methods. Control state and inbox are separate files with a durable replay marker, not an exactly-once progress-log or power-loss transaction. Historical cleanup functions and real dispatch remain held; no real worker, provider, claim mutation, release or deployment. Existing PR remains draft; no new functional branch. Main Sources archive reconciled. Master #135 previous governance success but main advanced; reconcile current board, confirm exact CI and master merge, then fresh authorized lab capture and independent runtime acceptance.

## 2026-12-08 — GRANADA GRANDE: native observation continuity and archived handoff correlation

**33% → 33% (4/12).** Previous exact [4381449 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48197384301), 498 tests.
- [4fa8849](https://github.com/michels-lab/granada/commit/4fa8849a9ac2d14f003a6db969666c270c06d024): strict native request journal, timestamp chronology and terminal marker validation before observation; rollback and corruption preserve bytes.
- [fc2e3e2](https://github.com/michels-lab/granada/commit/fc2e3e2c62d83fc60555b45a700edd2ed6d566cc): aggregate step accounting and ordered slot checkpoint recovery; independently advanced later slots held; eligible independent work continues.
- [db78c29](https://github.com/michels-lab/granada/commit/db78c2921fdc62714695d6e3d82af6add726a0c6): strict historical claim source/role and unique archive/handoff identity, package and chronological closure; actual disposable Git paired closure fixture.
- [351763c](https://github.com/michels-lab/granada/commit/351763cd0c2bcee1e813389219b2e2254a3a8d76): intermediate [CI failure](https://github.com/michels-lab/granada/actions/runs/48198512611) expected two independent samples instead of three after preflight hold; regression now requires all three actual fixture observations and preserved corrupt bytes. [Corrected intermediate](https://github.com/michels-lab/granada/actions/runs/48198727860) Ubuntu 3.14 PASS, 507 tests.
- [3607dc8](https://github.com/michels-lab/granada/commit/3607dc8fa5011b85888a75aa325a8c688685edd9): dashboard shares pure watch/campaign validators and explicitly labels unverified selector/manifest/slot correlation. [Functional CI](https://github.com/michels-lab/granada/actions/runs/48198932856) pending at checkpoint. Ten new test methods across this campaign.

Root causes: projection and journal validation diverged, aggregate counters permitted contradictory states, later independent slot advances could masquerade as interrupted campaign steps, completed handoffs could lack archived claim closure. No real worker, provider, claim mutation, release or production activation. Child AGENTS.md absent on previous inspection; master contract applied. Master #135 previous governance PASS but main moved; reentry: reconcile latest main without replacing concurrent progress, verify exact CI and master merge, obtain fresh authorized lab evidence and independent runtime acceptance.

## 2026-12-08 — GRANADA GRANDE: authority admission, publication recovery and durable task continuity

**33% → 33% (4/12).** Previous exact [eea13ce CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48192780557), 481 tests. Previous master [#131](https://github.com/michels-lab/Michel-Software-Standards/pull/131) merged [dafbb60](https://github.com/michels-lab/Michel-Software-Standards/commit/dafbb60c64d577d78a1a28d014ac5fda3b20bed2).
- [395702f](https://github.com/michels-lab/granada/commit/395702f1145784ec97ff201336819ee605654280): current authority reactivates LouderMe source development/QA only, registry admission bound to canonical application, duplicate case-folded identities rejected; distribution and self-development still held. [Linux 486 tests](https://github.com/michels-lab/granada/actions/runs/48196435969) PASS.
- [043857a](https://github.com/michels-lab/granada/commit/043857aad81f86f52a7f5e93e790e3071e590bc3): fresh planning shares authority bookends, strict pending transaction markers and complete claim/handoff history preservation, real disposable Git tests for dirty checkout, malformed marker and published tamper. [Linux 490 tests](https://github.com/michels-lab/granada/actions/runs/48196690632) PASS.
- [741c2ae](https://github.com/michels-lab/granada/commit/741c2ae034b25dcbf4ced4f5351b9f4dee8cc5d6): validate bounded ledger, task/worker/lease identity, dependency DAG, reservations and chronology, queue scope and terminal conflict. Intermediate CI superseded.
- [3ca2753](https://github.com/michels-lab/granada/commit/3ca2753bdc26a55663ddd5d8fa683fa71505c18f): promotion limit counts actual independent work, mirror rejects native target or unrelated dependencies, dashboard strictly decodes ledger, malformed master task repository rejected. [Exact code CI](https://github.com/michels-lab/granada/actions/runs/48197141401) both Linux PASS, 498 tests observed Ubuntu 3.12; Windows pending at checkpoint. 17 new regression methods across four commits.

Root causes: stale standby policy, permissive authority recovery/history, ledger identity corruption, and applying promotion limit before checking occupied scope. No real worker, provider, master claim mutation, release or deployment. Existing development PR remains draft. No new functional branch or issue. Child AGENTS.md absent (404); master agent contract and project brief applied. The master board again includes already-separated governance links in FoamLens primary evidence, so the current sync must reconcile against live main without overwriting unrelated rows. Reentry: exact CI, current master synchronization, fresh authorized lab capture and independent acceptance.

## 2026-12-08 — GRANADA GRANDE: restart continuity, historical recovery retirement and supervisor review

**33% → 33% (4/12).** Previous exact [13f7afc CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48190398847), 469 tests observed Ubuntu 3.12.
- [a97aa96](https://github.com/michels-lab/granada/commit/a97aa96bdd6895fe2ac1b05840e22094d7e4adb5): strict bounded intent/cycle journal, identity and settlement history checks, monotonic settlement lower bound and persistent quarantine of known account aliases. Six regression methods; [intermediate CI](https://github.com/michels-lab/granada/actions/runs/48192216571) Linux 475 tests PASS.
- [587acfc](https://github.com/michels-lab/granada/commit/587acfc3468fdf63e6baeb0cbfc1791574c159e4): retire historical PowerShell launcher, Python preparer and direct recovery entrypoint before provider/process/clone/config side effects; prior implementation in Git history. Three regression methods; [intermediate CI](https://github.com/michels-lab/granada/actions/runs/48192394019) Linux 478 tests PASS.
- [171eb21](https://github.com/michels-lab/granada/commit/171eb21d4aeb0b3e6c18445ef520fc80a499bb24): shared cycle validator for transition engine, dashboard and new read-only supervisor-cycle-review CLI; accepted vs proposed distinguished, IDs redacted, real child-process abrupt exit/restart regression plus CLI and missing-file tests. Three regression methods. [Exact code CI](https://github.com/michels-lab/granada/actions/runs/48192584489) pending at checkpoint.
- Root causes: permissive durable record parsing and inconsistent history could hide corruption; shared quota alias rename could defeat historical hold; old launch scripts did preparatory work before CLI gate; operator projection could accept journals that transition engine rejected. No real worker, actual provider or master claim mutation. Production, release and physical acceptance held. Master PR #131 remains blocked pending governance reconciliation.

Reentry: verify final matrix; reconcile master progress with non-owning governance evidence kept separate; collect authorized fresh lab capture and independently review. Do not relaunch old incident scripts or infer live acceptance from fixture subprocess.

## 2026-12-08 — GRANADA GRANDE: transport fencing, strict evidence, operator acceptance projection

**33% → 33% (4/12).** Latest full exact [8f2c62a CI 4/4](https://github.com/michels-lab/granada/actions/runs/48186027076), 439 tests observed. Previous master [PR #128](https://github.com/michels-lab/Michel-Software-Standards/pull/128) merged [44b11e2](https://github.com/michels-lab/Michel-Software-Standards/commit/44b11e21afa46d414406cc4d5e796429d086220b).

- [7898f12](https://github.com/michels-lab/granada/commit/7898f12b0c09d6f0de4deb1116931b46cfa5302d): exact socket deadline and response framing, duplicate content length, truncated bodies, native agent ID/name/default bookends, remaining observation budget, strict master/expected JSON and primary→provider→master chronology. 8 regression methods, actual disposable loopback HTTP. [Intermediate CI](https://github.com/michels-lab/granada/actions/runs/48189767774) both Linux jobs success (463 tests on 3.12); Windows cancelled by successor.
- [1d60c63](https://github.com/michels-lab/granada/commit/1d60c635be1be8e667f9ee7061379a2ba483014e): shared strict JSON parser, bounded native collection including per-Run observations, incomplete task/worker sample rejection and standalone review. 4 new regression methods; [intermediate CI](https://github.com/michels-lab/granada/actions/runs/48189996133) both Linux jobs success (467 tests on 3.12); Windows not verified at checkpoint.
- [4c352a1](https://github.com/michels-lab/granada/commit/4c352a1333ef7954ee542708e75166df361f3634): dashboard reads fixed private lab-preflight.json, independently recomputes Orca/master/provider structural evidence and freshness, displays review/preservation categories, strict JSON and two new regression methods. No raw report or runtime action. [Code CI](https://github.com/michels-lab/granada/actions/runs/48190256416) queued at checkpoint; no result inferred.
- Root causes: inactivity timeout did not bound slow header/body reads; native ID-only comparison missed changed default/identity; ambiguous JSON and truncated samples could present a structural pass; preflight windows did not enforce actual capture ordering and operator lacked a single combined evidence projection. No physical lab, provider, process exit, remote claim mutation, release, product merge or owner acceptance performed. New exact candidate CI and master progress sync required.

Reentry: verify exact combined candidate matrix, then collect a fresh combined authorized lab report with the existing dedicated master checkout and independently review it. Preserve running/manual sessions. Only controlled runtime acceptance after explicit owner approval can change the global milestones.

## 2026-12-08 — GRANADA GRANDE: provider inventory and correlated lab evidence

**33% → 33% (4/12).** Previous exact [8f2c62a CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48186027076), 439 tests observed Ubuntu 3.12; [master PR #127](https://github.com/michels-lab/Michel-Software-Standards/pull/127) merged [4a110ec](https://github.com/michels-lab/Michel-Software-Standards/commit/4a110ec9510c432ee5c5daf06ab4e89b712196d9). New code [a252078](https://github.com/michels-lab/granada/commit/a25207816a1983fe13c0b9abbb822114233ef9b9) awaits exact-head CI.
- Native agent inventory from source-pinned Orca 1.4.286: explicit local environment, status and installed-agent bookends, canonical mistral-vibe mapping, no unsupported or unknown agent treated as ready. Fixed output, no private name or raw identity.
- Ollama: fixed loopback HTTP GET version/tags/ps, no proxies or redirects; bounded JSON; exact reviewed local model, catalog/loaded-model bookends and minimum measured RAM. Loaded model or unavailable/changed inventory holds. No generation, pull, login, unload or cost inference.
- Independent provider review and optional combined lab preflight: stable private runtime identity compared in memory, exported only as correlation verdict, strict schema and chronology with recomputed structural result. Standalone or changed-runtime evidence cannot satisfy combined review.
- Dashboard projects sanitized fixed provider-observation.json with freshness and inventory/hold labels, no action or readiness promotion. 16 new regression cases (14 provider, one primary identity, one dashboard), real loopback HTTP test and fixture Orca/model responses; no actual lab/provider or production validation. Existing CLI default test updated.

## 2026-12-08 — GRANADA GRANDE: native exit-to-candidate-to-handoff evidence

**33% → 33% (4/12).** Previous exact [b1e76ca CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48183615081), 428 tests observed in Ubuntu 3.14. Prior [master PR #126](https://github.com/michels-lab/Michel-Software-Standards/pull/126) reconciled concurrent unrelated progress without force and merged [149723a](https://github.com/michels-lab/Michel-Software-Standards/commit/149723af5bc1d0f7b4c5bb94c553aa62c4dbbd2a). New functional candidate [85a0c72](https://github.com/michels-lab/granada/commit/85a0c72d20429fe10ef3cf7f15503658ad2fff3f) needs exact-head CI.
- Native exit-to-candidate bridge: 42f321b requires durable bound exit-review checkpoint, fresh completed request, same HMAC dispatch identity, exact task spec, matching fleet/direct exited projections and stable master bookends. No assertion of independent OS exit or functional QA.
- Actual isolated candidate verification: exact linked worktree and reserved branch/commit, clean including ignored files, direct parent and reviewed multi-file blob/syntax scope. Recheck before/after native sample; no execution, cleanup or publication.
- Published-handoff review: historical package claim on master ancestry, absence of competing reservations, unique later completed verified handoff with exact full candidate SHA, validations and chronology. A previous handoff or ambiguous evidence does not pass. No release, task completion or claim mutation.
- Operator CLI aadadb6 joins the two review modes; 11 new regression cases in 7e48db7/85a0c72, including real linked worktrees and disposable master Git remote claim-to-handoff roundtrip with fixture native observation. No real provider, worker launch, lab acceptance, product merge or release.

## 2026-12-08 — GRANADA GRANDE: independent campaign continuity and checkpoint recovery

**33% → 33% (4/12).** Previous exact [c497c80 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48180832409), 414 tests observed in Ubuntu 3.12. New functional candidate [3f80b51](https://github.com/michels-lab/granada/commit/3f80b5108bd87429bd58bd8b835674015bd92ecd) requires exact-head CI.
- Multi-repository native request observation: cece1ac/e4eb0a5, explicit private manifest of up to three distinct already-reviewed claims and native requests, bounded round-robin cursor across invocations, per-slot terminal holds without starving other repositories. No worker launch or scheduling.
- Crash recovery: 35cbffe verifies each bound journal against the campaign summary; one durable sample ahead is recovered without polling again; missing, inconsistent or corrupt evidence is preserved in review rather than recreated.
- Independent offline inspection: 922e3cf/17b8ada verifies campaign identity, slot correspondence and read bookends without contacting Orca or Git, showing interrupted checkpoints and quarantines; no authority or worker exit is inferred.
- Dashboard: c620da1 projects fixed campaign summary with sanitized ordinal slots and historical-only states. No new runtime control.
- 14 new regression cases added (13 campaign cases and one dashboard case); exact CI pending. Prior single-request watch could not maintain independent campaign fairness or reconcile the two durable checkpoints. New tests exercise read-only native fixtures and actual atomic local journal writes, including interruption after slot save. No real lab/provider/claim mutation, product merge, release or acceptance.

## 2026-12-08 — GRANADA GRANDE: prepared handoff, bound request watch and operator evidence

**33% → 33% (4/12).** Previous exact [d0c7443 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48179017323); Linux 3.12 logged 400 tests. Candidate code [ddefaad](https://github.com/michels-lab/granada/commit/ddefaad00cceafd6ba745968244fdda25e93e103) requires new exact-head CI. Four related functional blocks:
- Exit fence: 86e67b3 makes native exit-review durable across monitor restart; legacy truncated journals hold. No exit confirmation or retry.
- Prepared handoff: aedaa82 + 3e8c60f verify exact linked worktree, reserved branch/base, clean (including ignored) files, private exact spec outside worktrees, and master/source bookends. No launch or cleanup.
- Bound watcher: 7bbca75 + 26a6004 + 8ab1611 bind journal HMAC identity to reviewed claim; each tick requires exact native spec and fresh master bookends; scope loss quarantines permanently. No generic downgrade.
- Dashboard: bf34171 + 1ff371b + 49f7009 project fixed local request-watch journal without identities, secrets or current-liveness claims. Exit/quarantine states visible; no new control action.
- Regression additions: 2 exit-watch, 5 prepared-worktree, 6 bound-watch, 1 dashboard test cases. Auth/provider observations in tests are fixtures; worktrees are disposable real Git. Candidate verification is pending; no lab, master reservation mutation, launch, production, release or product main merge.
Root cause: prior watcher broke out of a loop on observed exit but could resume at restart; individual worktree/spec checks and generic request observations did not join the exact claim across the operator handoff. Negative tests target these gaps. Continue with actual lab preflight and independent authenticated receipt; master progress sync requires current governance evidence.

## 2026-12-08 — GRANADA: reviewed multi-file source packages

**33% → 33% (4/12).** Previous [afa28b33 CI 4/4 PASS](https://github.com/michels-lab/granada/actions/runs/48173238562). New schema-2 package supports up to six reviewed JS/Python/JSON additions or modifications, exact previous blob pins, no unrelated changes, syntax-only checks, digest binding through scheduler journal, candidate review and external handoff. Legacy contracts retained. Added private campaign manifest, authoritative master/source bookends, prior blob validation, cross-platform path collision checks and priority/independent-repo planning. Package claim binds digest/base in authoritative Git record; fresh source proof before/after claim is required. New exact-head CI pending; no real lab/provider execution or release.

## 2026-12-08 — direct worker observation and restart fencing

**33% → 33% (4/12).** Previous exact 13a5f84 passed [4/4 CI](https://github.com/michels-lab/granada/actions/runs/48169004854). New direct worker receipt path compares source-pinned runtime bookends, complete fleet membership and exact worker-show without exposing selectors; never authorizes release or dispatch. Malformed cluster journals fail closed, and interrupted local releases require fresh master reconciliation. New CI pending; no actual lab/provider execution or production release. Follow-up: cycle clock, chronological receipt fencing, and exact stopped-worker census prevent partial or contradictory settlement from triggering failover; new combined CI required.

## 2026-12-08 — GRANADA GRANDE: lab evidence integrity and authority fencing

**33% → 33% (4/12).** Prior exact d1b0909 passed 315 tests per job, 4/4: https://github.com/michels-lab/granada/actions/runs/48166043348. Commits df42cf9 and 5601f91 bind runtime receipts, correlate Run/task identity and worker counts, serialize master capture, atomically export evidence and independently review saved bundles. Intermediate CI 48167718919 Windows 3.14 failed (333 tests, two failures and four errors) due to nested authority lock; this checkpoint corrects already-serialized claim/handoff verification. Historical actual lab capture showed host_list alias differs; pinned upstream environment.ts confirms localSuccess uses id/runtimeId local (local pairing store), now validated as separate catalog, never runtime readiness. New CI pending. No new physical capture, dispatch, claim mutation, schedule, product main merge or release. Next: CI, recapture with explicit master, independent review, authenticated Orca receipts. Master PR #122 updated.

## 2026-12-08 — Real lab diagnostic follow-up

**Global 33% → 33% (4/12).** Owner-provided, sanitized diagnostic observed stable local Orca 1.4.286, eight Runs, six worker rows (one live, five exit reported without authorization), and task-list exit 1. Master was not requested in that capture. No raw machine file committed. Pinned upstream task-list handler selects a coordinator when Run is omitted; root cause remains provisional until recapture. Code [ed448e4](https://github.com/michels-lab/granada/commit/ed448e42de1b3110d21dee6a162e479ebf4e7099) now queries up to eight explicit safe Run IDs, correlates runtime and Run identities and count, retains partial/failure flags, and never calls an unscoped task-list. [c14b128](https://github.com/michels-lab/granada/commit/c14b12873cc92447dafb8fd034d383af0ba50480) rejects missing, partial or malformed scope coverage in offline review. Seven regression cases added. [Candidate CI](https://github.com/michels-lab/granada/actions/runs/48165835132) queued at checkpoint; prior 308-test/4-job code matrix stays verified separately. No new milestone, no process terminated, no claim mutation, no dispatch, no merge/release. Next: corrected lab capture including the actual dedicated master checkout; verify real receipt coverage and retain live-worker quarantine. MASTER_SYNC_BLOCKED pending independent master progress PR and verified main merge.

## 2026-12-08 — GRANADA GRANDE: exact candidate review, handoff continuity, publication recovery and operator panel

**Global 33% → 33% (4/12).** Prior code bc9a64c8 passed 285 tests per matrix job, 4/4: https://github.com/michels-lab/granada/actions/runs/48156716752. Current exact functional HEAD a5597da7073d2a2a25f63db0b73930bf1b8fa68d passed all 4 Windows/Linux × Python 3.12/3.14 jobs, 308 tests per job: https://github.com/michels-lab/granada/actions/runs/48160262803.
- Candidate gate 04d9fc5fcb2347a26ef18fa567fdd3b1b3ccf948: real Git direct-parent and single new regular JS file, branch bookends, immutable blob hash, Node syntax only; no generated source execution or checkout mutation.
- Review continuity bc68270000a85805b36022b8255ce84387bc8419: durable local review, master ancestry and exact historical claim/handoff match, independent published evidence before clearing journal, restart-safe continuation.
- Publication recovery e11a0bfcb4cad733f719019b9a44cbca1d715e4b: prove already published exact transaction scope and reservation delta; no replay, reset or push; ambiguous pre-commit preserved.
- Operator panel f205880276bfea5bd4db3526f29bcf4df80e262a: fixed local journal projections, quarantine and next action; absent/corrupt records are unknown, fixture supervisor is labelled synthetic, no launch.
- Integrated regression a5597da7073d2a2a25f63db0b73930bf1b8fa68d: two disposable real application Git repos and linked worktrees, actual local fixture subprocesses, real disposable Git master, independently simulated external reviewer handoff, restart and next task. All pass in Windows and Linux CI. No real provider or lab hardware.
- Live connector authority read at d865af9f881139dc9e60adf76850c148d07ee47a had matching main bookends, schema versions 7/1/2/1; 16 supported tasks, 5 need reviewed contracts, 8 manual/other, 2 not ready, 1 existing handoff; no active supported claims or implicit approved contracts. This is not lab runtime evidence.
No main merge or release, no new PR, no self-development, no live execution. Candidate PR #1 remains draft. Physical lab capture, authenticated Orca worker/receipt adapter, actual provider eligibility/failover and acceptance remain outstanding. Master progress PR #121 prepared; concurrent main changes must be preserved. See [CANDIDATE_HANDOFF.md](CANDIDATE_HANDOFF.md).

## 2026-12-08 — GRANADA GRANDE: candidate convergence, P0 lifecycle, authority, supervisor, lease quarantine

Prior stacked PR #2 merged by fast-forward into draft PR #1 at 7c17044, after exact CI 4/4 (https://github.com/michels-lab/granada/actions/runs/48153352404); main untouched. No claims by another worker on Granada. Global 33% -> 33% (4/12).
- Lifecycle (045db10): OS guard, durable launch fence, crash reconciliation, no historical PID kill, no unverified completion or retry after failed claim closure.
- Authority (d2b7c49): serialize clone operations, journal pre-commit/push, re-read exact claim before execution; unconfirmed worker exit retains reservation.
- Supervisor (9586b9f): persistent one-intent cycle, quota-group hold across restart, correlated settlement and independent task continuation; safe synthetic rehearsal CLI.
- Lease safety: expired ownership remains quarantined, case-insensitive repository admission across manual/queued work, dashboard API exposes quarantine count; stale token cannot release or regain authority on clock rollback.
- CI d2b7c49 failed in all four jobs on one legacy cluster mock lacking the new transaction/claim-commit contract (270 tests in Linux; other tests passed). Updated fixture to reflect real API, not bypass production checks. Final combined candidate requires exact-head CI; no release, provider or lab execution. See docs/GRANADA_LIFECYCLE_CAMPAIGN.md and docs/LEDGER.md.

## 2026-12-08 — Git authority integration and capture delivery

Global 33% -> 33% (4/12). Integrated preflight exact head `9ac8d2c` passed 4/4 CI: https://github.com/michels-lab/granada/actions/runs/48152305571. A separate GitHub connector read observed stable master revision `2cdf41a12b35cc5e2505c2ce27c63d94291a04ad`, matching authority and queue/claims/registry/handoff versions 7/1/2/1; no dispatch authorized. This is not a lab capture. New code `adfb145` adds four actual local Git repository integration tests (dirty worktree preservation, moving remote, replacement refs, transaction preservation) and four output tests; explicit UTF-8, replacement refs disabled, and exclusive JSON capture creation. New CI pending. No runtime launch, claim mutation, schedule, release or accepted milestone.

## 2026-12-08 — Integrated lab preflight

Global 33% -> 33% (4/12). Prior exact head `f095422` passed 4/4 Windows/Linux CI (https://github.com/michels-lab/granada/actions/runs/48137693904). New code `bcdc8a6` integrates the read-only Orca collector, capture review, commit-pinned master snapshot and optional claim correlation in one CLI. Git metadata fetch only, remote SHA bookends, no implicit task approvals, unresolved transaction hold, sanitized output. 12 new fixture tests; exact-head CI pending. See docs/LAB_PREFLIGHT.md. No actual lab capture, provider launch, schedule, claim mutation or release; production hold remains.

## 2026-12-08 — Offline evidence review and master claim correlation

Global 33% -> 33% (4/12). Capture reviewer `9ee92eb` passed 4/4 offline matrix jobs: https://github.com/michels-lab/granada/actions/runs/48136963883. Authority correlation `ba1aa42` adds 13 offline regressions for exact master revision, task/owner/branch identity, stale heartbeat, conflicting repository claims, handoff and registry consistency. New exact-head CI pending. Both modules are diagnostic-only; no claim mutation, live dispatch, release, or new accepted milestone. Stacked draft PR #2; real lab capture and trusted authority adapter still required.

## 2026-12-08 — Orca source-contract integration

**33% → 33% (4/12 global milestones).** Source-pinned review of Orca
v1.4.286 (upstream commit 761f5274edab678710c2a97e797de6f827b9e301).
Code `8b7f5aeee32ede9ac305fc650baa06beaf4c84f7` passed [4/4 exact-head offline CI](https://github.com/michels-lab/granada/actions/runs/48135497368). Added
local runtime readiness/bookend verification, Run and worker inventory,
pagination and host-scope gaps, worker liveness independent of Task
settlement, and explicit dispatch-ID receipt correlation. No actual lab
runtime, provider or schedule was exercised. The next non-synthetic
gate is a sanitized lab capture; no production or release.


## 2026-12-08 — Orca integration collector

**33% → 33% (4/12 global milestones).** Code `590011e832511dd28f13d081ebc50ffda4cdbf40`
passed [exact code CI 4/4](https://github.com/michels-lab/granada/actions/runs/48134296280) on Windows/Linux × Python 3.12/3.14.
Added read-only host, agent (manual and installed), terminal, worktree,
orchestration and automation observation, status bookends, bounded privacy-safe
aliases, and explicit manual-session admission. No live Orca or agent invoked
in CI. The next gate requires a real lab diagnostic report, not another
synthetic inventory. Production/release hold stays active.


## 2026-12-08 — Deterministic supervisor block

**33% → 33% (4/12 global milestones).** No new live acceptance milestone is
claimed. Code `dde0934f5b509828c00e1171db3a39499e75b25d` passed [exact-head CI 4/4](https://github.com/michels-lab/granada/actions/runs/48132947001)
on Windows/Linux × Python 3.12/3.14. Added deterministic provider selection,
provider-wide quota cooldown, shared-quota-group admission, local durable
request/receipt interlock, case-insensitive claim scope and a read-only
Orca structural diagnostic. No live provider, scheduler or worker was used.

The master tracker PR #118 was merged after 5/5 governance checks at
`c2d70d17b5cc0ed1dc1cedf2694d59fe838fcf7d`. The prior 33% baseline is now
registered on master. Remaining: lab runtime receipts, authoritative claim
and dispatch fencing, live quota failover, unattended scheduling, independent
acceptance and stable release. Production/self-development hold unchanged.


## 2026-12-08 — Global acceptance baseline

**25% → 33% (3/12 → 4/12).** This is the newly defined overall product route, not a subtraction from the historical 92% engineering block. The route counts independently specified offline and real-runtime milestones; CI does not count as physical acceptance. Scope: Standalone Granada Engine accepted for safe autonomous multi-repository coordination through Orca on the lab host, with deterministic scheduling, quota failover, claim isolation, recovery, independently accepted operator runtime and authorized stable release.

Code candidate `4c1365b8ae626081c2004226eadf29dc6bb29c37`; [exact code CI](https://github.com/michels-lab/granada/actions/runs/48130747667) passed all 4 Windows/Linux × Python 3.12/3.14 jobs. PR #1 remains draft/unmerged, production and release holds active. Documentation-only follow-up has its own CI. Main tracker PR #118 remains pending; do not bypass governance.

| # | Global milestone | State | Evidence |
|---|---|---|---|
| 1 | Standalone CLI, configuration, read-only status and production hold | Verified (offline) | Offline suite and CLI smoke; exact code CI 4/4. |
| 2 | Priority/dependency scheduling and semantic duplicate rules | Verified (offline) | Offline dependency and duplicate regression; exact code CI 4/4. |
| 3 | Dashboard read-only and authenticated control inbox | Verified (offline) | Offline control/dashboard regressions; not rendered or installed acceptance. |
| 4 | Local ledger atomic transactions and stale-lease fencing | Verified (offline) | Concurrent subprocess, stale snapshot and token regressions in exact code CI 4/4. |
| 5 | Ledger/queue crash consistency and dispatch fencing in runtime | Pending | Offline recovery fixtures pass; independent live restart and stale-worker side effects not certified. |
| 6 | Authoritative master claim integration | Pending | Claims bridge and stale-claim rejection not independently validated. |
| 7 | Live Orca worker dispatch, isolated edits and verified tests | Pending | Earlier prototype history is not acceptance of this standalone candidate. |
| 8 | Quota exhaustion and multi-provider failover | Pending | Real provider fallback and quota classification not independently validated. |
| 9 | Continuous deterministic supervision with non-overlapping restart | Pending | No proven unattended scheduled campaign on the lab host. |
| 10 | Host/capacity admission and recovery | Pending | Local lease tests pass; runtime admission and physical-host identity/recovery not certified. |
| 11 | Independent end-to-end Windows/dashboard/runtime and owner acceptance | Pending | Not performed. |
| 12 | Stable release and explicit production cutover | Pending | Held; no release exists. |

## Historical scoped block (2026-12-01)

Finite scope: production-readiness block for the standalone engine. No merge,
release, deployment or self-development is included. Percentages count only
verified acceptance milestones; code intent is not progress.

| Field | Value |
|---|---|
| Repository | `michels-lab/granada` |
| Program | Production readiness, branch `granada/production-readiness-20261201` |
| PR | #1 (draft; no merge) |
| Progress | 11 / 12 (92%) |
| Current phase | Code, docs, local regression and exact-head CI complete; master tracker PR #118 open, merge pending |
| Source SHA | `493aee11173bf0e06730a07d6834526a81c59ab4` |
| Exact-head CI | Success: [run 46788027518](https://github.com/michels-lab/granada/actions/runs/46788027518) at `918f11a`; [run 46789758813](https://github.com/michels-lab/granada/actions/runs/46789758813) at `493aee1`; 4/4 jobs each |
| Owner acceptance | Pending |
| Production hold | Active |
| Release hold | Active |

## Acceptance milestones

| # | Milestone | Weight | State | Evidence |
|---|---|---|---|---|
| 1 | Baseline offline suite green | 1 | Verified | 147 tests before this block |
| 2 | Atomic persistence with cross-process lock | 1 | Verified | `store.py` `file_lock`; queue writes locked |
| 3 | Queue v2 dependencies and duplicate prevention | 1 | Verified | `queue.py`; missing-parent negative test |
| 4 | Engine control and dependency reconciliation | 1 | Verified | `engine.py`; control consumed on run/tick |
| 5 | Dashboard control endpoint and recovery guidance | 1 | Verified | `granada_dashboard.py`; endpoint tests |
| 6 | Multi-repository ledger core | 1 | Verified | `ledger.py`; priorities, cycles, dedupe |
| 7 | Worker/host leases and expiry | 1 | Verified | `ledger.py`; capacity, host exclusivity, reap |
| 8 | Ledger/queue bridge and CLI | 1 | Verified | `promote`/`sync`; CLI round-trip test |
| 9 | Offline CI hardening and metadata smoke | 1 | Verified | `.github/workflows/granada-ci.yml` |
| 10 | Full standalone offline suite green | 1 | Verified | 169 tests pass locally |
| 11 | Exact-head CI on Windows/Linux, Python 3.12/3.14 | 1 | Verified | Runs 46788027518 and 46789758813, 4/4 green |
| 12 | Master progress tracker updated with evidence | 1 | Pending | [Standards PR #118](https://github.com/michels-lab/Michel-Software-Standards/pull/118) open; merge pending |

## Verified behavior

- Persistent ledger covers cross-repository tasks with P0-P3 priorities,
  explicit dependencies, semantic duplicate prevention and safe merging.
- Unknown dependencies, self-dependencies and cycles are rejected; failed or
  cancelled parents block pending descendants.
- Workers enforce capacity and one active lease per physical host; live leases
  cannot be stolen; expired leases return to pending.
- `ledger promote` mirrors only dependency-ready tasks into the queue and never
  dispatches. `ledger sync` reflects terminal outcomes once and blocks failed
  descendants.
- The dashboard renders ledger/recovery status read-only and can enqueue only
  `pause`/`resume` in the control inbox after token, host, origin, content type,
  action, campaign and rate-limit validation.
- The engine applies control requests during runs and ticks; local CLI ledger
  commands remain available while production execution stays on hold.

## Pending gates and blockers

1. Review and merge `michels-lab/Michel-Software-Standards` PR #118 after its
   governance checks pass; no merge has been performed.
2. Independent integration and rendered-UI/runtime acceptance by the owner.
3. Independent integration, rendered-UI/operator acceptance and explicit owner
   authorization remain outside this block.

## Notes

Local tests use synthetic fixtures and mocks. No live provider, operator
machine, release, or production path was exercised. Historic campaign evidence
does not prove current runtime behavior.


## 2026-12-08 — native request ledger and continuous observation

33% (4/12) unchanged. Previous 86dc056 CI 4/4 PASS. Added native Orca request lookup, full envelope and mutation UUID checks, Run/Task/Dispatch and fleet correlation, repeated bookends, durable bounded watch with restart and identity quarantine. New candidate CI pending. No live lab execution, production dispatch, or release.

Third block correlates reviewed package spec with historical/current master reservation and native Run/Task/Dispatch through full task-list, without creating or launching tasks. Structural correlation only.

Fourth block handles atomic pending acceptance and monotonic request completion, and prepares exact private task specs against fresh published authority. No launch or release.

Fifth block adds explicit local isolated worktree creation at pinned base/branch with fresh master and source proofs and no reuse or destructive cleanup. Offline real Git tests, physical lab validation pending.
