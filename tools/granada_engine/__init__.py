"""Granada Engine: autonomous local coordinator for Operación Granada.

The engine is deterministic Python. It keeps a persistent queue, manages
worktrees and reservations, detects exhausted provider quotas, rotates
providers and models, enforces RAM/developer/local-model limits, recovers
interrupted sessions and records progress. It never requires a live AI
session to report, pause, resume or stop, and it never uses paid services.
"""

__all__ = ["__version__"]

__version__ = "1.0.0"
