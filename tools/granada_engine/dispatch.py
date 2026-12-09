"""Worktree creation and reservation management.

Reuses the existing Michel-Software-Standards infrastructure instead of
duplicating it:

* ``tools/orca_worktree.py`` (PR #115) creates the isolated linked worktree;
* ``tools/manage_task_claims.py`` claims, heartbeats, completes and releases
  the shared reservation ledger;
* ``tools/granada_worker.py`` (PR #116) is used for the Antigravity dispatch
  when its reservation contract is satisfied.
"""

from __future__ import annotations

import os
import subprocess
from . import quiet_process
import sys
from dataclasses import dataclass
from pathlib import Path

from .util import clip, redact

ORCA_WORKTREE = "tools/orca_worktree.py"
CLAIMS_CLI = "tools/manage_task_claims.py"
GRANADA_WORKER = "tools/granada_worker.py"


class DispatchError(RuntimeError):
    """A worktree or reservation step could not be completed."""


def _git(checkout: Path, *args: str) -> str:
    return quiet_process.check_output(
        ["git", "-C", str(checkout), *args], text=True, stderr=subprocess.STDOUT
    ).strip()


def checkout_path(root: Path, config: dict, item: dict, source_override: str | None = None) -> Path:
    raw = source_override or item.get("source")
    if not raw:
        slug = item.get("repository", "")
        if slug not in config.get("repositories", {}):
            raise DispatchError(
                f"no checkout configured for {slug!r}; set repositories['{slug}'] "
                "or pass --source"
            )
        raw = config["repositories"][slug]
    path = Path(raw)
    if not path.is_absolute():
        path = Path(root) / path
    path = Path(os.path.normpath(str(path)))
    if not path.exists():
        raise DispatchError(f"checkout does not exist: {path}")
    return path


def resolve_base_sha(checkout: Path, branch: str) -> str:
    """Resolve the base for a new block: branch, its remote, then HEAD."""
    candidates = []
    if branch:
        candidates.extend([branch, f"origin/{branch}"])
    candidates.append("HEAD")
    for candidate in candidates:
        try:
            return _git(checkout, "rev-parse", "--verify", f"{candidate}^{{commit}}")
        except subprocess.CalledProcessError:
            continue
    raise DispatchError(f"cannot resolve a base SHA for {branch!r} in {checkout}")


def create_worktree(root: Path, checkout: Path, dest: Path, branch: str, base_sha: str) -> None:
    script = Path(root) / ORCA_WORKTREE
    if not script.exists():
        raise DispatchError(f"missing {ORCA_WORKTREE}; cannot create an isolated worktree")
    completed = quiet_process.run(
        [sys.executable, str(script), str(checkout), str(dest), branch, base_sha],
        capture_output=True,
        text=True,
        cwd=str(root),
    )
    if completed.returncode == 0:
        return
    error = redact(clip(completed.stderr or completed.stdout, 2000))
    if dest.exists():
        raise DispatchError(f"orca_worktree failed for {branch}: {error}")
    # A previous attempt may already own the branch; reuse it instead of
    # discarding that work.
    try:
        created = quiet_process.run(
            ["git", "-C", str(checkout), "worktree", "add", "--", str(dest), branch],
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise DispatchError(f"orca_worktree failed for {branch}: {error}") from exc
    if created.returncode == 0:
        return
    detail = redact(clip(created.stderr or created.stdout, 2000))
    raise DispatchError(f"orca_worktree failed for {branch}: {error} | {detail}")


def worktree_state(worktree: Path) -> dict:
    try:
        return {
            "branch": _git(worktree, "branch", "--show-current"),
            "head": _git(worktree, "rev-parse", "HEAD"),
            "dirty": bool(_git(worktree, "status", "--porcelain")),
            "tracked": True,
        }
    except (subprocess.CalledProcessError, OSError) as error:
        return {"branch": None, "head": None, "dirty": None, "tracked": False, "error": str(error)}


@dataclass
class CommandResult:
    returncode: int
    output: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class Reservation:
    """Thin wrapper around tools/manage_task_claims.py."""

    def __init__(self, root: Path, cli: Path | None = None):
        self.root = Path(root)
        self.cli = Path(cli) if cli else self.root / CLAIMS_CLI

    def _run(self, *args: str) -> CommandResult:
        if args and args[0] in ("claim", "heartbeat"):
            from .store import load_json
            marker = self.root / ".michelslab" / "standalone-granada.json"
            try:
                claims = load_json(self.root / ".michelslab" / "task-claims.json", {})
                if (marker.exists() or marker.is_symlink() or not isinstance(claims, dict)
                        or claims.get("reservation_mode") is not None):
                    return CommandResult(2, "legacy claim mutation disabled by owner")
            except (ValueError, OSError):
                return CommandResult(2, "historical reservation policy unreadable; no mutation")
        if not self.cli.exists():
            return CommandResult(1, f"claims CLI not found: {self.cli}")
        completed = quiet_process.run(
            [sys.executable, str(self.cli), *args],
            capture_output=True,
            text=True,
            cwd=str(self.root),
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        return CommandResult(completed.returncode, redact(clip(output, 4000)))

    def claim(self, task_id: str, *, owner: str, role: str, branch: str,
              source: str = "automation", note: str | None = None) -> CommandResult:
        args = [
            "claim", task_id, "--owner", owner, "--role", role,
            "--branch", branch, "--source", source,
        ]
        if note:
            args += ["--note", note]
        return self._run(*args)

    def heartbeat(self, task_id: str, *, owner: str, note: str | None = None) -> CommandResult:
        args = ["heartbeat", task_id, "--owner", owner]
        if note:
            args += ["--note", note]
        return self._run(*args)

    def status(self, task_id: str) -> CommandResult:
        return self._run("status", task_id)

    def complete(self, task_id: str, *, owner: str, outcome: str, evidence: str,
                 validations: list[str] | None = None, commits: list[str] | None = None,
                 note: str | None = None) -> CommandResult:
        args = [
            "complete", task_id, "--owner", owner, "--outcome", outcome,
            "--evidence-status", evidence,
        ]
        for value in validations or []:
            args += ["--validation", value]
        for value in commits or []:
            args += ["--commit", value]
        if note:
            args += ["--note", note]
        return self._run(*args)

    def release(self, task_id: str, *, owner: str, outcome: str, evidence: str,
                blockers: list[str] | None = None, note: str | None = None) -> CommandResult:
        args = [
            "release", task_id, "--owner", owner, "--outcome", outcome,
            "--evidence-status", evidence,
        ]
        for value in blockers or []:
            args += ["--blocker", value]
        if note:
            args += ["--note", note]
        return self._run(*args)


def contract_for_antigravity(
    reservation: Reservation,
    *,
    task_id: str,
    repository: str,
    owner: str,
) -> tuple[bool, str]:
    """Check the PR #116 dispatch contract before invoking granada_worker."""
    if not task_id:
        return False, "no tracked task id, granada_worker requires one"
    if owner != "orca-antigravity":
        return False, f"granada_worker requires owner 'orca-antigravity', got {owner!r}"
    result = reservation.status(task_id)
    if not result.ok:
        return False, f"reservation not visible for {task_id}: {result.output.strip()}"
    return True, "reservation contract satisfied"
