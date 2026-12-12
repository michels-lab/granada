"""Partition the existing Windows regression suite without dropping any tests.

Each invocation discovers the same complete suite and selects exactly one
bucket. Unknown/new test modules always belong to the remaining bucket.
No runtime, agent or application is launched by the partitioner itself.
"""
from __future__ import annotations

import argparse
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import Path
import sys
import unittest

GROUPS = {
    "identity": ("test_granada_guard_identity.py", "test_granada_snapshot_identity.py"),
    "schedule": ("test_granada_checkpoint_schedule.py",),
    "windows": ("test_granada_windows*.py",),
    "historical": ("test_granada_owned_job_review.py",),
    "custody": ("test_granada_orca_custody.py", "test_granada_orca_worker_receipt.py",
                "test_granada_orca_request_receipt.py", "test_granada_orca_request_watch.py",
                "test_granada_orca_task_binding.py"),
    "package": ("test_granada_supervisor_authority.py", "test_granada_campaign_preflight.py",
                "test_granada_reviewed_package.py", "test_granada_reviewed_package_watch.py",
                "test_granada_published_qa.py", "test_granada_lab_preflight.py"),
    "observer": ("test_granada_observation_scope.py", "test_granada_capture_output.py",
                 "test_granada_observation_transport.py",
                 "test_granada_local_diagnostics.py", "test_granada_orca_terminal_inventory.py",
                 "test_granada_orca_observe.py"),
    "development": ("test_granada_development_plan.py", "test_granada_development_ref.py",
                    "test_granada_master_bridge.py", "test_granada_authority_git_integration.py",
                    "test_granada_cluster.py", "test_granada_cluster_review.py",
                    "test_granada_cluster_cycle.py", "test_granada_workspace_preparation.py"),
    "ledger": ("test_granada_ledger.py",),
    "promotion": ("test_granada_promotion_tx.py",),
    "recovery": ("test_granada_state_recovery.py", "test_granada_recovery_profile.py",
                 "test_granada_runtime_recovery.py", "test_granada_external_recovery.py",
                 "test_granada_archived_authority.py"),
}
REMAINING = "remaining"


def flatten(suite):
    if isinstance(suite, unittest.TestSuite):
        for child in suite:
            yield from flatten(child)
    elif isinstance(suite, unittest.TestCase):
        yield suite
    else:
        raise ValueError("unsupported unittest suite member")


def partition(suite, groups=GROUPS):
    buckets = {name: [] for name in (*groups, REMAINING)}
    if REMAINING in groups or not groups:
        raise ValueError("invalid regression partition")
    hits = {(name, pattern): 0 for name, patterns in groups.items() for pattern in patterns}
    if any(not patterns or len(set(patterns)) != len(patterns) for patterns in groups.values()):
        raise ValueError("empty or duplicate directed patterns")
    original = list(flatten(suite))
    if not original:
        raise ValueError("empty regression discovery")
    for test in original:
        module = test.__class__.__module__.rsplit(".", 1)[-1] + ".py"
        matches = [(name, pattern) for name, pattern in hits if fnmatchcase(module, pattern)]
        if len(matches) > 1:
            raise ValueError("overlapping directed test patterns: " + module)
        if matches:
            name, pattern = matches[0]
            hits[name, pattern] += 1
        else:
            name = REMAINING
        buckets[name].append(test)
    if any(count == 0 for count in hits.values()):
        raise ValueError("directed regression pattern matched no tests")
    if not buckets[REMAINING]:
        raise ValueError("remaining regression suite unexpectedly empty")
    # Preserve multiplicity (including imported duplicate cases) from the
    # original discovery. A test is never silently skipped or deduplicated.
    if Counter(map(id, original)) != Counter(id(case) for cases in buckets.values() for case in cases):
        raise ValueError("regression partition coverage mismatch")
    return buckets


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=(*GROUPS, REMAINING))
    args = parser.parse_args(argv)
    tools = Path(__file__).resolve().parent
    loader = unittest.TestLoader()
    suite = loader.discover(str(tools), pattern="test_granada*.py", top_level_dir=str(tools))
    if loader.errors:
        print("\n".join(loader.errors), file=sys.stderr)
        return 1
    try:
        buckets = partition(suite)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("Regression partition:", ", ".join(f"{k}={len(v)}" for k, v in buckets.items()), flush=True)
    print(f"Total discovered: {sum(map(len, buckets.values()))}; selected: {args.group}", flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(buckets[args.group]))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
