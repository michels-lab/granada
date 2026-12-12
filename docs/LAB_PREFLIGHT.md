# Lab integration preflight (development only)

Run from the Granada candidate checkout, on the lab host only:

```powershell
python -B tools/granada.py supervisor-lab-preflight --include-capture
```

To include the authoritative master observation, specify the existing dedicated
Michel-Software-Standards clone explicitly using `--master-checkout` followed
by its actual path. Do not supply a guessed path or create a new clone merely
for the diagnostic. Optional `--expected-claim` accepts a locally reviewed
claim JSON (task_id, repository, owner, branch, claim_commit). Without that
file no claim is presumed to be authorized. Existing optional `--dispatch`
selectors remain available.

The command uses the read-only Orca collector, capture review and master
bridge. It reads four Git documents by one full commit SHA with remote
bookends; a fetch that observes a different revision results in a hold.
Under the current reservation-free master contract, legacy transactions and
malformed historical reservations are advisory only: their fixed status is
retained, never reconciled or adopted. The legacy reservation-enabled capture
still refuses unresolved transactions. The shared producer/reviewer master
summary distinguishes these formats, exposes historical count only when
validated, and never treats an old claim match as current authority. Existing native
request observation uses the separate historical correlation API only after
pinning the original ancestor, retained exact claim, fresh heartbeat and
remote bookends; its result remains read-only. New legacy preparation stays
disabled. The ordinary preflight claim review never substitutes this
historical match for current authority. The fetch updates Git metadata in the chosen
clone but never checks out files, clears transactions or pushes. No task is
implicitly approved. Only aggregate task/reservation counts, revision and
fixed findings are printed from the master; `--include-capture` includes the
existing sanitized Orca report, not raw CLI responses.

To save a new UTF-8 report directly, add `--output` with a new file
path outside the repository. Existing files are never overwritten.
For example (PowerShell):

```powershell
$report = Join-Path $env:TEMP ("granada-lab-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".json")
python -B tools/granada.py supervisor-lab-preflight --include-capture --output $report
$report
```

Use the existing dedicated master clone via `--master-checkout` when available.
The report retains sanitized aliases; do not publish it to the public repo.

Exit 2 is intentional: production and dispatch remain held, even if both
observations are structurally valid. Wrong host or invalid input returns 1.
A trusted local Git clone, actual lab capture and independent review are
still required. The preflight is not a claim fence or an authenticated
dispatch receipt; a changed remote after the final bookend remains possible.
Do not commit actual captures or claim files to the public repository.

Validation: the 12 integrated fixture tests passed 4/4 at 9ac8d2c.
This checkpoint adds four real local Git integration tests and four capture
output regressions; new CI pending. Git object replacements are disabled and
Git output explicitly decoded as UTF-8. No live lab machine was accessed.
Global 4/12 (33%) unchanged; this command provides the next integration
evidence path without lifting production hold.

## Independent exported evidence review

On the lab, include the actual existing master clone and the sanitized capture. For a destination on a filesystem supporting hard links (e.g. NTFS), capture publication flushes a private temporary file and atomically links it into a new destination; existing files are never overwritten. Unsupported filesystems fail closed. An interrupted writer cannot expose a partial report at the requested path.

On any review machine (no Orca or master checkout required):

```powershell
python -B tools/granada.py supervisor-review-lab PATH_TO_REPORT.json
```

This recomputes the Orca structural review, correlates Run/task alias coverage, worker counts, and runtime receipt identity, checks the shared master summary and observation timestamps (including first native observation inside the bundle), distinguishes fresh from historical evidence, and returns a SHA-256 of the exact input bytes for handoff. The fingerprint is not authentication. Exit 2 is always intentional; no dispatch, claims, provider, or production authorization. A live worker or incomplete scope remains a blocker. Older reports lacking the new fields require recapture. Never commit private captures.


## Single combined capture including provider evidence

From the candidate checkout on the lab, select the actual existing dedicated master clone. Use a new output path outside all repos. The additional flag is opt-in; the original capture command remains supported.

```powershell
$report = Join-Path $env:TEMP ("granada-lab-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".json")
python -B tools/granada.py supervisor-lab-preflight --master-checkout "ACTUAL_MASTER_CLONE" --include-capture --include-providers --output $report
python -B tools/granada.py supervisor-review-lab $report
$report
```

