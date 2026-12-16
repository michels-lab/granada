"""Session journal and interrupted-session recovery.

Every dispatch is journaled before the provider process starts. Recovery runs
before any new dispatch. Historical PIDs do not authorize termination;
ambiguous sessions and their worktrees are preserved for review.
"""

from __future__ import annotations

import hashlib
import re
import os
from datetime import datetime
from pathlib import Path
from itertools import islice

from .config import state_dir
from . import strict_json
from .store import (MAX_STATE_BYTES, _read_state_bytes, _state_stat, _same_snapshot,
                    load_json, save_json, try_file_lock, retain_state, verify_retained_state)
from .util import clip, iso, pid_alive

VERSION = 1
MAX_PROVIDER_LOG_BYTES = 4_000_000
STATES = ("running", "finished", "failed", "interrupted", "terminated")


def sessions_dir(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "sessions"


SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}")


def path(root: Path, config: dict, session_id: str) -> Path:
    if not isinstance(session_id,str) or not SESSION_ID.fullmatch(session_id) or ".." in session_id or session_id.endswith("."):
        raise ValueError("invalid session identity")
    # Reject ambiguous Windows device names, including on Linux fixtures.
    if re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])",session_id.split(".")[0]):
        raise ValueError("reserved session identity")
    return sessions_dir(root,config) / f"{session_id}.json"


def validate(doc, *, expected=None):
    if (not isinstance(doc,dict) or not isinstance(doc.get("id"),str)
            or not SESSION_ID.fullmatch(doc["id"]) or ".." in doc["id"]
            or (expected is not None and doc["id"]!=expected)
            or not isinstance(doc.get("task_id"),str) or not doc["task_id"].strip()
            or doc.get("state") not in STATES
            or type(doc.get("version",VERSION)) is not int or doc.get("version",VERSION)!=VERSION
            or any(k in doc and type(doc[k]) is not bool for k in ("recovery_pending","capacity_hold","local"))
            or ("ram_mb" in doc and (type(doc["ram_mb"]) is not int or doc["ram_mb"]<0))
            or doc.get("launch_phase") not in (None,"launch_intent","spawned")
            or (doc.get("capacity_hold") is True and doc["state"]!="interrupted")):
        raise ValueError("invalid or mismatched session journal")
    for key in ("pid","engine_pid"):
        if doc.get(key) is not None and (type(doc[key]) is not int or doc[key]<=0):
            raise ValueError("invalid session PID")
    if (doc.get("launch_phase")=="launch_intent" and doc.get("pid") is not None
            or doc.get("launch_phase")=="spawned" and (doc.get("pid") is None or doc.get("engine_pid") is None)):
        raise ValueError("inconsistent session launch identity")
    if doc["id"].endswith(".") or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])",doc["id"].split(".")[0]):
        raise ValueError("invalid session identity")
    if "output_identity" in doc:
        identities=doc["output_identity"]
        if (not isinstance(identities,dict) or set(identities)!={"stdout","stderr"}
                or any(not isinstance(v,dict) or set(v)!={"device","inode"}
                       or type(v["device"]) is not int or v["device"]<0
                       or type(v["inode"]) is not int or v["inode"]<=0
                       for v in identities.values())
                or identities["stdout"]==identities["stderr"]
                or doc.get("launch_phase") not in ("launch_intent","spawned")):
            raise ValueError("invalid provider output identity")
    if "spawn_attempt" in doc:
        marker=doc["spawn_attempt"]
        if (not isinstance(marker,dict) or set(marker)!={"scope","attempted_at"}
                or marker["scope"]!="owned_fixture_popen" or "output_identity" not in doc):
            raise ValueError("invalid owned spawn attempt")
        try:
            at=datetime.fromisoformat(marker["attempted_at"])
            if at.tzinfo is None:
                raise ValueError("spawn attempt requires timezone")
        except (ValueError,TypeError) as exc:
            raise ValueError("invalid owned spawn attempt timestamp") from exc
    if "spawn_rejected" in doc and (doc["spawn_rejected"] is not True
            or "spawn_attempt" not in doc or doc.get("launch_phase")!="launch_intent"):
        raise ValueError("invalid spawn rejection receipt")
    receipt=doc.get("child_exit")
    if receipt is not None:
        if (not isinstance(receipt,dict) or set(receipt)!={"scope","pid","engine_pid","returncode","observed_at","descendants_confirmed"}
                or receipt["scope"]!="owned_child_only" or receipt["pid"]!=doc.get("pid")
                or receipt["engine_pid"]!=doc.get("engine_pid") or type(receipt["returncode"]) is not int
                or receipt["descendants_confirmed"] is not False or doc.get("launch_phase")!="spawned"):
            raise ValueError("invalid owned child exit receipt")
        try:
            observed=datetime.fromisoformat(receipt["observed_at"])
            started=datetime.fromisoformat(doc["started_at"])
            if observed.tzinfo is None or started.tzinfo is None or observed<started:
                raise ValueError("invalid child exit chronology")
        except (ValueError,TypeError,KeyError,OverflowError) as exc:
            raise ValueError("invalid child exit chronology") from exc
    if "output_receipt" in doc:
        evidence=doc["output_receipt"]
        if (receipt is None or "output_identity" not in doc or not isinstance(evidence,dict)
                or set(evidence)!={"scope","stdout","stderr"}
                or evidence["scope"]!="bounded_owned_child_output"
                or any(not isinstance(evidence[key],dict)
                       or set(evidence[key])!={"sha256","bytes"}
                       or not isinstance(evidence[key]["sha256"],str)
                       or not re.fullmatch(r"[0-9a-f]{64}",evidence[key]["sha256"])
                       or type(evidence[key]["bytes"]) is not int
                       or not 0<=evidence[key]["bytes"]<=MAX_PROVIDER_LOG_BYTES
                       for key in ("stdout","stderr"))):
            raise ValueError("invalid provider output receipt")
    if "outcome_intent" in doc:
        intent=doc["outcome_intent"]
        if ("output_receipt" not in doc or not isinstance(intent,dict)
                or set(intent)!={"scope","classification"}
                or intent["scope"]!="fixture_outcome_application"
                or intent["classification"] not in ("ok","error","empty","timeout","spawn_error",
                    "quota_exhausted","resource_exhausted","unavailable")):
            raise ValueError("invalid fixture outcome intent")
    if "queue_settlement" in doc:
        from .queue_settlement import validate as validate_settlement
        if doc["state"] not in ("finished","failed"):
            raise ValueError("fixture settlement requires terminal session")
        if doc.get("launch_phase")=="spawned" and receipt is None:
            raise ValueError("fixture settlement lacks owned child exit")
        validate_settlement(doc["queue_settlement"],doc)
    return doc


