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

from . import strict_json, store, orca_custody
from .orca_observe import (COMMANDS, SOURCE_VERSION, SOURCE_COMMIT, MAX_TASK_RUNS,
                           MAX_CAPTURE_SECONDS, observation_stamp as _stamp,
                           capture_window_findings, OBSERVABLE_WORKER_STATES,
                           classify_worker_liveness, inventory_scope_partial, WORKER_IDENTITY_FINDING)

MAX_CAPTURE_BYTES = 4_000_000
MAX_DISPATCH_SHOW = 8


ALIAS = re.compile(r"^[0-9a-f]{24}$")


def _alias(value):
    return isinstance(value, str) and ALIAS.fullmatch(value) is not None


def _field(node, name):
    fields = node.get("fields") if isinstance(node, dict) and node.get("type") == "object" else None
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


def _alias_node(node):
    value = node.get("alias") if isinstance(node, dict) and node.get("type") == "string" else None
    return value if isinstance(value, str) else None


def _enum_node(node):
    value = node.get("enum") if isinstance(node, dict) and node.get("type") == "string" else None
    return value if isinstance(value, str) else None


def _true_node(node):
    return isinstance(node, dict) and node.get("type") == "boolean" and node.get("value") is True


def _runtime_bookend(row):
    """Reconstruct the public status identity from the redacted receipt."""
    root = row.get("shape")
    result = _field(root, "result")
    app, runtime, graph, target = (_field(result, key) for key in ("app", "runtime", "graph", "target"))
    alias = _alias_node(_field(runtime, "runtimeId"))
    pid = _field(app, "pid")
    pid_alias = _alias_node(pid) if isinstance(pid, dict) and set(pid) == {"type", "alias"} else None
    version = _field(runtime, "appVersion")
    if (not _true_node(_field(root, "ok"))
            or not _true_node(_field(app, "running"))
            or not _true_node(_field(runtime, "reachable"))
            or _enum_node(_field(runtime, "state")) != "ready"
            or _enum_node(_field(graph, "state")) != "ready"
            or _enum_node(_field(target, "kind")) != "local"
            or not _alias(alias) or not _alias(pid_alias)
            or alias != row.get("runtime_alias")
            or _alias_node(_field(_field(root, "_meta"), "runtimeId")) != alias
            or not isinstance(version, dict) or version.get("type") != "string"
            or version.get("version") != SOURCE_VERSION):
        return None
    return alias, pid_alias


def _remote_marker(*nodes):
    # An opaque string or truncated marker cannot prove absence. Only an
    # omitted/null marker (and explicit false for handoff booleans) is clear.
    for node in nodes:
        for name in ("server", "coordinatedFrom", "handedOnTo"):
            marker = _field(node, name)
            if marker is None:
                continue
            if isinstance(marker, dict) and (
                    marker.get("type") == "null" or
                    (name != "server" and marker.get("type") == "boolean"
                     and marker.get("value") is False)):
                continue
            return True
    return False


def _projected_liveness(row, *nested):
    projection = _field(row, "projection")
    return classify_worker_liveness(
        _enum_node(_field(_field(projection, "liveness"), "verdict")),
        _enum_node(_field(_field(projection, "host"), "kind")),
        _enum_node(_field(_field(projection, "resource"), "state")),
        remote=_remote_marker(row, *nested))


def _fleet_evidence(sample):
    """Recompute the entire bounded census, including unselected workers."""
    counts = {"live": 0, "unverifiable": 0, "exit_reported_not_authorized": 0}
    aliases = set()
    valid = True
    for item in sample:
        ident = _alias_node(_field(item, "dispatchId"))
        projected = _field(_field(item, "projection"), "dispatchId")
        if (not _alias(ident) or ident in aliases
                or (projected is not None and _alias_node(projected) != ident)):
            valid = False
        else:
            aliases.add(ident)
        counts[_projected_liveness(item)] += 1
    return counts, valid


