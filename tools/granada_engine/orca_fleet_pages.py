"""Bounded source-pinned Orca worker-list cursor traversal.

Read only, local target selected by the caller. Membership is checked
across the pinned page sequence; liveness/custody can still change.
No raw cursor, identifier, command output or permission is exported.
"""
from __future__ import annotations

import base64
import re
from . import strict_json, orca_observe as orca

PAGE_SIZE = 100
MAX_PAGES = 4
MAX_ROWS = PAGE_SIZE * MAX_PAGES
CURSOR = re.compile(r"[A-Za-z0-9_-]{1,4096}")


def _cursor(value, total, last):
    # Pinned unfiltered worker-list uses v1/v2 snapshot cursors. v3 is for
    # filtered terminal-state inventories and is not our request contract.
    if not isinstance(value, str) or not CURSOR.fullmatch(value):
        return None
    try:
        data = strict_json.loads(base64.urlsafe_b64decode(
            value + "=" * (-len(value) % 4)).decode("utf-8"))
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        return None
    version = data["version"]
    snapshot, after, inv = (data.get(k) for k in ("snapshot", "after", "inventory"))
    if (not isinstance(snapshot, dict) or not isinstance(after, dict)
            or not isinstance(inv, dict) or type(inv.get("total")) is not int
            or inv["total"] != total or "runId" in inv or "terminalState" in inv
            or orca.fleet_counts(inv.get("counts"), total) is None
            or after.get("dispatchId") != last
            or not isinstance(after.get("createdAt"), str)):
        return None
    if version == 2:
        boundary = snapshot.get("databaseId")
        position = after.get("databaseId")
        if (type(boundary) is not int or type(position) is not int
                or not 0 < position <= boundary <= 2**53-1):
            return None
    elif version == 1:
        if (not isinstance(snapshot.get("createdAt"), str)
                or not isinstance(snapshot.get("dispatchId"), str)):
            return None
        position = None
    else:
        return None
    return (version, snapshot, {"total": total, "counts": orca.fleet_counts(inv["counts"], total)}, position)


def collect(call, first):
    """Return complete rows or fixed finding; never a partial success.

    The caller supplies a bounded runtime-checked CLI adapter. The first
    single-page legacy fixture remains accepted. A multi-page capture
    additionally requires the source cursor's pinned inventory and exact
    pagination warning; arbitrary warnings and remote errors are held.
    """
    payload = first
    seen, cursors, rows = set(), set(), []
    total = baseline = prior_position = counts = None
    runtime = orca.receipt_runtime(first)
    if runtime is None:
        return None, "fleet_scope_incomplete"
    for index in range(MAX_PAGES):
        if orca.receipt_runtime(payload) != runtime:
            return None, "fleet_scope_incomplete"
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            return None, "fleet_scope_incomplete"
        page, batch, scope = (result.get(k) for k in ("page", "workers", "scope"))
        if (not orca.all_run_scope(scope)
                or not isinstance(page, dict) or not isinstance(batch, list)
                or type(page.get("total")) is not int or not 0 <= page["total"] <= MAX_ROWS
                or type(page.get("hasMore")) is not bool or "nextCursor" not in page
                or result.get("partialHostErrors") or len(batch) > PAGE_SIZE
                or ("limit" in page and (type(page["limit"]) is not int or page["limit"] != PAGE_SIZE))
                or (index > 0 and page.get("limit") != PAGE_SIZE)):
            return None, "fleet_scope_incomplete"
        if total is None:
            total = page["total"]
        elif page["total"] != total:
            return None, "fleet_scope_incomplete"
        current_counts = orca.fleet_counts(result.get("counts"), total)
        # A pinned multi-page response always repeats the original inventory.
        # Retain legacy single-page fixtures without counts, but never accept
        # their omission or replacement in a paginated source capture.
        if (("counts" in result and current_counts is None)
                or ((page["hasMore"] or index > 0) and current_counts is None)
                or (index > 0 and current_counts != counts)):
            return None, "fleet_scope_incomplete"
        if index == 0:
            counts = current_counts
        ids = [row.get("dispatchId") if isinstance(row, dict) else None for row in batch]
        if any(not isinstance(i, str) or not orca.DISPATCH_ID.fullmatch(i) for i in ids):
            return None, "fleet_dispatch_identity_invalid"
        if len(set(ids)) != len(ids) or seen.intersection(ids):
            return None, "fleet_dispatch_not_unique"
        rows.extend(batch)
        seen.update(ids)
        cursor = page["nextCursor"]
        if not page["hasMore"]:
            if cursor is not None or len(rows) != total or result.get("warnings"):
                return None, "fleet_scope_incomplete"
            return rows, None
        if (len(batch) != PAGE_SIZE or len(rows) >= total or index + 1 >= MAX_PAGES
                or not isinstance(cursor, str) or cursor in cursors
                or page.get("limit") != PAGE_SIZE):
            return None, "fleet_scope_incomplete"
        expected_warning = f"Showing {len(batch)} of {total} Dispatches, newest first; more are on later pages. Follow page.nextCursor with --cursor."
        if result.get("warnings") != [expected_warning]:
            return None, "fleet_scope_incomplete"
        parsed = _cursor(cursor, total, ids[-1])
        if parsed is None or parsed[2]["counts"] != counts:
            return None, "fleet_scope_incomplete"
        identity, position = parsed[:3], parsed[3]
        if baseline is None:
            baseline = identity
        elif baseline != identity:
            return None, "fleet_scope_incomplete"
        if prior_position is not None and (position is None or position >= prior_position):
            return None, "fleet_scope_incomplete"
        prior_position = position
        cursors.add(cursor)
        payload = call("fleet_page_" + str(index + 2), "orchestration", "worker-list",
                       "--full", "--limit", str(PAGE_SIZE), "--cursor", cursor)
    return None, "fleet_scope_incomplete"


def bound_observations(value, *, require_spec=True):
    """Allow only ordered, bounded fleet pages inside the exact read sequence."""
    if not isinstance(value, list):
        return False
    for pages in range(1, MAX_PAGES + 1):
        expected = ["status", "request", "fleet"] + [
            "fleet_page_" + str(i) for i in range(2, pages + 1)]
        tail = ["worker"] + (["native_task"] if require_spec else []) + ["request_end", "status_end"]
        if value == expected + tail:
            return True
    return False
