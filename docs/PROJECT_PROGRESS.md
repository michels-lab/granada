# Granada - Project Progress

Finite scope: production-readiness block for the standalone engine. No merge,
release, deployment or self-development is included. Percentages count only
verified acceptance milestones; code intent is not progress.

| Field | Value |
|---|---|
| Repository | `michels-lab/granada` |
| Program | Production readiness, branch `granada/production-readiness-20261201` |
| PR | #1 (draft; no merge) |
| Progress | 11 / 12 (92%) |
| Current phase | Code, docs, local regression and exact-head CI complete; master tracker sync in progress |
| Source SHA | `918f11ae8f7e86adc1eb35ce762b23d8dbf86f3c` |
| Exact-head CI | Success: [run 46788027518](https://github.com/michels-lab/granada/actions/runs/46788027518), 4/4 jobs |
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
| 11 | Exact-head CI on Windows/Linux, Python 3.12/3.14 | 1 | Verified | [Run 46788027518](https://github.com/michels-lab/granada/actions/runs/46788027518) 4/4 green at `918f11a` |
| 12 | Master progress tracker updated with evidence | 1 | Pending | `michels-lab/Michel-Software-Standards` |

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

1. Update `michels-lab/Michel-Software-Standards` registry and master progress
   board with this repository and its evidence, without merging governed work.
2. Confirm the metadata-only follow-up commit keeps the same CI matrix green.
3. Independent integration, rendered-UI/operator acceptance and explicit owner
   authorization remain outside this block.

## Notes

Local tests use synthetic fixtures and mocks. No live provider, operator
machine, release, or production path was exercised. Historic campaign evidence
does not prove current runtime behavior.
