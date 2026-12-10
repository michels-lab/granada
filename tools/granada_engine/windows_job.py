"""Retained Windows Job Object observation (development only).

No process creation, opening by PID, job assignment, termination, CLI, or
authority mutation. The caller must own an unnamed, non-breakaway job and
its root handle from creation. The observer duplicates those exact handles;
closing its copy is not a release protocol. In particular the caller must
keep its original job handle until the observation is complete. This is
not a proof that Orca uses a Job Object or an independently authenticated
receipt after a controller crash.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

from .windows_processes import MAX_TIME, valid_creation, valid_pid

KILL_ON_CLOSE = 0x2000
BREAKAWAY = 0x0800
SILENT_BREAKAWAY = 0x1000
MAX_DWORD = (1 << 32) - 1
MAX_MEMBERS = 8192
JOB_OBJECT_QUERY = 0x0004
PROCESS_QUERY_SYNC = 0x1000 | 0x00100000


class JobContradiction(ValueError):
    """An exact retained witness contradicts previously accepted evidence."""


class JobChanging(ValueError):
    """A bounded native observation crossed a process lifecycle transition."""


def checked_members(assigned, returned, pids):
    """Reject truncated/oversize inventory; never silently accept a prefix."""
    if not _uint(assigned) or not _uint(returned) or assigned > MAX_MEMBERS:
        raise ValueError("job inventory exceeds bound or is invalid")
    if assigned != returned:
        raise JobChanging("job inventory changed or incomplete")
    if (len(pids) != returned or any(not valid_pid(p) for p in pids)
            or len(set(pids)) != returned):
        raise ValueError("invalid job member inventory")
    return tuple(sorted(pids))


def _uint(value):
    return type(value) is int and 0 <= value <= MAX_DWORD


@dataclass(frozen=True)
class Sample:
    pid: int
    created: int
    root_signaled: bool
    member: bool
    flags: int
    total: int
    active: int
    limit_terminated: int
    root_exit_time: int
    member_pids: tuple[int, ...]

    def valid(self):
        return (valid_pid(self.pid) and valid_creation(self.created)
                and type(self.root_signaled) is bool and type(self.member) is bool
                and all(_uint(v) for v in (self.flags,self.total,self.active,self.limit_terminated))
                and self.active <= self.total and self.limit_terminated <= self.total-self.active
                and type(self.root_exit_time) is int
                and (self.created <= self.root_exit_time <= MAX_TIME if self.root_signaled else self.root_exit_time == 0)
                and type(self.member_pids) is tuple and len(self.member_pids) == self.active <= MAX_MEMBERS
                and all(valid_pid(p) for p in self.member_pids)
                and tuple(sorted(set(self.member_pids))) == self.member_pids
                and ((self.pid not in self.member_pids) if self.root_signaled
                     else (self.member and self.pid in self.member_pids))
                and self.total >= 1 and bool(self.flags & KILL_ON_CLOSE)
                and not self.flags & (BREAKAWAY | SILENT_BREAKAWAY))


class Witness:
    """Monotonic in-memory evidence for one retained root/job pair.

    Only a root observed live and enrolled before resumption can establish
    this witness. The pre-resumption claim comes from the caller, not from
    Job accounting. No positive result is operational authorization.
    """
    def __init__(self, reader):
        self.reader = reader
        self._guard=threading.RLock()
        self.initial = reader.read()
        if (not isinstance(self.initial,Sample) or not self.initial.valid()
                or self.initial.root_signaled or not self.initial.member
                or self.initial.total != 1 or self.initial.active != 1
                or self.initial.limit_terminated != 0):
            raise ValueError("fresh single-root job baseline required")
        self.previous = self.initial
        self.held = False

    def _check(self, row, previous):
        return (isinstance(row,Sample) and row.valid()
                and (row.pid,row.created,row.flags)==
                    (self.initial.pid,self.initial.created,self.initial.flags)
                and row.total>=previous.total
                and row.total-row.active>=previous.total-previous.active
                and len(set(row.member_pids)-set(previous.member_pids)) <= row.total-previous.total
                and row.limit_terminated>=previous.limit_terminated
                and (not previous.root_signaled or (row.root_signaled and row.root_exit_time == previous.root_exit_time))
                and (row.root_signaled or (row.member and row.active>=1))
                and (previous.active!=0 or row.active==0 and row.total==previous.total))

    def observe(self):
        with self._guard:
            return self._observe_locked()

    def _observe_locked(self):
        # Bookend both kernel accounting and root state. A transition is not
        # a stable drain; it can be observed again explicitly, never retried
        # in an unbounded internal loop.
        try:
            first=self.reader.read()
            if not self._check(first,self.previous):
                raise JobContradiction("job observation identity or accounting mismatch")
            # Keep each validated sample even when the second native read
            # crosses a transition. Otherwise a later rollback could erase
            # the first observed root exit or newly enrolled member.
            self.previous=first
            second=self.reader.read()
            if not self._check(second,first):
                raise JobContradiction("job observation identity or accounting mismatch")
            self.previous=second
            if first != second:
                status="changing_review"
            else:
                status=("owned_job_drained" if second.root_signaled and second.active==0
                        else "root_exited_members_remain" if second.root_signaled
                        else "root_or_members_active")
        except JobChanging:
            status="changing_review"
        except JobContradiction:
            self.held=True
            status="identity_or_accounting_review"
        except (OSError,ValueError,TypeError,AttributeError,RuntimeError):
            self.held=True
            status="observation_unavailable"
        if self.held and status in ("owned_job_drained","root_exited_members_remain","root_or_members_active","changing_review"):
            status="identity_or_accounting_review"
        stable=status in ("owned_job_drained","root_exited_members_remain","root_or_members_active")
        return {"schema":1,"scope":"retained_owned_job_development",
                "status":status,"stable":stable,
                "root_signaled":self.previous.root_signaled if stable else None,
                "active_members":self.previous.active if stable else None,
                "total_members":self.previous.total if stable else None,
                "limit_terminated":self.previous.limit_terminated if stable else None,
                "member_inventory_correlated":stable,
                "root_exit_chronology_observed":stable and self.previous.root_signaled,
                "owned_job_drained_observed":status=="owned_job_drained",
                "provider_root_verified":False,"complete_process_tree_verified":False,
                "authenticity_verified":False,"exit_confirmed":False,
                "release_allowed":False,"retry_allowed":False,
                "dispatch_allowed":False,"claim_mutation_allowed":False,
                "production_hold":True}

    def _review_samples(self, pid, created):
        """Return private immutable samples only for an explicitly matched root.

        Fresh retained-handle observation is mandatory. A returned pair is
        historical structural evidence, not authenticated provider ownership.
        """
        with self._guard:
            if (not valid_pid(pid) or not valid_creation(created)
                    or (pid,created)!=(self.initial.pid,self.initial.created)
                    or not self._observe_locked()["owned_job_drained_observed"]):
                raise ValueError("exact retained job drain unavailable")
            return self.initial,self.previous


def _types(c,w):
    class BasicLimits(c.Structure):
        _fields_=[("PerProcessUserTimeLimit",c.c_int64),("PerJobUserTimeLimit",c.c_int64),
                  ("LimitFlags",w.DWORD),("MinimumWorkingSetSize",c.c_size_t),
                  ("MaximumWorkingSetSize",c.c_size_t),("ActiveProcessLimit",w.DWORD),
                  ("Affinity",c.c_size_t),("PriorityClass",w.DWORD),("SchedulingClass",w.DWORD)]
    class IO(c.Structure):
        _fields_=[(name,c.c_uint64) for name in ("ReadOperationCount","WriteOperationCount",
                   "OtherOperationCount","ReadTransferCount","WriteTransferCount","OtherTransferCount")]
    class ExtendedLimits(c.Structure):
        _fields_=[("BasicLimitInformation",BasicLimits),("IoInfo",IO),
                  ("ProcessMemoryLimit",c.c_size_t),("JobMemoryLimit",c.c_size_t),
                  ("PeakProcessMemoryUsed",c.c_size_t),("PeakJobMemoryUsed",c.c_size_t)]
    class Accounting(c.Structure):
        _fields_=[(name,c.c_int64) for name in ("TotalUserTime","TotalKernelTime",
                    "ThisPeriodTotalUserTime","ThisPeriodTotalKernelTime")]+[
                    (name,w.DWORD) for name in ("TotalPageFaultCount","TotalProcesses",
                     "ActiveProcesses","TotalTerminatedProcesses")]
    return ExtendedLimits,Accounting


class NativeJobReader:
    """Read using duplicates of caller-owned handles, never a numeric PID."""
    def __init__(self,job_handle,root_handle):
        if os.name!="nt":
            raise ValueError("native Windows job observation required")
        import ctypes as c
        from ctypes import wintypes as w
        k=c.WinDLL("kernel32",use_last_error=True)
        def bind(name,args,result):
            f=getattr(k,name)
            f.argtypes,f.restype=args,result
            return f
        self._c,self._w=c,w
        self._limits,self._accounting=_types(c,w)
        self._close=bind("CloseHandle",[w.HANDLE],w.BOOL)
        self._current=bind("GetCurrentProcess",[],w.HANDLE)
        self._duplicate=bind("DuplicateHandle",[w.HANDLE,w.HANDLE,w.HANDLE,c.POINTER(w.HANDLE),
                              w.DWORD,w.BOOL,w.DWORD],w.BOOL)
        self._query=bind("QueryInformationJobObject",[w.HANDLE,c.c_int,c.c_void_p,w.DWORD,
                         c.POINTER(w.DWORD)],w.BOOL)
        self._member=bind("IsProcessInJob",[w.HANDLE,w.HANDLE,c.POINTER(w.BOOL)],w.BOOL)
        self._pid=bind("GetProcessId",[w.HANDLE],w.DWORD)
        self._times=bind("GetProcessTimes",[w.HANDLE,*([c.POINTER(w.FILETIME)]*4)],w.BOOL)
        self._wait=bind("WaitForSingleObject",[w.HANDLE,w.DWORD],w.DWORD)
        self.job=self.root=None
        self._guard=threading.RLock()
        try:
            # DuplicateHandle is constrained to current-process handles.
            self.job=self._dup(job_handle, JOB_OBJECT_QUERY)
            self.root=self._dup(root_handle, PROCESS_QUERY_SYNC)
        except BaseException:
            self.close()
            raise

    def _dup(self,handle,access):
        if not handle:
            raise ValueError("owned handle required")
        c,w=self._c,self._w
        result=w.HANDLE()
        current=self._current()
        if not self._duplicate(current,handle,current,c.byref(result),access,False,0):
            raise c.WinError(c.get_last_error())
        return result.value

    def close(self):
        # The caller must still own its original job handle. Close only our
        # duplicates, never terminate or change a job's configuration.
        with self._guard:
            for attr in ("root","job"):
                handle=getattr(self,attr,None)
                if handle:
                    setattr(self,attr,None)
                    self._close(handle)

    def __enter__(self):
        return self

    def __exit__(self,*_):
        self.close()

    def read(self):
        with self._guard:
            return self._read_locked()

    def _read_locked(self):
        c,w=self._c,self._w
        if not self.job or not self.root:
            raise ValueError("retained handles are closed")
        opening=self._wait(self.root,0)
        if opening not in (0,258):
            raise c.WinError(c.get_last_error())
        limits,account=self._limits(),self._accounting()
        for kind,value in ((9,limits),(1,account)):
            if not self._query(self.job,kind,c.byref(value),c.sizeof(value),None):
                raise c.WinError(c.get_last_error())
        # ULONG_PTR array, not DWORD: the layout depends on process bitness.
        class MemberList(c.Structure):
            _fields_=[("assigned",w.DWORD),("returned",w.DWORD),
                      ("pids",c.c_size_t * MAX_MEMBERS)]
        members=MemberList()
        if not self._query(self.job,3,c.byref(members),c.sizeof(members),None):
            raise c.WinError(c.get_last_error())
        assigned,returned=int(members.assigned),int(members.returned)
        if assigned > MAX_MEMBERS or returned > MAX_MEMBERS:
            raise ValueError("job inventory exceeds bound")
        pids=checked_members(assigned,returned,tuple(int(p) for p in members.pids[:returned]))
        if len(pids)!=int(account.ActiveProcesses):
            raise JobChanging("job member count changed during observation")
        member=w.BOOL()
        if not self._member(self.root,self.job,c.byref(member)):
            raise c.WinError(c.get_last_error())
        created,exited,kernel,user=(w.FILETIME() for _ in range(4))
        pid=int(self._pid(self.root))
        if not self._times(self.root,*(c.byref(v) for v in (created,exited,kernel,user))):
            raise c.WinError(c.get_last_error())
        state=self._wait(self.root,0)
        if state not in (0,258):
            raise c.WinError(c.get_last_error())
        if opening==258 and state==0:
            raise JobChanging("root exited during observation")
        if opening!=state:
            raise ValueError("root signal regressed")
        creation=(int(created.dwHighDateTime)<<32)|int(created.dwLowDateTime)
        exit_time=((int(exited.dwHighDateTime)<<32)|int(exited.dwLowDateTime)) if state==0 else 0
        if state==258 and not member.value:
            raise JobContradiction("live root is not a member of retained job")
        if (state==258 and pid not in pids) or (state==0 and pid in pids):
            # Accounting/list and root signal come from distinct kernel calls.
            # A signaled retained process cannot be an active member; treat
            # a cross-call transition as changing, never stable evidence.
            raise JobChanging("root signal and job inventory disagree")
        return Sample(pid,creation,state==0,bool(member.value),
                      int(limits.BasicLimitInformation.LimitFlags),int(account.TotalProcesses),
                      int(account.ActiveProcesses),int(account.TotalTerminatedProcesses),exit_time,pids)
