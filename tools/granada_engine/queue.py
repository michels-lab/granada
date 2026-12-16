"""Persistent work queue for the Granada Engine.

The queue survives process death: every transition is written atomically to
``queue.json`` so an interrupted engine resumes exactly where it stopped.
"""

from __future__ import annotations

import copy
import hashlib
import re
from pathlib import Path

from .config import state_dir, REPO_RE
from .store import file_lock, load_json_custody, save_json, verify_retained_state, MAX_STATE_BYTES
from .util import iso
from .dependency_graph import Graph

VERSION = 2
STATES = ("pending", "running", "done", "blocked", "failed", "cancelled")
TERMINAL = ("done", "failed", "cancelled")
DEPENDENCY_BLOCKING = ("failed", "cancelled", "blocked")
PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


class QueueError(ValueError):
    """Raised for an unusable queue mutation."""


def path(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "queue.json"


class QueueSnapshot(dict):
    """In-memory read baseline, never serialized into queue.json."""
    def __init__(self, doc, source, retained):
        super().__init__(doc)
        self.source = source
        self.retained = retained
        self.raw = retained[0]
        self.baseline = copy.deepcopy(dict(doc))

    def require_custody(self):
        try:
            verify_retained_state(self.source,MAX_STATE_BYTES,self.retained)
        except (OSError,ValueError) as exc:
            raise QueueError("stale queue generation; reload and repeat decision") from exc

    def accept(self, retained):
        self.retained = retained
        self.raw = retained[0]
        self.baseline = copy.deepcopy(dict(self))


def validate(doc):
    if (not isinstance(doc,dict) or type(doc.get("version")) is not int
            or doc["version"] != VERSION or not isinstance(doc.get("items"),list)
            or len(doc["items"])>20_000):
        raise QueueError("invalid queue inventory")
    rows={}
    for row in doc["items"]:
        if (not isinstance(row,dict) or not isinstance(row.get("id"),str)
                or not row["id"].strip() or row["id"] in rows
                or not isinstance(row.get("repository"),str) or not REPO_RE.fullmatch(row["repository"])
                or not isinstance(row.get("title"),str) or not row["title"].strip()
                or not isinstance(row.get("brief"),str) or not row["brief"].strip()
                or row.get("state") not in STATES or not isinstance(row.get("priority"),str)
                or row["priority"] not in PRIORITY_ORDER
                or type(row.get("attempts")) is not int or row["attempts"]<0
                or type(row.get("max_attempts")) is not int or row["max_attempts"]<1
                or row.get("fingerprint")!=fingerprint(row["repository"],row["title"])
                or not isinstance(row.get("depends_on"),list)
                or any(not isinstance(dep,str) or not dep for dep in row["depends_on"])
                or len(set(row["depends_on"]))!=len(row["depends_on"])):
            raise QueueError("invalid or ambiguous queue row")
        rows[row["id"]]=row
    # Missing dependencies are retained for the blocking reconciliation path.
    indegree={key:0 for key in rows}
    children={key:[] for key in rows}
    for key,row in rows.items():
        for dep in row["depends_on"]:
            if dep in rows:
                indegree[key]+=1
                children[dep].append(key)
    ready=[key for key,n in indegree.items() if n==0]
    count=0
    while ready:
        key=ready.pop()
        count+=1
        for child in children[key]:
            indegree[child]-=1
            if indegree[child]==0:
                ready.append(child)
    if count!=len(rows):
        raise QueueError("cyclic queue dependency graph")
    return doc


def load(root: Path, config: dict, *, allow_promotion=False) -> dict:
    if not allow_promotion:
        from .promotion_tx import require_clear
        require_clear(root,config)
    target=path(root,config)
    if config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root,config)
    retained, doc = load_json_custody(target,{"version":VERSION,"items":[]})
    snapshot=QueueSnapshot(normalize_document(doc),target,retained)
    snapshot.require_custody()
    return snapshot


def normalize_document(doc):
    """Pure legacy v1 -> v2 projection; never change the source document."""
    if (not isinstance(doc,dict) or not isinstance(doc.get("items"),list)
            or type(doc.get("version",1)) is not int or doc.get("version",1) not in (1,VERSION)):
        raise QueueError("invalid queue schema; preserve for review")
    doc=copy.deepcopy(doc)
    if doc.get("version",1)==1:
        doc["version"]=VERSION
        for row in doc["items"]:
            if isinstance(row,dict):
                row.setdefault("depends_on",[])
                if isinstance(row.get("repository"),str) and isinstance(row.get("title"),str):
                    row.setdefault("fingerprint",fingerprint(row["repository"],row["title"]))
    return validate(doc)


