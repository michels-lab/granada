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
| Worker/host coordination | Local transaction/fencing correction passed 4/4 offline CI on code 4c1365b; live capacity, identity and recovery acceptance pending |
| Authority bridge and global worker admission | Pending; prevent conflicting claims and concurrent lab usage |
| Grok | Installed in Orca per operator; access/cost/CLI verification pending |
| Cross-review, OS isolation, release automation | Pending |

Priority: the lifecycle and candidate handoff/recovery flow passed 308 offline tests × 4 exact-code matrix jobs. Next: physical lab capture, authenticated Orca receipt adapter, reviewed real task contracts and no-extra-cost provider readiness; then independent runtime acceptance. No activation until final gates. See [global acceptance route](PROJECT_PROGRESS.md). Production hold remains until all product gates pass; CI alone is not acceptance.

| Deterministic supervisor | Development preview, local intent guard, provider-wide quota protection and read-only Orca diagnostics pass 4/4 offline CI at dde0934; source-pinned v1.4.286 readiness/bookends, pagination, liveness and identity diagnostics pass 4/4 at 8b7f5ae; actual lab capture, receipt normalization, readiness and unattended acceptance pending |

## Final release gates

- [ ] Exact-head native Windows offline CI (PowerShell, Python 3.12/3.14) first; Linux compatibility (Python 3.12/3.14) only after both Windows jobs pass. Neither replaces physical Windows lab acceptance.
- [ ] Persistent prioritized multi-repository queue, dependency handling and verified claims bridge (ledger and queue implemented; master authority bridge pending).
- [ ] Multi-host admission, leases, recovery and failover without duplicate work (leases and expiry implemented; live three-machine enrollment pending).
- [ ] Safe agent isolation, verified code changes and negative regressions; no self-targets.
- [ ] Complete operator dashboard, controls and documented error recovery (safe controls and recovery guidance implemented; rendered/owner acceptance pending).
- [ ] Independent integration and final runtime acceptance on supported machines, after CI.
- [ ] Owner-authorized stable release and explicit production cutover.

No gate is counted as complete based on historic campaign output or this checklist alone.