This checks the same source-pinned Orca runtime identity across primary and provider observations in process, plus installed native agents, fixed loopback Ollama version/model/loaded inventory and RAM. No raw runtime ID, model digest, account, custom model name, command output or secret is exported. It cannot prove cloud entitlement, coordinator capability, actual inference, absence of manual workers or worker exit. Failed or mismatched provider inventory is explicit and independent from master observation. Both commands intentionally return 2. Do not activate any worker or scheduler. The saved bundle is not authentication; share only the sanitized report privately.

## Observation integrity and bounded transport

Native agent bookends compare IDs, names and the default assignment in memory; no names or identities are added to the exported schema. The local HTTP reader rejects ambiguous framing and truncated bodies, and interrupts a stalled connection at a fixed deadline. A depleted observation budget prevents further native calls. Offline bundles require Orca observation, provider start/end, then master observation in chronological order. Duplicate JSON keys and non-finite constants are rejected in saved evidence, authority documents and expected claim files. These remain structural checks, not authentication, dispatch or quota evidence.

### Shared provider observation deadline

The real Ollama transport inherits the capture's absolute monotonic deadline, capped by its own transport deadline. Connection setup, native calls and memory samples share the remaining budget; a late response cannot authorize a stable report. Expired budgets prevent new accesses. Producer and independent reviewer use the same offset-aware wall-clock duration contract. This does not prove provider readiness, entitlement, host idle state or execution authority.

### Independent evidence intake

`--include-providers` requires explicit `--include-capture`; incomplete combinations are rejected before native access, rather than silently exporting additional evidence. Optional expected-claim input uses the same bounded single-link snapshot reader as independent reports. Offline review rejects unknown top-level fields and contradicting supplied findings/advisories; absence of optional historical projections does not invent new authority. No raw values are echoed.

### Native receipt chronology

The primary Orca collector discards native success responses that arrive after its absolute capture deadline, including per-Run task responses. The producer and independent reviewer share offset-aware chronology validation. An invalid wall-clock window or expired monotonic budget cannot return the private runtime identity for correlation with provider observations. Previously collected sanitized partial evidence is retained; no authority is granted.

### Shared capture publication and offline review

The common export path enforces the dedicated local observer, provider and lab bundle byte limits before creating a file. All four independent capture review entrypoints compare retained bytes and named file identity across the review operation. A changed generation, including an equal-byte replacement, withholds the old verdict and fingerprint; no input is repaired. The fingerprint remains a structural commitment, not authentication or launch permission.

### Inherited observation budget

Lab and local observation use one monotonic outer window for their native and provider subcaptures; Git master reads inherit the remaining lab budget. Child budgets never extend the parent. Resolution/decoding and late subprocess returns are included. New aggregate reports carry a typed budget_exhausted marker; an exhausted observation never passes offline structural review. Historical reports without it remain readable. No guarantee of instant cancellation of a blocking OS operation or lock, and no runtime execution authority.

### Authority origin and pending-intent custody

The master and application source observers share exact origin inventory validation. A cached or fetched authority snapshot is enclosed by complete single fetch/push origin bookends. Changed or additional destinations withhold the observation without altering the checkout. Pending legacy transaction reads use the shared bounded single-link state reader; unsafe evidence is preserved for review rather than reconciled. These are optimistic observations, not a remote transaction or proof of exclusivity.

### Composed lab runtime closing receipt

When provider capture is explicitly included, a final local Orca status read closes the whole lab capture after provider and master observations. In-memory runtime ID, pinned version and process ID must all match the initial observation. Only the same ephemeral capture alias is exported. Independent review checks this closing alias against status_end and verifies chronology within the aggregate window. Current bundles missing or contradicting the closing receipt are held. Older exports are structural historical evidence; the receipt is not an authenticated process ownership proof or launch permission.


### Shared local and lab provider binding

The local observer now also closes the full capture with one local status read after provider observation. The same private, random per-capture salt binds the native status, matched provider inventory, and closing status to a report-local runtime alias. Current composed reports with a missing or different alias require review; standalone provider observations remain independent and older reports are not authenticated. The dashboard withholds both affected structural-check indicators when their underlying evidence disagrees and never displays the aliases. The local observer cannot confer lab admission. No provider execution, raw identity or production authority is introduced.