def interruption_requires_hold(doc):
    """A root exit or settled queue does not prove descendant/authority release."""
    return bool(doc.get("capacity_hold") is True or doc.get("launch_phase") is not None
                or doc.get("tracked_task_id") or doc.get("claim_owner"))


def has_capacity_hold(doc):
    # Old interrupted journals may lack the explicit flag. Never reinterpret
    # that historical omission as a verified capacity release.
    return doc["state"] == "interrupted" and interruption_requires_hold(doc)


def capacity_reserved(doc):
    return doc["state"]=="running" or doc.get("recovery_pending") is True or has_capacity_hold(doc)


def quota_held_providers(rows):
    """Conservative fixture provider holds derived from durable terminal evidence.

    A quota/billing rejection is not reset by losing state.json or waiting.
    The production supervisor has a separate account-graph policy; this
    fixture helper makes no inference about real account aliases.
    """
    held=set()
    for row in rows:
        if row.get("state")=="failed" and row.get("outcome")=="quota_exhausted":
            name=row.get("provider")
            if not isinstance(name,str) or not name.strip():
                raise ValueError("quota rejection provider identity missing; review required")
            held.add(name.casefold())
    return held


def repository_hold(sessions,repository):
    """Reserve the complete repository scope while any session owns capacity.

    Historical active records without an attributable repository cannot
    establish that a new repository is independent. Never infer release
    from a terminal-looking process or a different task identifier.
    """
    from .config import REPO_RE
    if not isinstance(repository,str) or not REPO_RE.fullmatch(repository):
        return "unverified task repository scope"
    target=repository.casefold()
    unknown=False
    for session in sessions:
        if not capacity_reserved(session):
            continue
        value=session.get("repository")
        if not isinstance(value,str) or not REPO_RE.fullmatch(value):
            unknown=True
            continue
        if value.casefold()==target:
            return ("repository held by interrupted session; independent review required"
                    if has_capacity_hold(session) else
                    "repository already reserved by an unresolved session")
    return "unverified active session repository scope; independent review required" if unknown else None


