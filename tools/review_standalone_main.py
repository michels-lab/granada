"""Review a new standalone Granada main locally without starting another coordinator."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def review(mirror, state):
    state.mkdir(parents=True, exist_ok=True)
    git = ["git", "-C", str(mirror)]
    subprocess.run(git + ["fetch", "--quiet", "--no-tags", "origin", "refs/heads/main:refs/remotes/review/main"],
                   check=True, timeout=90)
    sha = subprocess.check_output(git + ["rev-parse", "refs/remotes/review/main"], text=True).strip()
    receipt = state / "latest.json"
    if receipt.exists():
        previous = json.loads(receipt.read_text(encoding="utf-8"))
        if previous.get("sha") == sha:
            return previous["result"] == "pass"
    env = dict(os.environ, GRANADA_OLLAMA_URL="", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    log = state / (sha + ".log")
    with tempfile.TemporaryDirectory(prefix="granada-app-review-") as scratch:
        subprocess.run(["git", "clone", "-q", "--no-checkout", "--shared", str(mirror), scratch], check=True)
        subprocess.run(["git", "-C", scratch, "checkout", "-q", "--detach", sha], check=True)
        with log.open("wb") as output:
            result = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover",
                                     "-s", "tools", "-p", "test_granada*.py", "-v"],
                                    cwd=scratch, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=600)
    data = {"sha": sha, "result": "pass" if result.returncode == 0 else "fail",
            "log": str(log), "finished": time.time()}
    tmp = receipt.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(receipt)
    return result.returncode == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mirror", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    args = parser.parse_args()
    sys.exit(0 if review(args.mirror.resolve(), args.state.resolve()) else 1)