def guard_continuity(old, new):
    """Shared write/recovery fence: a queue row is a durable work identity.

    A missing branch may be bound once by worktree preparation. Runtime
    outcomes may advance, but identity, attempt history and terminal rows
    must not be rewritten. Legacy duplicates are retained for review;
    no new active fingerprint may collide with retained active work.
    """
    old,new=validate(old),validate(new)
    prior={row["id"]:row for row in old["items"]}
    live={row["id"]:row for row in new["items"]}
    scope=("repository","fingerprint","title","depends_on","brief","source",
           "context","priority","tracked_task_id","verify_command","max_attempts",
           "created_at","ledger_origin","native_target","native_extra_targets","native_edit")
    for ident,row in prior.items():
        successor=live.get(ident)
        if (successor is None or any(successor.get(k)!=row.get(k) for k in scope)
                or successor["attempts"]<row["attempts"]):
            raise QueueError("durable queue identity or attempt counter regressed")
        if row.get("branch") is not None and successor.get("branch")!=row["branch"]:
            raise QueueError("durable queue branch binding changed")
        if row.get("native_base_sha") is not None and successor.get("native_base_sha")!=row["native_base_sha"]:
            raise QueueError("durable queue native base changed")
        if row["state"] in TERMINAL and successor!=row:
            raise QueueError("terminal queue evidence changed")
    active={row["fingerprint"] for row in new["items"]
            if row["id"] in prior and row["state"] not in TERMINAL}
    for row in new["items"]:
        if row["id"] in prior or row["state"] in TERMINAL:
            continue
        if row["fingerprint"] in active:
            raise QueueError("new queue item duplicates active work")
        active.add(row["fingerprint"])
    return new


def require_decision(root,config,doc):
    """Require an unmodified, source-bound queue generation before effects.

    A valid-looking dict, a snapshot of another root, or a locally edited
    decision can never authorize a launch. Persist intentional changes first
    and load a new decision; do not adopt them while preparing a worktree.
    """
    if not isinstance(doc,QueueSnapshot) or doc.source!=path(root,config):
        raise QueueError("dispatch requires a retained queue snapshot from this source")
    doc.require_custody()
    if dict(doc)!=doc.baseline:
        raise QueueError("dispatch requires an unmodified persisted queue decision")
    return doc


def plan_save_locked(root,config,doc):
    """Validate a proposed queue write while the caller owns the writer.

    Shared by publication and the durable session-completion prepare phase.
    Only a compatible concurrent append can change the read generation.
    """
    if not isinstance(doc,QueueSnapshot) or doc.source!=path(root,config):
        raise QueueError("queue save requires a loaded snapshot from this source")
    validate(doc)
    current=load(root,config)
    base={row["id"]:row for row in doc.baseline["items"]}
    live={row["id"]:row for row in current["items"]}
    proposed={row["id"]:row for row in doc["items"]}
    if ({k:v for k,v in current.items() if k!="items"}
            != {k:v for k,v in doc.baseline.items() if k!="items"}):
        raise QueueError("stale queue metadata; reload and repeat decision")
    if any(key not in live or live[key]!=row or key not in proposed
           for key,row in base.items()):
        raise QueueError("stale queue snapshot; reload and repeat decision")
    if any(key in live and key not in base for key in proposed):
        raise QueueError("concurrent queue identity collision")
    new=[row for row in current["items"] if row["id"] not in base]
    # A concurrent append must retain the complete original prefix;
    # reordering/replacing it is not the supported merge operation.
    if new and current["items"][:len(base)]!=doc.baseline["items"]:
        raise QueueError("concurrent queue append lost original prefix")
    # The only supported stale-write exception is a real append.
    # An identical or reformatted replacement is not an append.
    if not new:
        doc.require_custody()
    merged={**doc,"items":doc["items"]+new}
    guard_continuity(current,merged)
    # A direct snapshot save can also append or reopen work. All new manual
    # owners serialize on this queue writer. Never nest the ledger lock here.
    from . import ledger
    if any(key not in live or (row["state"] in ("pending", "running")
            and row["state"] != live[key]["state"]) for key, row in proposed.items()):
        source = ledger.load(root, config)
        ledger.validate_bridge(source, merged)
        source.require_custody()
    if config.get("managed_recovery"):
        from .state_recovery import _no_secrets
        _no_secrets(merged)
    current.require_custody()
    return current,merged,new


