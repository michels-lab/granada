# Candidate review, handoff and recovery — development flow

Production hold is unchanged. No real worker launches, provider billing, remote
claim mutations from the review commands, or release. The scheduler's candidate
contract is initially restricted to exactly one new regular JavaScript file.

1. Review the already committed candidate using `candidate-review` with an explicit
   local trusted checkout, contract JSON, branch and full commit SHA. The contract
   requires exactly task_id, repository, base_sha, target, brief. The reviewed
   commit must be a direct child of the base, contain only the approved added
   file, and still be the local branch tip at both bookends. Git replacement refs
   are disabled; dirty operator edits are not read or changed. Node parses the
   bounded committed blob from stdin; never executes the candidate. CommonJS is
   default, specify --syntax module for ESM. Syntax is not functional QA.
2. For a scheduler-produced candidate with an existing durable journal, run
   `cluster-review` instead. Requires exact journal task, repo, base, target and
   recorded worker exit; stores the syntax report atomically, preserving claim.
3. Independent reviewer verifies functional acceptance outside Granada and
   publishes the structured master handoff with the exact task, owner, branch,
   candidate commit and validation evidence (or a blocked handoff with remaining
   work). Granada does not generate or publish this handoff automatically.
4. `cluster-reconcile` fetches the trusted master revision, verifies claim ancestry,
   exact historical owner, matching unique handoff in history, absence of
   competing repository reservations, and required outcome/commit evidence.
   It closes only the local journal. A subsequent development cycle can select
   another eligible task; no automatic runtime start.
5. If a master push response was lost, `authority-reconcile` proves already
   published parent, subject, changed paths, reservation transition, remote
   ancestry and current remote bookend. No retry/push/reset/checkout. It clears
   only the proved local push-intent marker; pre-commit/unknown transactions
   remain blocked and require independent review.

```powershell
python -B tools/granada.py candidate-review --checkout APP --contract CONTRACT.json --branch granada/lab-ID --candidate-sha SHA --output NEW-REPORT.json
python -B tools/granada.py cluster-review --journal JOURNAL.json --checkout APP --contract CONTRACT.json
python -B tools/granada.py authority-reconcile --master-checkout MASTER
python -B tools/granada.py cluster-reconcile --journal JOURNAL.json --master-checkout MASTER
python -B tools/granada.py coordination-status --journal JOURNAL.json
```

Use explicit existing paths; these are not activation commands. The dashboard
looks only for cluster-journal.json and supervisor-cycle.json in the selected
campaign state directory. Missing/corrupt journal is unknown, not idle;
supervisor-cycle.json is explicitly synthetic. The CLI can inspect another
explicit local path. No credentials, raw brief, source, owner, request IDs or
quota account identifiers are included in this projection.

The independent runtime/worker exit adapter, exact Orca receipt normalization,
real provider quota verification and installed Windows acceptance are still gates.

## Integrated regression

`test_granada_cluster_review.py` exercises real disposable Git authority and application repositories, real linked worktrees, actual local fixture subprocess exits, syntax verification, independent simulated reviewer publication, restart and next-repository continuation. It never contacts GitHub or an AI provider. This is an offline integration test, not actual Orca or owner acceptance.

## Direct worker observation and crash fence

Use `supervisor-worker-receipt --selector PRIVATE.json --output NEW.json` on the lab host. The private file contains exactly `runtime_id` and `dispatch_id` from independently reviewed local records. The command queries the source-pinned local runtime, full fleet census, exact worker-show and final status; it reports only sanitized consistency, not authority. Exit 2 always means hold. Do not commit the selector or output. A matching exit observation never confirms exit or links a Granada request to an Orca dispatch. A crash after recording a release now requires `cluster-reconcile` with the trusted master checkout; the scheduler does not clear a local release record by itself. Malformed or inconsistent attempt/history records are preserved.

## Reviewed source packages (schema 2)

The existing candidate-review and cluster-review commands accept a private schema-2 contract with task_id, repository, base_sha, brief, and changes (1–6 exact entries: path, action add/modify, syntax commonjs/module/python/json, previous_blob null for add or full Git blob SHA for modify). Each file must be a regular source blob; no delete/rename, executable/symlink, hidden governance path, distribution/dependency files, arbitrary command or case-colliding paths. The candidate remains a direct child of the pinned base. All approved changes must occur and no others; edits verify the reviewed previous blob. JS parsing, Python compilation and strict JSON parsing do not execute candidate code. A canonical SHA-256 binds the full contract to the scheduler journal, review and handoff; legacy single-JS contracts remain supported. No new runtime authority or production dispatch.

### Campaign intake

`python -B tools/granada.py campaign-preflight --master-checkout MASTER --manifest PRIVATE.json --output NEW.json` reads an explicit private manifest (`schema: 1`, `entries` containing absolute `checkout` and inline schema-2 `contract`), up to six tasks. It reads master before/after, reconciles current handoffs and claims, checks each eligible source origin and exact remote main SHA before/after reviewing pinned local base blobs, rejects Windows case/prefix collisions, and ranks independent repositories first. Missing Git credentials/objects or a moving source is a hold, not a retry; fetch/update the source separately and review a new contract. No checkout, candidate execution, provider, claim mutation, dispatch or publication. Exit 2 even when source checks pass. Keep the manifest and reports private. Git trust and independent product acceptance remain prerequisites.

