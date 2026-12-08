# Granada dashboard

Local operations monitor. Run `python -B tools/granada_dashboard.py` from any engine checkout that contains the dashboard. The console prints a randomly tokenized loopback URL; keep it running. Ctrl+C closes only the monitor. Optional `--orca-root`, `--port` and `--no-browser`. No npm installation or paid service.

Journal reads remain read-only. The only mutation is a validated pause/resume request sent to the engine control inbox (`control.json`): the POST endpoint requires the per-process URL token, loopback Host, same-origin Origin when present, `application/json`, an allowlisted action, a known campaign and rate limiting. The dashboard never starts, stops, repairs or publishes anything. The engine consumes the request on its next cycle.

The monitor discovers the main coordinator's known state directory, pilot configurations in Orca/pilot-* and real-candidates/*/config.json. It reads queue.json, state.json, session journals and a bounded tail of progress.jsonl. Refresh every five seconds, with campaign switch, manual refresh and pause of monitoring. It shows coordinator RAM, reported reservation, model, provider, alive process indicator, task targets, verification reason, session duration, ledger summary (cross-repository tasks, ready/waiting, workers, active leases) and read-only recovery guidance for interrupted engines, orphan sessions, unconfirmed tasks and stale locks.

Read-only data is not a coherent transactional snapshot; concurrent journal updates may briefly disagree. A stale read is clearly indicated. No raw command or brief is sent to the browser. Fields such as verification errors may contain sensitive project information; do not share the local dashboard URL. Server is bound to 127.0.0.1, checks Host, requires a per-process random URL token and rejects POST. It is not designed for remote or multi-user hosting.

Limitations: no live generation tokens, remote RAM measurement, actual Git diff, or production verification claim. Authorized targets are displayed separately from verified modification evidence. Done is only the configured verification result, including syntax-only candidates. No integration with Orca's native visual shell yet.

Regression command: `python -B -m unittest discover -s tools -p test_granada_dashboard.py -v`. Synthetic tests check read-only journal behavior, omission of raw commands/briefs, path allowlist, dead workers, empty root, bounded history, recovery hints, control capabilities and the authenticated control endpoint (valid request, invalid action/content type/campaign). Browser visual acceptance remains pending.

## Coordination and continuity

The selected campaign displays a read-only panel for fixed local `cluster-journal.json` and `supervisor-cycle.json` files and the ledger quarantine count. An absent or invalid journal is unknown; even a recorded executing/empty state is not live liveness proof. The supervisor journal is synthetic-only. Candidate review and reconciliation guidance points to explicit CLI operations, never a dashboard dispatch or claim release. Production remains held. See [candidate handoff](CANDIDATE_HANDOFF.md).


### Native request watch (historical evidence only)

If the operator explicitly chooses the fixed `request-watch.json` file in the selected private campaign state directory when running the native watcher, the coordination panel reads its bounded sanitized projection. It never reads other arbitrary journals or displays salt, hashes, private request IDs, paths or raw specs. An observed exit requires independent review; quarantine means preserve the journal and do not retry. Missing or invalid journals mean unknown, not idle. No new dashboard control or runtime action is exposed. The current candidate requires exact-head CI and rendered/owner acceptance separately.


### Multi-request campaign projection

The selected private campaign state directory may contain the fixed `request-campaign.json` summary. The panel shows ordinal slots, historical states and sample counts, never native selectors, contract fingerprints or current liveness. The separate `supervisor-campaign-review` command checks private slot evidence and interrupted checkpoint recovery; the dashboard summary alone does not certify consistency or worker exit.