def save_locked(root,config,doc):
    """Publish under the caller's existing queue writer; never acquire it twice."""
    current,merged,new=plan_save_locked(root,config,doc)
    published=save_json(path(root,config),merged,expected_retained=current.retained)
    verify_retained_state(path(root,config),MAX_STATE_BYTES,published)
    # Keep references to caller-owned rows used by dispatch/finish.
    doc["items"].extend(new)
    doc.accept(published)


def save(root: Path, config: dict, doc: dict) -> None:
    """Compare existing rows against their read baseline; merge only appends."""
    with _writer(root,config):
        save_locked(root,config,doc)


def _writer(root: Path, config: dict):
    return file_lock(path(root, config).with_suffix(".lock"))


def append_items(root: Path, config: dict, items: list[dict]) -> dict:
    with _writer(root, config):
        doc = load(root, config)
        batch = AppendBatch(doc)
        for item in items:
            batch.add(item)
        save_locked(root, config, doc)
    return doc


def fingerprint(repository: str | None, title: str | None, source: str | None = None) -> str:
    """Stable identity for duplicate prevention across task ids.

    The repository plus the normalized title define the work. ``source`` is
    accepted for call-site compatibility but does not weaken duplicate
    detection, so the same work cannot bypass it via another tracking id.
    """
    normalized = re.sub(r"[^a-z0-9 ]+", "", (title or "").strip().lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    material = f"{(repository or '').strip().lower()}|{normalized}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def make_item(
    *,
    item_id: str,
    title: str,
    repository: str,
    brief: str,
    source: str | None = None,
    branch: str | None = None,
    context: list[str] | None = None,
    priority: str = "P1",
    tracked_task_id: str | None = None,
    verify_command: list[str] | None = None,
    max_attempts: int = 3,
    depends_on: list[str] | None = None,
) -> dict:
    if not item_id or not str(item_id).strip():
        raise QueueError("queue item id is required")
    if priority not in PRIORITY_ORDER:
        raise QueueError(f"priority must be one of {sorted(PRIORITY_ORDER)}")
    if not brief or not str(brief).strip():
        raise QueueError(f"queue item {item_id} needs a non-empty brief")
    dependencies = [str(dep) for dep in (depends_on or []) if str(dep).strip()]
    if item_id in dependencies:
        raise QueueError(f"queue item {item_id} cannot depend on itself")
    if len(set(dependencies)) != len(dependencies):
        raise QueueError(f"queue item {item_id} declares a duplicate dependency")
    display = title or item_id
    return {
        "id": item_id,
        "title": display,
        "repository": repository,
        "source": source,
        "branch": branch,
        "brief": brief,
        "context": list(context or []),
        "priority": priority,
        "tracked_task_id": tracked_task_id,
        "verify_command": list(verify_command) if verify_command else None,
        "depends_on": dependencies,
        "fingerprint": fingerprint(repository, display, source),
        "state": "pending",
        "attempts": 0,
        "max_attempts": max_attempts,
        "provider": None,
        "model": None,
        "session_id": None,
        "created_at": iso(),
        "updated_at": iso(),
        "last_reason": None,
        "last_outcome": None,
    }


class AppendBatch:
    """Append to one private staged queue, indexing existing rows once."""

    def __init__(self, doc):
        self.items = doc.setdefault("items", [])
        self.ids = {row.get("id") for row in self.items}
        self.active = {}
        for row in self.items:
            if row.get("state") not in TERMINAL:
                self.active.setdefault(row.get("fingerprint"), row)

    def add(self, item, *, allow_duplicate=False):
        ident = item["id"]
        if ident in self.ids:
            raise QueueError(f"queue item {ident} already exists")
        key = item.setdefault("fingerprint", fingerprint(
            item.get("repository"), item.get("title"), item.get("source")))
        if not allow_duplicate and key in self.active:
            raise QueueError(f"queue item {ident} duplicates active item {self.active[key]['id']}")
        missing = [dep for dep in item.get("depends_on", []) if dep not in self.ids]
        if missing:
            raise QueueError(f"queue item {ident} depends on unknown item(s): {', '.join(missing)}")
        self.items.append(item)
        self.ids.add(ident)
        if item.get("state") not in TERMINAL:
            self.active.setdefault(key, item)
        return item


