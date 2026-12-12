"""Read-only optimistic branch comparison for human/chat Git development.

The report is not a lock and cannot prove that another writer is absent.
No fetch, checkout, staging, push, branch creation or provider effect.
It compares a local single-parent commit or bounded linear chain against
an expected existing remote branch; an explicit published continuation
mode observes a chain already on the remote. Publication is external and
must still use a non-force expected-head transaction.
"""
from __future__ import annotations

import re
import hashlib
import json
from pathlib import Path
from . import candidate_review as git, product_policy

SHA = re.compile(r"[0-9a-f]{40}")
# A deliberately conservative subset, not arbitrary refspecs or revisions.
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*")
GRANADA = "michels-lab/granada"


class RefError(ValueError):
    pass


def _expected_urls(repository):
    base = "https://github.com/" + repository
    return (base, base + ".git")


def _inputs(repository, branch, expected_head, candidate_sha):
    if (not isinstance(repository, str)
            or repository not in product_policy.HUMAN_SOURCE_APPS
            or not isinstance(branch, str) or len(branch) > 180 or not BRANCH.fullmatch(branch)
            or ".." in branch or any(part.endswith((".", ".lock")) for part in branch.split("/"))
            or any(not isinstance(value, str) or not SHA.fullmatch(value)
                   for value in (expected_head, candidate_sha))
            or expected_head == candidate_sha):
        raise RefError("invalid development ref comparison identity")


def _origin(root, repository):
    accepted = _expected_urls(repository)
    fetch = git._text(root, "remote", "get-url", "--all", "origin").splitlines()
    push = git._text(root, "remote", "get-url", "--push", "--all", "origin").splitlines()
    # Git permits multiple push destinations. A matching first URL alone
    # is insufficient and a configured alternate destination is not safe.
    if (len(fetch) != 1 or len(push) != 1
            or fetch[0] not in accepted or push[0] not in accepted):
        raise RefError("repository_origin_mismatch")
    return fetch[0], push[0]


def _remote(root, ref):
    fields = git._text(root, "ls-remote", "--exit-code", "--refs", "origin", ref).split()
    if len(fields) != 2 or fields[1] != ref or not SHA.fullmatch(fields[0]):
        raise RefError("remote_ref_unverified")
    return fields[0]


def _local(root, ref):
    observed = git._text(root, "rev-parse", "--verify", ref)
    if not SHA.fullmatch(observed):
        raise RefError("local_ref_unverified")
    return observed


def _scope_paths(paths):
    if paths is None:
        return None
    if not isinstance(paths, (list, tuple)) or not 1 <= len(paths) <= 256:
        raise RefError("invalid expected committed scope")
    folded = set()
    for path in paths:
        if (not isinstance(path, str) or not 1 <= len(path) <= 512
                or any(ord(c) < 32 or ord(c) == 127 or c in '\\:*?"<>|' for c in path)
                or any(not part or part in (".", "..") or part.endswith((".", " "))
                       or part.casefold() == ".git"
                       or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", part.split(".")[0])
                       for part in path.split("/"))
                or path.casefold() in folded):
            raise RefError("invalid expected committed scope")
        folded.add(path.casefold())
    return frozenset(paths)


def _committed_delta(root, base, candidate):
    raw = git._git(root, "diff-tree", "--no-commit-id", "--no-renames",
                   "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
                   "--raw", "-z", "--no-abbrev", "-r", base, candidate, "--")
    fields = raw.split(b"\0")
    if fields[-1] != b"" or (len(fields) - 1) % 2 or len(fields) > 513:
        raise RefError("committed_scope_unverified")
    paths = []
    regular = {"100644", "100755"}
    for head, name in zip(fields[0:-1:2], fields[1:-1:2]):
        try:
            header = head.decode("ascii")
            path = name.decode("utf-8")
        except UnicodeError as exc:
            raise RefError("committed_scope_unverified") from exc
        match = re.fullmatch(r":([0-7]{6}) ([0-7]{6}) ([0-9a-f]{40}) ([0-9a-f]{40}) ([ADM])", header)
        if not match:
            raise RefError("committed_scope_unsupported_change")
        old_mode, new_mode, old_sha, new_sha, status = match.groups()
        zero = "0" * 40
        if not ((status == "A" and old_mode == "000000" and old_sha == zero
                 and new_mode in regular and new_sha != zero)
                or (status == "D" and new_mode == "000000" and new_sha == zero
                    and old_mode in regular and old_sha != zero)
                or (status == "M" and old_mode in regular and new_mode in regular
                    and old_sha != zero and new_sha != zero)):
            raise RefError("committed_scope_unsupported_change")
        paths.append(path)
    if not paths:
        raise RefError("committed_scope_mismatch")
    return _scope_paths(paths), hashlib.sha256(raw).hexdigest()


def _committed_scope(root, base, candidate, expected):
    paths, digest = _committed_delta(root, base, candidate)
    if paths != expected:
        raise RefError("committed_scope_mismatch")
    return len(paths), digest


