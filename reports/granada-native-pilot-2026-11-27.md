# Granada native Ollama pilot — 2026-11-27

Evidence source: operator's PowerShell transcript; execution was on the operator's computers, not in the GitHub connector.

Validated implementation: `6953184b91b4145f1065416fa2991afb100a76d9`.
Pilot task: `native-20261127-115635`, repository `pilot/Demo`, provider `ollama-native`, model `qwen3.5:4b`, dispatch mode `native-file`.
Remote Ollama node: laboratory computer, CPU mode. Coordinator and Python verification: EliteBook.

## Results
- 52 engine tests passed in 11.915 s.
- 3 native-worker tests passed in 0.006 s.
- One job done, zero failed, blocked, or interrupted.
- Session started 17:56:51 UTC and finished 17:57:01 UTC (10 seconds elapsed by timestamps; the session's seconds field was 0.0 and should not be used as a measurement).
- Verification passed: `python -m unittest test_stats -v`.
- Admission reported 939 MB available on the coordinator.
- Output: `stats.py` containing `average(values)` with empty-list ValueError and arithmetic mean.
- Git status showed only untracked stats.py and __pycache__/; no commit or release was reported.

## Scope and remaining work
This validates the isolated, single-new-Python-file workflow, not autonomous edits to existing applications. Source is syntax-checked, not sandboxed; verification executes generated Python. The lab slot limit is per coordinator, not a distributed lock. Native tasks require explicit opt-in and a verification command. Existing production queue items must not be automatically routed to this limited worker. Main coordinator remains paused pending reservation reconciliation and deployment validation.

Next: design explicit existing-file context and diff-based edits, enforce target boundaries and preimage checks, verify in isolated disposable execution, then exercise a multi-step synthetic task. Evaluate the other installed models separately. No commercial quota or paid service is necessary for the demonstrated native path. Do not resume tracked application tasks solely on the basis of this pilot.