def add(doc: dict, item: dict, *, allow_duplicate: bool = False) -> dict:
    return AppendBatch(doc).add(item, allow_duplicate=allow_duplicate)


def dependency_status(doc: dict, item: dict) -> tuple[str, list[str]]:
    """Return ('ready'|'waiting'|'blocked', details) for dependencies."""
    return Graph(doc.get("items",[]),DEPENDENCY_BLOCKING).status(item)


def block_dependents(doc: dict, item_id: str, reason: str) -> list[str]:
    """Mark pending dependents, including descendants, blocked."""
    def mark(entry):
        touch(entry,state="blocked",reason=f"dependency {item_id}: {reason}",
              outcome="dependency_failed")
    return Graph(doc.get("items",[]),DEPENDENCY_BLOCKING).descendants(item_id,mark)


def get(doc: dict, item_id: str) -> dict | None:
    return next((entry for entry in doc.get("items", []) if entry.get("id") == item_id), None)


def touch(item: dict, *, state: str | None = None, reason: str | None = None,
          outcome: str | None = None) -> None:
    if state is not None:
        if state not in STATES:
            raise QueueError(f"unknown queue state {state!r}")
        item["state"] = state
    if reason is not None:
        item["last_reason"] = reason
    if outcome is not None:
        item["last_outcome"] = outcome
    item["updated_at"] = iso()


def order_key(item: dict) -> tuple:
    return (
        PRIORITY_ORDER.get(item.get("priority", "P3"), 9),
        item.get("created_at", ""),
        item.get("id", ""),
    )


def pending(doc: dict, *, skip: set[str] | None = None) -> list[dict]:
    blocked = skip or set()
    graph=Graph(doc.get("items",[]),DEPENDENCY_BLOCKING)
    return sorted(
        [entry for entry in doc.get("items", []) if entry.get("state") == "pending"
         and entry.get("id") not in blocked
         and graph.status(entry)[0] == "ready"],
        key=order_key,
    )


def waiting(doc: dict) -> list[dict]:
    """Pending items held only by unfinished (non-terminal) dependencies."""
    graph=Graph(doc.get("items",[]),DEPENDENCY_BLOCKING)
    return sorted(
        [entry for entry in doc.get("items", []) if entry.get("state") == "pending"
         and graph.status(entry)[0] == "waiting"],
        key=order_key,
    )


def blocked_by_dependency(doc: dict) -> list[dict]:
    graph=Graph(doc.get("items",[]),DEPENDENCY_BLOCKING)
    rows = []
    for entry in doc.get("items", []):
        if entry.get("state") not in ("pending", "blocked"):
            continue
        status, details = graph.status(entry)
        if status == "blocked":
            rows.append({"id": entry.get("id"), "details": details})
    return rows


def reconcile_dependencies(doc: dict) -> list[str]:
    """Block pending items whose dependency can no longer succeed."""
    def mark(entry,details):
        touch(entry,state="blocked",
              reason="dependency cannot complete: "+"; ".join(details),
              outcome="dependency_failed")
    return Graph(doc.get("items",[]),DEPENDENCY_BLOCKING).reconcile(mark)


def counts(doc: dict) -> dict[str, int]:
    tally = {state: 0 for state in STATES}
    for entry in doc.get("items", []):
        tally[entry.get("state", "pending")] = tally.get(entry.get("state"), 0) + 1
    tally["total"] = len(doc.get("items", []))
    return tally


def requeue(item: dict, reason: str) -> None:
    """Return an interrupted or retried item to the pending pool."""
    item["provider"] = None
    item["model"] = None
    item["session_id"] = None
    touch(item, state="pending", reason=reason)


def note_hold(item: dict, reason: str) -> None:
    """Retain the first observation of an unchanged transient hold."""
    if item.get("last_reason")!=reason:
        touch(item,reason=reason)


def snapshot(doc: dict) -> dict:
    return copy.deepcopy(doc)