def guard_transition(old,new):
    """Keep observed identity, terminal state and unresolved capacity monotonic."""
    for key in ("id","task_id","repository","branch","base_sha","worktree","provider","model",
                "local","ram_mb","dispatch_mode","tracked_task_id","claim_owner","engine_pid","started_at"):
        if key in old and old[key]!=new.get(key):
            raise ValueError("session identity changed: "+key)
    if old.get("pid") is not None and old["pid"]!=new.get("pid"):
        raise ValueError("session PID identity changed")
    if old.get("launch_phase")=="spawned" and new.get("launch_phase")!="spawned":
        raise ValueError("session launch phase regressed")
    if old.get("launch_phase")=="launch_intent" and new.get("launch_phase") not in ("launch_intent","spawned"):
        raise ValueError("session launch intent disappeared")
    if old["state"]!="running" and (new["state"]!=old["state"]
            or any(k in old and old[k]!=new.get(k) for k in ("ended_at","exit_code","outcome","launch_phase","pid"))):
        raise ValueError("terminal session evidence changed")
    if old.get("capacity_hold") is True and new.get("capacity_hold") is not True:
        raise ValueError("unresolved capacity hold is immutable")
    if has_capacity_hold(old) and not has_capacity_hold(new):
        raise ValueError("unresolved capacity hold is immutable")
    if "output_identity" in old and old["output_identity"]!=new.get("output_identity"):
        raise ValueError("provider output identity is immutable")
    for marker in ("spawn_attempt","spawn_rejected"):
        if marker in old and old[marker]!=new.get(marker):
            raise ValueError("owned spawn evidence is immutable")
    if "output_receipt" in old and old["output_receipt"]!=new.get("output_receipt"):
        raise ValueError("provider output receipt is immutable")
    if "outcome_intent" in old and old["outcome_intent"]!=new.get("outcome_intent"):
        raise ValueError("fixture outcome intent is immutable")
    if old.get("child_exit") is not None and old["child_exit"]!=new.get("child_exit"):
        raise ValueError("owned child exit receipt is immutable")
    if "queue_settlement" in old and old["queue_settlement"]!=new.get("queue_settlement"):
        raise ValueError("fixture queue settlement is immutable")
    if "queue_settlement" in old and old.get("recovery_pending") is False and new.get("recovery_pending") is not False:
        raise ValueError("fixture queue settlement acknowledgment regressed")
    if "queue_settlement" in new and "queue_settlement" not in old and old["state"]!="running":
        raise ValueError("fixture queue settlement requires running preimage")


def writer(root, config):
    """Single session inventory writer domain, shared with backup/migration."""
    state = state_dir(root, config)
    state.mkdir(parents=True, exist_ok=True)
    return try_file_lock(state / "sessions.lock")


def _require_primary(root, config):
    if config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root, config)


def _checked_directory(directory):
    if (directory.is_symlink() or getattr(directory, "is_junction", lambda: False)()
            or (directory.exists() and not directory.is_dir())):
        raise ValueError("unsafe session directory")
    return directory


def _directory(root, config):
    return _checked_directory(sessions_dir(root, config))


def _read_file(target, limit=MAX_STATE_BYTES, *, with_custody=False):
    retained=retain_state(target,limit)
    raw=retained[0]
    doc=None if raw is None else validate(strict_json.loads(raw.decode("utf-8")),expected=target.stem)
    verify_retained_state(target,limit,retained)
    return (retained,doc) if with_custody else (raw,doc)


def _read(root, config, session_id):
    _directory(root, config)
    return _read_file(path(root, config, session_id))


def validate_inventory(rows):
    """One identity and at most one unresolved session per task, including archives."""
    seen, active_tasks = set(), set()
    for doc in rows:
        validate(doc)
        ident = doc["id"].casefold()
        if ident in seen:
            raise ValueError("ambiguous session identity")
        seen.add(ident)
        if capacity_reserved(doc):
            if doc["task_id"] in active_tasks:
                raise ValueError("multiple unresolved sessions for task")
            active_tasks.add(doc["task_id"])
    return rows


def _directory_identity(directory):
    directory=_checked_directory(directory)
    try:
        info=directory.stat()
    except FileNotFoundError:
        return None
    return info.st_dev,info.st_ino


def _session_names(directory,limit):
    values=sorted(islice(directory.glob("*.json"),limit+1))
    if len(values)>limit:
        raise ValueError("session inventory exceeds review bound")
    return values


class SessionInventory(dict):
    """A bounded logical inventory with private generation custody."""
    def __init__(self,directory,identity,limit):
        super().__init__()
        self.directory,self.identity,self.limit=directory,identity,limit
        self.retained={}

    def require_custody(self):
        try:
            if (_directory_identity(self.directory)!=self.identity
                    or set(_session_names(self.directory,self.limit))!=set(self.retained)):
                raise ValueError("session inventory changed")
            for member,retained in self.retained.items():
                verify_retained_state(member,MAX_STATE_BYTES,retained)
            if (_directory_identity(self.directory)!=self.identity
                    or set(_session_names(self.directory,self.limit))!=set(self.retained)):
                raise ValueError("session inventory changed")
        except (OSError,ValueError) as exc:
            raise ValueError("session preimage changed; preserve inventory") from exc

    def advance(self,member,doc,published):
        self.retained[member]=published
        self[member.stem]=(published[0],doc)


def _snapshot_directory(directory, *, limit=20000, max_bytes=64*1024*1024):
    """Bounded independent inventory; no writer lock or state creation."""
    directory=_checked_directory(Path(directory))
    rows=SessionInventory(directory,_directory_identity(directory),limit)
    remaining=max_bytes
    for file in _session_names(directory,limit):
        retained,doc=_read_file(file,min(MAX_STATE_BYTES,remaining),with_custody=True)
        if retained[0] is None:
            raise ValueError("session disappeared during inventory; preserve evidence")
        remaining-=len(retained[0])
        rows.advance(file,doc,retained)
    validate_inventory([doc for _,doc in rows.values()])
    rows.require_custody()
    return rows


