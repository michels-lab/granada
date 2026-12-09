# Migration from Michel-Software-Standards

Source snapshot: https://github.com/michels-lab/Michel-Software-Standards/commit/72e1486b92b6f3b8c8e1324dd3b5f8d58e4d2a2d

Selective source import: coordinator, providers, workers, dashboard, regression suites, pilot launchers and historical pilot reports. The old branch remains intact and retains its original commit history. No credentials, live configuration, state, task reservations, app code or complete master history imported. An empty local claims fixture exists solely for regression tests; standalone tracked dispatch fails closed until an authority bridge exists. Existing running processes remain untouched. The independent coordinator defaults to its own job directory. No release or deployment. Run fresh regression and local browser checks before use.

The dashboard can discover old and new journals inside the existing Orca directory. It includes bounded terminal-task Git inspection and on-demand Ollama model inventory; no raw remote OS RAM/CPU measurement. The latter queries the operator's fixed tailnet address only. Inspect sensitive diffs locally. Changes are candidate-only; source migration does not certify Windows execution.

## Operational state migration review (candidate, 2026-12-09)

This is distinct from the historical source import above. The new `state-recovery migration-preview` records an exact bounded legacy core digest; `migration-stage` checks it again under the original writer locks and copies byte-exact data into a new quarantined review directory. Legacy queue v1 is normalized only into a separate `normalized/queue.json` and revalidated with the ledger. Unknown journal inventory, newer schema, source change or unresolved runtime holds. No config/credentials, master claims, worker launch, replay or active-state switch. Lock files may be created; existing source data is never moved, rewritten or deleted. See [state recovery](STATE_RECOVERY.md) for commands and remaining acceptance.