def _worker_binding(row, fleet_sample):
    """Independently correlate the redacted selected/direct/fleet identity.

    Raw custody is unavailable to an offline reviewer. Require the retained
    producer's bounded custody report and recompute the visible identity,
    stage and liveness agreement rather than accepting a direct exit label.
    """
    alias = row.get("selected_dispatch_alias")
    if not _alias(alias) or fleet_sample is None:
        return False
    matches = [item for item in fleet_sample if _alias_node(_field(item, "dispatchId")) == alias]
    if len(matches) != 1:
        return False
    fleet = matches[0]
    direct = _field(row.get("shape"), "result")
    dispatch, worker = _field(direct, "dispatch"), _field(direct, "worker")
    fp, dp = _field(fleet, "projection"), _field(direct, "projection")
    if (_alias_node(_field(dispatch, "id")) != alias
            or _alias_node(_field(worker, "dispatchId")) != alias):
        return False
    # Every visible identity must agree. Omitted optional native fields
    # remain unobserved, not reconstructed from an adjacent row.
    for key in ("dispatchId", "taskId", "runId"):
        nodes = [_field(item, key) for item in (fleet, fp, direct, dispatch, worker, dp)]
        values = [_alias_node(node) for node in nodes if node is not None]
        if (any(not _alias(value) for value in values)
                or len(set(values)) > 1
                or (key == "dispatchId" and any(value != alias for value in values))):
            return False
    stage = _enum_node(_field(_field(fp, "stage"), "worker"))
    direct_stage = _enum_node(_field(worker, "state"))
    projected = _field(dp, "stage")
    if (stage not in OBSERVABLE_WORKER_STATES or stage != direct_stage
            or (projected is not None and _enum_node(_field(projected, "worker")) != stage)
            or (_field(fleet, "workerState") is not None
                and _enum_node(_field(fleet, "workerState")) != stage)):
        return False
    expected = _projected_liveness(fleet)
    if (expected == "unverifiable" or expected != _projected_liveness(direct, dispatch, worker)
            or row.get("worker_liveness") != {"status": expected}):
        return False
    custody = row.get("worker_custody")
    return orca_custody.valid_report(custody) and custody["status"] != "contradictory"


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

    runtime_alias = None
    opening_bookend = None
    closing_bookend = None
    run_aliases = None
    fleet_sample = None
    direct_aliases = set()
    for row in rows:
        if not isinstance(row, dict):
            flag("invalid_observation")
            continue
        if row.get("status") != "json_observed" or type(row.get("returncode")) is not int or row["returncode"] != 0:
            flag("command_not_successfully_observed")
        if not isinstance(row.get("shape"), dict):
            flag("structural_evidence_missing")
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
        if name == "status":
            opening_bookend = _runtime_bookend(row)
        elif name == "status_end":
            closing_bookend = _runtime_bookend(row)
        if name == "run_list":
            run_aliases = _run_aliases(row)
            if run_aliases is None:
                flag("run_census_identity_unverified")
        if name in ("terminal_list", "run_list", "worker_list", "task_list"):
            flags = row.get("inventory_flags")
            if not isinstance(flags, list):
                flag("inventory_flags_missing")
            else:
                if inventory_scope_partial(flags):
                    flag("inventory_scope_requires_review")
                if WORKER_IDENTITY_FINDING in flags:
                    flag("worker_census_identity_unverified")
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
                fleet_sample = _array(_field(_field(row.get("shape"),"result"),"workers"),20)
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
                    if fleet_sample is not None:
                        recomputed, identities_valid = _fleet_evidence(fleet_sample)
                        if not identities_valid:
                            flag("worker_census_identity_unverified")
                        if counts != recomputed:
                            flag("worker_census_liveness_mismatch")
                        if recomputed["live"]:
                            flag("live_worker_reported")
                        if recomputed["unverifiable"]:
                            flag("worker_liveness_unverified")
                    if counts["live"]:
                        flag("live_worker_reported")
                    if counts["unverifiable"]:
                        flag("worker_liveness_unverified")
            else:
                alias = row.get("selected_dispatch_alias")
                if not _worker_binding(row, fleet_sample):
                    flag("worker_fleet_binding_unverified")
                if _alias(alias):
                    if alias in direct_aliases:
                        flag("worker_direct_selection_duplicate")
                    direct_aliases.add(alias)
                if liveness.get("status") == "live":
                    flag("live_worker_reported")
                elif liveness.get("status") != "exit_reported_not_authorized":
                    flag("worker_receipt_unverified")

    if opening_bookend is None or closing_bookend is None or opening_bookend != closing_bookend:
        flag("runtime_status_bookends_unverified")

    for finding in capture_window_findings(rows,report.get("observed_at")):
        flag(finding)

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
            return count, inventory_scope_partial(flags) if isinstance(flags,list) else None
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
    from .capture_io import review_snapshot
    result = review_snapshot(args.capture,MAX_CAPTURE_BYTES,review,
                             failure=None,fingerprint=False)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "structural_checks_passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
