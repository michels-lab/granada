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

The old default is .michelslab/granada-engine under checkout. There is **no implicit migration** from that directory, no installer or cleanup action, and no change to the operator's machines. For a new synthetic profile or separately reviewed migration, keep the explicit config and durable state in a stable owner-private data location (Windows LocalAppData or Linux XDG_STATE_HOME/~/.local/state), not a download, cache, Temp, checkout or installation folder. Use an independent owner-selected absolute vault path, preferably a different physical device. On POSIX vault/export directories must deny group/other access; Windows inherits operator-configured ACLs and independent ACL acceptance remains pending. A same-drive backup does not protect against drive loss or arbitrary deletion. The dashboard retains its existing discovery scope; use CLI for this external profile until independently integrated.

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
