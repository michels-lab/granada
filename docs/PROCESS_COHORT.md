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
