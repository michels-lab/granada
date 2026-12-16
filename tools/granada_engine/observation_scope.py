"""Host admission for read-only observations, never runtime execution."""
from __future__ import annotations

import socket
from .supervisor import LAB, SupervisorError

LAB_ONLY = "lab"
LOCAL_OBSERVER = "local_observer"


def admit(hostname, scope):
    """Explicit observer scope cannot satisfy any lab-only admission."""
    if scope not in (LAB_ONLY, LOCAL_OBSERVER):
        raise SupervisorError("unknown diagnostic scope")
    host = (hostname or socket.gethostname()).casefold()
    if scope == LAB_ONLY and host != LAB:
        raise SupervisorError("Orca diagnostics must run on the lab host")
    return host if scope == LAB_ONLY else LOCAL_OBSERVER


def local_args(args, scope):
    """All diagnostic scopes target this machine, never an ambient peer."""
    if scope not in (LAB_ONLY, LOCAL_OBSERVER):
        raise SupervisorError("unknown diagnostic scope")
    return [*args, "--environment", "local"]
