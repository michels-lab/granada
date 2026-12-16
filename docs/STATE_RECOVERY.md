# State persistence and recovery — development candidate

## Publication identity across rotation and export (2026-12-16)

Publication returns the verified archive bytes, decoded members, digest and file identity together. Checkpoint extends the validated prefix using that observation. The boundary from the previous generation to the collected records was checked before publication. Exact member equality and inventory, file identity and byte checks remain mandatory after publication and before pruning. Bootstrap and export retain that same file identity too. A same-content replacement can leave four generations for review or a destination copy without an export receipt. Preserve the files. Never infer successful export from the name alone. No cache survives the operation.

## Recover an exact retained package result (development hold)

New result publications must use the dedicated `package-result.json` in the same private directory as `request-watch.json`. This is the existing watch lock and recovery source domain, not a new runtime. Old separately stored files remain available through historical package status; never move or adopt them automatically. The recovery inventory now includes the exact immutable result and its terminal, completed, non-quarantined custody-bound watch. Register a private external source with the existing managed profile source-plan/registration mechanism to include a package directory in generations; result bytes and watch bytes are preserved, while envelopes, selectors, native specs, briefs, credentials and unknown files remain excluded. A missing/changed pair prevents new verified generations and preserves previous copies. The canonical watch writer also checks the exact sibling result under its existing owner guard: an orphan result, changed watch or unsafe result blocks resampling/recreation; a valid terminal pair returns without observation. A result appearing during a sample blocks publication of that sample. Publication preflights the exact terminal watch bytes before native polling, and local historical result status and vault review share the same strict paired validation. A legacy watch whose completion or exit markers exist only after in-memory migration is not publishable or verifiable as an exact pair; preserve the original for independent review. Even package-watch status without an explicit result digest now checks any canonical sibling pair and its read-only bookends, rather than reporting an orphaned result as an unused observer. Structural pair presence is distinct from independent digest verification; no candidate metadata or authority is inferred. Preserve both records for independent review, never delete the result to clear this hold. Do not infer current worktree or provider identity from the archive.

Use `state-recovery result-review --generation <name> --archive-sha256 <retained-digest> --result-sha256 <retained-result-file-digest>` or replace `--generation` with `--archive <absolute-private-export>`. Works even if primary state, original worktree or vault were lost. Both expected digests must be retained independently, not copied from the archive currently being checked. If matching copies exist in multiple archive source groups, provide `--result-source primary` or the private registered external source ID; no automatic selection. Dashboard reports copies separately from distinct commitments and highlights overlapping evidence, never duplicate workers. With `--master-checkout <absolute-local-master> --master-sha <exact-local-descendant-SHA>`, additionally recheck the retained exact completed handoff against original master SHA and descendant append-only history. No fetch or mutation; this optional review requires a handoff digest to be present. For a schema-2 result with a committed owned Job attachment, optional paired `--owned-job-review <private-attachment>` and `--owned-job-bundle <independent-cohort-bundle>` independently recheck attachment, marker and exact cohort inventory against the already retained result digests. These artifacts must be outside the live state, registered source and vault, and are retained separately; the archive contains the commitments, not the external artifacts. Missing/mismatched inputs hold; no fetch, live sampling or reconstruction. This works after complete primary/vault loss using an independent archive plus the separate artifacts. Without the original envelope, these checks do not revalidate package contract or candidate scope. Archive result verification is historical bytes/structure only, not live authority, process exit, functional QA, settlement, release or activation.

## Capture evidence continuity (2026-12-10)

Capture publication now shares the exact independent no-overwrite primitive with recovery exports. The writer verifies staging identity and bytes; ambiguous or aliased residues are retained for review, and flush-failure cleanup only removes the confirmed unchanged staging name. Local/provider/lab/Orca offline readers share the bounded retained-handle single-link snapshot read. An unreadable, missing, aliased or substituted file never receives a review digest. This is a cooperative filesystem identity check, not protection against arbitrary post-observation changes or operational acceptance.