def _snapshot(root, config):
    return _snapshot_directory(_directory(root, config))


def inspect_directory(directory, *, limit=500, max_bytes=16*1024*1024):
    """Read-only observer: require the same complete byte inventory twice.

    No locks are created and no missing directory is interpreted as an idle
    host. The dashboard uses this same validator, not a parallel session
    schema or partial scan.
    """
    directory = _checked_directory(Path(directory))
    if not directory.is_dir():
        raise ValueError("session inventory not observed")
    if type(limit) is not int or limit < 1 or type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("invalid session inventory bound")
    before = _snapshot_directory(directory, limit=limit, max_bytes=max_bytes)
    after = _snapshot_directory(directory, limit=limit, max_bytes=max_bytes)
    if not directory.is_dir() or before != after:
        raise ValueError("session inventory changed during observation")
    before.require_custody()
    return [doc for _, doc in before.values()]


def _replace(root, config, session, retained, old):
    validate(session)
    guard_transition(old, session)
    if config.get("managed_recovery"):
        from .state_recovery import _no_secrets
        _no_secrets(session)
    target=path(root,config,session["id"])
    published=save_json(target,session,expected_retained=retained)
    verify_retained_state(target,MAX_STATE_BYTES,published)
    return published


def launch_owned_child(root,config,session,handles,launch,*,recheck):
    """Last launch boundary; serialize the exact queue and session preimages.

    The caller already owns the queue writer. No provider may be invoked
    on a replaced session, changed task or changed output destination.
    The callback retains its newly created handle before returning.
    """
    _require_fixture(root,config)
    if (session.get("state")!="running" or session.get("launch_phase")!="launch_intent"
            or session.get("engine_pid")!=os.getpid() or session.get("pid") is not None
            or not session.get("output_identity") or set(handles)!={"stdout","stderr"}
            or "spawn_attempt" in session):
        raise ValueError("launch requires current owned intent and output handles")
    with writer(root,config):
        _require_primary(root,config)
        inventory=_snapshot(root,config)
        found=inventory.get(session["id"])
        if found is None or found[1]!=session:
            raise ValueError("launch intent preimage changed")
        paths=output_paths(root,config,session["id"])
        for key,target in paths.items():
            named=_state_stat(target)
            opened=os.fstat(handles[key].fileno())
            if (named is None or not os.path.samestat(named,opened)
                    or session["output_identity"][key]!={"device":named.st_dev,"inode":named.st_ino}):
                raise ValueError("launch output identity changed")
        inventory.require_custody()
        recheck()
        # Persist the single-use invocation fence before calling Popen. An
        # exception or a process crash after this write is never a retry grant.
        target=path(root,config,session["id"])
        marked={**session,"spawn_attempt":{"scope":"owned_fixture_popen","attempted_at":iso()}}
        published=_replace(root,config,marked,inventory.retained[target],session)
        inventory.advance(target,marked,published)
        inventory.require_custody()
        recheck()
        proc=launch()
        if proc is None:
            # The fixture caller returns None only for a caught Popen OSError.
            # This is a rejected invocation receipt, not process-tree evidence.
            rejected={**marked,"spawn_rejected":True}
            published=_replace(root,config,rejected,inventory.retained[target],marked)
            inventory.advance(target,rejected,published)
            inventory.require_custody()
            return rejected,None
        return marked,proc


def record_spawn(root,config,session,proc):
    """Bind a newly returned owned handle to its exact launch-intent journal."""
    _require_fixture(root,config)
    if (session.get("state")!="running" or session.get("launch_phase")!="launch_intent"
            or session.get("engine_pid")!=os.getpid()
            or not session.get("output_identity") or "spawn_attempt" not in session
            or session.get("spawn_rejected") is True or type(proc.pid) is not int or proc.pid<=0):
        raise ValueError("spawn requires exact owned launch intent")
    return _update(root,config,session["id"],{"pid":proc.pid,"launch_phase":"spawned"},
                   expected=session)


def signal_owned_child(root,config,session,proc,action,*,recheck):
    """Signal only the retained current coordinator's handle, never a PID.

    Serialize the identity check and signal with cooperative journal writers.
    Revalidate queue custody immediately before either termination signal.
    Waiting for process exit is separate from signaling and from settlement.
    """
    _require_fixture(root,config)
    if action not in ("terminate","kill"):
        raise ValueError("invalid owned child signal")
    with writer(root,config):
        _require_primary(root,config)
        _directory(root,config)
        target=path(root,config,session["id"])
        retained,current=_read_file(target,with_custody=True)
        if (current!=session or current.get("state")!="running"
                or current.get("launch_phase")!="spawned"
                or current.get("engine_pid")!=os.getpid() or current.get("pid")!=proc.pid):
            raise ValueError("owned child signal identity mismatch")
        verify_retained_state(target,MAX_STATE_BYTES,retained)
        recheck()
        if proc.poll() is None:
            getattr(proc,action)()


