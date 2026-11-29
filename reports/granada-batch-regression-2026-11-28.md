# Granada operator evidence — 2026-11-28

Operator console transcript provided after the previous pilots.

- Python contextual task context-20261127-144859-870f02, checkout 60f1e13: Qwen failed empty-input test (16.673 s); DeepSeek Coder repaired it (74.713 s); four tests passed and only stats.py changed. Successful real model failover confirmed.
- JavaScript task javascript-20261127-203213-ea8513, checkout 9cf1d1d: Qwen failed missing reference import (62.874 s), DeepSeek returned ambiguous fenced output (172.203 s), Qwen succeeded (55.432 s). Four tests passed, only src/stats.mjs changed.
- Batch checkout a4381ae: 59 engine tests and 18 worker tests passed, including batch rollback, manifest validation, target digest retry and unauthorized changes. Engine wall duration 88079.798 s is anomalous; cause unknown, possibly sleep.
- Batch task batch-20261127-204133-cbd58d enqueued; fixture base 9a64ba8. No terminal outcome in the provided transcript. Inspect existing config and queue before restarting or creating another task.
- No release or production deployment; actual multi-file inference still unverified. No OS sandbox guarantee. Grok access mode remains unverified.