Owner issue [#4](https://github.com/michels-lab/granada/issues/4) adopts the master [Data persistence and recovery standard](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/DATA_PERSISTENCE_AND_RECOVERY_STANDARD.md). This is offline recovery tooling; the standalone production hold remains absolute. No backup operation starts an engine, worker, provider, release or master claim mutation.

## Storage inventory

| Class | Existing writer/reader and path | Recovery handling |
|---|---|---|
| Durable task ledger | ledger.py, state_dir/ledger.json | validated exact records, revision and task-identity continuity |
| Durable mirrored queue | queue.py and promotion_tx.py, state_dir/queue.json | validated exact bytes, bridge and task identity; no running queue checkpoint |
| Local engine mode/counters | engine.py, state_dir/state.json | optional existing member; refuses recorded non-null PID |
| Control requests | control.py, state_dir/control.json | validated exact pending/history; never consumed during restore |
| Session journals | sessions.py, state_dir/sessions/*.json | bounded regular files, validated identities; running or unresolved sessions hold |
| Local event journal | progress.py, state_dir/progress.jsonl | optional strict complete JSONL; incomplete/corrupt line holds |
| Transaction intent/engine lock | promotion_tx.py and store.py, state_dir/promotion-intent.json and engine.lock | unresolved marker blocks checkpoint; use existing promotion review/recovery, not deletion |
| Fixed coordinator/Orca evidence | cluster-journal.json, supervisor-cycle.json, request-watch.json, request-campaign.json and request-slot-1..3.json | bounded validated private records included when co-located with the configured state; preserve ambiguous holds and exact bytes, never replay |
| Other private runtime evidence | manifest, selectors, provider capture, arbitrary journal paths, worktree/authority records | excluded from fixed inventory; separate independent review, no credentials imported |
| Configuration, provider credentials, lease tokens, logs | config.json, provider/runtime logs and private selectors | configuration and arbitrary provider logs/selectors are excluded; recognized secret fields/credential-shaped strings and manual lease tokens block checkpoint, not silently redact or release |
| Cache, temporary staging | separate operator-selected disposable cache; vault .generation-*.tmp staging | cache never part of snapshot; at most three interrupted staging files before hold; preserve ambiguous leftovers for review |

The old default is .michelslab/granada-engine under checkout. There is **no implicit migration** from that directory, no installer or cleanup action, and no change to the operator's machines. For a new synthetic profile or separately reviewed migration, keep the explicit config and durable state in a stable owner-private data location (Windows LocalAppData or Linux XDG_STATE_HOME/~/.local/state), not a download, cache, Temp, checkout or installation folder. Use an independent owner-selected absolute vault path, preferably a different physical device. On POSIX vault/export directories must deny group/other access; Windows inherits operator-configured ACLs and independent ACL acceptance remains pending. A same-drive backup does not protect against drive loss or arbitrary deletion. The legacy dashboard discovery scope stays unchanged; an explicit startup-only managed recovery configuration can now project redacted recovery health without adding the profile to the campaign/control selector.

Example **synthetic configuration fragment** (merge with existing default config; choose real directories only in an authorized environment):
```json
{
  "state_dir": "C:/ExamplePrivateData/Granada/state",
  "recovery_vault": "D:/ExamplePrivateRecovery/Granada",
  "recovery_profile_id": "0123456789abcdef0123456789abcdef"
}
```
The vault must already exist, be private, and not overlap checkout, state or worktrees. Generate a distinct stable lowercase 32-hex profile identity for each profile (e.g. Python uuid.uuid4().hex); keep it with the durable config, not in cache. Never reuse an example identity for real data. An explicitly selected missing config fails instead of silently migrating. Existing profiles without recovery_vault remain unchanged; legacy migration and default adoption are not certified.

## Offline commands (synthetic profile)

Use an explicit absolute config file:
```text
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery checkpoint
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery list
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery preview --generation GENERATION_FILENAME
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery export --generation GENERATION_FILENAME --destination PRIVATE_EXPORT_DIRECTORY
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery restore-review --generation GENERATION_FILENAME --destination NEW_PRIVATE_REVIEW_DIRECTORY
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery import-review --archive EXPORTED_GENERATION_FILE --destination NEW_PRIVATE_REVIEW_DIRECTORY
```
Preview reports matching/changed/missing/unreadable members, never overwrites a newer primary. Checkpoints are attempted after successful mutating ledger CLI operations with a configured vault. If the mutation already committed but checkpoint fails, CLI returns 2 and explicitly warns **do not replay**. Resolve the checkpoint condition separately; an uncommitted promotion still uses ledger promotion-status/recover-promotion. No automatic checkpoint when an unresolved runtime or secret-bearing record cannot be proved safe. A completely lost vault can be recovered into review from an independent export only if the stable profile identity is preserved.

## Verification and retention

- Engine guard → ledger → queue → control → vault lock order; two matching reads of the bounded core inventory, existing schema validators and full bridge validation. No lock removal or runtime takeover.
- At most 512 members, 24 MB raw aggregate, 34 MB encoded generation; 16 MB per member. Manifest includes product/schema/profile/generation and SHA-256 per member plus whole manifest digest; not an authenticity signature.
- Exclusive same-filesystem temporary staging, flush/fsync, atomic hard-link publication without overwrite and reread verification. Requires a filesystem supporting local hard links. Rotate only after verified publication; at most three normal generations. If process exits after publication but before retention, the exact current primary must equal the latest valid generation before reconciling a fourth. Corrupt older generations and staging remnants are preserved, not silently removed.
- Previously captured files cannot disappear into defaults. Ledger revision rollback/equal-revision divergence and missing or changed task identities hold; a newer valid primary is never overwritten from an older backup. Configuration/backup directory deletion together, malicious tampering, disk failure and physical power loss are not certified by these checks.
- Restore always creates a new review directory with quarantine marker before any state bytes, verifies each written member, and keeps marker after success or interruption. The configured state resolver rejects the review directory and descendants. Manual removal/moving bytes is not authorization; no active restore, claim release, requeue or action replay is implemented.

## QA scope and remaining acceptance

Disposable fixtures exercise cache-only deletion, exact roundtrip, missing/corrupt primary and backup, invalid schema/product/profile/digests/member paths, interrupted publication/restore/retention, failed checkpoint after committed mutation, and ledger/queue promotion recovery. Exact CI and progress are recorded in [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md). No actual owner data, installed update/reinstall, complete supervisor/runtime journal backup, provider exit, physical Windows ACL, power-loss, or live-state restore acceptance. Issue #4 remains open; no production or release.

## Managed private profile continuation (candidate, 2026-12-09)

The previous opt-in recovery vault remains supported for compatibility. The new managed profile is an explicit offline storage mode, not a runtime cutover or automatic migration. Choose stable owner-private data storage (Windows LocalAppData or Linux XDG_STATE_HOME / ~/.local/state) outside the checkout, installer, downloads and cache. Choose a separate vault, preferably another physical device. Both destination and vault must be new absolute paths with existing parents, disjoint from checkout, legacy state and worktrees. Windows uses inherited ACLs; POSIX checks private directory permissions. No cloud or extra subscription.

### Fresh profile (only if the selected legacy inventory is empty)

```text
python -B tools/granada.py --root REPO state-recovery profile-create --destination NEW_PRIVATE_PROFILE --vault NEW_PRIVATE_VAULT
python -B tools/granada.py --root REPO --config NEW_PRIVATE_PROFILE/config.json state-recovery profile-status
```

The implementation refuses an existing legacy inventory rather than resetting it. It creates an initialization quarantine marker before data, initializes the ledger and queue, verifies an initial generation, writes matching state/vault bindings and a vault anchor to the exact generation digest, then writes a separate explicit config. A partial initialization remains quarantined; an existing destination is never overwritten. It does not change the default config or switch any current process. The managed profile configuration disables all providers and publication, ignores the legacy lab environment override, and denies runtime/control/lease-token operations. Normal legacy API and fixtures retain their existing behavior.

Location-bound bindings protect against opening a managed directory with legacy settings or pointing the same identity at a copied state. The anchor binds a complete verified generation, not merely the presence of a directory. Missing or changed anchor, missing latest anchored archive, lost bindings or corrupt archive require review, never automatic empty initialization. A successfully published newer generation may exist after interrupted anchoring; checkpoint reconciliation verifies both inventories before moving the anchor. Rotation occurs only after anchor publication. This is accidental-loss protection and local integrity evidence, not an authenticity signature or protection against arbitrary deletion of every copy.

### Mutation and recovery lifecycle

Managed ledger CLI writes serialize the mutation plus its automatic checkpoint under a profile-operation guard. The normal checkpoint lock order remains engine → ledger → queue → control → vault. Before new mutations, current core inventory must match the newest fully verified anchored checkpoint. If the process exits after the ledger commit, or a checkpoint returns exit 2, **do not replay the committed mutation**. Inspect:

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery profile-status
python -B tools/granada.py --config PROFILE_CONFIG state-recovery checkpoint
python -B tools/granada.py --config PROFILE_CONFIG ledger promotion-status
python -B tools/granada.py --config PROFILE_CONFIG ledger recover-promotion
```

Use promotion recovery only when the existing transaction classifier permits it; it does not dispatch. Unknown durable records block managed checkpoint and new mutation rather than being silently excluded. Recognized credential-shaped fields are rejected before managed ledger/queue/promotion writes; this is not a universal secret scanner. Manual execution leases are not allowed in this offline profile. No external action replay.

Status meanings: `baseline_only` means one valid initial generation, not full redundancy; `protected` means at least two verified generations and current matching anchored core; `checkpoint_pending` means state/anchor changed and requires explicit checkpoint; `promotion_pending`, `retention_review_required`, `inventory_review_required`, `runtime_review_required` and `recovery_required` are holds. CLI profile-status returns 0 for baseline/current and 2 for holds or non-managed; inspect the redundancy flag independently. All reported permissions for dispatch/activation remain false.

### Existing profiles and migration review

```text
python -B tools/granada.py --root REPO --config LEGACY_CONFIG state-recovery migration-preview
python -B tools/granada.py --root REPO --config LEGACY_CONFIG state-recovery migration-stage --expected-digest SOURCE_DIGEST --destination NEW_PRIVATE_REVIEW
```

Preview reads a bounded core twice, reports the digest, schema versions and unclassified count without revealing file contents. Stage locks the old writer domains and rechecks the exact digest. Unknown/unclassified records, unsafe paths, unresolved engine/promotion or secret-bearing data hold. Source operational bytes stay unchanged (OS lock/guard files may be created); no provider config or secrets are copied. Raw records are in the quarantined data directory. For queue v1, normalized/queue.json is a separate validated v2 projection, retaining raw v1 exactly. Unsupported newer formats are refused; interruption before the projection or source recheck leaves the review incomplete. There is no automatic activation, destructive migration, or authority/claim transfer.

### Read-only monitor

```text
python -B tools/granada_dashboard.py --orca-root ORCA_ROOT --recovery-config ABSOLUTE_PROFILE_CONFIG --no-browser
```

The startup-selected configuration supplies status and generation counts only; HTTP query values cannot select a profile, and quarantined or managed profiles are not admitted to legacy campaign controls. A bounded 15-second server-side observation cache is timestamped and labeled historical, not permission. No raw paths, task IDs, archive digests, payloads, provider credentials or control activation are exposed.

### Remaining acceptance

No owner profile was created or migrated. Current implementation is explicitly selected, offline and restricted to core durable records. Complete runtime/supervisor inventory coverage, activation/cutover and rollback authority, installer/reinstall and uninstall behavior, independent physical Windows ACL, power-loss and actual lab acceptance remain pending. No release, live worker, or production authorization. See [project progress](PROJECT_PROGRESS.md) for exact CI.

## Coordination journal continuity and external review (candidate, 2026-12-09)

The existing core vault now includes the following fixed local names, when present in the configured state directory. These are **historical evidence**, not an authority ledger or live worker census. No native Orca request, claim mutation, process launch, release or worker replay is made by recovery.

| Durable class | Writer / reader | Per-file bound and validation |
|---|---|---|
| Cluster attempts and active intent | cluster_cycle.Journal / cluster_review / coordination_status | cluster-journal.json, 2 MB; strict unique JSON, ordered attempt/history identity, active phase and released handoff identity |
| Supervisor fixture intent, quota holds and settlement history | supervisor_cycle.tick / supervisor_cycle.validate | supervisor-cycle.json, 2 MB; validated intent and settlement chronology |
| Standalone request observation | orca_request_watch.watch / validate | request-watch.json, 128 KB; bounded observation sequence, selector/dispatch digest, irreversible completion/exit/quarantine markers |
| Multi-request observation | orca_campaign_watch.run / validate | request-campaign.json, 32 KB; request-slot-1.json through request-slot-3.json, 128 KB each; fingerprint, cursor, counters and sample checkpoint ownership |

When checkpointing, existing engine → ledger → queue → control guards are followed by the real cluster recovery lock, supervisor lock, campaign guard, individual watch/slot guards, then vault lock. Acquisition of these additional runtime guards is nonblocking. Guard files remain as OS synchronization primitives; stale ownership markers remain untouched and block checkpoint instead of being mistaken for a worker exit. The fixed journal inventory is reread under these locks. No arbitrary manifests, private selectors, provider credentials, claims or live worktree content is copied. The validated campaign inflight token is a random local sample nonce, **not** an authentication/lease token; only this specific field is excluded from the generic secret scan. The private identity salt and hashes are retained byte-exactly in the owner-private vault, not published in status. Unknown formats/names are not certified; ordinary credential-shaped content is rejected. This is not a universal secret detector.

Cross-journal validation refuses missing or extra slots, an unowned advanced sample, mismatched slot state or missing inflight baseline. A one-step advanced journal whose nonce and retained prefix match the persisted inflight sample may be preserved as an interrupted observation, but no replay or reconciliation of that sample is executed by backup. Across generations, cluster attempts and settled history cannot disappear, active identity and phase cannot regress, supervisor quota/exclusion/settlement evidence cannot disappear, and watch/campaign counters, overlapping observation rows, identity digests and irreversible exit/quarantine flags cannot regress. The shared watch reader now reconstructs request completion transitions and refuses a correlated regression without quarantine. Generation continuity accepts an exact overlapping suffix or adjacent retained tick ranges with monotonic time; an unobserved tick gap, earlier adjacent timestamp, or later unquarantined request regression holds checkpoint and preserves the old generation. Checkpoint before more than 24 observations have advanced between retained generations (including individual campaign slots); no automatic repair or activation is authorized. A structurally valid old archive is not proof of a live claim or verified worker exit.

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-status
python -B tools/granada.py --config PROFILE_CONFIG state-recovery checkpoint
python -B tools/granada.py --config PROFILE_CONFIG state-recovery preview --generation GENERATION_FILENAME
python -B tools/granada.py --config PROFILE_CONFIG state-recovery restore-review --generation GENERATION_FILENAME --destination NEW_PRIVATE_REVIEW_DIRECTORY
```

Runtime-status is a read-only count/status projection; it compares against the latest available validated profile generation when configured. Missing/malformed or regressed evidence, ownership markers, and outstanding or historical watch records require independent review. The exit code is 2 for absent or review-required runtime evidence and 0 only for structurally valid historical records without outstanding observation. It does not report idle, dispatch permission or current liveness. Managed profile status reports the known runtime journal count after an exact matching checkpoint and retains a runtime review hold for outstanding intent/observations. Direct cluster/supervisor/Orca watch/campaign writer entrypoints refuse managed, initialization-quarantined and restored review paths before effects. This restriction does not authenticate manually copied bytes outside those paths. Existing hold remains binding.

### Standalone external coordination folder (review only)

Orca campaign journals may live outside the configured state folder. The operator may explicitly select an existing absolute owner-private source directory disjoint from checkout, primary state and worktrees. No automatic search or host invocation.

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-preview --source ABSOLUTE_PRIVATE_SOURCE
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-stage --source ABSOLUTE_PRIVATE_SOURCE --expected-digest SOURCE_DIGEST --destination NEW_PRIVATE_REVIEW_DIRECTORY
```

Preview computes a digest over exact known member hashes and the list of unclassified names (names/contents not printed). Stage locks original writer domains, rechecks the digest, writes only validated known members under a new quarantine marker, verifies their bytes, rechecks source and finalizes the review marker. Unknown entries are never read or copied; the output explicitly says partial_review_ready when excluded entries exist. Source operational bytes are unchanged, though OS guard files may be created. A source change, malformed member, stale ownership marker, unsafe/overlapping path or existing destination holds. The staged directory is not an active profile or a new independent automatic vault. For co-located known members the existing generation/retention mechanism is used, not a second backup implementation. Older readers may reject archives containing newly recognized members rather than silently drop them.

### Remaining limits

Coverage is fixed-name evidence only. External staging is an explicit offline review, not automatic ongoing backup of arbitrary external journals. Active-state restoration, authority transfer/retirement, independent process-tree exit proof, full provider/runtime inventory, installed update/reinstall and actual physical Windows ACL/power-loss/host recovery remain unaccepted. No owner data changed. The exact candidate test matrix is separately recorded in project progress. Issue #4 remains open.

## Registered external runtime sources and checkpoint series (candidate, 2026-12-09)

This extends the existing managed offline profile and vault rather than introducing a new authority, ledger or backup repository. A standalone journal folder can now participate in the same bounded generations when explicitly registered. No automatic discovery of owner folders or activation. The earlier external preview/stage remains an independent quarantined review path.

### 1. Review and register a private source

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-source-plan --source ABSOLUTE_PRIVATE_SOURCE
```

The command is read-only: returns a new random source_id, initial_digest, count and partial inventory review information; it does not write config or register itself. After explicit operator review, add one descriptor to the managed profile's **private local** config. Example placeholders (not real data):

```json
{
  "external_recovery_sources": [
    {
      "id": "0123456789abcdef0123456789abcdef",
      "path": "ABSOLUTE_PRIVATE_SOURCE",
      "initial_digest": "64 lowercase hex characters from plan"
    }
  ]
}
```

Use the actual absolute source path and plan-generated identity/digest. Do not commit the local config. At most three sources, disjoint from each other, checkout, state, worktree root and vault. POSIX owner-private directory permissions required; Windows inherited ACLs still require physical verification. Symlink and junction path components are rejected for registered sources. The initial checkpoint must match the exact planned digest; if evidence changed, review again before the first successful checkpoint. No reset or replacement of a previously archived descriptor by omitting, renaming, or rebinding it.

Fixed recognized journals are stored byte-exactly under `external/<source_id>/<journal>` in the same generation manifest. `source.json` binds the group ID, initial review digest and location hash; `inventory.json` records bounded count and digest of excluded **names**, not names or contents. Group membership is validated independently: no arbitrary nested paths, duplicate locations, cross-group slots or missing metadata. The config path stays private; the location digest is integrity evidence, not a secret or anonymity guarantee. Only the explicitly validated sample nonce is exempt from generic credential scan. Unrecognized names, manifests, selectors, credentials, worktrees and raw provider inputs are never read as archive members. Changes in excluded-name inventory are recorded, not certified as complete coverage.

### 2. Checkpoint continuity

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery checkpoint
python -B tools/granada.py --config PROFILE_CONFIG state-recovery checkpoint-series --samples 4 --interval 30
python -B tools/granada.py --config PROFILE_CONFIG state-recovery profile-status
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-status
```

An ordinary checkpoint (including existing automatic ledger checkpoints) incorporates registered sources. The explicit foreground series samples automatically for 1..12 iterations with 15..300 seconds between samples, at most one series per vault and one profile operation per sample. The CLI rechecks the original configuration before each sample. It exits after the bounded series or the first hold; no indefinite polling, automatic retry, scheduler installation, provider probe or worker launch. A new invocation is an operator decision. On ambiguity `series_held` is exit 2; the completed count refers to successfully returned checkpoints, not necessarily all effects of an interrupted write.

The lock order is engine → ledger → queue → control → local runtime guards → registered runtime guards (stable source-ID order) → vault. Existing runtime writers use those guard files. Busy guards, stale ownership markers, missing known source records, source rebinding, rollback of history, invalid inputs or changed first digest hold; no deletion of prior good generation. A previously backed-up campaign inflight nonce must be accounted for by a preserved exact slot sample or a matching sample row in a later journal. If the sample has already fallen out of retained history without an earlier archived proof, require independent review. Counter increases alone are insufficient. A changed CLI configuration stops a running series rather than adopting new source scope. This is a bounded cooperative-writer model, not a guarantee against arbitrary external filesystem modification between reads.

Managed profile/dashboard status shows known external source and journal counts and excluded count. `external_inventory_review_required` indicates partial external coverage even if known bytes match. Runtime observation/intent continues to require independent review even with a current checkpoint. No raw path, selector, task ID or credential is displayed. The monitor remains read-only.

### 3. Independent recovery verification

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery export --generation GENERATION_FILENAME --destination EXISTING_PRIVATE_EXPORT_DIRECTORY
python -B tools/granada.py --config PROFILE_CONFIG state-recovery import-review --archive EXPORTED_GENERATION --destination NEW_PRIVATE_REVIEW
python -B tools/granada.py --config PROFILE_CONFIG state-recovery review-verify --archive EXPORTED_GENERATION --destination NEW_PRIVATE_REVIEW
```

Alternatively use `review-verify --generation GENERATION_FILENAME --destination EXISTING_REVIEW` for a generation in the original vault. Verification checks the complete quarantine marker and bounded exact membership/byte hashes twice, including external group directories. Missing, extra, changed, unreadable or unsafe members, mismatched/incomplete marker or changing inventory hold; success `review_bytes_verified` means the included bytes match the verified archive, not authenticity, complete source coverage or activation. Independent export/import/review can be used even when original vault and external source are unavailable, using the original private profile identity. No changes to source or restored bytes. Restore paths cannot overlap registered originals. Do not remove quarantine markers to activate state.

### 4. Historical authority review

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-authority-review --generation GENERATION_FILENAME --master-checkout ABSOLUTE_LOCAL_MASTER_CHECKOUT --master-sha FULL_40_HEX_SHA
```

This reads only local immutable Git objects (restricted local Git commands, bounded claim/handoff blobs, no network or checkout) and the selected verified generation. Cluster outstanding records, including external groups, are compared with the selected historical claims, original claim commit ancestry, matching owner/repository/branch/contract evidence and unique archived closure/handoff. Results are aggregate categories such as matching_claim_historical, conflicting_claim, closure_structure_matches or review-required. No raw task/owner/branch output. Supervisor pending rows and watch records require separate independent review because fixture intent or hashed observation does not bind live authority. Always `fresh_fetch:false`, `authority_authenticity_verified:false`, `exit_confirmed:false`, `dispatch_allowed:false`, `claim_mutation_allowed:false`, `activation_allowed:false`. A matching historical structure cannot retire a live claim or prove worker exit. Current remote authority still requires the separately reviewed live protocol.

### Paired closure, terminal history and independent authority review

The shared reconciliation predicate requires the reservation's original claim and handoff documents, immutable claim metadata, a unique archived closure with the same handoff ID and role, exact closure/handoff chronology, and retention of both history prefixes. Missing or pruned histories and legacy incomplete closure records require independent review; no reset or retry. Actual current authority still needs the live bookended protocol and independently confirmed process-tree exit.

Terminal archived cluster rows are reviewed at their recorded handoff SHA, with claim ancestry and retention at the selected master descendant. Newer handoffs may supersede latest without erasing the older pair. A newly reserved repository is explicitly distinguished; it never authorizes replay. Review pages at most 16 terminal rows, with bounded cache. `terminal_total`, `terminal_reviewed`, `next_history_offset` and `complete_history_review` describe inspection coverage, not acceptance. Use the same master SHA and the returned archive SHA256 for each subsequent page.

```text
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-authority-review --archive ABSOLUTE_INDEPENDENT_ARCHIVE --archive-sha256 REVIEWED_ARCHIVE_DIGEST --master-checkout ABSOLUTE_LOCAL_MASTER_CHECKOUT --master-sha FULL_40_HEX_SHA
python -B tools/granada.py --config PROFILE_CONFIG state-recovery runtime-authority-review --generation GENERATION_FILENAME --archive-sha256 REVIEWED_ARCHIVE_DIGEST --history-offset NEXT_OFFSET --history-limit 16 --master-checkout ABSOLUTE_LOCAL_MASTER_CHECKOUT --master-sha FULL_40_HEX_SHA
```

Ordinary `export` returns the archive SHA256; retain it independently. Independent archive review requires the original private profile identity, disjoint owner-private source and expected SHA256, rejects path indirection and rechecks exact bytes after review. Neither historical review nor an exported digest authenticates the current master or confirms physical exit. `cross_inventory` counts duplicate task IDs, overlapping case-insensitive active repositories and active/terminal overlaps across local and external journal groups. Checkpoint preserves conflicting bytes; profile-status and runtime-status report review-required, and managed writes hold. Duplicated evidence does not prove duplicate worker processes. No paths or private IDs returned.

### Remaining gates

No actual source registration, foreground backup series, physical disk loss, owner configuration edit, runtime execution, remote claim, migration cutover or active restore was performed on owner equipment. CI fixtures include disposable Git histories and process interruption before anchor publication. No automatic OS scheduler installed. Managed profile remains offline and providers disabled. Coverage stays fixed to supported journal names and approved scope; arbitrary runtime/provider/worktree records, source retirement/relocation with live authority, actual host/process-tree exit, physical ACL/power loss and installed update/reinstall remain independent acceptance gates. The issue remains open.

## Durable single-shot checkpoint schedule (2026-12-09 candidate)

This is offline data protection, not an engine/worker scheduler. No background process, Task Scheduler registration, activation, provider, remote claim, real app campaign or automatic retry is initiated. A future OS installation requires independent owner authorization, actual Windows validation and the applicable product hold review.

### Inventory and transaction boundary

| Record | Writer / reader and location | Recovery handling |
|---|---|---|
| Schedule intent and latest receipt | checkpoint_schedule.py, private vault/.checkpoint-schedule.json | strict bounded schema, private immutable config digest, last observed UTC time, next eligible slot, pending baseline generation/digest and receipt; atomically replaced; one schedule per managed vault |
| Immutable schedule binding | checkpoint_schedule.py, state_dir/.checkpoint-schedule-binding.json | exact plan ID, product/profile, config hash, interval and creation time; included in verified archive inventory, immutable across generations |
| Schedule OS synchronization guard | vault/.checkpoint-schedule.lock | nonblocking exclusive OS guard, not durable execution evidence; never delete as recovery |
| Windows candidate definition | windows_checkpoint_task.py, explicitly chosen new private XML file outside checkout/state/worktrees/vault/registered sources | no overwrite; exact bytes/SHA-256 comparison, no OS import/registration; local path and user SID are private and must never be published |

The state-side binding is written before the vault plan record, then included in an initial verified checkpoint. Both copies of immutable identity must match; loss or incomplete creation holds. If both copies disappear, an archived binding prevents a new schedule from being initialized over it. No reset, source relocation or reconfiguration command is provided. Config changes require separate independent migration review. The mutable intent/receipt record is deliberately not recursively included in each generation (a checkpoint cannot contain its own final receipt). Ordinary generation export contains the immutable binding, not the mutable schedule/receipt. Explicit schedule metadata export is separate and includes selected retained generations. Never initialize over lost evidence or activate a restored schedule.

Lock order: schedule guard → profile operation guard → existing engine/ledger/queue/control/runtime/external writer guards → vault. The ordinary checkpoint uses the existing shared guard path and does not acquire a nested schedule lock; under vault guard it checks the schedule binding and protects the exact pending baseline against rotation. An unresolved baseline cannot be pruned even by a manual checkpoint; bounded retention holds before publication instead of dropping evidence. An operator may perform an ordinary checkpoint to establish the missing first binding or repair an existing interrupted anchor when the existing rules permit; never interpret this as proof of scheduled execution. Managed ledger CLI mutation holds on invalid schedule, pending intent or clock regression.

### Explicit private local candidate workflow

All commands below are development/offline commands, not authorization to run them on owner equipment now. Use a fixture or later independently approved managed profile with providers disabled.

```text
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-create --interval-minutes 30
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-status
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-tick --schedule-id SCHEDULE_ID
```

Creation validates the existing managed profile, records one immutable plan, and checkpoints its identity; returns the local schedule ID. Interval is 15..1440 minutes, fixed UTC cadence from creation. A tick before the next due slot makes no checkpoint or receipt change; a late tick handles at most one current checkpoint and advances to the next original cadence slot after completion. No replay/catch-up loop. A backwards clock holds; missed intervals are not silently counted as backups. An explicit absolute config is required, reread before intent and receipt. The current verified generation must include the binding, and a retained receipt archive must match its recorded hash. Legitimate rotation can remove a previously successful receipt archive, so the receipt is historical, not a guarantee that that generation remains available.

At due time the intent (time and exact previously anchored generation/hash) is published to the witness and primary, then sealed and verified before a checkpoint. Interrupted or divergent publication holds. On normal return, the resulting anchored generation is independently decoded and receipt published with kind checkpoint_returned. If a process exits or storage/config changes before receipt, preserve pending evidence; the next tick refuses replay. No unbounded wait or automatic catch-up. Failure after a receipt write can leave a completed record despite an error response; inspect status, never repeat a call blindly.

### Pending review and reconciliation

```text
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-review --schedule-id SCHEDULE_ID
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-reconcile --schedule-id SCHEDULE_ID --generation EXACT_GENERATION --archive-sha256 REVIEWED_DIGEST
```

Review holds all existing writer domains while checking the preserved baseline digest, latest anchor, all retained generation schemas, inter-generation continuity, full known current inventory and exact repeated primary/external bytes. It returns the local generation and hash for explicit review; no record or archive write (guard files can be created). Reconcile repeats those checks and requires exact selected generation/hash. Receipt kind reconciled_existing acknowledges that an existing snapshot is current; scheduled_run_proven remains false. Even when the existing snapshot is the original baseline, no scheduled execution is invented. No checkpoint/worker/provider/claim is replayed. Missing or changed baseline, partial binding, lost metadata, invalid config, unanchored newest or changed primary holds. No automated repair of ambiguous state.

### Redundant metadata and independent export (offline)

The state-side `.checkpoint-schedule-witness.json` and vault `.checkpoint-schedule.json` must match the vault `.checkpoint-schedule-seal.json` before the next scheduled effect. Witness, primary and seal are separate atomic publications; partial publication is not silently repaired. A missing primary can be reviewed and explicitly recovered only when surviving evidence, profile identity, anchor and any pending baseline match. Never overwrite an existing primary, infer execution or replay an unresolved intent. Legacy records lacking witness/seal require independent migration review.

```text
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-metadata-review --schedule-id SCHEDULE_ID
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-metadata-recover --schedule-id SCHEDULE_ID --generation EXACT_GENERATION --archive-sha256 REVIEWED_ARCHIVE --record-sha256 REVIEWED_RECORD
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-metadata-export --schedule-id SCHEDULE_ID --destination NEW_PRIVATE_DIRECTORY
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-metadata-verify --destination EXISTING_PRIVATE_DIRECTORY --export-sha256 REVIEWED_EXPORT_DIGEST
```

The independent bundle has an exact `schedule-metadata.json` digest and at most three selected retained archives (anchor, pending baseline, receipt generation if retained). No overwrite, path indirection or incomplete-manifest acceptance. Verification is historical and can work without the original state or vault, but requires original profile configuration identity and independently retained expected export digest. Pruned receipt evidence is not reconstructed. No active restore or scheduler activation. The dashboard exposes redacted `metadata_status` diagnostics only; no paths, secrets or repair controls.

### Disabled Windows definition (review only)

```text
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-windows-plan --schedule-id SCHEDULE_ID --pythonw ABSOLUTE_PYTHONW_EXE --user-sid REVIEWED_USER_SID --destination NEW_PRIVATE_TASK_XML
python -B tools/granada.py --config ABSOLUTE_PRIVATE_CONFIG state-recovery schedule-windows-verify --schedule-id SCHEDULE_ID --pythonw ABSOLUTE_PYTHONW_EXE --user-sid REVIEWED_USER_SID --destination EXISTING_PRIVATE_TASK_XML
```

Windows-only file export; pure renderer has cross-platform fixtures. The [Microsoft Task Scheduler schema](https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-schema) is the basis for a single disabled TimeTrigger and disabled task setting, IgnoreNew instance policy, no catch-up, no on-demand start, no restart-on-failure, bounded 10-minute execution, no wake, battery stop, InteractiveToken/LeastPrivilege principal and one absolute pythonw.exe Exec action. The script arguments are isolated Python (-I -B), exact local Granada entrypoint/root/config and schedule-tick ID, no shell. Local path restrictions exclude UNC, environment expansion, traversal, device names, symlink/junction paths and built-in/system SID forms. User SID syntax is checked, not OS account identity. Output is UTF-16 XML, new private file only, read-back byte equality; verification recomputes expected disabled bytes and rejects changes. No schtasks, PowerShell, COM registration, OS task activation, or task execution is performed. Do not register/enable this candidate under the current hold. No operating-system import compatibility, ACL, installed interpreter authenticity or physical console behavior has been accepted. The candidate points to the reviewed local checkout, not an immutable signed executable; re-review after any code/config/host change.

### Status and remaining limitations

Profile-status and dashboard project a historical schedule state, interval, next eligibility and receipt kind without source paths, ID, digest or task SID. A byte-current checkpoint may still have an unresolved scheduled intent. No dashboard action is added. scheduler_installed:false and os_registration_verified:false describe this tool's non-installing/no-OS-verification contract, not a census of existing operating-system tasks. No actual scheduler run is inferred from due time.

CI includes actual disposable process exit after checkpoint and before receipt, independent explicit reconciliation, missed interval and fixed-cadence tests, a real isolated Python CLI process, pending baseline retention, identity loss/tamper, disabled XML structure and Windows-only private file export fixture. No actual Task Scheduler registration, owner machine, physical ACL/power-loss/update/reinstall, user SID authentication, live authority, Orca execution or active state restoration. Rollback of primary/witness while the current seal survives is detected. Complete rollback/loss of all copies and physical durability remain unproved; legacy migration and existing corrupt/divergent primary repair remain held. Issue #4 and the production hold remain open.

CI recurrence note: the first complete 667-case matrix passed three environments but the Windows 3.12 bound-watch positive fixture reused an old observation timestamp. The fixture now generates fresh observations inside each callback; an explicit cross-second negative regression preserves the strict existing freshness window. This is test harness prevention, not proof of live Orca freshness or runtime acceptance.

## Windows process cohort and origin (2026-12-09)

The fixed runtime inventory now recognizes `process-cohort.json` and `process-cohort-origin.json`, serialized under `process-cohort.json.lock`. Anchor publication precedes the journal, with no-clobber initialization. A missing primary cannot be reinitialized while origin survives; a lost origin is held. A previously archived missing/rolled-back journal holds the generation; origin-only first observation remains quarantined evidence. Export/import and historical review preserve included bytes and report only aggregates. Complete-copy rollback and physical recovery remain unaccepted. See [process continuity](PROCESS_COHORT.md).

## Cohort latest witness and independent review recovery (2026-12-09)

The registered runtime inventory includes the fixed `process-cohort-witness.json` under the same writer lock. An interrupted witness-ahead pair can be preserved; previously archived members and history cannot disappear/regress. Exact independent review bundles support verification after source loss, comparison against later evidence and explicit primary repair of a missing or strict-prefix journal. Missing origin or witness may be recreated only from exact reference bytes with both surviving files matched; legacy sources without such reference remain held. Restored review and managed state cannot be repaired or consumed as live sources. See [process continuity](PROCESS_COHORT.md).

## Campaign sample and committed-slot integrity (2026-12-09)

Managed and registered external recovery inventories validate exact current sample seals and the campaign's committed slot digest, and preserve the prior identity and completion anchors across an interrupted sample. A prior inflight checkpoint cannot be advanced by a nonce alone: baseline, retained prefix, sealed sample and prior anchors must be consistent. Missing or altered anchors, same-tick replacement and legacy unproven advanced samples hold managed checkpointing; retained earlier generations remain unchanged. Redacted projection distinguishes anchored and legacy slot counts. The seal is not a signature and cannot authenticate coordinated rewriting of every local copy; an independently retained later generation and actual Windows durability acceptance remain necessary. The disposable child fixture exits after slot publication, before summary settlement; independent review and restart exercise this boundary without a real Orca worker.

## Independent archive identity and committed review inventory (2026-12-09)

Recovery import and independent review verification now accept `--archive-sha256` from a separately retained export receipt. The expected digest checks the exact archive bytes before any quarantine writes; a structurally valid regenerated manifest does not satisfy a different retained SHA. Newly created restore/import markers bind the actual archive digest and explicitly label whether an external digest was checked. Legacy unbound markers require the external expected digest to verify; an explicit contradictory marker never passes. Review creation checks all restored files and the exact archive again before publishing review_ready, and independent verification checks both the archive and the full bounded directory inventory. Aliased restored file hardlinks and path indirection are refused. Interrupted or changed inventory remains incomplete and cannot activate. These checks are cooperative filesystem evidence, not signed authenticity, physical ACL proof or a live restore permission.

## Retained control FIFO and progress continuity

Recovery generation continuity now requires queue terminal states and attempt counters not to regress, prior control receipts to retain an exact overlapping suffix and pending requests to remain FIFO or have exact acknowledgements, and the progress JSONL to retain its complete byte prefix. An exhausted control history with no overlap is an explicit review hold, never inferred settlement. Protected control/progress readers and append paths check the retained generation before effects; a torn progress journal is not extended. The recovery-configured progress writer and checkpoint/migration share a nonblocking OS guard, and JSONL writes are size-bounded, flushed and fsynced. No automatic truncation, requeue, restoration or release. This is cooperative file-lock/prefix evidence; physical loss and arbitrary coordinated rewriting remain unaccepted.

## Independently retained generation fence and complete vault chain

```powershell
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery compare-reference --reference-archive PRIVATE_INDEPENDENT/generation-ID.json --reference-sha256 RETAINED_SHA256
python -B tools/granada.py --config PRIVATE_CONFIG state-recovery checkpoint --reference-archive PRIVATE_INDEPENDENT/generation-ID.json --reference-sha256 RETAINED_SHA256
```

Compare is read-only; checkpoint remains an explicitly selected offline write. A supplied reference must be outside the vault and match the independently retained SHA. Every retained generation must preserve the previous inventory/history; a same-name changed archive is refused even if its members match. A reference newer than the vault or missing/regressed history blocks publication. The reference and complete chain are checked again before anchor advancement/rotation; a change after new publication preserves all generations for review. Managed status reports a hold on invalid retained chain rather than silently dropping old evidence. The optional reference is not silently persisted or automatically applied to future checkpoints; retain it and resupply it for protected operations. Complete rollback of all local copies cannot be detected without a genuinely independently retained reference; no physical storage/ACL, authenticity, production or live recovery acceptance is implied.

The quarantine marker itself must be non-aliased, and schema/independent-check flags have exact types. Disposable subprocess crash before the ready marker and a native Windows junction fixture run with the early dedicated Windows recovery gate. Review remains nonactivating; no OS configuration or live runtime changed.

## Promotion witness continuity

The protected state inventory holds checkpointing and managed mutation if either `promotion-intent.json` or `promotion-witness.json` exists. The exact preimage-based promotion recovery command is the only supported reconciliation, under ledger then queue locks; missing primary can be reviewed from the surviving witness, while missing witness or divergent bytes remains held. No unresolved promotion bytes enter a quiescent generation. See [ledger transaction contract](LEDGER.md).

Ledger generation continuity now shares the normal persistence validator: exact durable scope, non-regressed attempts, terminal evidence, quarantined reservation, workers and retained history. A larger revision alone is not proof of progress. The snapshot compare-and-swap is source-bound and checks the full prior logical state. No live recovery, external authenticity or physical storage guarantee follows.


### Retained guard identity and final retention bookends (2026-12-09)

Blocking/nonblocking guards, the engine lifetime guard and historical recovery guard use a non-truncating file handle, reject aliased/non-regular/reparse lock paths, and compare the handle identity against the named file before granting entry. Engine release preserves the marker when guard identity differs. This protects cooperative processes against observed alias or replacement, not a malicious process modifying a protected directory after a check. Keep guard files and directory permissions intact. After archive publication and managed anchor update, the checkpoint rechecks exact primary records, the retained chain, the current anchor and an optional independently retained reference before pruning. Late disagreement preserves all generations; do not replay the task, replace state, manually delete the guard or activate a review copy. Physical Windows acceptance remains separate.


### Independent snapshot and export identity (2026-12-09)

Private JSON reads refuse aliased or disappearing records; compare same-file identity and size across path/handle, and timestamps within each source. Atomic replacement checks the previous snapshot again after staging; append checks the retained handle and byte ceiling. Archive checkpoint retires its temporary hardlink before verification, so two-name crash residue is held. Retained archives and primary checkpoint reads require single-link stable identity. Export holds both nonblocking vault guards, compares exact source and copy before returning its digest; a late mismatch preserves both without successful receipt. These cooperative checks are not physical durability or protection from arbitrary untrusted directory mutation after a bookend.


## 2026-12-10 — End-to-end recovery publication and quarantine fences

Snapshot and archive staging share a single-link, retained-handle write/read
verification. Exact staged bytes and identity are checked before publication;
a late mismatch is review evidence, never permission to retry or overwrite.
Staging cleanup only removes an unchanged known single-link temporary.
A changed, replaced or unexpected hardlink staging name stays for review.
Recovery readers (including bindings, anchors, quarantine markers and runtime
journals) now bind bytes to the actual open file and bounded size. An
unterminated progress row cannot be silently extended by a later append.
Managed anchor validation and digest come from the same archive read.
Initialization retains its marker until the new configuration, primary,
inventory, binding and archive are verified. Legacy migration rechecks the
exact source and both the byte-exact destination and the optional normalized
queue before marking the review ready; extra files or changed bytes keep
quarantine incomplete. No restored content is activated.

Limits: checks are bounded observations under cooperative writer guards,
not hostile-filesystem isolation or physical power-loss guarantees. A
publication may already be visible when a late check fails; preserve it and
reconcile independently. No new dispatch, production or release authority.

## Checkpoint schedule publication preimages (2026-12-12)

The schedule binds exact bytes of the binding, state-side witness, primary and seal before publication. Creation requires all four absent. Every member write uses the observed preimage and checks all other members before and after; intent/receipt and reconciliation retain their original snapshots through archive work. A changed or partially written copy remains review evidence, never automatic retry or repair. Existing cooperative guards remain mandatory; this is not a multi-file atomic transaction or physical durability certification.

The managed vault generation anchor is published only against the previously verified raw anchor and both binding copies; the target digest comes from the already verified generation chain. Rotation is withheld if any metadata preimage changes, including otherwise valid JSON reserialization. Bootstrap uses absent-only binding/anchor publication. No automatic repair or replay is authorized.

## Common create-only storage boundary (2026-12-12)

An initially absent snapshot or first append is published from a flushed, verified independent staging file with the existing no-overwrite link primitive. A competing empty or nonempty destination is preserved, not adopted or replaced. The returned file identity is the final single-link observation after staging retirement. Existing-file replacements and appends retain their exact-preimage and cooperative guard requirements; this does not guarantee atomic compare-and-replace of existing files against arbitrary noncooperative writers. Unsupported link publication fails closed; no silent overwrite fallback.

## Campaign sample and inventory convergence (2026-12-12)

A thrown watcher exception does not prove absence of a saved sample. Exact sealed checkpoint evidence (nonce, original baseline, retained identity, history prefix and seal) is reconstructed under the same slot writer guard and committed without another native read. Busy guard or remaining owner marker preserves the pending intent. Unsealed samples still require review. The reserved request-slot JSON namespace is checked consistently by campaign observation/review and primary/external archive collection; unknown or case-aliased slots are preserved and held, not omitted. Cooperative locks cannot prove an arbitrary external writer will not change state after return.

### Retained read descriptor boundary

All common state, archive and evidence snapshot reads acquire a raw read-only descriptor, reject a non-regular or changed single-link identity before buffering, enforce the byte bound and recheck retained and named metadata after reading. POSIX uses no-follow/nonblocking flags where available so a replacement FIFO does not wait for a peer. Windows retains native identity checks and binary mode; this is not an adversarial filesystem transaction or physical acceptance.

### Reader/writer byte budget and exact cluster preimage

Specialized journal writers now check the same serialized-byte budget as their readers before replacing evidence; recovery uses the same constants. Cohort initialization checks all file bounds before publishing the immutable origin. Cluster transitions also fence the exact retained bytes, including changes that leave the decoded JSON semantically equal. The storage layer does not trim, rotate or discard historical state to meet a bound; exhaustion is a review boundary.

### Cohort generation publication

Existing cohort sampling retains the exact origin, witness and primary bytes through the native observation. Witness-first publication and the primary successor both require their original byte preimages. A changed generation is held, including semantically equal formatting changes. A missing-primary repair publishes the retained witness bytes exactly; existing-primary repair fences its reviewed preimage. Interrupted witness-ahead generations remain reviewable, never authorization to resume work.


### Retained source generations across checkpoint and review

The primary inventory (core, sessions and fixed coordination journals) and registered external sources now retain exact file bytes, named identity, metadata, absence and directory membership through verification. Checkpoint publication rechecks that same generation before advancing an anchor and again before retention; an equal-byte replacement or new member is not silently adopted. A new immutable archive may already exist on an ambiguous return, but previous generations are preserved for reconciliation. Standalone external preview/staging and the campaign monitor use the same fixed-generation reader. This is bounded optimistic filesystem observation under existing cooperative locks, not a guarantee against arbitrary noncooperating writers or physical power loss. No activation, replay, or release is authorized.


### Interrupted checkpoint recovery plan

The managed profile status and dashboard now distinguish dirty primary state, an exact published but unanchored checkpoint, excess retention, and ambiguous retention requiring independent review. The plan exposes only aggregate counts and a fixed action, never paths, record contents, automatic retries or activation. The exact primary and vault generations are rechecked after projection. The checkpoint also retains the identity of every existing archive through publication and anchor/retention; an equal-byte replacement preserves the old copies rather than pruning them. These remain cooperative-lock/optimistic checks, not physical power-loss proof.


Independent export, import, restore and reference comparison retain the named archive generation across the operation. A same-byte replacement cannot yield a successful receipt; copies already written remain preserved and restoration remains quarantined if the source changed before completion. A pending, invalid or clock-held schedule takes precedence over the generic recovery plan. The coordination-status CLI uses the same bounded strict reader as the dashboard, never treating ambiguous bytes as a clean journal.
