# Native contextual repair pilot — 2026-11-27

Operator-provided PowerShell evidence, not a connector-executed test.
Candidate expected: 60f1e13740b0f21d81bc02a5a18b756808675889 (the pasted successful excerpt does not repeat the checkout SHA).
Task: context-20261127-144629-a62dea. Fixture base: f73752b.
Provider: ollama-native; model: qwen3.5:4b; coordinator EliteBook; inference laboratory node.
Started 20:46:52 UTC, finished 20:47:11 UTC, measured 18.864 s.
Queue: done=1, blocked=0, failed=0, attempts=1/3.
10 native worker tests passed. Engine regression count is not visible in this excerpt; the pilot runner gates execution on both suites.
Independent final verification: all four functional tests passed, including dynamic scale, negative input, empty input and normal input.
Only stats.py modified; rules.py and test_stats.py remained unchanged according to pilot integrity checks.
Output:
```python
import rules
def weighted_total(values):
    if not values:
        raise ValueError("values required")
    return sum(values) * rules.SCALE
```
No evidence in the excerpt establishes whether the model itself or static import repair supplied the import. DeepSeek was configured but not invoked in the successful pilot. Earlier contextual pilot exercised retries and model switching but did not recover successfully.

Scope: one root-level Python target with explicit read-only references; no general repository autonomy, sandbox guarantee, release, or production deployment. Next: multilang support, stronger execution isolation, real-project bounded tasks and independent model evaluation.
