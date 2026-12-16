# Granada large campaign: lifecycle, authority and continuous supervision

Development candidate only. The prior capture PR #2 was fast-forwarded into
PR #1 at 7c17044 after exact CI 4/4. Main and release remain unchanged.

## P0 lifecycle and ownership
- The engine holds a real OS guard for its lifetime, separate from the visible
  legacy PID marker. Missing marker cannot admit a second process. Corrupt
  markers are preserved, historical numeric PIDs never killed.
- Before provider spawn, journal launch intent and persist queue ownership.
  Interrupted or ambiguous dispatches block, preserving worktree and claim.
  Recovery marker survives interruption between journal and queue write.
  New sessions never automatically requeue on uncertain restart.
- Unowned process logs or missing verification cannot prove task completion.
  Failed claim closure blocks instead of reporting success or retrying.

## Authority and bounded scheduling
- Serialize master operations in one clone; separate clones use normal
  non-force push contention. Record intent before local commit and before push.
- Return exact published claim SHA, re-read pinned remote claim before executor,
  and reject if authority changes. Explicit exit confirmation is necessary
  for blocked-worker release; no release on ambiguous worker outcome.

## Persistent supervisor cycle
Run the isolated rehearsal (no credentials, GitHub, Orca, model or shell calls):

```powershell
python -B tools/granada.py supervisor-rehearsal
```

The rehearsal executes Grok proposal, confirmed synthetic quota rejection,
Antigravity fallback, accepted outstanding request, hold across subsequent
ticks, correlated settlement, and next independent task. The local cycle
journal atomically combines intent, persistent quota-group holds, exclusions
and history. An unknown receipt cannot clear a request; a stale or wrong
identity is rejected; settled work must have a correlated master handoff
and no remaining repository reservation. Shared-account or renamed-agent
quota holds persist; no automatic quota reset. The synthetic command never
writes actual engine state and never authorizes dispatch.

All outputs from this cycle are development-only. Production adapter,
authenticated receipts, live host census, independent physical tests and
explicit final release remain blocked. Local process/Git fixtures are not
real provider evidence. No new global acceptance milestone claimed.
