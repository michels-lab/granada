"""Offline review of a sanitized Orca diagnostic capture.

This is an evidence quality gate, not a runtime adapter. A report cannot
authenticate itself, certify a complete census, or authorize a dispatch.
No subprocess, network, credential, claim or provider access is performed.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import strict_json, store
from .orca_observe import COMMANDS, SOURCE_VERSION, SOURCE_COMMIT, MAX_TASK_RUNS, MAX_CAPTURE_SECONDS

MAX_CAPTURE_BYTES = 4_000_000
MAX_DISPATCH_SHOW = 8


def _stamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


ALIAS = re.compile(r"^[0-9a-f]{24}$")


def _alias(value):
    return isinstance(value, str) and ALIAS.fullmatch(value) is not None


def _field(node, name):
    fields = node.get("fields") if isinstance(node, dict) else None
    return fields.get(name) if isinstance(fields, dict) else None


def _array(node, limit):
    if not isinstance(node, dict) or node.get("type") != "array":
        return None
    count, sample = node.get("count"), node.get("sample")
    if (type(count) is not int or not 0 <= count <= limit
            or node.get("truncated") is not False or not isinstance(sample, list)
            or len(sample) != count):
        return None
    return sample


def _run_aliases(row, *, scoped=False):
    root = row.get("shape")
    parent = root if scoped else _field(root, "result")
    sample = _array(_field(parent, "runs"), MAX_TASK_RUNS)
    if sample is None:
        return None
    aliases = []
    for item in sample:
        ident = _field(item, "runId" if scoped else "id")
        value = ident.get("alias") if isinstance(ident, dict) else None
        if not _alias(value):
            return None
        aliases.append(value)
    return aliases if len(set(aliases)) == len(aliases) else None


def _local_catalog_valid(row):
    root = row.get("shape")
    meta = _field(_field(root, "_meta"), "runtimeId")
    ident = _field(root, "id")
    a = meta.get("alias") if isinstance(meta, dict) else None
    b = ident.get("alias") if isinstance(ident, dict) else None
    hosts = _array(_field(_field(root, "result"), "hosts"), 20)
    summary = row.get("host_catalog")
    if (row.get("receipt_kind") != "local_pairing_store"
            or "runtime_alias" in row or not _alias(a) or a != b
            or hosts is None or not isinstance(summary, dict)
            or type(summary.get("count")) is not int or summary["count"] != len(hosts)
            or type(summary.get("local_count")) is not int or summary["local_count"] != 1
            or summary.get("live_readiness_verified") is not False):
        return False
    ids = []
    for host in hosts:
        kind = _field(host, "kind")
        ident = _field(host, "id")
        k = kind.get("enum") if isinstance(kind, dict) else None
        h = ident.get("alias") if isinstance(ident, dict) else None
        if k not in ("local", "ssh", "environment") or not _alias(h):
            return False
        ids.append((k, h))
    return len(set(ids)) == len(ids) and ids.count(("local", a)) == 1


def _worker_count(row):
    node = _field(_field(row.get("shape"), "result"), "workers")
    sample = _array(node, 20)
    return len(sample) if sample is not None else None


def review(report, *, local_observer=False):
    """Return bounded codes only; never echo raw report values or paths."""
    problems = []
    def flag(code):
        if code not in problems:
            problems.append(code)

    if not isinstance(report, dict):
        report = {}
        flag("invalid_report")
    if (report.get("mode") != ("development_local_diagnostics" if local_observer else "development_diagnostics")
            or (local_observer and report.get("host") != "local_observer")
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
    if local_observer and count != 0:
        flag("local_observer_dispatch_selector_not_allowed")

    first = previous = None
    runtime_alias = None
    run_aliases = None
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
        if name == "host_list":
            if not _local_catalog_valid(row):
                flag("local_host_catalog_unverified")
        else:
            alias = row.get("runtime_alias")
            if name == "status" and _alias(alias):
                runtime_alias = alias
            if not _alias(alias) or alias != runtime_alias:
                flag("receipt_runtime_unverified")
            if name != "task_list":
                meta = _field(_field(row.get("shape"), "_meta"), "runtimeId")
                if not isinstance(meta, dict) or meta.get("alias") != alias:
                    flag("receipt_runtime_shape_mismatch")
        if name == "run_list":
            run_aliases = _run_aliases(row)
            if run_aliases is None:
                flag("run_census_identity_unverified")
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
                wanted = coverage.get("requested_aliases")
                actual = coverage.get("observed_aliases")
                scoped = _run_aliases(row, scoped=True)
                run_sample = _array(_field(row.get("shape"), "runs"), MAX_TASK_RUNS)
                if (run_sample is None or any(_array(_field(r, "tasks"), 20) is None
                                              for r in run_sample)):
                    flag("task_row_sample_incomplete")
                if (not isinstance(wanted, list) or not isinstance(actual, list)
                        or not all(_alias(a) for a in wanted + actual)
                        or len(wanted) != requested or len(actual) != observed
                        or len(set(wanted)) != len(wanted) or len(set(actual)) != len(actual)
                        or run_aliases is None or wanted != run_aliases
                        or scoped is None or actual != scoped
                        or not set(actual).issubset(wanted)):
                    flag("task_run_census_mismatch")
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
                    if _worker_count(row) is None:
                        flag("worker_row_sample_incomplete")
                    if sum(counts.values()) != _worker_count(row):
                        flag("worker_census_count_mismatch")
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

    binding = None
    if local_observer:
        from . import orca_terminal_inventory
        def observed(label, key):
            selected = [r for r in rows if isinstance(r,dict) and r.get("command")==label]
            if len(selected)!=1 or selected[0].get("status")!="json_observed":
                return None, None
            node = _field(_field(selected[0].get("shape"),"result"),key)
            flags = selected[0].get("inventory_flags")
            count = node.get("count") if isinstance(node,dict) and node.get("type")=="array" else None
            return count, bool(flags) if isinstance(flags,list) else None
        tc, tf = observed("terminal_list","terminals")
        wc, wf = observed("worker_list","workers")
        stable = (report.get("runtime_bookends_match") is True
                  and isinstance(source,dict) and source.get("observed_version_matches") is True)
        binding = orca_terminal_inventory.review(report.get("terminal_binding"),
            terminal_count=tc, worker_count=wc, source_stable=stable)
        recomputed = orca_terminal_inventory.recompute(report.get("terminal_binding_evidence"),
            terminal_count=tc, worker_count=wc, source_stable=stable,
            partial=(tf or wf) if tf is not None and wf is not None else None)
        if recomputed is None or recomputed != binding:
            flag("local_terminal_binding_evidence_unverified")
        if binding["findings"] or not binding["observed"]:
            flag("local_terminal_binding_requires_review")

    return {
        **({"terminal_binding":binding} if local_observer else {}),
        "mode": "offline_local_evidence_review" if local_observer else "offline_evidence_review",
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
        raw = store.read_existing_bytes(args.capture, MAX_CAPTURE_BYTES)
        result = review(strict_json.loads(raw))
    except (OSError, ValueError, UnicodeError, RecursionError):
        result = review(None)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "structural_checks_passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
