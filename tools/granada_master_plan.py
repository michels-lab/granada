#!/usr/bin/env python3
"""Inspect human/chat development backlog; legacy reservation records are advisory only. Never claim, dispatch, publish or execute tasks."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from granada_engine.master_bridge import MasterCheckout, BridgeError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("master_checkout", type=Path)
    parser.add_argument("--fetch", action="store_true", help="Explicitly refresh the main snapshot")
    args = parser.parse_args()
    try:
        result = MasterCheckout(args.master_checkout).read_plan(fetch=args.fetch)
    except (BridgeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print("Master plan refused: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
