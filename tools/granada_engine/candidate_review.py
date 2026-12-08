"""Commit-pinned review of an isolated, already produced JavaScript candidate.

No checkout, reset, worktree mutation, provider launch, candidate execution,
network, claim update or publication. Git and Node installations and the
operator-selected repository must be trusted. A syntax check is not functional
QA, remote provenance, worker-exit proof or permission to merge.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import quiet_process, product_policy
from .cluster_cycle import Contract

SHA = re.compile(r"[0-9a-f]{40}")
BRANCH = re.compile(r"granada/[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
MAX_SOURCE = 256_000
MAX_CONTRACT = 16_000


class CandidateError(ValueError):
    pass


def read_contract(path):
    with Path(path).open("rb") as f:
        raw = f.read(MAX_CONTRACT + 1)
    if len(raw) > MAX_CONTRACT:
        raise CandidateError("contract_too_large")
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or set(doc) != {
                "task_id", "repository", "base_sha", "target", "brief"}:
            raise CandidateError("invalid_contract_schema")
        if not all(isinstance(v, str) for v in doc.values()):
            raise CandidateError("invalid_contract_values")
        return Contract(**doc)
    except (ValueError, TypeError) as exc:
        raise CandidateError("invalid_contract") from exc


def _env():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GIT_", "NODE_", "NPM_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1",
               GCM_INTERACTIVE="Never")
    return env


def _git(root, *args):
    git = shutil.which("git")
    if not git:
        raise CandidateError("git_unavailable")
    try:
        result = quiet_process.run([git, "-c", "core.hooksPath=" + os.devnull,
            "-c", "core.fsmonitor=false", "-c", "maintenance.auto=false",
            "-c", "core.quotePath=false", "-C", str(root), *args],
            env=_env(), stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CandidateError("git_unavailable") from exc
    if result.returncode:
        raise CandidateError("git_read_failed")
    if len(result.stdout) > 2_000_000:
        raise CandidateError("git_output_too_large")
    return result.stdout


def _text(root, *args):
    try:
        return _git(root, *args).decode("utf-8").strip()
    except UnicodeError as exc:
        raise CandidateError("invalid_git_encoding") from exc


def _syntax(source, syntax):
    node = shutil.which("node")
    if not node:
        raise CandidateError("node_unavailable")
    try:
        result = quiet_process.run([node, "--input-type=" + syntax, "--check", "-"],
            env=_env(), input=source, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CandidateError("syntax_checker_unavailable") from exc
    if result.returncode:
        raise CandidateError("javascript_syntax_rejected")


def review(checkout, contract, *, branch, candidate_sha, syntax="commonjs"):
    """Check immutable committed content; report no raw code, brief or output."""
    if not isinstance(contract, Contract) or product_policy.blocked_reason(contract.repository):
        raise CandidateError("invalid_contract_scope")
    if (not isinstance(branch, str) or not BRANCH.fullmatch(branch)
            or ".." in branch or branch.endswith((".", ".lock"))
            or not isinstance(candidate_sha, str) or not SHA.fullmatch(candidate_sha)
            or syntax not in ("commonjs", "module")):
        raise CandidateError("invalid_candidate_identity")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}", contract.task_id):
        raise CandidateError("invalid_task_identity")
    root = Path(checkout).resolve(strict=True)
    if not root.is_dir() or Path(_text(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise CandidateError("checkout_root_required")
    origin = _text(root, "remote", "get-url", "origin").rstrip("/")
    expected = "https://github.com/" + contract.repository
    if origin not in (expected, expected + ".git"):
        raise CandidateError("repository_origin_mismatch")
    ref = "refs/heads/" + branch
    def verify_ref():
        if _text(root, "rev-parse", "--verify", ref) != candidate_sha:
            raise CandidateError("candidate_branch_moved")
    verify_ref()
    if _text(root, "cat-file", "-t", candidate_sha) != "commit":
        raise CandidateError("candidate_is_not_commit")
    if _text(root, "cat-file", "-t", contract.base_sha) != "commit":
        raise CandidateError("base_is_not_commit")
    if _text(root, "show", "-s", "--format=%P", candidate_sha) != contract.base_sha:
        raise CandidateError("candidate_not_direct_child_of_reviewed_base")
    # Only one newly added file, not an edit, rename, delete or merge.
    changes = _git(root, "diff-tree", "--no-commit-id", "--no-renames",
                   "--no-ext-diff", "--no-textconv", "-r", "--name-status", "-z",
                   contract.base_sha, candidate_sha, "--")
    if changes != b"A\x00" + contract.target.encode("ascii") + b"\x00":
        raise CandidateError("candidate_changes_outside_contract")
    entry = _git(root, "ls-tree", "-z", candidate_sha, "--", contract.target)
    header, sep, tail = entry.partition(b"\t")
    fields = header.split()
    if (not sep or tail != contract.target.encode("ascii") + b"\x00"
            or len(fields) != 3 or fields[:2] != [b"100644", b"blob"]):
        raise CandidateError("candidate_not_regular_source_file")
    blob = fields[2].decode("ascii")
    if not SHA.fullmatch(blob):
        raise CandidateError("invalid_blob_identity")
    size = _text(root, "cat-file", "-s", blob)
    if not size.isdigit() or not 0 < int(size) <= MAX_SOURCE:
        raise CandidateError("candidate_source_size_rejected")
    source = _git(root, "cat-file", "blob", blob)
    if len(source) != int(size) or b"\x00" in source:
        raise CandidateError("invalid_candidate_source")
    try:
        source.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise CandidateError("invalid_candidate_source") from exc
    _syntax(source, syntax)
    verify_ref()
    return {"schema": 1, "status": "syntax_verified", "task_id": contract.task_id,
            "repository": contract.repository, "branch": branch,
            "base_sha": contract.base_sha, "candidate_sha": candidate_sha,
            "target": contract.target, "blob_sha": blob,
            "source_sha256": hashlib.sha256(source).hexdigest(), "source_bytes": len(source),
            "syntax": syntax, "functional_qa_verified": False,
            "remote_provenance_verified": False, "worker_exit_verified": False,
            "dispatch_allowed": False, "claim_mutation_allowed": False,
            "merge_allowed": False, "release_allowed": False, "production_hold": True}
