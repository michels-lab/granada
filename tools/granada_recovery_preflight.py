"""Read-only preflight for the single-worker recovery campaign."""
import sys
from pathlib import Path
from granada_dashboard import discover, snapshot


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    active = []
    for key in discover(root):
        data = snapshot(root, key)
        if data.get("engine", {}).get("alive") or any(s.get("alive") for s in data.get("active", [])):
            active.append(key)
    print("Active campaigns:", active)
    return int(bool(active))


if __name__ == "__main__":
    raise SystemExit(main())