def record_child_exit(root,config,session,proc,returncode):
    with writer(root, config):
        _require_primary(root, config)
        _directory(root,config)
        target=path(root,config,session["id"])
        retained,current=_read_file(target,with_custody=True)
        if (current!=session or current.get("state")!="running" or current.get("launch_phase")!="spawned"
                or current.get("engine_pid")!=os.getpid() or current.get("pid")!=proc.pid
                or type(returncode) is not int or proc.poll()!=returncode):
            raise ValueError("owned child exit identity mismatch")
        receipt={"scope":"owned_child_only","pid":proc.pid,"engine_pid":os.getpid(),
                 "returncode":returncode,"observed_at":iso(),"descendants_confirmed":False}
        if current.get("child_exit") is not None:
            if any(current["child_exit"][k]!=v for k,v in receipt.items() if k!="observed_at"):
                raise ValueError("owned child exit receipt changed")
            verify_retained_state(target,MAX_STATE_BYTES,retained)
            return current
        updated = {**current, "child_exit": receipt}
        _replace(root,config,updated,retained,current)
        return updated


class AdmissionRejected(ValueError):
    """The current durable inventory no longer supports an intended launch."""


def reserve_launch(root,config,session,*,recheck=None):
    """Recompute capacity inside the same writer transaction that reserves it."""
    _require_fixture(root,config)
    if session.get("launch_phase")!="launch_intent" or session.get("state")!="running":
        raise ValueError("fresh launch intent required")
    from . import resources
    policy=config["engine"]
    def check(rows):
        if session["provider"].casefold() in quota_held_providers(rows):
            raise AdmissionRejected("durable quota rejection retained for independent review")
        result=resources.admission(rows,max_developers=policy["max_developers"],
            max_local_models=policy["max_local_models"],ram_mb=session["ram_mb"],
            local=session["local"],reserved_mb=policy["ram"]["reserved_mb"],
            max_committed_mb=policy["ram"]["max_committed_mb"])
        if not result.allowed:
            raise AdmissionRejected(result.reason)
    save(root,config,session,_admission_check=check,_recheck=recheck)


def save(root: Path, config: dict, session: dict, *, _admission_check=None,_recheck=None) -> None:
    """Create a new session only; existing identities require an explicit update."""
    validate(session)
    if session.get("child_exit") is not None:
        raise ValueError("child exit receipt requires owned process observation")
    if "output_identity" in session:
        raise ValueError("provider output identity requires owned handles")
    if "spawn_attempt" in session or "spawn_rejected" in session:
        raise ValueError("spawn evidence requires owned launch boundary")
    if "output_receipt" in session:
        raise ValueError("provider output receipt requires owned child exit")
    if "outcome_intent" in session:
        raise ValueError("fixture outcome intent requires explicit admission")
    if "queue_settlement" in session:
        raise ValueError("fixture queue settlement requires explicit completion")
    with writer(root, config):
        _require_primary(root, config)
        existing = _snapshot(root, config)
        if any(ident.casefold() == session["id"].casefold() for ident in existing):
            raise ValueError("session already exists; use explicit update")
        rows=[doc for _,doc in existing.values()]
        validate_inventory(rows+[session])
        if session.get("launch_phase")=="launch_intent" and session["state"]=="running":
            reason=repository_hold(rows,session.get("repository"))
            if reason:
                raise AdmissionRejected(reason)
        if _admission_check is not None:
            _admission_check(rows)
        if config.get("managed_recovery"):
            from .state_recovery import _no_secrets
            _no_secrets(session)
        existing.require_custody()
        if _recheck is not None:
            _recheck()
        target=path(root,config,session["id"])
        published=save_json(target,session,expected_retained=(None,None))
        if existing.identity is None:
            existing.identity=_directory_identity(existing.directory)
        existing.advance(target,session,published)
        existing.require_custody()
        if _recheck is not None:
            _recheck()


def load_all(root: Path, config: dict) -> list[dict]:
    _require_primary(root, config)
    first = _snapshot(root, config)
    if _snapshot(root, config) != first:
        raise ValueError("session inventory changed during read")
    first.require_custody()
    return [doc for _, doc in first.values()]


def active(root: Path, config: dict) -> list[dict]:
    return [s for s in load_all(root,config) if s["state"]=="running"]


def find(root: Path, config: dict, session_id: str) -> dict | None:
    _require_primary(root, config)
    return _read(root, config, session_id)[1]


