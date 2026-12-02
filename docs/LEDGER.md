# Multi-repository task ledger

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
- **Persistence**: `ledger save` is lock-protected and merges tasks appended by
  another process instead of dropping them.

## Workers, hosts and leases

Workers register with an id, host, optional node/roles and capacity. Leasing a
ready task creates a time-bounded lease (`60`-`86400` seconds):

- a worker cannot exceed its capacity;
- a physical host accepts one active lease at a time (three-node cluster
  admission);
- a live lease cannot be stolen by another worker;
- expired leases are returned to `pending` by `ledger reap` or automatically
  before the next lease attempt;
- `renew` refreshes both lease and worker heartbeat; `release` returns the task
  to the pool without losing context.

The ledger is coordination state, not proof of correctness or release approval.

## Engine bridge

`ledger promote` mirrors dependency-ready, not-yet-queued tasks into the engine
queue with the same ids and priorities. It does not dispatch. `ledger sync`
reflects terminal queue outcomes back to the ledger exactly once and blocks
descendants of failed work. Duplicate fingerprints apply to both layers.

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
python -B tools/granada.py ledger renew --id T1 --worker w1
python -B tools/granada.py ledger release --id T1 --worker w1
python -B tools/granada.py ledger complete|fail|cancel|block --id T1 --note "..."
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
