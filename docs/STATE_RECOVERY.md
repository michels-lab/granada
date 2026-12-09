# State persistence and recovery — development candidate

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
| Other coordinator/Orca evidence | private supervisor/cluster/request journals and worktree files | not included in this bounded core snapshot; preserve originals and reconcile independently |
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
