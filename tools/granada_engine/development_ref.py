"""Read-only optimistic branch comparison for human/chat Git development.

The report is not a lock and cannot prove that another writer is absent.
No fetch, checkout, staging, push, branch creation or provider effect.
It compares one local single-parent commit against an expected existing
remote branch and repeats the observations. Publication is external and
must still use a non-force expected-head transaction.
"""
from __future__ import annotations

import re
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
            or repository not in product_policy.SOURCE_APPS | {GRANADA}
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


def _report(expected_head, candidate_sha):
    return {"schema":1,"mode":"development_ref_comparison","status":"review_required",
            "expected_head":expected_head,"candidate_sha":candidate_sha,
            "observations_match":False,"findings":[],
            "reservation_created":False,"actual_concurrent_writes_verified":False,
            "worktree_checked":False,"write_authorization":False,"push_allowed":False,
            "dispatch_allowed":False,"claim_mutation_allowed":False,"production_hold":True}


def compare(checkout, repository, branch, expected_head, candidate_sha):
    _inputs(repository, branch, expected_head, candidate_sha)
    report = _report(expected_head,candidate_sha)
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
        if opening != expected_head:
            raise RefError("remote_head_changed")
        if local != candidate_sha:
            raise RefError("local_candidate_ref_changed")
        if (git._text(root,"cat-file","-t",expected_head) != "commit"
                or git._text(root,"cat-file","-t",candidate_sha) != "commit"):
            raise RefError("non_commit_identity")
        if git._text(root,"show","-s","--format=%P",candidate_sha) != expected_head:
            raise RefError("candidate_not_exact_single_parent_successor")
        if _origin(root,repository) != origin:
            raise RefError("repository_origin_changed")
        if _local(root,ref) != local:
            raise RefError("local_candidate_ref_changed")
        if _remote(root,ref) != opening:
            raise RefError("remote_head_changed_during_observation")
        report.update(status="observed_exact_successor",observations_match=True)
    except RefError as exc:
        report["findings"].append(str(exc))
    except (git.CandidateError,OSError,ValueError,RecursionError):
        # Do not return repository URLs, absolute paths or credential errors.
        report["findings"].append("git_observation_unavailable")
    return report
