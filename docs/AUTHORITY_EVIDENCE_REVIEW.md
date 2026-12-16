# Master claim evidence correlation — 2026-12-08

Offline development addition to the capture review candidate. The new
`granada_engine.authority_review.review(expected, snapshot, now=...)`
function checks a normalized, independently collected master snapshot against
an expected published claim. It never fetches, claims, releases or dispatches.

Expected fields: task_id, repository, owner, branch, claim_commit.
Snapshot fields: authority, ref, fresh_fetch, observed_at, sha, queue,
claims, registry, handoffs. The documents use the master queue v7,
claims v1, registry v2 and handoffs v1 contracts verified at
master commit cc7b0ce909a608e38f47596260de9cb1169dbe58.

Exact revision equality is intentionally restrictive. If main moves,
hold until a future trusted adapter verifies ancestry, fetches fresh
documents and reconciles the active claim. A boolean supplied by an
untrusted JSON producer is not evidence of authenticity. Even a
structural match cannot authorize dispatch, worker exit or claim mutation.

Checks include claim identity (task/repository/owner/branch), recent
heartbeat, competing repository claims (case insensitive), canonical
registry entry, ready reviewed scope, and existing handoff evidence.
Output uses fixed codes only. No raw private capture is committed.

Tests: `python -B -m unittest discover -s tools -p "test_granada_authority_review.py"`.
13 offline regression cases; exact-head CI pending at checkpoint.
Previous capture-review commit 9ee92eb passed Windows/Linux x Python
3.12/3.14 (4/4): https://github.com/michels-lab/granada/actions/runs/48136963883.
Global progress remains 4/12 (33%): actual lab capture, verified GitHub
publication, authority authenticity and dispatch integration are still open.
No production launch or release. Both PRs remain drafts.
