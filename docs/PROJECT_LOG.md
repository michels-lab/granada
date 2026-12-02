# Granada - Project Audit Log

## 2026-12-01 - Operational block: coordination, controls, tests, CI

### Change / finding
Added durable multi-repository coordination and safe operator control to the
standalone engine: locked atomic persistence, queue v2 dependencies and
semantic duplicate prevention, a priority/dependency ledger, worker and host
leases with expiry, engine control reconciliation, dashboard pause/resume and
recovery guidance, ledger CLI, docs and CI hardening.

### Evidence
- Local `python -B -m unittest discover -s tools -p "test_granada*.py"`:
  169 tests OK (baseline 147; 22 added).
- `python -B -m compileall -q tools`: OK.
- New tests: `test_granada_ledger.py`, `test_granada_control.py`; expanded
  `test_granada_dashboard.py` and `test_granada_engine.py`.
- Both PR #1 and this branch remain unmerged and unreleased.

### Impact
Granada can now coordinate cross-repository work, refuse duplicates and unsafe
dependency graphs, respect per-host admission and recover expired leases while
the production execution hold remains active. The dashboard can request only a
validated pause/resume; it cannot launch or publish.

### Action completed
Implemented and documented in `tools/granada_engine/{store,queue,ledger,control,engine,cli}.py`,
`tools/granada_dashboard.{py,html}`, `docs/LEDGER.md`, `docs/GRANADA_DASHBOARD.md`,
`docs/ROADMAP.md`, `docs/CLUSTER.md`, `README.md`, `.michelslab/project.yml`,
`MICHELS_LAB_PROJECT.md`, this log and `docs/PROJECT_PROGRESS.md`.

### Validation
Offline suite and compile green locally. Exact-head GitHub CI for the final
commit is pending at the time of this entry; see the progress file for the
verified status.

### Pending
Push final commit, confirm exact-head Windows/Linux CI on Python 3.12/3.14,
update the master project progress board, then independent integration and
rendered-UI/owner acceptance. No merge or release.

### Current status
Code and local regression complete; CI and master tracker sync pending;
production and release holds active.

### Global project progress - mandatory per Granada
- Finite scoped goal: production-readiness block of the standalone engine.
- Estimated overall completion before -> after: 58% -> 83% (10/12).
- Verified / total acceptance milestones: 10 / 12.
- Source SHA, exact-head CI, merged, release, device/owner acceptance: final
  SHA and CI pending; not merged; not released; owner acceptance pending.
- Next missing milestones and blocker: exact-head CI and master tracker sync.
- Child `docs/PROJECT_PROGRESS.md` + manifest updated: yes.
- Main `reports/PROJECT_PROGRESS.md` + JSON commit SHA: `MASTER_SYNC_BLOCKED`
  pending push of the standards synchronization branch.
