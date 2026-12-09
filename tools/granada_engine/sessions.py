"""Session journal and interrupted-session recovery.

Every dispatch is journaled before the provider process starts. Recovery runs
before any new dispatch. Historical PIDs do not authorize termination;
ambiguous sessions and their worktrees are preserved for review.
"""

from __future__ import annotations

import shutil
import re
import os
from datetime import datetime
from pathlib import Path

from .config import state_dir
from .store import load_json, save_json
from .util import clip, iso, pid_alive

VERSION = 1
STATES = ("running", "finished", "failed", "interrupted", "terminated")


def sessions_dir(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "sessions"


SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}")


def path(root: Path, config: dict, session_id: str) -> Path:
    if not isinstance(session_id,str) or not SESSION_ID.fullmatch(session_id) or ".." in session_id:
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
    return doc


def capacity_reserved(doc):
    return doc["state"]=="running" or doc.get("recovery_pending") is True or doc.get("capacity_hold") is True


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
    if old.get("child_exit") is not None and old["child_exit"]!=new.get("child_exit"):
        raise ValueError("owned child exit receipt is immutable")


def record_child_exit(root,config,session,proc,returncode):
    current=find(root,config,session["id"])
    if (current!=session or current.get("state")!="running" or current.get("launch_phase")!="spawned"
            or current.get("engine_pid")!=os.getpid() or current.get("pid")!=proc.pid
            or type(returncode) is not int or proc.poll()!=returncode):
        raise ValueError("owned child exit identity mismatch")
    receipt={"scope":"owned_child_only","pid":proc.pid,"engine_pid":os.getpid(),
             "returncode":returncode,"observed_at":iso(),"descendants_confirmed":False}
    if current.get("child_exit") is not None:
        if any(current["child_exit"][k]!=v for k,v in receipt.items() if k!="observed_at"):
            raise ValueError("owned child exit receipt changed")
        return current
    current["child_exit"]=receipt
    save(root,config,current)
    return current


def save(root: Path, config: dict, session: dict) -> None:
    validate(session)
    target=path(root,config,session["id"])
    if target.parent.is_symlink() or target.is_symlink():
        raise ValueError("unsafe session journal")
    if not target.exists() and config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root,config)
    if target.exists():
        old=validate(load_json(target,None),expected=session["id"])
        guard_transition(old,session)
    save_json(target,session)


def load_all(root: Path, config: dict) -> list[dict]:
    if config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root,config)
    directory=sessions_dir(root,config)
    if directory.is_symlink():
        raise ValueError("unsafe session directory")
    if not directory.exists():
        return []
    if not directory.is_dir():
        raise ValueError("invalid session directory")
    rows=[]
    seen=set()
    active_tasks=set()
    for file in sorted(directory.glob("*.json")):
        if file.is_symlink() or not file.is_file():
            raise ValueError("unsafe session journal")
        doc=validate(load_json(file,None),expected=file.stem)
        path(root,config,doc["id"])
        ident=doc["id"].casefold()
        if ident in seen:
            raise ValueError("ambiguous session identity")
        seen.add(ident)
        if capacity_reserved(doc):
            if doc["task_id"] in active_tasks:
                raise ValueError("multiple unresolved sessions for task")
            active_tasks.add(doc["task_id"])
        rows.append(doc)
    return rows


def active(root: Path, config: dict) -> list[dict]:
    return [s for s in load_all(root,config) if s["state"]=="running"]


def find(root: Path, config: dict, session_id: str) -> dict | None:
    target=path(root,config,session_id)
    if target.parent.is_symlink() or target.is_symlink():
        raise ValueError("unsafe session journal")
    if not target.exists():
        if config.get("recovery_vault"):
            from . import state_recovery
            state_recovery.require_primary(root,config)
        return None
    return validate(load_json(target,None),expected=session_id)


def update(root: Path, config: dict, session_id: str, **fields) -> dict | None:
    session=find(root,config,session_id)
    if session is None:
        return None
    if "id" in fields or "task_id" in fields:
        raise ValueError("session identity is immutable")
    session.update(fields)
    session["updated_at"]=iso()
    save(root,config,session)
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
    active_rows = active(root, config)
    for session in active_rows:
        if session.get("engine_pid") != current_pid and pid_alive(session.get("pid")):
            raise RuntimeError("historical worker PID still alive; manual identity review required")
    recovered = []
    for session in active_rows:
        if session.get("engine_pid") == current_pid and pid_alive(session.get("pid")):
            continue
        session.update(state="interrupted", ended_at=iso(), outcome="interrupted",
                       detail=clip("worker PID absent or unconfirmed; worktree preserved"),
                       updated_at=iso(), recovery_pending=True)
        if session.get("launch_phase") is not None or session.get("tracked_task_id") or session.get("claim_owner"):
            session["capacity_hold"]=True
        save(root, config, session)
        recovered.append(session)
    return recovered


def prune(root: Path, config: dict, keep: int = 200) -> int:
    """Keep only the newest finished journals; interrupted ones are always kept."""
    directory = sessions_dir(root, config)
    if not directory.exists():
        return 0
    if type(keep) is not int or keep<0:
        raise ValueError("invalid retention limit")
    # Managed checkpoint membership is retained; pruning would invalidate the vault.
    if config.get("recovery_vault"):
        return 0
    # Validate the complete inventory before deleting any historical record.
    rows=load_all(root,config)
    finished = sorted(
        (path(root,config,row["id"]) for row in rows if row["state"] in ("finished","failed")
         and not capacity_reserved(row) and not row.get("tracked_task_id")
         and not row.get("claim_owner")),
        key=lambda f: f.stat().st_mtime,
    )
    remove = finished[: max(0, len(finished) - keep)]
    for file in remove:
        file.unlink(missing_ok=True)
    return len(remove)


def _state_of(file: Path) -> str:
    doc = load_json(file, {})
    return doc.get("state", "") if isinstance(doc, dict) else ""


def clear_all(root: Path, config: dict) -> None:
    shutil.rmtree(sessions_dir(root, config), ignore_errors=True)
