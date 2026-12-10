#!/usr/bin/env python3
"""Inspect human/chat development backlog; legacy reservation records are advisory only. Never claim, dispatch, publish or execute tasks."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from granada_engine.master_bridge import MasterCheckout, BridgeError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("master_checkout", type=Path)
    parser.add_argument("--fetch", action="store_true", help="Explicitly refresh the main snapshot")
    parser.add_argument("--batch-limit", type=int, choices=range(1, 7), default=3,
                        help="Independent repositories to review in this development batch")
    parser.add_argument("--exclude-task", action="append", default=[],
                        help="Task already being handled; repeat as needed")
    args = parser.parse_args(argv)
    try:
        result = MasterCheckout(args.master_checkout).read_plan(fetch=args.fetch,
                    excluded=args.exclude_task, batch_limit=args.batch_limit)
    except (BridgeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print("Master plan refused: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