Package dispatch remains adapter-injected only: before reservation and after claim, the scheduler requires an exact fresh source proof supplied by the reviewed read-only adapter. Missing/mismatched proof before claim skips that package; changed source after claim produces a blocked handoff without launching. A schema-2 master claim carries only schema, contract digest and base SHA; historical claim and review must match those pins. Legacy claims cannot reconcile package journals. The included tests publish only to disposable local Git remotes, never real master claims.

### Explicit local worktree preparation (development)

`supervisor-prepare-worktree --master-checkout MASTER --contract PACKAGE.json --claim CLAIM.json --source ABSOLUTE_CLONE --destination NEW_ABSOLUTE_DIR` creates one linked worktree only on the lab and only for a fresh published schema-2 package claim. Destination parent must exist, destination must not exist or overlap registered worktrees/Git metadata, reserved branch must not exist; source main and reviewed blobs are checked before/after, as is historical/current master authority. The original dirty worktree remains untouched. Follow the master helper's isolation rules, but use quiet one-step `git worktree add -b` and preserve partial effects rather than trying a cleanup/reuse fallback. Operator-selected trusted clones are required (Git checkout may use repository-configured filters). No push, claim mutation, agent launch, Orca adoption or production authorization; exit 2. On ambiguity preserve branch/path, inspect separately; never rerun blindly. Tests use real disposable Git worktrees with fixture source/authority checks.


### Prepared handoff verification and authority-bound request watch

After workspace and private spec preparation, run:

```powershell
python -B tools/granada.py supervisor-verify-handoff --master-checkout MASTER --contract PACKAGE.json --claim CLAIM.json --source ABSOLUTE_CLONE --destination ABSOLUTE_WORKTREE --spec ABSOLUTE_PRIVATE_SPEC
```

The existing linked worktree must be clean at the reserved base/branch, including ignored files; the exact private spec must be outside master and all registered source worktrees. Master/source and local checks bracket the read. Optional `--output NEW.json` writes a sanitized structural report. Exit 2 is intentional, not admission. Never repair, reuse, retry or release from this command.

For a manually submitted, independently reviewed existing native request only:

```powershell
python -B tools/granada.py supervisor-request-watch --selector PRIVATE_SELECTOR.json --journal PRIVATE_WATCH.json --master-checkout MASTER --contract PACKAGE.json --claim CLAIM.json --ticks 6 --interval 30
```

All three authority arguments are required together. Each poll matches the exact native spec and fresh published claim before/after observation; changed/missing proof or mismatching accepted task quarantines the journal. Bound journals cannot be reused as generic journals or with a different claim. Exit-review persists across restart. Old truncated journals without the new marker hold for independent review. Do not commit private files. The observer never starts/stops/retries workers or mutates claims; no authenticity or functional acceptance is inferred.


### Multi-repository native watch campaign and offline recovery review

Use a private JSON manifest `{"schema":1,"entries":[{"contract":...,"claim":...,"selector":...}]}` containing one to three distinct already-reviewed package contracts (schema 2), corresponding private claims, and native request selectors. Do not generate or infer requests from the queue. Keep the manifest outside Git, with a dedicated existing absolute private state directory (outside master). The first run pins the ordered manifest; never reorder, replace, or reuse its directory for another campaign.

```powershell
python -B tools/granada.py supervisor-campaign-watch --master-checkout MASTER --manifest PRIVATE_MANIFEST.json --state-dir PRIVATE_STATE --samples 12 --interval 30
python -B tools/granada.py supervisor-campaign-review --manifest PRIVATE_MANIFEST.json --state-dir PRIVATE_STATE
```

The first command observes existing native requests round-robin, using fresh authoritative claim and exact spec per sample. Each slot has its own bound journal. A held slot is not repolled; other independent slots continue. The round-robin cursor persists across invocations. If interrupted after a slot journal write, one extra durable observation is reconciled without repolling. Missing or inconsistent records hold for review. The second command is offline and does not mutate any journal, and reports checkpoint recovery or corruption without proving authenticity. Both return 2 intentionally, and accept optional `--output NEW.json` for sanitized output. Neither launches workers, changes claims, retries work, or lifts production hold.


### Post-exit candidate and published-handoff review

After a bound watch has reached durable exit-review, use an explicitly selected clean reserved linked worktree and full candidate commit SHA. Do not use the original product checkout or a generic watch journal. Both modes reobserve the exact native request with fresh master bookends and check the actual local candidate before/after the read.

```powershell
python -B tools/granada.py supervisor-post-exit-review --master-checkout MASTER --contract PACKAGE.json --claim CLAIM.json --selector PRIVATE_SELECTOR.json --journal ABSOLUTE_BOUND_WATCH.json --source ABSOLUTE_CLONE --destination ABSOLUTE_WORKTREE --candidate-sha FULL_SHA --output NEW_REPORT.json
````

The default active-claim mode returns `candidate_ready_for_independent_qa` only for structurally matched native exit projection and syntax-verified candidate. An independent reviewer must still verify actual process exit, run approved functional QA and use the existing master handoff process. After a verified completed handoff is published, repeat with `--published` and a new output file to correlate the historical claim, unique later master handoff and exact candidate commit. If a reservation is active, a previous handoff is reused, the native request is incomplete, dispatch differs, evidence changes, or the worktree is dirty (even ignored files), preserve everything for review. Both modes intentionally return 2; neither confirms exit, grants dispatch or release, mutates master or executes candidate source. Git fetch updates metadata in the trusted dedicated clone only. Keep private inputs and report local.
