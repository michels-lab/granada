"""Prepare one explicitly reserved isolated Git worktree on the lab.

No claims, pushes, providers, Orca sessions or automatic recovery. Follow
master orca_worktree.py's literal SHA and protected-destination invariants,
but use one quiet Git operation and preserve all partial effects on failure.
Trusted operator-selected Git repositories are required.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

from . import candidate_review as git, campaign_preflight, orca_task_binding as binding
from .store import EngineLock
from .supervisor import LAB, SupervisorError


def _root(path):
    p = Path(path)
    if not p.is_absolute():
        raise SupervisorError("absolute checkout required")
    p = p.resolve(strict=True)
    if Path(git._text(p,"rev-parse","--show-toplevel")).resolve() != p:
        raise SupervisorError("checkout root required")
    return p


def _common(root):
    return Path(git._text(root,"rev-parse","--path-format=absolute","--git-common-dir")).resolve(strict=True)


def _worktrees(root):
    raw = git._git(root,"worktree","list","--porcelain","-z")
    rows = []
    current = None
    for field in raw.split(b"\x00"):
        if field.startswith(b"worktree "):
            current = {"path":Path(os.fsdecode(field[9:])).resolve()}
            rows.append(current)
        elif field.startswith(b"branch ") and current is not None:
            current["branch"] = os.fsdecode(field[7:])
        elif field.startswith(b"HEAD ") and current is not None:
            current["head"] = os.fsdecode(field[5:])
    if not rows or len({r["path"] for r in rows}) != len(rows):
        raise SupervisorError("invalid worktree inventory")
    return rows


def _check_new(root, common, dest, branch):
    if os.path.lexists(dest):
        raise SupervisorError("destination exists; preserve and review")
    rows = _worktrees(root)
    if any(dest.is_relative_to(p) or p.is_relative_to(dest)
           for p in [common,*[r["path"] for r in rows]]):
        raise SupervisorError("destination overlaps existing worktree or Git metadata")
    if any(r.get("branch")==branch for r in rows):
        raise SupervisorError("reserved branch already registered")
    refs = git._text(root,"for-each-ref","--format=%(refname)",branch).splitlines()
    if branch in refs:
        raise SupervisorError("reserved branch already exists")
    # Reject nesting in an unrelated Git repository, not just this clone.
    for ancestor in (dest.parent,*dest.parent.parents):
        if os.path.lexists(ancestor/".git"):
            raise SupervisorError("destination inside unrelated Git checkout")


def _check_at_revision(root,common,dest,branch,revision):
    """Check the registered, isolated worktree against one exact revision."""
    if _root(dest)!=dest or _common(dest)!=common:
        raise SupervisorError("prepared worktree identity mismatch")
    if (git._text(dest,"symbolic-ref","HEAD")!=branch
            or git._text(dest,"rev-parse","HEAD")!=revision
            or git._git(dest,"status","--porcelain","-z","--untracked-files=all")):
        raise SupervisorError("prepared worktree not clean at expected revision")
    matches=[r for r in _worktrees(root) if r["path"]==dest]
    if matches!=[{"path":dest,"branch":branch,"head":revision}]:
        raise SupervisorError("prepared worktree not uniquely registered")


def _check_prepared(root,common,dest,branch,contract):
    _check_at_revision(root,common,dest,branch,contract.base_sha)
    git.verify_package_base(dest,contract)


def prepare(authority,contract,claim,source,destination,*,hostname=None,source_check=None):
    binding._validate(contract,claim)
    if (hostname or socket.gethostname()).casefold()!=LAB:
        raise SupervisorError("worktree preparation must run on lab")
    root=_root(source)
    dest=Path(destination)
    if not dest.is_absolute() or os.path.lexists(dest):
        raise SupervisorError("new absolute destination required")
    dest=dest.resolve()
    if not dest.parent.is_dir():
        raise SupervisorError("existing destination parent required")
    common=_common(root)
    branch="refs/heads/"+claim["branch"]
    check=source_check or campaign_preflight.check_source
    # Lock in Git common dir; does not touch product worktree or branch.
    with EngineLock(common/"granada-prepare.owner"):
        _check_new(root,common,dest,branch)
        before=binding._authority_check(authority,contract,claim,new_work=True)
        if check(root,contract)!=contract.source_proof():
            raise SupervisorError("source proof unavailable")
        if binding._authority_check(authority,contract,claim,new_work=True)!=before:
            raise SupervisorError("master changed before local preparation")
        _check_new(root,common,dest,branch)
        # Reserve exclusive destination; no implicit reuse, no forced checkout.
        # Leave any partial path/branch untouched if Git or later proof fails.
        dest.mkdir(exist_ok=False)
        git._git(root,"-c","submodule.recurse=false","worktree","add","-b",
                 claim["branch"],"--",str(dest),contract.base_sha)
        _check_prepared(root,common,dest,branch,contract)
        if check(root,contract)!=contract.source_proof() or binding._authority_check(authority,contract,claim,new_work=True)!=before:
            raise SupervisorError("authority or source changed; preserve prepared worktree")
    return {"schema":1,"mode":"development_worktree_preparation",
            "status":"isolated_worktree_prepared","base_sha":contract.base_sha,
            "contract_sha256":contract.digest,"master_sha":before,
            "file_count":len(contract.changes),"dispatch_allowed":False,
            "claim_mutation_allowed":False,"production_hold":True,"release_allowed":False}
