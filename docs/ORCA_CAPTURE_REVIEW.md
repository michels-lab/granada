# Offline Orca capture review — 2026-12-08

Candidate layered on PR #1, independent file scope. This tool checks the
sanitized JSON emitted by the existing read-only Orca diagnostic; it never
executes Orca, starts a provider, claims tasks or changes any journal.

From the repository checkout (PowerShell or shell):

```
cd tools
python -B -m granada_engine.orca_capture_review ../capture.json
python -B -m unittest test_granada_orca_capture_review
```

Use a capture produced on the lab host by the existing diagnostic command,
not an invented report. It may contain report-local aliases; do not commit
actual machine captures to the public repo.

The reviewer checks the pinned source identity and runtime bookends, exact
command coverage/order (including optional worker-show rows), individual
command results, timestamp ordering and a five-minute capture window,
inventory warnings, and worker-liveness summaries. It prints only bounded
finding codes. It rejects missing/malformed reports and caps input size.
Exit 2 means review is needed; exit 0 only means structural checks passed.
A normal upstream capture may return review_required because task scope
remains intentionally unverified. Neither outcome authorizes dispatch or
claim mutation. A fabricated report can pass structural checks, so it
does not establish authenticity, manual session completeness, live exit,
quota entitlement, or master authority.

## Handoff

- Global verified milestones remain 4/12 (33%); no new live acceptance.
- Candidate scope: offline evidence intake, fail-closed checks, regression
  tests, operator handoff. No modifications to the existing supervisor,
  collector, runtime, claims, production hold, or release configuration.
- Validation: new exact-head CI required; physical lab capture and authority
  correlation remain open. No provider calls or schedules authorized.

### Explicit Run scope (lab follow-up)

Current captures report requested/observed bounded Run counts for task-list.
The reviewer rejects absent, malformed or partial counts, including older
captures without this evidence. A clean empty Run page is not proof of idle
workers. The independent worker-liveness finding remains a separate hold.
