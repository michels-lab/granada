# JavaScript contextual pilot — 2026-11-27

Evidence supplied by the operator from the EliteBook PowerShell console, not executed by this connector.
Task: javascript-20261127-203213-ea8513. Fixture base: 5ce1a9e.
Candidate expected: 9cf1d1d59b39eac8b966c1f9a107f32d13cc1719; checkout SHA not visible in supplied excerpts.
Configured models: qwen3.5:4b and deepseek-coder:6.7b. Actual selected model, attempts and inference duration were not visible in the final excerpt.
14 worker regression tests passed. All four JavaScript functional tests passed independently using Node.js: normal, negative, empty, dynamic scale. Runner reported JAVASCRIPT PILOT VERIFIED; only src/stats.mjs was modified. The runner checks reference and test file integrity.
Generated module:
```javascript
import { rules } from "./rules.mjs";

export function weightedTotal(values) {
    if (values.length === 0) {
        throw new Error(rules.emptyError);
    }
    return values.reduce((a, b) => a + b * rules.scale, 0);
}
```
Scope: nested single-file JavaScript edit with read-only references and explicit tests. Python and JavaScript pilots verified; other language extensions remain unvalidated. Worktree guard is not execution sandboxing. No production deployment or release. Grok installation reported by operator, but access mode and cost constraints not yet verified.
Next: coordinated multi-file tasks with bounded manifests and rollback, isolation, then real application trials.
