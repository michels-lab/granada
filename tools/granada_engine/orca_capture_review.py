"""Offline review of a sanitized Orca diagnostic capture.

This is an evidence quality gate, not a runtime adapter. A report cannot
authenticate itself, certify a complete census, or authorize a dispatch.
No subprocess, network, credential, claim or provider access is performed.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from .orca_observe import COMMANDS, SOURCE_VERSION, SOURCE_COMMIT, MAX_TASK_RUNS

MAX_CAPTURE_BYTES = 4_000_000
MAX_CAPTURE_SECONDS = 300
MAX_DISPATCH_SHOW = 8


def _stamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def review(report):
    """Return bounded codes only; never echo raw report values or paths."""
    problems = []
    def flag(code):
        if code not in problems:
            problems.append(code)

    if not isinstance(report, dict):
        report = {}
        flag("invalid_report")
    if (report.get("mode") != "development_diagnostics"
            or report.get("diagnostic_only") is not True
            or report.get("scope_complete") is not False
            or report.get("dispatch_allowed") is not False):
        flag("unsafe_or_unknown_report_contract")
    source = report.get("source_contract")
    if (not isinstance(source, dict)
            or source.get("version") != SOURCE_VERSION
            or source.get("commit") != SOURCE_COMMIT
            or source.get("observed_version_matches") is not True):
        flag("source_contract_unverified")
    if report.get("runtime_bookends_match") is not True:
        flag("runtime_bookends_unverified")

    rows = report.get("observations")
    fixed = [name for name, _ in COMMANDS]
    if not isinstance(rows, list) or len(rows) > len(fixed) + 1 + MAX_DISPATCH_SHOW:
        rows = []
        flag("invalid_observation_inventory")
    names = [r.get("command") if isinstance(r, dict) else None for r in rows]
    count = len(rows) - len(fixed) - 1
    expected = fixed + ["worker_show_" + str(i+1) for i in range(max(0, count))] + ["status_end"]
    if count < 0 or names != expected:
        flag("missing_duplicate_or_reordered_commands")

    first = previous = None
    for row in rows:
        if not isinstance(row, dict):
            flag("invalid_observation")
            continue
        if row.get("status") != "json_observed" or type(row.get("returncode")) is not int or row["returncode"] != 0:
            flag("command_not_successfully_observed")
        if not isinstance(row.get("shape"), dict):
            flag("structural_evidence_missing")
        start, end = _stamp(row.get("started_at")), _stamp(row.get("finished_at"))
        if start is None or end is None or end < start or (previous is not None and start < previous):
            flag("observation_time_invalid")
        else:
            first = first or start
            previous = end

        name = row.get("command")
        if name in ("terminal_list", "run_list", "worker_list", "task_list"):
            flags = row.get("inventory_flags")
            if not isinstance(flags, list):
                flag("inventory_flags_missing")
            elif flags:
                flag("inventory_scope_requires_review")
        if name == "task_list":
            coverage = row.get("task_run_coverage")
            if not isinstance(coverage, dict):
                flag("explicit_task_run_coverage_missing")
            else:
                requested, observed, limit = (coverage.get(k) for k in
                                              ("requested", "observed", "limit"))
                if (type(requested) is not int or type(observed) is not int
                        or type(limit) is not int or limit != MAX_TASK_RUNS
                        or not 0 <= observed <= requested <= limit):
                    flag("explicit_task_run_coverage_invalid")
                elif observed != requested:
                    flag("explicit_task_run_coverage_partial")
        if isinstance(name, str) and (name == "worker_list" or name.startswith("worker_show_")):
            liveness = row.get("worker_liveness")
            if not isinstance(liveness, dict):
                flag("worker_evidence_missing")
            elif name == "worker_list":
                counts = liveness.get("counts")
                keys = {"live", "unverifiable", "exit_reported_not_authorized"}
                if (liveness.get("status") != "observed_rows_only"
                        or not isinstance(counts, dict) or set(counts) != keys
                        or any(type(v) is not int or v < 0 for v in counts.values())):
                    flag("worker_evidence_invalid")
                else:
                    if counts["live"]:
                        flag("live_worker_reported")
                    if counts["unverifiable"]:
                        flag("worker_liveness_unverified")
            elif liveness.get("status") == "live":
                flag("live_worker_reported")
            elif liveness.get("status") != "exit_reported_not_authorized":
                flag("worker_receipt_unverified")

    captured = _stamp(report.get("observed_at"))
    if (first is None or previous is None or captured is None or captured < previous
            or (captured - first).total_seconds() > MAX_CAPTURE_SECONDS):
        flag("capture_window_invalid")

    return {
        "mode": "offline_evidence_review",
        "status": "review_required" if problems else "structural_checks_passed",
        "findings": problems,
        "observation_count": len(rows),
        "authenticity_verified": False,
        "manual_inventory_complete": False,
        "scope_complete": False,
        "dispatch_allowed": False,
        "claim_mutation_allowed": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.capture.open("rb") as stream:
            raw = stream.read(MAX_CAPTURE_BYTES + 1)
        if len(raw) > MAX_CAPTURE_BYTES:
            raise ValueError("size limit")
        result = review(json.loads(raw))
    except (OSError, ValueError, UnicodeError, RecursionError):
        result = review(None)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "structural_checks_passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
