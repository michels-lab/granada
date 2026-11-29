# Windows console incident — operator regression evidence

Operator supplied PowerShell output from EliteBook, local 2026-11-28 21:59:54. Exact tested checkout d93be114440f24ced77cf877dfada7476928caf1. Fresh private repository clone and detached safe worktree succeeded. DNS flush required elevation but did not prevent checkout.

- test_granada_quiet_process.py: 6/6 passed in 0.099 s.
- test_granada_dashboard.py: 6/6 passed in 0.105 s.
- Windows flag policy was mocked; loopback HTTP and duplicate lock tests executed. No physical console suppression or browser acceptance proven by these tests.
- Operator previously confirmed desktop usability after ending Python. Exact incident parent/command remains unconfirmed.
- No engine, worker, or browser started by the test block. Next gate: manually start only the exact safe dashboard in an existing foreground console, open its tokenized localhost URL manually, observe desktop and stop using Ctrl+C. Do not start Orca or autonomous work yet. Preserve OpenFOAM and other unrelated processes.
