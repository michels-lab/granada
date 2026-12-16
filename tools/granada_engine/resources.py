"""RAM accounting, developer slots and the single local-model gate.

The engine refuses to start work it cannot afford: admission checks the real
free memory of this machine, the declared footprint of the provider/model and
the two hard ceilings (at most two simultaneous developers, at most one
active local model).
"""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from .util import iso, pid_alive
from .sessions import capacity_reserved


@dataclass
class MemoryInfo:
    total_mb: int
    available_mb: int | None
    source: str
    measured_at: str

    @property
    def known(self) -> bool:
        return self.available_mb is not None


def _windows_memory() -> MemoryInfo | None:
    if os.name != "nt":
        return None

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return MemoryInfo(
        total_mb=status.ullTotalPhys // 1048576,
        available_mb=status.ullAvailPhys // 1048576,
        source="GlobalMemoryStatusEx",
        measured_at=iso(),
    )


def _proc_memory() -> MemoryInfo | None:
    path = Path("/proc/meminfo")
    if not path.exists():
        return None
    values: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="ascii", errors="ignore").splitlines():
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts:
                values[key.strip()] = int(parts[0]) // 1024
    except (OSError, ValueError):
        return None
    if "MemTotal" not in values:
        return None
    return MemoryInfo(
        total_mb=values["MemTotal"],
        available_mb=values.get("MemAvailable"),
        source="/proc/meminfo",
        measured_at=iso(),
    )


def memory() -> MemoryInfo:
    """Best-effort real memory probe; available_mb is None when unknown."""
    # Never substitute guest or synthetic /proc memory for native Windows.
    info = _windows_memory() if os.name == "nt" else _proc_memory()
    if info is not None:
        return info
    return MemoryInfo(total_mb=0, available_mb=None, source="unknown", measured_at=iso())


@dataclass
class Admission:
    allowed: bool
    reason: str
    slots_used: int
    local_used: int
    committed_mb: int
    available_mb: int | None

    def as_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "slots_used": self.slots_used,
            "local_used": self.local_used,
            "committed_mb": self.committed_mb,
            "available_mb": self.available_mb,
        }


def _live_sessions(sessions: list[dict]) -> list[dict]:
    # Use exactly the same rule as session inventory and repository admission.
    # Older interrupted journals may omit capacity_hold while retaining a
    # launch or authority identity; that omission does not prove release.
    return [s for s in sessions if capacity_reserved(s)]


def admission(
    sessions: list[dict],
    *,
    max_developers: int,
    max_local_models: int,
    ram_mb: int,
    local: bool,
    reserved_mb: int,
    max_committed_mb: int,
    info: MemoryInfo | None = None,
) -> Admission:
    """Decide whether a new provider session may start right now."""
    probe = info if info is not None else memory()
    def valid_int(value, minimum=0):
        return type(value) is int and value >= minimum
    def held(reason):
        return Admission(False, reason, 0, 0, 0, None)
    if (not isinstance(sessions,list) or any(not isinstance(s,dict) for s in sessions)
            or not valid_int(max_developers,1) or max_developers>2
            or type(max_local_models) is not int or max_local_models!=1
            or not all(valid_int(v) for v in (ram_mb,reserved_mb,max_committed_mb))
            or type(local) is not bool):
        return held("invalid capacity policy or inventory; fail closed")
    if any(s.get("state") not in ("running","finished","failed","interrupted","terminated")
           or any(k in s and type(s[k]) is not bool for k in ("recovery_pending","capacity_hold"))
           or s.get("launch_phase") not in (None,"launch_intent","spawned")
           or (s.get("capacity_hold") is True and s["state"]!="interrupted")
           for s in sessions):
        return held("unverified session state; capacity held")
    live = _live_sessions(sessions)
    if any(type(s.get("local")) is not bool or not valid_int(s.get("ram_mb")) for s in live):
        return held("unverified session resource reservation; capacity held")
    slots_used = len(live)
    local_used = sum(1 for session in live if session.get("local"))
    committed = sum(int(session.get("ram_mb") or 0) for session in live)
    available = getattr(probe,"available_mb",None)
    total = getattr(probe,"total_mb",None)
    if not valid_int(total) or (available is not None and
            (not valid_int(available) or available>total or total==0)):
        return held("invalid native memory observation; fail closed")

    base = dict(
        slots_used=slots_used,
        local_used=local_used,
        committed_mb=committed,
        available_mb=available,
    )
    if slots_used >= max_developers:
        return Admission(False, f"developer slots {slots_used}/{max_developers} in use", **base)
    if local and local_used >= max_local_models:
        return Admission(
            False, f"local model slots {local_used}/{max_local_models} in use", **base
        )
    if committed + ram_mb > max_committed_mb:
        return Admission(
            False,
            f"committed {committed}+{ram_mb} MB exceeds ceiling {max_committed_mb} MB",
            **base,
        )
    if local and available is None:
        return Admission(False,"free RAM unknown; refusing to load a local model (fail closed)",**base)
    if ram_mb > 0:
        if available is None:
            return Admission(False,"free RAM unknown; cannot reserve declared footprint (fail closed)",**base)
        else:
            usable = available - reserved_mb
            if usable < ram_mb:
                return Admission(
                    False,
                    f"free RAM {available} MB minus reserve {reserved_mb} MB "
                    f"is below the {ram_mb} MB this session needs",
                    **base,
                )
    return Admission(True, "admitted", **base)


def is_local(model: dict, provider: dict) -> bool:
    return bool(model.get("local", provider.get("local", False)))


def process_tree_alive(pid: int | None) -> bool:
    return pid_alive(pid)


def boot_time_hint() -> str:
    """Human hint used when a session pid could not be inspected."""
    return sys.platform