def _history(root, base, candidate, expected, limit):
    """Prove bounded linear ancestry and every intermediate changed path.

    Looking only at the final diff can hide an unapproved file that was
    committed and subsequently removed. No historical side effects are run.
    """
    current = candidate
    chain = []
    while current != base:
        if len(chain) >= limit:
            raise RefError("candidate_chain_exceeds_bound")
        parent = git._text(root, "show", "-s", "--format=%P", current)
        if not SHA.fullmatch(parent):
            raise RefError("candidate_chain_not_linear")
        paths, digest = _committed_delta(root, parent, current)
        if not paths.issubset(expected):
            raise RefError("intermediate_committed_scope_mismatch")
        chain.append([parent, current, digest])
        current = parent
    if not chain:
        raise RefError("empty_candidate_chain")
    chain.reverse()
    payload = json.dumps(chain, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return len(chain), hashlib.sha256(payload).hexdigest()


def _report(expected_head, candidate_sha):
    return {"schema":1,"mode":"development_ref_comparison","status":"review_required",
            "expected_head":expected_head,"candidate_sha":candidate_sha,
            "observations_match":False,"findings":[],
            "reservation_created":False,"actual_concurrent_writes_verified":False,
            "worktree_checked":False,"scope_requested":False,"scope_matches":False,
            "committed_scope_sha256":None,"changed_path_count":None,
            "commit_count":None,"commit_chain_sha256":None,"history_scope_verified":False,
            "write_authorization":False,"push_allowed":False,
            "dispatch_allowed":False,"claim_mutation_allowed":False,"production_hold":True}


def compare(checkout, repository, branch, expected_head, candidate_sha, *, expected_paths=None, max_commits=1,
            remote_at_candidate=False, published_continuation=False):
    _inputs(repository, branch, expected_head, candidate_sha)
    expected = _scope_paths(expected_paths)
    if type(published_continuation) is not bool or type(remote_at_candidate) is not bool:
        raise RefError("invalid published observation mode")
    if published_continuation and (remote_at_candidate or expected is None):
        raise RefError("published continuation requires separate exact scope")
    if remote_at_candidate and (expected is None or max_commits!=1):
        raise RefError("published candidate requires exact single-commit scope")
    if type(max_commits) is not int or not 1 <= max_commits <= 16 or (max_commits > 1 and expected is None):
        raise RefError("bounded multi-commit review requires exact expected paths")
    report = _report(expected_head,candidate_sha)
    report['scope_requested'] = expected is not None
    if published_continuation:
        report["continuation_observation"]=True
    try:
        root = Path(checkout).resolve(strict=True)
        if not root.is_dir() or Path(git._text(root,"rev-parse","--show-toplevel")).resolve() != root:
            raise RefError("checkout_root_required")
        ref = "refs/heads/" + branch
        # Use a literal fully qualified branch; do not accept rev expressions.
        git._text(root,"check-ref-format",ref)
        origin = _origin(root, repository)
        opening = _remote(root,ref)
        local = _local(root,ref)
        if opening != (candidate_sha if remote_at_candidate or published_continuation else expected_head):
            raise RefError("remote_head_changed")
        if local != candidate_sha:
            raise RefError("local_candidate_ref_changed")
        if (git._text(root,"cat-file","-t",expected_head) != "commit"
                or git._text(root,"cat-file","-t",candidate_sha) != "commit"):
            raise RefError("non_commit_identity")
        history = None
        if max_commits == 1 and not published_continuation:
            if git._text(root,"show","-s","--format=%P",candidate_sha) != expected_head:
                raise RefError("candidate_not_exact_single_parent_successor")
        else:
            history = _history(root, expected_head, candidate_sha, expected, max_commits)
        scope = _committed_scope(root, expected_head, candidate_sha, expected) if expected is not None else None
        if scope is not None:
            if _committed_scope(root, expected_head, candidate_sha, expected) != scope:
                raise RefError("committed_scope_changed_during_observation")

        if history is not None:
            if _history(root, expected_head, candidate_sha, expected, max_commits) != history:
                raise RefError("candidate_chain_changed_during_observation")

        # These bookends must follow the final scope/history verification,
        # rather than leaving another potentially long read after the last
        # remote observation. No result grants a lock or push permission.
        if _origin(root,repository) != origin:
            raise RefError("repository_origin_changed")
        if _local(root,ref) != local:
            raise RefError("local_candidate_ref_changed")
        if _remote(root,ref) != opening:
            raise RefError("remote_head_changed_during_observation")
        if scope is not None:
            report.update(scope_matches=True, changed_path_count=scope[0], committed_scope_sha256=scope[1])
        if history is not None:
            report.update(commit_count=history[0], commit_chain_sha256=history[1], history_scope_verified=True)
        else:
            report.update(commit_count=1)
        report.update(status=("observed_published_continuation" if published_continuation else
                              "observed_published_successor" if remote_at_candidate else
                              "observed_exact_chain" if history is not None else "observed_exact_successor"),
                      observations_match=True)
    except RefError as exc:
        report["findings"].append(str(exc))
    except (git.CandidateError,OSError,ValueError,RecursionError):
        # Do not return repository URLs, absolute paths or credential errors.
        report["findings"].append("git_observation_unavailable")
    return report
