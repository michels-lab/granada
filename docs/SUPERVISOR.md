# Deterministic supervisor (development preview)

The lab is the only execution host; the EliteBook remains a remote client
and reserve. Orca is the intended runtime. This candidate does not start
providers, create schedules, mutate master claims or launch workers.

## Decision protocol

Run `python -B tools/granada.py supervisor-preview --snapshot snapshot.json`.
The command prints JSON with `dispatch_allowed: false` in every successful
decision. It never interprets the input as shell commands. Exit 0 only means
the preview was evaluated, NOT permission to run an Orca precheck.

The normalized snapshot (schema 1) is deliberately not claimed to be Orca's
native response schema. Supply only observations obtained and verified by
the lab adapter: host, runtime_id, scope_complete, observed_at, workers,
unresolved_intents, provider health, and a fresh master snapshot with SHA,
queue, claims, registry, latest handoffs and explicitly approved/excluded IDs.
All timestamps must be offset-aware and no more than 300 seconds old.
Missing/uncertain inventory holds; silence is never proof that a worker exited.
A worker row contains dispatch_id, runtime_id, state, observed_at, and
exit_confirmed for stopped workers. Unknown or lost workers block dispatch.
The snapshot additionally requires manual_inventory_complete: true and a
manual_sessions list (session_id, runtime_id, state, observed_at, exit_confirmed
for stopped sessions). Manual Orca work is preserved even with no supervised
dispatches. The raw diagnostic cannot certify either inventory.
Existing running or waiting workers are preserved. Master claims exclude
their repository scopes; an unrelated reservation does not starve a distinct
eligible app. No automatic stale takeover.

Provider rows contain agent, quota_group, state, checked_at, runtime_id,
no_extra_cost and coordinator_verified. The priority is Grok, Antigravity,
Codex, OpenCode, Copilot, Kiro, Vibe, Ollama. Exhausted or billing-held groups
block even a different model in the same group. A timestamp or guessed reset
does not restore quota: require fresh readiness and confirmed zero additional
cost. Group IDs are non-secret labels, not account credentials. No provider
is probed or billed by this code.

The decision can be hold, preserve, idle, wait or propose_coordinator. The
last one selects the highest priority reviewed task through the existing
master bridge. It is still a preview, not a claim or launch authorization.
Granada and LouderMe cannot be assigned by this planner.

## Durable intent guard

The development-only supervisor_intent module serializes one outstanding
request with an OS lock and atomic JSON. Unresolved state survives restart.
A timeout, missing response, wrong runtime or unrelated receipt never clears
it. Accepted requests remain outstanding until a matched dispatch receipt
confirms exit and authority reconciliation. A definite rejection without
effects is the only alternative clearing path. Fixture receipts exercise
these rules; the future adapter must authenticate real receipts and ensure
live dispatch exit/ownership and master claim fencing. It is not a distributed transaction or a substitute for claims.

## Read-only lab diagnostic command

On the lab host only, run `python -B tools/granada.py supervisor-inspect-orca`.
It executes fixed read-only Orca status, host list, agent list, installed
agents, terminal list, worktree inventory, orchestration task-list and
automation list, with optional exact `--dispatch ID` worker-show queries.
It samples status again at the end. It outputs bounded allowlisted structural
summaries with report-local opaque aliases for IDs, permitting correlation
across responses without sharing raw session IDs, prompts or credentials.
Samples are explicitly truncated above 20 rows; they are not complete
inventories. Terminal hostScope/omittedHostIds must be reviewed. An installed
agent is not evidence of a usable quota. It stops on a failed runtime status; never reports
complete scope or authorization. The actual installed Orca version must still
be tested on the lab. A timeout or empty result does not imply worker exit.

## Orca integration gates

Official documentation: https://orca.dev/docs/cli/orchestration and
https://orca.dev/docs/cli/automations. Orca has tracked Runs/Tasks/Dispatches,
read-only worker-show and task-list, and scheduled prechecks. Its current
documentation marks orchestration experimental and warns that lost or
unverifiable workers may still be alive. Before implementing live dispatch,
capture real version-specific receipts on the lab host, verify scope and
identity, map statuses and confirmed exits, and test restart/ambiguity and
actual quota failure with authorized free accounts. Do not treat a successful
CLI status as proof of worker liveness or quota. Do not activate a schedule
from the preview or relax the existing production hold.

Offline regressions live in tools/test_granada_supervisor.py.
