"""Session journal and interrupted-session recovery.

Every dispatch is journaled before the provider process starts. Recovery runs
before any new dispatch: a session that outlived its engine is terminated,
journalled as interrupted, and its queue item is returned to the pending
pool without losing the worktree or any local edits.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .config import state_dir
from .store import load_json, save_json
from .util import clip, iso, pid_alive

VERSION = 1
STATES = ("running", "finished", "failed", "interrupted", "terminated")


def sessions_dir(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "sessions"


def path(root: Path, config: dict, session_id: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in session_id)
    return sessions_dir(root, config) / f"{safe}.json"


def save(root: Path, config: dict, session: dict) -> None:
    save_json(path(root, config, session["id"]), session)


def load_all(root: Path, config: dict) -> list[dict]:
    directory = sessions_dir(root, config)
    if not directory.exists():
        return []
    sessions = []
    for file in sorted(directory.glob("*.json")):
        doc = load_json(file, None)
        if isinstance(doc, dict) and doc.get("id"):
            sessions.append(doc)
    return sessions


def active(root: Path, config: dict) -> list[dict]:
    return [s for s in load_all(root, config) if s.get("state") == "running"]


def find(root: Path, config: dict, session_id: str) -> dict | None:
    target = path(root, config, session_id)
    if not target.exists():
        return None
    return load_json(target, None)


def update(root: Path, config: dict, session_id: str, **fields) -> dict | None:
    session = find(root, config, session_id)
    if session is None:
        return None
    session.update(fields)
    session["updated_at"] = iso()
    save(root, config, session)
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
    """Close sessions left behind by a previous engine process.

    Returns the interrupted sessions so the caller can requeue their items.
    The worktree and its changes are always preserved.
    """
    recovered: list[dict] = []
    for session in load_all(root, config):
        if session.get("state") != "running":
            continue
        owner = session.get("engine_pid")
        child = session.get("pid")
        detail = ""
        if owner == current_pid and pid_alive(child):
            continue
        if pid_alive(child):
            if (Path(root) / ".michelslab" / "standalone-granada.json").is_file():
                raise RuntimeError("historical worker PID still alive; manual identity review required")
            action = _terminate(int(child), grace_seconds)
            detail = f"orphan worker {child} {action}"
        else:
            detail = "worker already gone"
        session["state"] = "interrupted"
        session["ended_at"] = iso()
        session["outcome"] = "interrupted"
        session["detail"] = clip(f"{detail}; worktree {session.get('worktree')} preserved")
        session["updated_at"] = iso()
        save(root, config, session)
        recovered.append(session)
    return recovered


def prune(root: Path, config: dict, keep: int = 200) -> int:
    """Keep only the newest finished journals; interrupted ones are always kept."""
    directory = sessions_dir(root, config)
    if not directory.exists():
        return 0
    finished = sorted(
        (f for f in directory.glob("*.json") if _state_of(f) in ("finished", "failed")),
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
