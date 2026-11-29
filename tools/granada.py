#!/usr/bin/env python3
"""Granada Engine CLI — autonomous local coordinator for Operación Granada.

Usage::

    python tools/granada.py start   [--detach] [--max-ticks N] [--exit-when-idle]
    python tools/granada.py status  [--json]
    python tools/granada.py pause | resume | stop
    python tools/granada.py probe | enqueue | queue | report

No paid services, no releases, no merge. State is persisted under
``.michelslab/granada-engine/`` so any other agent can recover the run from
GitHub without this conversation.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from granada_engine.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
