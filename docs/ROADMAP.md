# Granada development roadmap

| Stage | Evidence/status |
|---|---|
| Distributed inference | Operator verified in previous repo |
| Python and JavaScript edits | Operator verified |
| Model rotation and repair | Operator verified |
| Multi-file edit | Operator verified, 25.027 s, 2 files |
| Real-repository campaigns | Prepared, outcome pending |
| Dashboard | Implemented, standalone regression and UI acceptance pending |
| Self-development | Prohibited: Orca/GitHub develops Granada Engine |
| Authority bridge and global worker admission | Pending; prevent conflicting claims and concurrent lab usage |
| Grok | Installed in Orca per operator; access/cost/CLI verification pending |
| Cross-review, OS isolation, release automation | Pending |

Priority: make dashboard show actual task progress, candidate diffs, and model activity; add safe pause/resume controls after authority checks. Production hold remains until all product gates pass; CI alone is not acceptance.

## Final release gates

- [ ] Exact-head offline CI on Windows and Linux (Python 3.12/3.14).
- [ ] Persistent prioritized multi-repository queue, dependency handling and verified claims bridge.
- [ ] Multi-host admission, leases, recovery and failover without duplicate work.
- [ ] Safe agent isolation, verified code changes and negative regressions; no self-targets.
- [ ] Complete operator dashboard, controls and documented error recovery.
- [ ] Independent integration and final runtime acceptance on supported machines, after CI.
- [ ] Owner-authorized stable release and explicit production cutover.

No gate is counted as complete based on historic campaign output or this checklist alone.
