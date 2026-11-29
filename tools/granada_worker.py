"""Dispatch a claimed block from its clean linked worktree."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from granada_engine import quiet_process
from manage_task_claims import is_stale, utc_now


PROJECTS = {"FoamLens", "michel-s-life", "IG-Cleaner-Pro", "LouderMe"}


def git(root, *args):
    return quiet_process.check_output(["git", "-C", root, *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("worktree", type=Path)
    parser.add_argument("base")
    parser.add_argument("brief", type=Path)
    parser.add_argument("--context", action="append", default=[], help="Tracked UTF-8 source for tool-free patch proposal")
    args = parser.parse_args()
    root = args.worktree.resolve()
    registry = json.loads(quiet_process.check_output([
        "gh", "api", "-H", "Accept: application/vnd.github.raw+json",
        "repos/michels-lab/Michel-Software-Standards/contents/.michelslab/task-claims.json?ref=main",
    ]))
    claim = registry["claims"].get(args.task, {})
    repo = claim.get("repository", "")
    if repo not in {"michels-lab/" + project for project in PROJECTS}:
        parser.error("unknown project or missing reservation")
    if claim.get("owner") != "orca-antigravity" or is_stale(claim, registry["stale_after_hours"], utc_now()):
        parser.error("active Antigravity claim required")
    if git(root, "remote", "get-url", "origin").removesuffix(".git") != "https://github.com/" + repo:
        parser.error("repository mismatch")
    if root != Path(git(root, "rev-parse", "--show-toplevel")).resolve() or not (root / ".git").is_file():
        parser.error("linked worktree required")
    if git(root, "branch", "--show-current") != claim["branch"] or git(root, "rev-parse", "HEAD") != args.base or git(root, "status", "--porcelain"):
        parser.error("branch, base or clean state mismatch")
    prompt = args.brief.read_text(encoding="utf-8")
    if args.context:
        prompt += "\nUse no tools. Return only JSON array of edits {file,old,new}; old must match unique complete lines. Coordinator applies reviewed edits.\n"
        for path in args.context:
            prompt += f"\nFILE {path}\n" + quiet_process.check_output(["git", "-C", root, "show", f"HEAD:{path}"]).decode("utf-8")
    lock = Path(git(root, "rev-parse", "--absolute-git-dir")) / "granada-worker.lock"
    with lock.open("x") as handle:
        handle.write(str(os.getpid()))
    try:
        run = quiet_process.run(["agy", "--sandbox", "--mode", "accept-edits", "--print-timeout", "15m",
                              "-p", prompt + "\nWork only in this checkout. No push, releases or paid APIs."],
                             cwd=root, stdout=subprocess.PIPE)
        reply = run.stdout.decode("utf-8").strip()
        print(reply)
        if run.returncode or not reply or "no output produced" in reply.lower():
            return run.returncode or 1
        if args.context:
            edits = json.loads(reply.removeprefix("```json").removesuffix("```").strip())
            if not isinstance(edits, list) or not edits or not all(
                isinstance(edit, dict) and edit.get("file") in args.context
                and isinstance(edit.get("old"), str) and edit["old"] and isinstance(edit.get("new"), str)
                for edit in edits
            ):
                parser.error("invalid or out-of-scope edit proposal")
        return 0
    finally:
        lock.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
