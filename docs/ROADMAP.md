# Granada development roadmap

| Stage | Evidence/status |
|---|---|
| Distributed inference | Operator verified in previous repo |
| Python and JavaScript edits | Operator verified |
| Model rotation and repair | Operator verified |
| Multi-file edit | Operator verified, 25.027 s, 2 files |
| Real-repository campaigns | Prepared, outcome pending |
| Dashboard | Read-only journals, recovery guidance and safe pause/resume control implemented and regression-tested; visual/owner acceptance pending |
| Self-development | Prohibited: Orca/GitHub develops Granada Engine |
| Multi-repository ledger | Implemented: cross-repo tasks, priorities, dependencies, duplicate prevention, persistence and engine bridge |
| Worker/host coordination | Implemented: registration, heartbeats, capacity, host exclusivity, TTL leases and expiry reaping |
| Authority bridge and global worker admission | Pending; prevent conflicting claims and concurrent lab usage |
| Grok | Installed in Orca per operator; access/cost/CLI verification pending |
| Cross-review, OS isolation, release automation | Pending |

Priority: convert the ledger/queue bridge into the authority-checked claims path, then independent runtime acceptance. Production hold remains until all product gates pass; CI alone is not acceptance.

## Final release gates

- [ ] Exact-head offline CI on Windows and Linux (Python 3.12/3.14).
- [ ] Persistent prioritized multi-repository queue, dependency handling and verified claims bridge (ledger and queue implemented; master authority bridge pending).
- [ ] Multi-host admission, leases, recovery and failover without duplicate work (leases and expiry implemented; live three-machine enrollment pending).
- [ ] Safe agent isolation, verified code changes and negative regressions; no self-targets.
- [ ] Complete operator dashboard, controls and documented error recovery (safe controls and recovery guidance implemented; rendered/owner acceptance pending).
- [ ] Independent integration and final runtime acceptance on supported machines, after CI.
- [ ] Owner-authorized stable release and explicit production cutover.

No gate is counted as complete based on historic campaign output or this checklist alone.