def update(root: Path, config: dict, session_id: str, **fields) -> dict | None:
    if "queue_settlement" in fields:
        raise ValueError("fixture queue settlement requires explicit completion")
    if "output_identity" in fields:
        raise ValueError("provider output identity requires owned handles")
    if "spawn_attempt" in fields or "spawn_rejected" in fields:
        raise ValueError("spawn evidence requires owned launch boundary")
    if "output_receipt" in fields:
        raise ValueError("provider output receipt requires owned child exit")
    if "outcome_intent" in fields:
        raise ValueError("fixture outcome intent requires explicit admission")
    return _update(root,config,session_id,fields)


def _require_fixture(root,config):
    marker=Path(root)/".michelslab"/"standalone-granada.json"
    if config.get("managed_recovery") or marker.exists() or marker.is_symlink():
        raise ValueError("development fixture required")


def output_paths(root,config,session_id):
    target=path(root,config,session_id)
    _directory(root,config)
    return {"stdout":target.with_suffix(".out"),"stderr":target.with_suffix(".err")}


def record_output_identity(root,config,session,handles):
    """Bind newly created provider logs before any subprocess launch."""
    _require_fixture(root,config)
    if (session.get("state")!="running" or session.get("launch_phase")!="launch_intent"
            or "output_identity" in session or set(handles)!={"stdout","stderr"}):
        raise ValueError("provider output requires fresh launch intent")
    paths=output_paths(root,config,session["id"])
    def observe():
        result={}
        for key,target in paths.items():
            named=_state_stat(target)
            opened=os.fstat(handles[key].fileno())
            if named is None or not _same_snapshot(named,_state_stat(target)) or not os.path.samestat(named,opened):
                raise ValueError("provider output handle identity changed")
            result[key]={"device":named.st_dev,"inode":named.st_ino}
        return result
    identity=observe()
    def recheck():
        if observe()!=identity:
            raise ValueError("provider output handle identity changed")
    return _update(root,config,session["id"],{"output_identity":identity},
                   expected=session,recheck=recheck)


def _provider_output_observation(root,config,session):
    """Retain both original, bounded log generations as one observation."""
    validate(session)
    identities=session.get("output_identity")
    if not identities:
        raise ValueError("provider output identity unavailable")
    paths=output_paths(root,config,session["id"])
    observations={}
    for key,target in paths.items():
        retained=retain_state(target,MAX_PROVIDER_LOG_BYTES)
        raw,info=retained
        if raw is None or identities[key]!={"device":info.st_dev,"inode":info.st_ino}:
            raise ValueError("provider output identity missing or replaced")
        observations[key]=retained
    def recheck():
        for key,target in paths.items():
            verify_retained_state(target,MAX_PROVIDER_LOG_BYTES,observations[key])
    recheck()
    return observations,recheck


def read_provider_output(root,config,session):
    observations,_=_provider_output_observation(root,config,session)
    return tuple(observations[key][0].decode("utf-8",errors="replace")
                 for key in ("stdout","stderr"))


