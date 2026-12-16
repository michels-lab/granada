"""Persistent multi-repository task ledger for Operación Granada.

The ledger is the coordination source of truth that outlives a single machine
or engine process. It stores:

* repositories and cross-repository tasks with priorities;
* explicit dependencies and cycle detection;
* duplicate prevention by semantic fingerprint, not only by task id;
* worker registration, host exclusivity and time-bounded leases;
* an append-only coordination history.

Every mutation is written atomically under a cross-process lock. The module is
deterministic Python and never calls a provider, starts a worker or publishes
anything.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .config import REPO_RE, state_dir
from .store import file_lock, load_json_custody, save_json, verify_retained_state
from . import strict_json
from .dependency_graph import Graph
from .util import iso, utc_now

VERSION = 1
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")
WORKER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,59}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
STATES = ("pending", "leased", "done", "blocked", "failed", "cancelled")
TERMINAL = ("done", "failed", "cancelled")
DEPENDENCY_BLOCKING = ("failed", "cancelled", "blocked")
DEFAULT_LEASE_SECONDS = 900
MAX_HISTORY = 500


class LedgerError(ValueError):
    """Raised for an invalid or conflicting ledger mutation."""


class LedgerSnapshot(dict):
    """Loaded logical state with a private source-bound compare-and-swap baseline."""
    def __init__(self, doc, source, retained):
        super().__init__(doc)
        self.source = source
        self.retained = retained
        self.raw = retained[0]
        self.baseline = copy.deepcopy(dict(doc))

    def require_custody(self):
        try:
            verify_retained_state(self.source,MAX_LEDGER_BYTES,self.retained)
        except (OSError,ValueError) as exc:
            raise LedgerError("stale ledger generation; reload and repeat validation") from exc

    def accept(self, doc, retained):
        self.update(doc)
        self.retained = retained
        self.raw = retained[0]
        self.baseline = copy.deepcopy(dict(self))


def path(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "ledger.json"


MAX_LEDGER_BYTES = 16_000_000
MAX_TASKS = 20_000


def _read_snapshot(source: Path):
    """Use the same bounded, identity-checked reader as all state journals."""
    try:
        retained, doc = load_json_custody(source, _empty(), limit=MAX_LEDGER_BYTES)
    except (OSError, ValueError, RecursionError) as exc:
        raise LedgerError("unreadable ledger; preserve for review") from exc
    validated=validate(doc)
    verify_retained_state(source,MAX_LEDGER_BYTES,retained)
    return retained,validated


def read_file(source: Path) -> dict:
    return _read_snapshot(source)[1]


def load(root: Path, config: dict, *, allow_promotion=False) -> dict:
    if not allow_promotion:
        from .promotion_tx import require_clear
        require_clear(root,config)
    target = path(root, config)
    if config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root, config)
    retained, doc = _read_snapshot(target)
    return LedgerSnapshot(doc,target,retained)


def validate(doc: dict) -> dict:
    """Reject conflicting reservations, invalid graphs and ambiguous state."""
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int
            or doc["version"] != VERSION or type(doc.get("revision")) is not int
            or doc["revision"] < 0 or not isinstance(doc.get("tasks"), list)
            or not isinstance(doc.get("workers"), dict) or not isinstance(doc.get("history"), list)
            or len(doc["tasks"]) > MAX_TASKS or len(doc["workers"]) > MAX_TASKS
            or len(doc["history"]) > MAX_HISTORY):
        raise LedgerError("invalid durable ledger schema")
    if any(not isinstance(row,dict) or not isinstance(row.get("event"),str)
           or _moment(row.get("at")) is None for row in doc["history"]):
        raise LedgerError("invalid durable ledger history")
    registry = doc["workers"]
    for ident, worker in registry.items():
        if (not isinstance(ident,str) or not WORKER_ID_RE.fullmatch(ident)
                or not isinstance(worker,dict) or worker.get("id") != ident
                or not isinstance(worker.get("host"),str) or not HOST_RE.fullmatch(worker["host"])
                or type(worker.get("capacity")) is not int or not 1 <= worker["capacity"] <= 8
                or worker.get("state") not in ("active","inactive")
                or _moment(worker.get("heartbeat_at")) is None):
            raise LedgerError("invalid durable worker identity")
    by_id, tokens, hosts, repositories = {}, set(), set(), set()
    for row in doc["tasks"]:
        if not isinstance(row,dict):
            raise LedgerError("invalid durable task")
        ident = row.get("id")
        _validate_task_id(ident)
        if (ident in by_id or not isinstance(row.get("repository"),str)
                or not REPO_RE.fullmatch(row["repository"]) or row.get("state") not in STATES
                or not isinstance(row.get("title"),str) or not row["title"].strip()
                or row.get("fingerprint") != fingerprint(row["repository"],row["title"])
                or not isinstance(row.get("priority"),str) or row["priority"] not in PRIORITY_ORDER
                or not isinstance(row.get("depends_on"),list)
                or any(not isinstance(dep,str) for dep in row["depends_on"])
                or len(set(row["depends_on"])) != len(row["depends_on"])
                or type(row.get("attempts")) is not int or row["attempts"] < 0
                or type(row.get("max_attempts")) is not int or row["max_attempts"] < 1
                or type(row.get("queued",False)) is not bool):
            raise LedgerError("invalid or duplicate durable task")
        by_id[ident] = row
        state, queued, lease = row["state"], row.get("queued",False), row.get("lease")
        if state == "leased" or (queued and state == "pending"):
            repo = row["repository"].casefold()
            if repo in repositories:
                raise LedgerError("overlapping durable repository reservations")
            repositories.add(repo)
        if state != "leased":
            if lease is not None:
                raise LedgerError("lease on a non-leased task")
            continue
        if not isinstance(lease,dict):
            raise LedgerError("missing durable lease")
        acquired, heartbeat, expiry = (_moment(lease.get(k)) for k in
                                       ("acquired_at","heartbeat_at","expires_at"))
        if acquired is None or heartbeat is None or expiry is None or not acquired <= heartbeat < expiry:
            raise LedgerError("invalid durable lease chronology")
        if not queued and not 60 <= (expiry - heartbeat).total_seconds() <= 86400:
            raise LedgerError("invalid persisted lease ttl")
        if queued:
            if (lease.get("worker_id") != "queue-coordinator" or lease.get("host") != "coordinator"
                    or lease.get("token") is not None
                    or ("quarantined_at" in lease and (_moment(lease["quarantined_at"]) is None
                        or _moment(lease["quarantined_at"]) < acquired))):
                raise LedgerError("invalid queue mirror lease")
            continue
        worker_id, host, token = (lease.get(k) for k in ("worker_id","host","token"))
        if (not isinstance(worker_id,str) or worker_id not in registry
                or not isinstance(host,str) or registry[worker_id]["host"].casefold() != host.casefold()
                or not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{32}",token)
                or token in tokens or host.casefold() in hosts
                or ("quarantined_at" in lease and _moment(lease["quarantined_at"]) is None)):
            raise LedgerError("conflicting durable lease identity")
        tokens.add(token)
        hosts.add(host.casefold())
    # Iterative topological validation, not recursion on an imported graph.
    indegree = {k:len(row["depends_on"]) for k,row in by_id.items()}
    children = {k:[] for k in by_id}
    for ident,row in by_id.items():
        for dep in row["depends_on"]:
            if dep not in by_id:
                raise LedgerError("missing durable dependency")
            if row["state"]=="done" and by_id[dep]["state"]!="done":
                raise LedgerError("completed task has unfinished dependency")
            children[dep].append(ident)
    ready = [k for k,n in indegree.items() if n == 0]
    visited = 0
    while ready:
        ident = ready.pop()
        visited += 1
        for child in children[ident]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    if visited != len(by_id):
        raise LedgerError("cyclic durable dependency graph")
    return doc


def _history_delta(old, new):
    """Only events beyond the retained prefix can explain a new disposition."""
    before, after = old["history"], new["history"]
    overlap = next((n for n in range(min(len(before), len(after)), 0, -1)
                    if before[-n:] == after[:n]), 0)
    if before and (not overlap or (overlap < len(before) and len(after) != MAX_HISTORY)):
        raise LedgerError("retained ledger history lost or rewritten")
    return after[overlap:]


def _lease_events(old, new):
    events = {}
    for event in _history_delta(old, new):
        if event["event"] in ("lease.renewed", "lease.released", "task.finished", "task.leased"):
            if not isinstance(event.get("task"), str):
                raise LedgerError("invalid lease history identity")
            events.setdefault(event["task"], []).append(event)
    return events


def _guard_lease_change(row, current, events):
    """Replay manual ownership from the newly appended events only.

    Queue mirrors do not own manual tokens. Release returns to an unowned
    task which may be finished directly, or leased again with a new token.
    """
    prior = row.get("lease") or {}
    later = current.get("lease") or {}
    old_token, new_token = prior.get("token"), later.get("token")
    if not old_token and not new_token:
        return
    owner = prior.get("worker_id") if old_token else None
    acquisition = renewal = None
    for position, event in enumerate(events):
        kind, worker = event["event"], event.get("worker")
        if kind == "task.leased":
            if owner is not None or not isinstance(worker, str) or not WORKER_ID_RE.fullmatch(worker):
                raise LedgerError("lease replaced without release or valid owner")
            owner, acquisition, renewal = worker, event, None
        elif kind == "task.finished":
            # A blocked disposition drops the token but is nonterminal.
            # Only another explicit, unowned finish may resolve it.
            if position == len(events) - 1:
                valid = current["state"] == event.get("state") and current["state"] in DEPENDENCY_BLOCKING + ("done",)
            else:
                valid = event.get("state") == "blocked" and events[position + 1]["event"] == "task.finished"
            if worker != owner or not valid:
                raise LedgerError("lease outcome disagrees with history")
            owner = None
        elif owner is None or worker != owner:
            raise LedgerError("lease disposition worker mismatch")
        elif kind == "lease.released":
            owner = None
        else:
            renewal = event
    if owner != (later.get("worker_id") if new_token else None):
        raise LedgerError("lease changed without fresh disposition evidence")
    if not new_token:
        return
    if (new_token != old_token) != (acquisition is not None):
        raise LedgerError("lease token rotation disagrees with acquisition history")
    if acquisition is not None:
        for key in ("host", "acquired_at"):
            if key in acquisition and acquisition[key] != later[key]:
                raise LedgerError("lease acquisition disagrees with history")
    evidence = renewal or acquisition
    for key in ("heartbeat_at", "expires_at"):
        if evidence is None and prior[key] != later[key]:
            raise LedgerError("lease change without fresh renewal evidence")
        # Legacy entries can omit clocks. Current writers commit both.
        if evidence is not None and key in evidence and evidence[key] != later[key]:
            raise LedgerError("lease chronology disagrees with history")


def guard_continuity(old, new):
    """No silent identity, outcome, attempt, worker or retained-history loss."""
    old, new = validate(old), validate(new)
    if new["revision"] < old["revision"] or (new["revision"] == old["revision"] and new != old):
        raise LedgerError("ledger revision regressed or diverged")
    events = _lease_events(old, new)
    live = {row["id"]: row for row in new["tasks"]}
    immutable = ("repository", "fingerprint", "title", "depends_on", "brief",
                 "source", "branch", "priority", "created_at", "max_attempts", "duplicate_of")
    for row in old["tasks"]:
        current = live.get(row["id"])
        if (current is None or any(current.get(k) != row.get(k) for k in immutable)
                or current["attempts"] < row["attempts"]):
            raise LedgerError("durable ledger task scope or attempts regressed")
        if row["state"] in TERMINAL and current != row:
            raise LedgerError("terminal task evidence changed")
        prior = row.get("lease") or {}
        later = current.get("lease") or {}
        if (prior.get("token") is not None and prior.get("token")==later.get("token")):
            if (current.get("queued") or any(prior.get(k)!=later.get(k)
                    for k in ("worker_id","host","acquired_at"))
                    or _moment(later["heartbeat_at"])<_moment(prior["heartbeat_at"])):
                raise LedgerError("retained lease identity or heartbeat regressed")
            old_worker=old["workers"][prior["worker_id"]]
            new_worker=new["workers"][later["worker_id"]]
            if any(old_worker.get(k)!=new_worker.get(k) for k in ("host","node_id","capacity")):
                raise LedgerError("retained lease worker identity changed")
        if prior.get("quarantined_at") and current.get("lease") != prior:
            # No ordinary release can settle an expired/ambiguous lease.
            # Repeated sync may refresh a queue quarantine timestamp, but
            # cannot remove it or change the reservation identity.
            later = current.get("lease") or {}
            if (not later.get("quarantined_at") or current["state"] != "leased"
                    or current.get("queued") != row.get("queued")
                    or {k:v for k,v in prior.items() if k!="quarantined_at"} !=
                       {k:v for k,v in later.items() if k!="quarantined_at"}
                    or _moment(later["quarantined_at"]) < _moment(prior["quarantined_at"])):
                raise LedgerError("quarantined reservation regressed")
    previous = {row["id"]: row for row in old["tasks"]}
    for ident, current in live.items():
        _guard_lease_change(previous.get(ident, {}), current, events.get(ident, ()))
    for ident, worker in old["workers"].items():
        current = new["workers"].get(ident)
        if (current is None or current.get("registered_at") != worker.get("registered_at")
                or _moment(current["heartbeat_at"]) < _moment(worker["heartbeat_at"])):
            raise LedgerError("durable worker registration or heartbeat regressed")
    return new


def writer(root: Path, config: dict):
    """Serialize read/validate/mutate/write across processes."""
    return file_lock(path(root, config).with_suffix(".lock"))


def save_locked(root: Path, config: dict, doc: dict) -> None:
    """Persist under writer(); reject stale snapshots, never merge them."""
    current = load(root, config)
    validate(doc)
    revision = doc["revision"]
    if (not isinstance(doc, LedgerSnapshot) or doc.source != path(root,config)
            or doc.baseline != current or revision != current["revision"]):
        raise LedgerError("stale ledger snapshot or foreign source; reload and repeat validation")
    doc.require_custody()
    updated = {**doc, "revision": revision + 1, "updated_at": iso()}
    guard_continuity(current, updated)
    if config.get("managed_recovery"):
        from .state_recovery import _no_secrets
        _no_secrets(updated)
    published=save_json(path(root,config),updated,expected_retained=doc.retained,max_bytes=MAX_LEDGER_BYTES)
    verify_retained_state(path(root,config),MAX_LEDGER_BYTES,published)
    doc.accept(updated,published)


def save(root: Path, config: dict, doc: dict) -> None:
    from . import queue
    with writer(root, config):
        validate(doc)
        if any(row["state"] == "leased" and not row.get("queued") for row in doc["tasks"]):
            # Direct snapshot users share the CLI's ledger -> queue boundary.
            with queue._writer(root, config):
                observed = queue.load(root, config)
                validate_bridge(doc, observed)
                observed.require_custody()
                save_locked(root, config, doc)
        else:
            save_locked(root, config, doc)


def _empty() -> dict:
    return {"version": VERSION, "revision": 0, "tasks": [], "workers": {}, "history": [], "updated_at": None}


def _record(doc: dict, event: str, **fields) -> None:
    entry = {"at": iso(), "event": event}
    entry.update(fields)
    doc.setdefault("history", []).append(entry)
    del doc["history"][:-MAX_HISTORY]


def _now(now: datetime | None) -> datetime:
    value = now or utc_now()
    if not isinstance(value,datetime) or value.tzinfo is None:
        raise LedgerError("ledger clock must be timezone aware")
    return value


def _stamp(now: datetime | None) -> str:
    return iso(_now(now))


def _moment(value: str | None) -> datetime | None:
    if not isinstance(value,str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z","+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def fingerprint(repository: str, title: str, source: str | None = None) -> str:
    """Repository plus normalized title define one unit of work.

    ``source`` is intentionally excluded so a duplicate cannot bypass
    prevention by arriving under another issue/action id.
    """
    normalized = re.sub(r"[^a-z0-9 ]+", "", (title or "").strip().lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    material = f"{(repository or '').strip().lower()}|{normalized}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def task(doc: dict, task_id: str) -> dict | None:
    return next((row for row in doc.get("tasks", []) if row.get("id") == task_id), None)


def workers(doc: dict) -> dict:
    return doc.setdefault("workers", {})


def _validate_task_id(task_id: str) -> None:
    if not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id):
        raise LedgerError("task id must be 1-120 safe identifier characters")
    if ".." in task_id:
        raise LedgerError("task id must not contain '..'")


def _branch_fragment(task_id: str) -> str:
    fragment = re.sub(r"[^A-Za-z0-9._-]+", "-", task_id).strip("-.")
    return fragment[:60] or "task"


def _validate_priority(priority: str) -> None:
    if priority not in PRIORITY_ORDER:
        raise LedgerError(f"priority must be one of {sorted(PRIORITY_ORDER)}")


def _transitive_dependencies(doc: dict, task_id: str, seen: set[str] | None = None) -> set[str]:
    seen = seen or set()
    for row in doc.get("tasks", []):
        if row.get("id") == task_id:
            for dependency in row.get("depends_on", []) or []:
                if dependency in seen:
                    continue
                seen.add(dependency)
                seen |= _transitive_dependencies(doc, dependency, seen)
    return seen


def _check_cycle(doc: dict, task_id: str, depends_on: list[str]) -> None:
    for dependency in depends_on:
        if dependency == task_id or task_id in _transitive_dependencies(doc, dependency):
            raise LedgerError(f"dependency cycle detected through {dependency}")


def find_duplicate(doc: dict, *, repository: str, title: str,
                   source: str | None = None) -> dict | None:
    marker = fingerprint(repository, title, source)
    return next(
        (row for row in doc.get("tasks", [])
         if row.get("state") not in TERMINAL and row.get("fingerprint") == marker),
        None,
    )


def add_task(
    doc: dict,
    *,
    task_id: str,
    title: str,
    repository: str,
    priority: str = "P1",
    brief: str | None = None,
    source: str | None = None,
    branch: str | None = None,
    depends_on: list[str] | None = None,
    max_attempts: int = 3,
    allow_duplicate: bool = False,
    now: datetime | None = None,
) -> dict:
    _validate_task_id(task_id)
    _validate_priority(priority)
    if not isinstance(repository, str) or not REPO_RE.fullmatch(repository):
        raise LedgerError("repository must look like owner/name")
    if not str(title or "").strip():
        raise LedgerError("task title is required")
    if task(doc, task_id) is not None:
        raise LedgerError(f"task {task_id} already exists")
    dependencies = [str(dep) for dep in (depends_on or []) if str(dep).strip()]
    if task_id in dependencies:
        raise LedgerError("a task cannot depend on itself")
    if len(set(dependencies)) != len(dependencies):
        raise LedgerError("duplicate dependency")
    missing = [dep for dep in dependencies if task(doc, dep) is None]
    if missing:
        raise LedgerError("unknown dependency: " + ", ".join(missing))
    _check_cycle(doc, task_id, dependencies)
    marker = fingerprint(repository, title, source)
    duplicate = find_duplicate(doc, repository=repository, title=title, source=source)
    if duplicate is not None and not allow_duplicate:
        raise LedgerError(
            f"task {task_id} duplicates active task {duplicate['id']} "
            f"(same repository/title)"
        )
    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or max_attempts < 1:
        raise LedgerError("max_attempts must be a positive integer")
    stamp = _stamp(now)
    row = {
        "id": task_id,
        "title": str(title).strip(),
        "repository": repository,
        "priority": priority,
        "brief": brief or title,
        "source": source,
        "branch": branch,
        "depends_on": dependencies,
        "fingerprint": marker,
        "duplicate_of": duplicate["id"] if duplicate else None,
        "state": "pending",
        "attempts": 0,
        "max_attempts": max_attempts,
        "lease": None,
        "created_at": stamp,
        "updated_at": stamp,
        "last_reason": None,
        "outcome": None,
    }
    doc.setdefault("tasks", []).append(row)
    _record(doc, "task.added", task=task_id, repository=repository,
            priority=priority, duplicate_of=row["duplicate_of"])
    return row


def order_key(row: dict) -> tuple:
    return (
        PRIORITY_ORDER.get(row.get("priority", "P3"), 9),
        row.get("created_at", ""),
        row.get("id", ""),
    )


def dependency_status(doc: dict, row: dict) -> tuple[str, list[str]]:
    return Graph(doc.get("tasks",[]),DEPENDENCY_BLOCKING).status(row)


def repository_reserved(doc: dict, row: dict) -> bool:
    scope = str(row.get("repository", "")).casefold()
    return any(other.get("id") != row.get("id")
               and str(other.get("repository", "")).casefold() == scope
               and (other.get("state") == "leased"
                    or (other.get("queued") and other.get("state") == "pending"))
               for other in doc.get("tasks", []))


def ready_tasks(doc: dict, *, repository: str | None = None,
                limit: int | None = None) -> list[dict]:
    tasks=doc.get("tasks",[])
    graph=Graph(tasks,DEPENDENCY_BLOCKING)
    reserved={row["repository"].casefold() for row in tasks
              if row.get("state")=="leased" or (row.get("queued") and row.get("state")=="pending")}
    rows = [
        row for row in tasks
        if row.get("state") == "pending"
        and not row.get("queued")
        and row["repository"].casefold() not in reserved
        and (repository is None or row.get("repository") == repository)
        and graph.status(row)[0] == "ready"
    ]
    rows.sort(key=order_key)
    return rows[:limit] if limit else rows


def list_tasks(doc: dict, *, state: str | None = None,
               repository: str | None = None) -> list[dict]:
    rows = [
        row for row in doc.get("tasks", [])
        if (state is None or row.get("state") == state)
        and (repository is None or row.get("repository") == repository)
    ]
    rows.sort(key=order_key)
    return rows


def reconcile(doc: dict) -> list[str]:
    """Block pending tasks whose dependencies can no longer complete."""
    graph=Graph(doc.get("tasks",[]),DEPENDENCY_BLOCKING)
    def mark(row,details):
        row["state"]="blocked"
        row["last_reason"]="dependency cannot complete: "+"; ".join(details)
        row["outcome"]="dependency_failed"
        row["updated_at"]=iso()
    changed=graph.reconcile(mark)
    if changed:
        _record(doc, "dependencies.blocked", tasks=changed)
    return changed


def register_worker(
    doc: dict,
    *,
    worker_id: str,
    host: str,
    node_id: str | None = None,
    roles: list[str] | None = None,
    capacity: int = 1,
    now: datetime | None = None,
) -> dict:
    if not isinstance(worker_id, str) or not WORKER_ID_RE.fullmatch(worker_id):
        raise LedgerError("worker id must be 1-60 safe identifier characters")
    if not isinstance(host, str) or not HOST_RE.fullmatch(host):
        raise LedgerError("host must be a short host name")
    if not isinstance(capacity, int) or isinstance(capacity, bool) or not 1 <= capacity <= 8:
        raise LedgerError("capacity must be an integer between 1 and 8")
    host = host.casefold()
    registry = workers(doc)
    existing = registry.get(worker_id)
    stamp = _stamp(now)
    if existing:
        if _moment(existing.get("heartbeat_at")) is None or _now(now) < _moment(existing["heartbeat_at"]):
            raise LedgerError("worker registration clock rollback")
        if _worker_leases(doc,worker_id) and (
                str(existing.get("host","")).casefold() != host or existing.get("node_id") != node_id
                or existing.get("capacity") != capacity):
            raise LedgerError("worker identity/capacity cannot change while leases remain")
    registry[worker_id] = {
        "id": worker_id,
        "host": host,
        "node_id": node_id,
        "roles": sorted({str(role) for role in (roles or []) if str(role).strip()}),
        "capacity": capacity,
        "state": "active",
        "registered_at": (existing or {}).get("registered_at") or stamp,
        "heartbeat_at": stamp,
        "updated_at": stamp,
    }
    _record(doc, "worker.registered", worker=worker_id, host=host, capacity=capacity)
    return registry[worker_id]


def heartbeat_worker(doc: dict, *, worker_id: str, now: datetime | None = None) -> dict:
    worker = workers(doc).get(worker_id)
    if worker is None:
        raise LedgerError(f"unknown worker {worker_id!r}")
    previous = _moment(worker.get("heartbeat_at"))
    if previous is None or _now(now) < previous:
        raise LedgerError("worker heartbeat clock rollback")
    stamp = _stamp(now)
    worker["heartbeat_at"] = stamp
    worker["updated_at"] = stamp
    worker["state"] = "active"
    _record(doc, "worker.heartbeat", worker=worker_id)
    return worker


def _worker_leases(doc: dict, worker_id: str) -> list[dict]:
    return [
        row for row in doc.get("tasks", [])
        if row.get("state") == "leased"
        and (row.get("lease") or {}).get("worker_id") == worker_id
    ]


def _expired(lease: dict, now: datetime) -> bool:
    lease = lease or {}
    acquired, heartbeat, expires = (_moment(lease.get(k)) for k in
                                     ("acquired_at","heartbeat_at","expires_at"))
    return (bool(lease.get("quarantined_at")) or acquired is None or heartbeat is None
            or expires is None or not acquired <= heartbeat <= now < expires)


def sweep_expired(doc: dict, *, now: datetime | None = None) -> list[str]:
    """Quarantine expired ownership; elapsed time is not worker exit proof.

    Preserve the lease, its token and physical/repository reservation.
    Do not reissue until an independently verified recovery adapter exists.
    Queue-owned tasks are reconciled only by the queue bridge.
    """
    moment = _now(now)
    quarantined = []
    for row in doc.get("tasks", []):
        lease = row.get("lease")
        if (row.get("queued") or row.get("state") != "leased" or not lease
                or lease.get("quarantined_at") or not _expired(lease, moment)):
            continue
        lease["quarantined_at"] = _stamp(now)
        row["last_reason"] = "lease expired; worker exit unconfirmed; reservation preserved"
        row["updated_at"] = _stamp(now)
        quarantined.append(row["id"])
    if quarantined:
        _record(doc, "leases.quarantined", tasks=quarantined)
    return quarantined


def lease_task(
    doc: dict,
    *,
    task_id: str,
    worker_id: str,
    host: str | None = None,
    ttl_seconds: int = DEFAULT_LEASE_SECONDS,
    now: datetime | None = None,
) -> dict:
    moment = _now(now)
    sweep_expired(doc, now=moment)
    row = task(doc, task_id)
    if row is None:
        raise LedgerError(f"unknown task {task_id!r}")
    worker = workers(doc).get(worker_id)
    if worker is None:
        raise LedgerError(f"register worker {worker_id!r} before leasing")
    if host and host.casefold() != str(worker.get("host", "")).casefold():
        raise LedgerError("lease host does not match the registered worker host")
    if worker.get("state") != "active":
        raise LedgerError(f"worker {worker_id} is not active")
    heartbeat = _moment(worker.get("heartbeat_at"))
    if heartbeat is None or moment < heartbeat:
        raise LedgerError("worker heartbeat clock rollback")
    if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool) or not 60 <= ttl_seconds <= 86400:
        raise LedgerError("lease ttl must be between 60 and 86400 seconds")
    if row.get("queued"):
        raise LedgerError(f"task {task_id} belongs to the engine queue")
    if row.get("state") != "pending":
        raise LedgerError(f"task {task_id} is {row.get('state')}, not pending")
    status, details = dependency_status(doc, row)
    if status != "ready":
        raise LedgerError(f"task {task_id} dependencies not ready: {'; '.join(details)}")
    if repository_reserved(doc, row):
        raise LedgerError("repository already reserved; avoid overlapping work")
    active = _worker_leases(doc, worker_id)
    capacity = int(worker.get("capacity", 1))
    if len(active) >= capacity:
        raise LedgerError(f"worker {worker_id} already holds {len(active)}/{capacity} lease(s)")
    host_owner = next(
        (other for other in doc.get("tasks", [])
         if other.get("state") == "leased"
         and str((other.get("lease") or {}).get("host", "")).casefold()
         == str(worker.get("host", "")).casefold()),
        None,
    )
    if host_owner is not None:
        raise LedgerError(
            f"host {worker.get('host')} is already reserved by task {host_owner['id']}"
        )
    lease = {
        "token": uuid.uuid4().hex,
        "worker_id": worker_id,
        "host": worker.get("host"),
        "acquired_at": iso(moment),
        "heartbeat_at": iso(moment),
        "expires_at": iso(moment + timedelta(seconds=ttl_seconds)),
    }
    row["lease"] = lease
    row["state"] = "leased"
    row["updated_at"] = _stamp(now)
    _record(doc, "task.leased", task=task_id, worker=worker_id,
            host=worker.get("host"), acquired_at=lease["acquired_at"],
            heartbeat_at=lease["heartbeat_at"], expires_at=lease["expires_at"])
    return row


def _require_live_lease(doc: dict,row: dict, worker_id: str | None,
                        lease_token: str | None, now: datetime) -> dict:
    lease = row.get("lease") or {}
    if row.get("queued"):
        raise LedgerError("queue-owned task must be synchronized through the queue")
    if row.get("state") != "leased" or not worker_id or lease.get("worker_id") != worker_id:
        raise LedgerError("task is not leased by this worker")
    if _expired(lease, now):
        raise LedgerError("lease expired or quarantined; independent exit review required")
    if not lease_token or not lease.get("token") or lease_token != lease["token"]:
        raise LedgerError("missing or stale lease token")
    worker=workers(doc).get(worker_id)
    heartbeat=_moment(worker.get("heartbeat_at")) if worker else None
    if (worker is None or worker.get("state")!="active"
            or worker.get("host","").casefold()!=lease.get("host","").casefold()
            or heartbeat is None or now<heartbeat):
        raise LedgerError("worker identity or heartbeat clock rollback")
    return lease


def renew_lease(
    doc: dict,
    *,
    task_id: str,
    worker_id: str,
    lease_token: str,
    ttl_seconds: int = DEFAULT_LEASE_SECONDS,
    now: datetime | None = None,
) -> dict:
    moment = _now(now)
    row = task(doc, task_id)
    if row is None:
        raise LedgerError(f"unknown task {task_id!r}")
    lease = _require_live_lease(doc,row, worker_id, lease_token, moment)
    if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool) or not 60 <= ttl_seconds <= 86400:
        raise LedgerError("lease ttl must be between 60 and 86400 seconds")
    lease["heartbeat_at"] = iso(moment)
    lease["expires_at"] = iso(moment + timedelta(seconds=ttl_seconds))
    row["updated_at"] = _stamp(now)
    heartbeat_worker(doc, worker_id=worker_id, now=moment)
    _record(doc, "lease.renewed", task=task_id, worker=worker_id,
            heartbeat_at=lease["heartbeat_at"], expires_at=lease["expires_at"])
    return row


def release_lease(
    doc: dict,
    *,
    task_id: str,
    worker_id: str,
    lease_token: str,
    reason: str = "released by worker",
    now: datetime | None = None,
) -> dict:
    row = task(doc, task_id)
    if row is None:
        raise LedgerError(f"unknown task {task_id!r}")
    _require_live_lease(doc,row, worker_id, lease_token, _now(now))
    row["lease"] = None
    row["state"] = "pending"
    row["last_reason"] = reason
    row["updated_at"] = _stamp(now)
    _record(doc, "lease.released", task=task_id, worker=worker_id, reason=reason)
    return row


def finish_task(
    doc: dict,
    *,
    task_id: str,
    state: str,
    worker_id: str | None = None,
    lease_token: str | None = None,
    outcome: str | None = None,
    note: str | None = None,
    now: datetime | None = None,
) -> dict:
    if state not in ("done", "failed", "cancelled", "blocked"):
        raise LedgerError("finish state must be done, failed, cancelled or blocked")
    row = task(doc, task_id)
    if row is None:
        raise LedgerError(f"unknown task {task_id!r}")
    lease = row.get("lease") or {}
    if row.get("queued"):
        raise LedgerError("queue-owned task must be synchronized through the queue")
    if row.get("state") == "leased" or worker_id is not None or lease_token is not None:
        _require_live_lease(doc,row, worker_id, lease_token, _now(now))
    if row.get("state") in TERMINAL:
        if (state != row["state"] or (outcome is not None and outcome != row.get("outcome"))
                or (note is not None and note != row.get("last_reason"))):
            raise LedgerError(f"task {task_id} is already terminal; preserve recorded outcome")
        return row
    if state=="done" and dependency_status(doc,row)[0]!="ready":
        raise LedgerError("cannot complete task with unfinished dependency")
    row["state"] = state
    row["lease"] = None
    row["outcome"] = outcome or state
    row["last_reason"] = note
    row["updated_at"] = _stamp(now)
    _record(doc, "task.finished", task=task_id, state=state,
            worker=worker_id or lease.get("worker_id"), outcome=row["outcome"])
    if state in DEPENDENCY_BLOCKING:
        blocked = _block_descendants(doc, task_id, state=state, note=note, now=now)
        if blocked:
            _record(doc, "dependents.blocked", dependency=task_id, tasks=blocked)
    return row


def _block_descendants(doc: dict, task_id: str, *, state: str, note: str | None,
                       now: datetime | None) -> list[str]:
    def mark(dependent):
        dependent["state"]="blocked"
        dependent["last_reason"]=(f"dependency chain from {task_id} ({state}): {note or ''}").strip()
        dependent["outcome"]="dependency_failed"
        dependent["updated_at"]=_stamp(now)
    return Graph(doc.get("tasks",[]),DEPENDENCY_BLOCKING).descendants(task_id,mark)

def summary(doc: dict) -> dict:
    counts = {state: 0 for state in STATES}
    for row in doc.get("tasks", []):
        state = row.get("state", "pending")
        counts[state] = counts.get(state, 0) + 1
    ready = ready_tasks(doc)
    graph=Graph(doc.get("tasks",[]),DEPENDENCY_BLOCKING)
    waiting = [row for row in doc.get("tasks", [])
               if row.get("state") == "pending" and graph.status(row)[0] == "waiting"]
    repositories = sorted({row.get("repository") for row in doc.get("tasks", [])
                           if row.get("repository")})
    registry = workers(doc)
    return {
        "counts": counts,
        "total": len(doc.get("tasks", [])),
        "ready": len(ready),
        "waiting": len(waiting),
        "blocked_by_dependency": len([
            row for row in doc.get("tasks", [])
            if row.get("state") == "blocked" and (row.get("depends_on") or [])
        ]),
        "repositories": repositories,
        "workers": len(registry),
        "active_workers": sum(1 for worker in registry.values()
                              if worker.get("state") == "active"),
        "active_leases": sum(1 for row in doc.get("tasks", [])
                             if row.get("state") == "leased"),
        "quarantined_leases": sum(1 for row in doc.get("tasks", [])
                                  if row.get("state") == "leased" and
                                  (bool((row.get("lease") or {}).get("quarantined_at")) or
                                   (not row.get("queued") and _expired(row.get("lease") or {}, utc_now())))),
        "duplicate_rejections": sum(1 for entry in doc.get("history", [])
                                    if entry.get("event") == "task.duplicate_rejected"),
    }


def record_duplicate_rejection(doc: dict, *, task_id: str, duplicate_of: str) -> None:
    _record(doc, "task.duplicate_rejected", task=task_id, duplicate_of=duplicate_of)


def queue_matches(row: dict, item: dict) -> bool:
    return (item.get("ledger_origin") == row["id"]
            and item.get("id") == row["id"]
            and item.get("fingerprint") == row.get("fingerprint")
            and item.get("repository") == row.get("repository")
            and item.get("title") == row.get("title")
            and item.get("brief") == (row.get("brief") or row.get("title"))
            and item.get("source") == row.get("source")
            and item.get("priority") == row.get("priority")
            and item.get("max_attempts") == row.get("max_attempts")
            and item.get("branch") == (row.get("branch") or f"granada/{_branch_fragment(row['id'])}")
            and not item.get("tracked_task_id") and not item.get("verify_command")
            and not item.get("context")
            and not any(v for k,v in item.items() if k.startswith("native_"))
            and isinstance(item.get("depends_on"),list)
            and all(isinstance(dep,str) and dep in row["depends_on"] for dep in item["depends_on"])
            and len(set(item["depends_on"])) == len(item["depends_on"]))


def _queue_reservations(index):
    """One operation-local index, including workers with unresolved exit."""
    scopes = {}
    for ident, item in index.items():
        if item["state"] in ("pending", "running") or queue_exit_review(item):
            scopes.setdefault(item["repository"].casefold(), set()).add(ident)
    return scopes


def queue_repository_reserved(queue_doc, row, *, exclude_self=False):
    owners = _queue_reservations(_queue_index(queue_doc)).get(row["repository"].casefold(), set())
    return bool(owners - {row["id"]}) if exclude_self else bool(owners)


def queue_exit_review(item):
    """A blocked dispatch with any worker/claim ambiguity is not a release."""
    return (item.get("state")=="blocked" and
            (item.get("attempts",0)>0 or bool(item.get("session_id"))
             or bool(item.get("tracked_task_id")) or item.get("last_outcome") in
             ("recovery_review","claim_review","review_required","unverified")))


def _queue_index(queue_doc):
    from . import queue as queue_module
    if not isinstance(queue_doc,dict) or not isinstance(queue_doc.get("items"),list):
        raise LedgerError("invalid queue observation")
    result = {}
    for item in queue_doc["items"]:
        if (not isinstance(item,dict) or not isinstance(item.get("id"),str)
                or item["id"] in result or item.get("state") not in queue_module.STATES
                or not isinstance(item.get("repository"),str)):
            raise LedgerError("ambiguous queue inventory")
        result[item["id"]] = item
    return result


def validate_bridge(doc,queue_doc):
    """Validate the complete origin and dependency projection before adoption."""
    from . import queue as queue_module
    validate(doc)
    queue_module.validate(queue_doc)
    rows={row["id"]:row for row in doc["tasks"]}
    index=_queue_index(queue_doc)
    scopes = _queue_reservations(index)
    for row in rows.values():
        if (row["state"] == "leased" and not row.get("queued")
                and row["repository"].casefold() in scopes):
            raise LedgerError("manual lease overlaps queue repository reservation")
    for ident,item in index.items():
        origin=item.get("ledger_origin")
        row=rows.get(ident)
        if origin is not None and (origin!=ident or row is None):
            raise LedgerError("orphan or mismatched queue origin")
        if row is None:
            continue
        if (not queue_matches(row,item) or
                item["depends_on"]!=[dep for dep in row["depends_on"] if dep in index]):
            raise LedgerError("queue identity or exact dependency projection conflict")
        if row["state"] in TERMINAL and item["state"]!=row["state"]:
            raise LedgerError("terminal ledger/queue state conflict")
        if row["state"]=="leased" and not row.get("queued"):
            raise LedgerError("manual lease conflicts with queue identity")
        owners = scopes.get(item["repository"].casefold(), ())
        if ident in owners and len(owners) > 1:
            raise LedgerError("overlapping queue repository reservation")
        if item["state"] in ("pending","running","done"):
            for dep in row["depends_on"]:
                parent=rows[dep]
                mirror=index.get(dep)
                if parent["state"]=="done":
                    continue
                if (mirror is None or mirror["state"]!="done"
                        or parent["state"] in ("failed","cancelled","blocked")
                        or (parent.get("lease") or {}).get("quarantined_at")):
                    raise LedgerError("queue progress lacks completed dependency")
    for ident,row in rows.items():
        if row.get("queued") and ident not in index:
            raise LedgerError("missing queue mirror for reserved task")
    return index


def enqueue_ready(root: Path, config: dict, doc: dict, queue_doc: dict,
                  *, limit: int = 10, branch_prefix: str = "granada", stamp: str | None = None) -> list[str]:
    """Stage both inventories; commit in memory only after all checks pass."""
    from . import queue as queue_module
    validate_bridge(doc,queue_doc)
    if branch_prefix != "granada":
        raise LedgerError("unsupported queue branch prefix; use explicit task branch")
    staged=copy.deepcopy(doc)
    proposed=copy.deepcopy(dict(queue_doc))
    stamp = iso() if stamp is None else stamp
    if _moment(stamp) is None:
        raise LedgerError("invalid promotion timestamp")
    created=_enqueue_ready(root,config,staged,proposed,limit=limit,branch_prefix=branch_prefix,stamp=stamp)
    validate_bridge(staged,proposed)
    doc.update(staged)
    # The caller's queue baseline is retained for disk comparison.
    queue_doc.update(proposed)
    return created


def _enqueue_ready(root: Path, config: dict, doc: dict, queue_doc: dict,
                   *, limit: int, branch_prefix: str, stamp: str) -> list[str]:
    """Mirror ready ledger tasks without dispatching; staged inputs only."""
    from . import queue as queue_module

    if type(limit) is not int or limit < 1:
        raise LedgerError("positive queue promotion limit required")
    index = _queue_index(queue_doc)
    scopes = _queue_reservations(index)
    batch = queue_module.AppendBatch(queue_doc)
    created: list[str] = []
    adopted = 0
    for row in ready_tasks(doc):
        if len(created)+adopted >= limit:
            break
        scope = row["repository"].casefold()
        existing = index.get(row["id"])
        if existing is not None:
            if not queue_matches(row, existing):
                raise LedgerError(f"queue identity conflict for {row['id']}; manual reconciliation required")
            if existing.get("state") != "pending":
                raise LedgerError("existing queue outcome requires explicit sync before promotion")
            if scopes.get(scope, set()) - {row["id"]}:
                raise LedgerError("existing queue mirror overlaps another repository reservation")
            row["queued"] = True
            row["queued_at"] = stamp
            row["updated_at"] = stamp
            adopted += 1
            continue
        if scope in scopes:
            continue
        try:
            item = queue_module.make_item(
                item_id=row["id"],
                title=row["title"],
                repository=row["repository"],
                brief=row.get("brief") or row["title"],
                source=row.get("source"),
                branch=row.get("branch") or f"{branch_prefix}/{_branch_fragment(row['id'])}",
                priority=row.get("priority", "P2"),
                max_attempts=int(row.get("max_attempts", 3)),
                depends_on=[dep for dep in row.get("depends_on", [])
                            if dep in index],
            )
            item["ledger_origin"] = row["id"]
            item["created_at"] = item["updated_at"] = stamp
            batch.add(item)
            index[row["id"]] = item
            scopes[scope] = {row["id"]}
        except queue_module.QueueError:
            continue
        row["queued"] = True
        row["queued_at"] = stamp
        row["updated_at"] = stamp
        created.append(row["id"])
    if created or adopted:
        _record(doc, "queue.promoted", tasks=created, adopted=adopted, at=stamp)
    return created


def sync_from_queue(doc: dict, queue_doc: dict) -> list[str]:
    """Reflect outcomes atomically in memory; a late conflict changes nothing."""
    from . import queue as queue_module
    validate_bridge(doc,queue_doc)
    staged=copy.deepcopy(doc)
    changed=_sync_from_queue(staged,queue_doc)
    validate_bridge(staged,queue_doc)
    doc.update(staged)
    return changed


def _sync_from_queue(doc: dict, queue_doc: dict) -> list[str]:
    """Reconcile on a private staged ledger."""
    from . import queue as queue_module

    index = _queue_index(queue_doc)
    changed: list[str] = []
    mapping = {"done": "done", "failed": "failed", "cancelled": "cancelled",
               "blocked": "blocked", "running": "leased"}
    for row in doc.get("tasks", []):
        item = index.get(row["id"])
        if row.get("state") in TERMINAL:
            if item is not None and (not queue_matches(row,item) or item.get("state") != row["state"]):
                raise LedgerError("terminal ledger/queue identity or state conflict")
            continue
        if item is None:
            if row.get("queued"):
                raise LedgerError(f"missing queue item for {row['id']}; manual reconciliation required")
            continue
        if not queue_matches(row, item):
            raise LedgerError(f"queue identity conflict for {row['id']}; manual reconciliation required")
        if row.get("state") == "leased" and not row.get("queued"):
            raise LedgerError(f"manual lease conflicts with queue item {row['id']}")
        if row.get("queued") and (row.get("lease") or {}).get("quarantined_at"):
            if not queue_exit_review(item):
                raise LedgerError("quarantined queue reservation requires independent exit review")
            continue
        target = "leased" if queue_exit_review(item) else mapping.get(item.get("state"))
        if row.get("state") == target == "blocked" and not row.get("queued"):
            continue
        # Recover a queue write completed before its ledger marker was saved.
        if not row.get("queued"):
            row["queued"] = True
            row["updated_at"] = iso()
            changed.append(row["id"])
        if item.get("state") == "pending":
            if row.get("state") == "leased":
                row["state"] = "pending"
                row["lease"] = None
                row["updated_at"] = iso()
                changed.append(row["id"])
            continue
        if target is None:
            continue
        if target == "leased":
            if row.get("state") != "leased":
                row["state"] = "leased"
                row["lease"] = {
                    "worker_id": "queue-coordinator",
                    "host": "coordinator",
                    "acquired_at": iso(),
                    "heartbeat_at": iso(),
                    "expires_at": iso(utc_now() + timedelta(seconds=DEFAULT_LEASE_SECONDS)),
                }
                row["updated_at"] = iso()
                changed.append(row["id"])
            if queue_exit_review(item):
                row["lease"]["quarantined_at"] = iso()
                row["last_reason"] = "queue worker or claim exit unconfirmed; reservation preserved"
                row["updated_at"] = iso()
                changed.append(row["id"])
            continue
        if row.get("state") == target and not row.get("queued"):
            continue
        row["state"] = target
        row["lease"] = None
        row["queued"] = False
        row["outcome"] = item.get("last_outcome") or target
        row["last_reason"] = item.get("last_reason")
        row["updated_at"] = iso()
        changed.append(row["id"])
        if target in DEPENDENCY_BLOCKING:
            changed.extend(_block_descendants(
                doc, row["id"], state=target, note=row.get("last_reason"), now=None))
    if changed:
        _record(doc, "queue.synchronized", tasks=sorted(set(changed)))
    return sorted(set(changed))


def snapshot(doc: dict) -> dict:
    return copy.deepcopy(doc)
