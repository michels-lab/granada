"""Development-only verification of an existing reserved worktree and spec."""
from __future__ import annotations

import hashlib
import socket
import stat
from pathlib import Path

from . import workspace_preparation as workspace, orca_task_binding as binding
from . import campaign_preflight
from .store import EngineLock
from .supervisor import LAB, SupervisorError

MAX_SPEC = 16000


def _private_spec(path, expected, forbidden):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise SupervisorError("absolute private regular spec required")
    path = path.resolve(strict=True)
    if any(path.is_relative_to(root) for root in forbidden):
        raise SupervisorError("private spec must remain outside worktrees and Git metadata")
    if not stat.S_ISREG(path.stat().st_mode):
        raise SupervisorError("private regular spec required")
    with path.open("rb") as stream:
        data = stream.read(MAX_SPEC + 1)
    if len(data) > MAX_SPEC or data != expected:
        raise SupervisorError("private task spec differs from reviewed package")
    return hashlib.sha256(data).hexdigest()


def verify(authority, contract, claim, source, destination, spec, *,
           hostname=None, source_check=None):
    """Check worktree, spec and authority; never launch, clean, or reuse."""
    binding._validate(contract, claim)
    if (hostname or socket.gethostname()).casefold() != LAB:
        raise SupervisorError("prepared handoff review must run on lab")
    root = workspace._root(source)
    dest = workspace._root(destination)
    common = workspace._common(root)
    branch = "refs/heads/" + claim["branch"]
    if dest == root or dest.is_relative_to(root) or root.is_relative_to(dest):
        raise SupervisorError("isolated destination required")
    if workspace._common(dest) != common:
        raise SupervisorError("destination not linked to reviewed source")
    check = source_check or campaign_preflight.check_source
    expected = binding.task_spec(contract, claim).encode("utf-8")
    if len(expected) > MAX_SPEC:
        raise SupervisorError("native task specification exceeds bound")
    with EngineLock(common / "granada-prepare.owner"):
        before = binding._authority_check(authority, contract, claim)

        def local_check():
            workspace._check_prepared(root, common, dest, branch, contract)
            if workspace.git._git(dest, "status", "--porcelain", "-z",
                                    "--ignored", "--untracked-files=all"):
                raise SupervisorError("prepared worktree contains local files")
            if check(root, contract) != contract.source_proof():
                raise SupervisorError("source proof unavailable")
            forbidden = [common, Path(authority.root).resolve(), *[
                r["path"] for r in workspace._worktrees(root)]]
            return _private_spec(spec, expected, forbidden)

        first = local_check()
        second = local_check()
        if first != second or binding._authority_check(authority, contract, claim) != before:
            raise SupervisorError("prepared handoff changed; preserve all evidence")
    return {"schema": 1, "mode": "development_prepared_handoff_review",
            "status": "structurally_ready_for_independent_review",
            "master_sha": before, "base_sha": contract.base_sha,
            "contract_sha256": contract.digest, "spec_sha256": first,
            "file_count": len(contract.changes), "worktree_clean": True,
            "native_spec_matches": True, "authenticity_verified": False,
            "dispatch_allowed": False, "retry_allowed": False,
            "claim_mutation_allowed": False, "release_allowed": False,
            "production_hold": True}
