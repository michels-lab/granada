"""Small shared helpers for the Granada Engine."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone

STILL_ACTIVE = 259

_SECRET_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)\b(?:bearer|token|api[_-]?key|password|authorization)\s*[=:]\s*\S+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None = None) -> str:
    moment = value or utc_now()
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(text: str) -> datetime:
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def redact(text: str, limit: int = 8000) -> str:
    """Remove credential-shaped material before anything is persisted."""
    clean = text or ""
    for pattern in _SECRET_PATTERNS:
        clean = pattern.sub("[REDACTED]", clean)
    if len(clean) > limit:
        clean = clean[:limit] + "\n...[truncated]"
    return clean


def pid_alive(pid: int | None) -> bool:
    if type(pid) is not int or not 0 < pid <= (0xFFFFFFFF if os.name == "nt" else 0x7FFFFFFF):
        return False
    if os.name == "nt":
        # Use the existing pointer-width-safe Win32 process reader. A denied
        # or failed query is unresolved liveness, never permission to recover.
        from .windows_processes import WindowsProcesses

        try:
            return WindowsProcesses().pid_may_be_alive(pid)
        except (OSError, ValueError, RuntimeError):
            return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        # Only explicit process-not-found above proves absence.
        return True
    return True


def clip(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"
