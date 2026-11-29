#!/usr/bin/env python3
"""Create a new linked worktree and branch at a full commit object ID."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys


def create_worktree(repo: Path, dest: Path, branch: str, base_sha: str) -> None:
    # An inherited hook environment can redirect even a git -C command.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}

    def git(directory: Path, *args: str) -> bytes:
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-c", f"core.hooksPath={os.devnull}",
             "-C", directory, *args], env=env, creationflags=(subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0),
        )

    dest = dest.absolute()
    if os.path.lexists(dest):
        raise ValueError(f"destination already exists: {dest}")
    dest = dest.resolve()
    object_format = git(repo, "rev-parse", "--show-object-format").strip()
    length = {b"sha1": 40, b"sha256": 64}.get(object_format)
    if len(base_sha) != length or not re.fullmatch("[0-9a-fA-F]+", base_sha):
        raise ValueError("BASE_SHA must be a full commit object ID")
    if git(repo, "cat-file", "-t", base_sha).strip() != b"commit":
        raise ValueError("BASE_SHA must identify a commit directly")
    if git(repo, "check-ref-format", "--branch", branch).rstrip(b"\r\n") != os.fsencode(branch):
        raise ValueError("BRANCH must be a literal branch name")

    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    protected = [Path(os.fsdecode(common.rstrip(b"\r\n"))).resolve()]
    for field in git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if field.startswith(b"worktree "):
            protected.append(Path(os.fsdecode(field[9:])).resolve())
        if field == b"branch refs/heads/" + os.fsencode(branch):
            raise ValueError(f"branch already in use: {branch}")
    if any(dest.is_relative_to(path) for path in protected):
        raise ValueError(f"destination inside a registered worktree or Git directory: {dest}")

    # Reserve the path exclusively. Git alone would accept an existing empty directory.
    dest.mkdir(parents=True, exist_ok=False)
    try:
        git(repo, "worktree", "add", "--detach", "--", str(dest), base_sha)
    except subprocess.CalledProcessError:
        if dest.is_dir():
            dest.rmdir()  # Only remove our empty reservation.
        raise
    try:
        # -c atomically refuses existing branches, including concurrently created ones.
        git(dest, "switch", "-c", branch)
    except subprocess.CalledProcessError:
        git(repo, "worktree", "remove", "--", str(dest))
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", metavar="REPO", type=Path)
    parser.add_argument("dest", metavar="DEST", type=Path)
    parser.add_argument("branch", metavar="BRANCH")
    parser.add_argument("base_sha", metavar="BASE_SHA")
    args = parser.parse_args()
    try:
        create_worktree(args.repo, args.dest, args.branch, args.base_sha)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"orca_worktree: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