def record_provider_output(root,config,session):
    """Bind exactly the bytes classified by the coordinator to the exit journal.

    This is bounded root-child output evidence, not a process-tree exit or
    proof that a provider completed its assigned task.
    """
    _require_fixture(root,config)
    if session.get("state")!="running" or not session.get("child_exit"):
        raise ValueError("provider output receipt requires owned child exit")
    observations,recheck=_provider_output_observation(root,config,session)
    evidence={"scope":"bounded_owned_child_output"}
    for key,(raw,_) in observations.items():
        evidence[key]={"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)}
    if "output_receipt" in session and session["output_receipt"]!=evidence:
        raise ValueError("provider output changed after durable observation")
    updated=_update(root,config,session["id"],{"output_receipt":evidence},
                    expected=session,recheck=recheck)
    return updated,*(observations[key][0].decode("utf-8",errors="replace")
                     for key in ("stdout","stderr"))


def record_outcome_intent(root,config,session,classification,*,recheck):
    """Fence outcome/verification effects before they may be attempted.

    A surviving intent without a terminal settlement cannot tell us whether
    verification, cooldown publication or authority closure already ran.
    It is deliberately not a replay authorization.
    """
    _require_fixture(root,config)
    if (session.get("state")!="running" or not session.get("output_receipt")
            or "outcome_intent" in session):
        raise ValueError("fixture outcome already attempted or missing output receipt")
    return _update(root,config,session["id"],{"outcome_intent":{
        "scope":"fixture_outcome_application","classification":classification}},
        expected=session,recheck=recheck)


def record_completion(root,config,session,before,after,**fields):
    _require_fixture(root,config)
    from . import queue,queue_settlement
    if fields.get("state") not in ("finished","failed") or fields.get("recovery_pending") is not True:
        raise ValueError("fixture completion must retain pending recovery")
    if (session.get("launch_phase")=="spawned" and "output_identity" in session
            and ("output_receipt" not in session or "outcome_intent" not in session)):
        raise ValueError("fixture completion lacks durable output and outcome intent")
    if not isinstance(after,queue.QueueSnapshot) or before!=after.baseline:
        raise ValueError("fixture completion requires exact queue read baseline")
    # Lock order matches recovery: queue -> sessions. The same queue planner
    # guards prepare and publish, including a compatible concurrent append.
    with queue._writer(root,config):
        current,merged,_=queue.plan_save_locked(root,config,after)
        # The effect was computed against the retained decision baseline.
        # Compatible appends after that decision are verified by the shared
        # writer plan, but are not retroactively part of the failure receipt.
        # Otherwise a newly appended dependent could prevent the terminal
        # journal from being published after verification already ran.
        receipt=queue_settlement.prepare(session,before,after)
        terminal={**session,**fields,"queue_settlement":receipt}
        validate(terminal)
        _,needed=queue_settlement.reconcile(merged,terminal)
        if needed:
            raise ValueError("fixture completion target is not exact")
        return _update(root,config,session["id"],{**fields,"queue_settlement":receipt},
                       expected=session,recheck=current.require_custody)


def acknowledge_completion(root,config,session):
    """Retire only the queue recovery marker, not native process authority."""
    _require_fixture(root,config)
    from . import queue,queue_settlement
    if "queue_settlement" not in session or session.get("recovery_pending") is not True:
        raise ValueError("pending fixture completion required")
    with queue._writer(root,config):
        current=queue.load(root,config)
        _,needed=queue_settlement.reconcile(current,session)
        if needed:
            raise ValueError("fixture queue settlement not committed")
        return _update(root,config,session["id"],{"recovery_pending":False},
                       expected=session,acknowledge=True,recheck=current.require_custody)


def record_uncertain_exit(root,config,session,detail):
    """Record uncertainty only against the session actually observed."""
    _require_fixture(root,config)
    if session.get("state")!="running":
        raise ValueError("uncertain exit requires running session")
    return _update(root,config,session["id"],{"detail":clip(detail)},
                   expected=session)


def record_interruption(root,config,session,reason):
    """Publish interruption against the exact observed running session."""
    _require_fixture(root,config)
    if session.get("state")!="running":
        raise ValueError("interruption requires running session")
    if session.get("launch_phase")=="spawned" and session.get("child_exit") is None:
        raise ValueError("owned interruption lacks child exit observation")
    fields=dict(state="interrupted",outcome="interrupted",ended_at=iso(),
                recovery_pending=True,detail=clip(reason+"; worktree preserved"))
    if interruption_requires_hold(session):
        fields["capacity_hold"]=True
    return _update(root,config,session["id"],fields,expected=session)


def acknowledge_interruption(root,config,session,expected_item):
    """Retire only a committed queue interruption; never release capacity.

    The caller's published row and session are the preimages. A changed
    queue owner, a new outcome, or a running row cannot erase recovery.
    Compatible appends do not invalidate an unchanged settled row.
    """
    _require_fixture(root,config)
    from . import queue
    if (session.get("state")!="interrupted" or session.get("recovery_pending") is not True
            or "queue_settlement" in session):
        raise ValueError("pending interruption required")
    with queue._writer(root,config):
        current=queue.load(root,config)
        row=queue.get(current,session["task_id"])
        if (row is None or row!=expected_item
                or (session.get("repository") is not None
                    and row.get("repository")!=session["repository"])
                or row.get("session_id") not in (None,session["id"])):
            raise ValueError("interruption queue acknowledgment preimage conflict")
        if row["state"]=="pending":
            if (interruption_requires_hold(session) or row.get("tracked_task_id")
                    or any(row.get(k) is not None for k in ("session_id","provider","model"))):
                raise ValueError("interruption retry retains unresolved ownership")
        elif row["state"]!="blocked":
            raise ValueError("interruption queue settlement not committed")
        fields={"recovery_pending":False}
        if has_capacity_hold(session):
            fields["capacity_hold"]=True
        return _update(root,config,session["id"],fields,expected=session,
                       acknowledge=True,recheck=current.require_custody)


def _update(root,config,session_id,fields,*,expected=None,acknowledge=False,recheck=None):
    if "id" in fields or "task_id" in fields:
        raise ValueError("session identity is immutable")
    if "child_exit" in fields:
        raise ValueError("child exit receipt requires owned process observation")
    path(root, config, session_id)
    with writer(root, config):
        _require_primary(root, config)
        inventory = _snapshot(root, config)
        if session_id not in inventory:
            if expected is not None:
                raise ValueError("fixture completion session missing")
            return None
        raw, old = inventory[session_id]
        if expected is not None and old!=expected:
            raise ValueError("fixture completion session preimage changed")
        if "queue_settlement" in old and "recovery_pending" in fields:
            if fields["recovery_pending"] is not old.get("recovery_pending"):
                if not (acknowledge and old.get("recovery_pending") is True
                        and fields["recovery_pending"] is False):
                    raise ValueError("fixture queue settlement requires checked acknowledgment")
        if (old["state"]=="interrupted" and old.get("recovery_pending") is True
                and fields.get("recovery_pending") is False and not acknowledge):
            raise ValueError("interruption requires checked acknowledgment")
        session = {**old, **fields, "updated_at": iso()}
        if has_capacity_hold(session):
            if fields.get("capacity_hold") is False:
                raise ValueError("unresolved capacity hold is immutable")
            session["capacity_hold"] = True
        if (old.get("launch_phase") == "spawned" and old["state"] == "running"
                and session["state"] in ("finished", "failed", "terminated")
                and old.get("child_exit") is None):
            raise ValueError("spawned session requires an owned child exit receipt")
        validate_inventory([session if key == session_id else doc
                            for key, (_, doc) in inventory.items()])
        inventory.require_custody()
        if recheck is not None:
            recheck()
        target=path(root,config,session_id)
        published=_replace(root,config,session,inventory.retained[target],old)
        inventory.advance(target,session,published)
        inventory.require_custody()
        if recheck is not None:
            recheck()
        return session


def _terminate(pid: int, grace: float = 3.0) -> str:
    """Stop an engine-owned worker tree. Never touches the worktree."""
    import os
    import subprocess
    from . import quiet_process
    import time

    if not pid_alive(pid):
        return "already-exited"
    try:
        if os.name == "nt":
            quiet_process.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        else:
            import signal

            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline and pid_alive(pid):
                time.sleep(0.1)
            if pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
    except Exception:
        pass
    return "terminated" if not pid_alive(pid) else "unresponsive"


def recover(
    root: Path,
    config: dict,
    *,
    current_pid: int,
    grace_seconds: float = 3.0,
) -> list[dict]:
    """Journal dead/ambiguous sessions without killing historical PIDs.

    A recorded PID is not a process identity or evidence of descendant exit.
    First reject any foreign live PID; only then journal interrupted sessions.
    Queue reconciliation is separately durable and can resume after a crash.
    """
    with writer(root, config):
        _require_primary(root, config)
        inventory = _snapshot(root, config)
        active_rows = [(raw, doc) for raw, doc in inventory.values() if doc["state"] == "running"]
        for _, session in active_rows:
            if session.get("engine_pid") != current_pid and pid_alive(session.get("pid")):
                raise RuntimeError("historical worker PID still alive; manual identity review required")
        recovered = []
        for raw, old in active_rows:
            if old.get("engine_pid") == current_pid and pid_alive(old.get("pid")):
                continue
            session = {**old, "state": "interrupted", "ended_at": iso(), "outcome": "interrupted",
                       "detail": clip("worker PID absent or unconfirmed; worktree preserved"),
                       "updated_at": iso(), "recovery_pending": True}
            if interruption_requires_hold(old):
                session["capacity_hold"] = True
            inventory.require_custody()
            target=path(root,config,session["id"])
            published=_replace(root,config,session,inventory.retained[target],old)
            inventory.advance(target,session,published)
            recovered.append(session)
        inventory.require_custody()
        return recovered


def prune(root: Path, config: dict, keep: int = 200) -> int:
    """Keep only the newest finished journals; interrupted ones are always kept."""
    if type(keep) is not int or keep < 0:
        raise ValueError("invalid retention limit")
    if config.get("recovery_vault"):
        return 0
    with writer(root, config):
        inventory = _snapshot(root, config)
        finished = []
        for ident, (raw, row) in inventory.items():
            if (row["state"] in ("finished", "failed") and not capacity_reserved(row)
                    and not interruption_requires_hold(row) and row.get("child_exit") is None
                    and row.get("outcome")!="quota_exhausted"):
                target = path(root, config, ident)
                info = inventory.retained[target][1]
                if info is None or _read_state_bytes(target, MAX_STATE_BYTES) != raw:
                    raise ValueError("retention candidate changed; preserve evidence")
                finished.append((info.st_mtime_ns, ident, raw, info))
        finished.sort(key=lambda item: (item[0], item[1]))
        removed = 0
        for _, ident, raw, info in finished[:max(0, len(finished) - keep)]:
            inventory.require_custody()
            target = path(root, config, ident)
            if (not _same_snapshot(info, _state_stat(target))
                    or _read_state_bytes(target, MAX_STATE_BYTES) != raw
                    or not _same_snapshot(info, _state_stat(target))):
                raise ValueError("retention candidate changed; preserve evidence")
            target.unlink()
            del inventory.retained[target]
            del inventory[ident]
            removed += 1
        inventory.require_custody()
        return removed


def _state_of(file: Path) -> str:
    doc = load_json(file, {})
    return doc.get("state", "") if isinstance(doc, dict) else ""


def clear_all(root: Path, config: dict) -> None:
    # Historical destructive API: no blanket reset of durable session evidence.
    with writer(root, config):
        _require_primary(root, config)
        if _snapshot(root, config):
            raise ValueError("session reset would discard durable evidence; preserve for review")
