"""Read-only Windows process identity collection; no process launch or stop.

A PID alone is not a process identity. Creation FILETIME is read from the
same process handle. Toolhelp parent IDs are historical hints, not durable
parent handles or a containment boundary. An inaccessible or disappeared
process is never reported as exited. The lab caller supplies the identity
association; this module does not attest Orca ownership.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

MAX_PID = 2**32 - 1
MAX_TIME = 2**64 - 1
MAX_PROCESSES = 8192


def valid_pid(pid):
    return type(pid) is int and 0 < pid <= MAX_PID


def valid_creation(value):
    return type(value) is int and 0 < value <= MAX_TIME


@dataclass(frozen=True)
class ProcessSample:
    pid: int
    creation: int
    signaled: bool
    exit_time: int

    def valid(self):
        return (valid_pid(self.pid) and valid_creation(self.creation)
                and type(self.signaled) is bool and type(self.exit_time) is int
                and (self.creation<=self.exit_time<=MAX_TIME if self.signaled else self.exit_time==0))


class ProcessChanging(ValueError):
    """A normal live-to-signaled transition needs a new stable observation."""


class RetainedProcess:
    """Exact query/sync handle, owned by this object until close.

    The caller supplies a previously observed creation FILETIME. A PID
    lookup is only used during enrollment; subsequent samples never open
    the number again. A signaled handle proves this one process exited,
    not its descendants, Orca ownership, authority or release.
    """
    def __init__(self,reader,pid,creation):
        if not valid_pid(pid) or not valid_creation(creation):
            raise ValueError("exact prior process identity required")
        self.reader,self.pid,self.creation=reader,pid,creation
        self.handle=None
        self._guard=threading.RLock()
        self.last=None
        self.held=False
        handle=reader._open(0x1000|0x00100000,False,pid)
        if not handle:
            raise ValueError("process identity unavailable")
        self.handle=handle
        try:
            initial=self._sample()
            if not initial.valid() or (initial.pid,initial.creation)!=(pid,creation) or initial.signaled:
                raise ValueError("exact live process identity mismatch")
            self.last=initial
        except BaseException:
            self.close()
            raise

    def _sample(self):
        if not self.handle:
            raise ValueError("retained process handle closed")
        reader=self.reader
        c,w=reader._c,reader._w
        opening=reader._wait(self.handle,0)
        created,exited,kernel,user=(w.FILETIME() for _ in range(4))
        if not reader._times(self.handle,*(c.byref(v) for v in (created,exited,kernel,user))):
            raise ValueError("process times unavailable")
        pid=int(reader._pid(self.handle))
        closing=reader._wait(self.handle,0)
        if opening==258 and closing==0:
            raise ProcessChanging("process exited during observation")
        if opening not in (0,258) or opening!=closing:
            raise ValueError("inconsistent retained process state")
        def ticks(value):
            return (int(value.dwHighDateTime)<<32)|int(value.dwLowDateTime)
        # Win32 documents lpExitTime as undefined while the process is live.
        return ProcessSample(pid,ticks(created),closing==0,ticks(exited) if closing==0 else 0)

    def _matches(self,row,previous):
        return (isinstance(row,ProcessSample) and row.valid()
                and (row.pid,row.creation)==(self.pid,self.creation)
                and (not previous.signaled or row.signaled and row.exit_time==previous.exit_time))

    def observe(self):
        with self._guard:
            return self._observe_locked()

    def _observe_locked(self):
        try:
            first=self._sample()
            if not self._matches(first,self.last):
                raise ValueError("retained process observation mismatch")
            # Commit each validated observation before reading again. A
            # transient second read cannot erase an already observed exit.
            self.last=first
            second=self._sample()
            if not self._matches(second,first):
                raise ValueError("retained process observation mismatch")
            self.last=second
            status=("retained_process_changing" if first!=second else
                    "same_handle_exited" if second.signaled else "same_handle_live")
        except ProcessChanging:
            # A transition on the same handle is not lost identity, but
            # cannot establish exit until an explicitly repeated stable read.
            if self.last.signaled:
                self.held=True
            status="retained_process_changing"
        except (OSError,ValueError,TypeError,AttributeError,RuntimeError):
            self.held=True
            status="retained_identity_review"
        if self.held:
            status="retained_identity_review"
        return {"schema":1,"scope":"retained_single_process_development",
                "status":status,"single_process_exit_observed":status=="same_handle_exited",
                "provider_root_verified":False,"complete_process_tree_verified":False,
                "exit_confirmed":False,"release_allowed":False,"retry_allowed":False,
                "dispatch_allowed":False,"claim_mutation_allowed":False,"production_hold":True}

    def close(self):
        with self._guard:
            if self.handle:
                handle=self.handle
                self.handle=None
                self.reader._close(handle)

    def __enter__(self):
        return self

    def __exit__(self,*_):
        self.close()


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
        self._pid = bind("GetProcessId", [w.HANDLE], w.DWORD)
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

    def retain(self,pid,creation):
        return RetainedProcess(self,pid,creation)

    def pid_may_be_alive(self, pid):
        """Conservative legacy PID check; not a process-incarnation receipt.

        A signaled synchronization handle or ERROR_INVALID_PARAMETER for a
        valid nonzero PID is negative liveness. Access denied and every other
        failed observation preserve the owner. Wait state, not exit code 259,
        distinguishes an exited process from a running one.
        """
        if not valid_pid(pid):
            raise ValueError("invalid PID")
        handle = self._open(0x00100000, False, pid)  # SYNCHRONIZE only
        if not handle:
            return self._c.get_last_error() != 87  # ERROR_INVALID_PARAMETER
        try:
            return self._wait(handle, 0) != 0  # WAIT_OBJECT_0: signaled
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
