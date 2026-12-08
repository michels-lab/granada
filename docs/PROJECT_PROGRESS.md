# Granada - Project Progress

**2026-12-08 correction:** the 11/12 (92%) below is the historical scoped
block measurement, not the current overall product completion or a fresh
production-readiness verdict. A P0 concurrency audit invalidated the assumption
of fully safe reservations. A candidate transaction/fencing patch is under
review in PR #1. New exact-head CI, independent concurrency review, live
Orca/provider integration and owner acceptance are pending; do not deploy.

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
