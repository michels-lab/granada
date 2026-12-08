"""Bounded read-only Orca diagnostics on the lab host.

No command output is a dispatch authorization. Only a redacted structural
summary is returned; real schema/coverage must be verified separately.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
from . import quiet_process
from .config import resolve_command
from .supervisor import LAB, SupervisorError
from .util import iso

COMMANDS = (
    ("status", ("status", "--json")),
    ("worktree_ps", ("worktree", "ps", "--json")),
    ("task_list", ("orchestration", "task-list", "--full", "--json")),
)
DISPATCH_ID = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
MAX_BYTES = 2_000_000
# Only safe status enums are surfaced. Never emit arbitrary prompt text,
# paths, environment values, credentials or receipt IDs.
ENUMS = frozenset(("running", "waiting", "idle", "ready", "pending", "completed",
                   "failed", "blocked", "dispatched", "stopped", "lost", "exited",
                   "unknown", "unverifiable", "settled", "active", "inactive",
                   "local", "remote", "none", "success", "error"))
KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,45}$")
KNOWN = frozenset(("ok", "result", "data", "status", "state", "scope", "coverage",
    "complete", "runtime", "runtimeId", "runtime_id", "host", "hostId",
    "environment", "environmentId", "items", "tasks", "task", "dispatches",
    "dispatch", "workers", "worker", "worktrees", "worktree", "sessions",
    "session", "agents", "agent", "processes", "terminals", "id", "taskId",
    "dispatchId", "worktreeId", "stopReason", "liveness", "outcome",
    "nextCursor", "hasMore", "total", "count", "message", "error", "code"))


def shape(value, depth=0):
    if depth >= 7:
        return {"type": "truncated"}
    if isinstance(value, dict):
        # Unknown keys are counted, not printed (object keys can be IDs or
        # arbitrary sensitive strings). Preserve only allowlisted field names.
        fields = {k: shape(v, depth+1) for k, v in value.items() if k in KNOWN}
        return {"type": "object", "fields": fields,
                "unknown_field_count": len(value)-len(fields)}
    if isinstance(value, list):
        return {"type": "array", "count": len(value),
                "sample": [shape(v, depth+1) for v in value[:2]]}
    if type(value) is bool:
        return {"type": "boolean", "value": value}
    if isinstance(value, str):
        return {"type": "string", **({"enum": value} if value in ENUMS else {})}
    return {"type": "null" if value is None else "number"}


def inspect(*, dispatch_ids=(), runner=None, hostname=None):
    host = (hostname or socket.gethostname()).casefold()
    if host != LAB:
        raise SupervisorError("Orca diagnostics must run on the lab host")
    if len(dispatch_ids) > 8 or len(set(dispatch_ids)) != len(dispatch_ids):
        raise SupervisorError("invalid dispatch inspection count")
    for value in dispatch_ids:
        if not isinstance(value, str) or not DISPATCH_ID.fullmatch(value):
            raise SupervisorError("invalid dispatch selector")
    runner = runner or quiet_process.run
    commands = list(COMMANDS) + [
        ("worker_show_" + str(i+1),
         ("orchestration", "worker-show", "--dispatch", ident, "--full", "--json"))
        for i, ident in enumerate(dispatch_ids)]
    observations = []
    for label, args in commands:
        row = {"command": label}
        try:
            proc = runner(resolve_command(["orca", *args]), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=20,
                          stdin=subprocess.DEVNULL)
            row["returncode"] = proc.returncode
            if proc.returncode != 0:
                row["status"] = "command_failed"
            elif len((proc.stdout or "").encode("utf-8")) > MAX_BYTES:
                row["status"] = "output_too_large"
            else:
                payload = json.loads(proc.stdout)
                if not isinstance(payload, (dict, list)):
                    row["status"] = "unexpected_json"
                else:
                    row["status"] = ("reported_failure" if isinstance(payload, dict)
                                     and payload.get("ok") is False else "json_observed")
                    row["shape"] = shape(payload)
        except subprocess.TimeoutExpired:
            row["status"] = "timeout"
        except (OSError, ValueError, TypeError):
            row["status"] = "unavailable_or_invalid_json"
        observations.append(row)
        if label == "status" and row["status"] != "json_observed":
            break
    return {"mode": "development_diagnostics", "host": host,
            "observed_at": iso(), "scope_complete": False,
            "dispatch_allowed": False, "observations": observations}
