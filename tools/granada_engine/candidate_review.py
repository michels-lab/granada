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
from . import source_contract, store, strict_json

SHA = re.compile(r"[0-9a-f]{40}")
BRANCH = re.compile(r"granada/[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
MAX_SOURCE = 256_000
MAX_CONTRACT = 16_000
MAX_PACKAGE_SOURCE = 1_000_000


class CandidateError(ValueError):
    pass


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def read_contract(path):
    try:
        raw = store.read_existing_bytes(Path(path), MAX_CONTRACT)
    except (OSError, ValueError) as exc:
        raise CandidateError("contract_unreadable_or_oversized") from exc
    try:
        doc = strict_json.loads(raw.decode("utf-8"))
        if isinstance(doc, dict) and "schema" in doc:
            return source_contract.decode(doc)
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
    if not isinstance(contract, (Contract, source_contract.PackageContract)) or contract.repository not in product_policy.SOURCE_APPS:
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
    if isinstance(contract, source_contract.PackageContract):
        result = _review_package(root, contract, branch, candidate_sha)
        verify_ref()
        return result
    # Legacy single-file contract: only one newly added file, not an edit.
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

def _entry(root, revision, path):
    entry = _git(root, "ls-tree", "-z", revision, "--", path)
    if not entry:
        return None
    header, sep, tail = entry.partition(b"\t")
    fields = header.split()
    if (not sep or tail != path.encode("ascii") + b"\x00"
            or len(fields) != 3 or fields[:2] != [b"100644", b"blob"]):
        raise CandidateError("candidate_not_regular_source_file")
    blob = fields[2].decode("ascii")
    if not SHA.fullmatch(blob):
        raise CandidateError("invalid_blob_identity")
    return blob


def _source(root, blob):
    size = _text(root, "cat-file", "-s", blob)
    if not size.isdigit() or not 0 < int(size) <= MAX_SOURCE:
        raise CandidateError("candidate_source_size_rejected")
    raw = _git(root, "cat-file", "blob", blob)
    if len(raw) != int(size) or b"\x00" in raw:
        raise CandidateError("invalid_candidate_source")
    try:
        return raw, raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise CandidateError("invalid_candidate_source") from exc


def _check_source(raw, text, syntax):
    if syntax in ("commonjs", "module"):
        _syntax(raw, syntax)
    elif syntax == "python":
        try:
            compile(text, "<reviewed-source>", "exec", dont_inherit=True)
        except (SyntaxError, ValueError, OverflowError, RecursionError) as exc:
            raise CandidateError("python_syntax_rejected") from exc
    elif syntax == "json":
        try:
            json.loads(text, object_pairs_hook=_unique_pairs,
                       parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        except (ValueError, RecursionError) as exc:
            raise CandidateError("json_syntax_rejected") from exc
    else:
        raise CandidateError("unknown_source_syntax")


def verify_package_base(root, contract):
    """Verify exact reviewed blobs and Windows-portable target spelling."""
    if not isinstance(contract, source_contract.PackageContract):
        raise CandidateError("package_contract_required")
    raw = _git(root, "ls-tree", "-r", "-z", "--name-only", contract.base_sha)
    try:
        existing = [p.decode("utf-8", "strict") for p in raw.split(b"\x00") if p]
    except UnicodeError as exc:
        raise CandidateError("base_paths_encoding_invalid") from exc
    for change in contract.changes:
        parts = change.path.split("/")
        for path in existing:
            other = path.split("/")
            for a, b in zip(parts, other):
                if a.casefold() != b.casefold():
                    break
                if a != b:
                    raise CandidateError("base_path_case_collision")
            else:
                if path != change.path:
                    # Exact shared prefix through the shorter path: a file
                    # cannot also be a directory.
                    raise CandidateError("base_path_prefix_collision")
        before = _entry(root, contract.base_sha, change.path)
        if before != change.previous_blob:
            raise CandidateError("reviewed_base_blob_mismatch")


def _review_package(root, contract, branch, candidate_sha):
    verify_package_base(root, contract)
    raw = _git(root, "diff-tree", "--no-commit-id", "--no-renames",
               "--no-ext-diff", "--no-textconv", "-r", "--name-status", "-z",
               contract.base_sha, candidate_sha, "--")
    fields = raw.split(b"\x00")
    if not fields or fields[-1] != b"" or (len(fields)-1) % 2:
        raise CandidateError("invalid_candidate_diff")
    actual = list(zip(fields[:-1:2], fields[1:-1:2]))
    expected = [(b"A" if c.action == "add" else b"M", c.path.encode("ascii"))
                for c in contract.changes]
    if sorted(actual) != sorted(expected):
        raise CandidateError("candidate_changes_outside_contract")
    entries, total = [], 0
    for change in contract.changes:
        before = _entry(root, contract.base_sha, change.path)
        after = _entry(root, candidate_sha, change.path)
        if before != change.previous_blob or after is None or before == after:
            raise CandidateError("reviewed_base_blob_mismatch")
        raw, text = _source(root, after)
        total += len(raw)
        if total > MAX_PACKAGE_SOURCE:
            raise CandidateError("candidate_package_size_rejected")
        _check_source(raw, text, change.syntax)
        entries.append({"path": change.path, "action": change.action,
                        "syntax": change.syntax, "previous_blob": before,
                        "blob_sha": after, "source_sha256": hashlib.sha256(raw).hexdigest(),
                        "source_bytes": len(raw)})
    return {"schema": 2, "status": "syntax_verified", "task_id": contract.task_id,
            "repository": contract.repository, "branch": branch,
            "base_sha": contract.base_sha, "candidate_sha": candidate_sha,
            "target": contract.target, "contract_sha256": contract.digest,
            "files": entries, "source_bytes": total,
            "functional_qa_verified": False, "remote_provenance_verified": False,
            "worker_exit_verified": False, "dispatch_allowed": False,
            "claim_mutation_allowed": False, "merge_allowed": False,
            "release_allowed": False, "production_hold": True}
