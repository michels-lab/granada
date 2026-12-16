"""Bind offline CI to the actual candidate commit, not a PR merge surrogate.

Only the disposable Actions checkout is switched, and only after verifying
that the event merge tree is identical to the reviewed candidate tree. This
is checkout evidence, not authenticated functional or production acceptance.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SHA = re.compile(r"[0-9a-f]{40}")
MAX_EVENT = 4_000_000


class CheckoutError(ValueError):
    pass


def _sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise CheckoutError("invalid CI commit identity")
    return value


def _git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_ATTR_NOSYSTEM="1")
    try:
        result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull,
            "-c", "core.fsmonitor=false", "-c", "maintenance.auto=false",
            "-c", "core.autocrlf=false", "-c", "core.eol=lf",
            "-C", str(root), *args], env=env, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CheckoutError("CI Git observation unavailable") from exc
    if result.returncode or len(result.stdout) > 1_000_000:
        raise CheckoutError("CI Git command failed")
    return result.stdout


def _text(root, *args):
    try:
        return _git(root, *args).decode("utf-8").strip()
    except UnicodeError as exc:
        raise CheckoutError("invalid CI Git output") from exc


def _tree(root, revision):
    if _text(root, "cat-file", "-t", _sha(revision)) != "commit":
        raise CheckoutError("CI revision is not a commit")
    return _sha(_text(root, "rev-parse", "--verify", revision + "^{tree}"))


def _clean(root):
    # A sparse/assume-unchanged index can conceal modified tracked bytes.
    # The disposable CI checkout must not use either exemption.
    entries = _git(root, "ls-files", "-v", "-z").split(b"\0")
    if any(entry and (entry[:1] == b"S" or entry[:1].islower()) for entry in entries):
        raise CheckoutError("CI index contains hidden tracked paths")
    changes = _git(root, "status", "--porcelain=v1", "--no-renames",
                   "--untracked-files=all", "-z")
    if changes:
        # Report bounded categories, never untracked filenames or file contents.
        rows = [row for row in changes.split(b"\0") if row]
        staged = sum(row[:1] not in (b" ", b"?") for row in rows)
        worktree = sum(row[1:2] not in (b" ", b"?") for row in rows)
        untracked = sum(row[:2] == b"??" for row in rows)
        raise CheckoutError(f"CI checkout has local changes "
                            f"(staged={staged}, worktree={worktree}, untracked={untracked})")


def verify_checkout(root, event_name, event_sha, event, repository, *, prepare=False):
    """Verify event identity and clean tree; optionally select exact PR head."""
    event_sha = _sha(event_sha)
    if (type(prepare) is not bool or not isinstance(event, dict)
            or not isinstance(repository, str) or not repository
            or not isinstance(event.get("repository"), dict)
            or event["repository"].get("full_name") != repository):
        raise CheckoutError("CI event repository mismatch")
    candidate, base = event_sha, None
    if event_name == "pull_request":
        pr = event.get("pull_request")
        if (not isinstance(pr, dict) or not isinstance(pr.get("base"), dict)
                or not isinstance(pr.get("head"), dict)
                or not isinstance(pr["base"].get("repo"), dict)
                or pr["base"]["repo"].get("full_name") != repository):
            raise CheckoutError("invalid CI pull request identity")
        base, candidate = _sha(pr["base"].get("sha")), _sha(pr["head"].get("sha"))
        if len({base, candidate, event_sha}) != 3:
            raise CheckoutError("invalid CI merge identity")
    elif event_name == "push":
        if event.get("after") != event_sha:
            raise CheckoutError("CI push identity mismatch")
    elif event_name != "workflow_dispatch":
        raise CheckoutError("unsupported CI event")
    root = Path(root).resolve(strict=True)
    if Path(_text(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise CheckoutError("CI checkout root mismatch")
    _clean(root)
    opening = _sha(_text(root, "rev-parse", "--verify", "HEAD"))
    if opening != (event_sha if prepare else candidate):
        raise CheckoutError("CI checkout does not match exact expected commit")
    event_tree = _tree(root, event_sha)
    candidate_tree = _tree(root, candidate)
    if base is not None:
        if _text(root, "show", "-s", "--format=%P", event_sha).split() != [base, candidate]:
            raise CheckoutError("CI merge parents do not match event")
        _tree(root, base)
        if event_tree != candidate_tree:
            raise CheckoutError("CI merge tree differs from candidate; converge before exact-head QA")
    if prepare and opening != candidate:
        # No force/reset; hooks disabled. The tracked trees are identical.
        _git(root, "checkout", "--detach", candidate)
    _clean(root)
    if (_text(root, "rev-parse", "--verify", "HEAD") != candidate
            or _text(root, "rev-parse", "--verify", "HEAD^{tree}") != candidate_tree):
        raise CheckoutError("CI exact candidate changed during verification")
    return {"schema": 1, "mode": "prepare" if prepare else "verify",
            "event": event_name, "event_sha": event_sha, "base_sha": base,
            "tested_sha": candidate, "tested_tree": candidate_tree,
            "integration_tree_equivalent": True, "clean_tracked_and_nonignored": True,
            "functional_qa_verified": False, "production_hold": True}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CheckoutError("duplicate CI event field")
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    try:
        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise CheckoutError("only the disposable Actions checkout is supported")
        root = Path(os.environ["GITHUB_WORKSPACE"])
        if not root.is_absolute():
            raise CheckoutError("absolute CI workspace required")
        with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as stream:
            raw = stream.read(MAX_EVENT + 1)
        if len(raw) > MAX_EVENT:
            raise CheckoutError("CI event exceeds bound")
        event = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        report = verify_checkout(root, os.environ["GITHUB_EVENT_NAME"],
                                 os.environ["GITHUB_SHA"], event,
                                 os.environ["GITHUB_REPOSITORY"], prepare=args.prepare)
    except CheckoutError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, RecursionError):
        print("CI event or checkout unavailable", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
