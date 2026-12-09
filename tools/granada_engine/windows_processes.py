"""Read-only Windows process identity collection; no process launch or stop.

A PID alone is not a process identity. Creation FILETIME is read from the
same process handle. Toolhelp parent IDs are historical hints, not durable
parent handles or a containment boundary. An inaccessible or disappeared
process is never reported as exited. The lab caller supplies the identity
association; this module does not attest Orca ownership.
"""
from __future__ import annotations

import os

MAX_PID = 2**32 - 1
MAX_TIME = 2**64 - 1
MAX_PROCESSES = 8192


def valid_pid(pid):
    return type(pid) is int and 0 < pid <= MAX_PID


def valid_creation(value):
    return type(value) is int and 0 < value <= MAX_TIME


class WindowsProcesses:
    """Windows native read-only API, no shell or subprocess fallback."""

    def __init__(self):
        if os.name != "nt":
            raise ValueError("Windows process observation required")
        import ctypes as c
        from ctypes import wintypes as w

        class Entry(c.Structure):
            _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD),
                        ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", c.c_size_t),
                        ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                        ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", w.LONG),
                        ("dwFlags", w.DWORD), ("szExeFile", w.WCHAR * 260)]

        k = c.WinDLL("kernel32", use_last_error=True)

        def bind(name, args, result):
            f = getattr(k, name)
            f.argtypes, f.restype = args, result
            return f

        self._c, self._w, self._Entry = c, w, Entry
        self._snapshot = bind("CreateToolhelp32Snapshot", [w.DWORD, w.DWORD], w.HANDLE)
        self._first = bind("Process32FirstW", [w.HANDLE, c.POINTER(Entry)], w.BOOL)
        self._next = bind("Process32NextW", [w.HANDLE, c.POINTER(Entry)], w.BOOL)
        self._open = bind("OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
        self._times = bind("GetProcessTimes", [w.HANDLE, *([c.POINTER(w.FILETIME)] * 4)], w.BOOL)
        self._wait = bind("WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        self._close = bind("CloseHandle", [w.HANDLE], w.BOOL)

    def parents(self):
        """One bounded complete PID/PPID snapshot; names never leave this call."""
        c = self._c
        handle = self._snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if not handle or handle == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        try:
            entry = self._Entry()
            entry.dwSize = c.sizeof(entry)
            if not self._first(handle, c.byref(entry)):
                raise c.WinError(c.get_last_error())
            rows = {}
            count = 0
            while True:
                count += 1
                if count > MAX_PROCESSES:
                    raise ValueError("process inventory exceeds bound")
                pid, parent = int(entry.th32ProcessID), int(entry.th32ParentProcessID)
                if pid:
                    if not valid_pid(pid) or not 0 <= parent <= MAX_PID or pid in rows:
                        raise ValueError("ambiguous process inventory")
                    rows[pid] = parent
                entry.dwSize = c.sizeof(entry)
                if not self._next(handle, c.byref(entry)):
                    if c.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                        raise c.WinError(c.get_last_error())
                    break
            return rows
        finally:
            self._close(handle)

    def identity(self, pid):
        """Return creation ticks only while the exact opened process is live.

        Access denied, concurrent exit and PID not found all return None.
        The caller must compare creation ticks before using parent hints.
        """
        if not valid_pid(pid):
            raise ValueError("invalid PID")
        c, w = self._c, self._w
        # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE; no terminate access.
        handle = self._open(0x1000 | 0x00100000, False, pid)
        if not handle:
            return None
        try:
            created, exited, kernel, user = (w.FILETIME() for _ in range(4))
            if not self._times(handle, *(c.byref(v) for v in (created, exited, kernel, user))):
                return None
            if self._wait(handle, 0) != 258:  # WAIT_TIMEOUT: still unsignaled
                return None
            ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
            return ticks if valid_creation(ticks) else None
        finally:
            self._close(handle)
