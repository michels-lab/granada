"""Retired historical campaign preparation entrypoint.

The previous implementation remains in Git history. No local campaign,
provider probe, clone or queue may be created by this command during the
development hold.
"""
import sys


def main():
    print("GRANADA DEVELOPMENT HOLD: historical campaign preparation is disabled", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
