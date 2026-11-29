# Granada dashboard

Local read-only operations monitor. Run `python -B tools/granada_dashboard.py` from any engine checkout that contains the dashboard. Browser opens a randomly tokenized loopback URL; keep its console running. Ctrl+C closes only the monitor. Optional `--orca-root`, `--port` and `--no-browser`. No npm installation or paid service.

The monitor discovers the main coordinator's known state directory, pilot configurations in Orca/pilot-* and real-candidates/*/config.json. It reads queue.json, state.json, session journals and a bounded tail of progress.jsonl. Refresh every five seconds, with campaign switch, manual refresh and pause of monitoring. It shows coordinator RAM, reported reservation, model, provider, alive process indicator, task targets, verification reason and session duration. It never starts, stops, repairs or publishes tasks.

Read-only data is not a coherent transactional snapshot; concurrent journal updates may briefly disagree. A stale read is clearly indicated. No raw command or brief is sent to the browser. Fields such as verification errors may contain sensitive project information; do not share the local dashboard URL. Server is bound to 127.0.0.1, checks Host, requires a per-process random URL token and rejects POST. It is not designed for remote or multi-user hosting.

Limitations: no live generation tokens, remote RAM measurement, actual Git diff, or production verification claim. Authorized targets are displayed separately from verified modification evidence. Done is only the configured verification result, including syntax-only candidates. No integration with Orca's native visual shell yet.

Regression command: `python -B -m unittest discover -s tools -p test_granada_dashboard.py -v`. Six synthetic tests check read-only behavior, omission of raw commands/briefs, path allowlist, dead workers, empty root and bounded history. Tests and browser acceptance must be run on the coordinator; no test execution claimed by this commit.
