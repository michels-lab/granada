"""Windows job accounting and creation-time containment, disposable CI only."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from granada_engine import windows_job as job, windows_processes as processes

BASE=job.Sample(123,100,False,True,job.KILL_ON_CLOSE,1,1,0,0,(123,))


class WitnessTests(unittest.TestCase):
    def reader(self,*rows):
        return Mock(read=Mock(side_effect=[BASE,*rows]))

    def test_root_exit_does_not_clear_descendant_capacity(self):
        active=replace(BASE,root_signaled=True,total=2,active=1,root_exit_time=110,member_pids=(124,))
        drained=replace(active,active=0,member_pids=())
        witness=job.Witness(self.reader(active,active,drained,drained))
        self.assertEqual(witness.observe()["status"],"root_exited_members_remain")
        report=witness.observe()
        self.assertTrue(report["owned_job_drained_observed"])
        for key in ("provider_root_verified","complete_process_tree_verified","exit_confirmed",
                    "release_allowed","retry_allowed","dispatch_allowed","claim_mutation_allowed"):
            self.assertFalse(report[key])
        self.assertNotIn("pid",json.dumps(report))
        self.assertNotIn("created",json.dumps(report))

    def test_wrong_initial_job_and_breakaway_rejected(self):
        for row in (replace(BASE,member=False),replace(BASE,active=0),
                    replace(BASE,total=2),replace(BASE,root_signaled=True),
                    replace(BASE,flags=job.KILL_ON_CLOSE|job.BREAKAWAY),
                    replace(BASE,flags=job.KILL_ON_CLOSE|job.SILENT_BREAKAWAY),
                    replace(BASE,flags=0)):
            with self.assertRaises(ValueError):
                job.Witness(Mock(read=Mock(return_value=row)))

    def test_identity_or_policy_change_latches_hold(self):
        for row in (replace(BASE,created=101),replace(BASE,pid=124),
                    replace(BASE,flags=job.KILL_ON_CLOSE|8),
                    replace(BASE,limit_terminated=2),replace(BASE,active=2)):
            good=replace(BASE,root_signaled=True,active=0,root_exit_time=110,member_pids=())
            w=job.Witness(self.reader(row,row,good,good))
            self.assertEqual(w.observe()["status"],"identity_or_accounting_review")
            self.assertFalse(w.observe()["owned_job_drained_observed"])

    def test_changing_accounting_requires_stable_bookends(self):
        active=replace(BASE,total=2,active=2,member_pids=(123,124))
        stopped=replace(active,root_signaled=True,active=0,root_exit_time=110,member_pids=())
        w=job.Witness(self.reader(active,stopped,stopped,stopped))
        self.assertEqual(w.observe()["status"],"changing_review")
        self.assertTrue(w.observe()["owned_job_drained_observed"])

    def test_missing_observation_and_counter_rollback_hold(self):
        good=replace(BASE,root_signaled=True,total=2,active=0,root_exit_time=110,member_pids=())
        w=job.Witness(self.reader(OSError("private"),good,good))
        self.assertEqual(w.observe()["status"],"observation_unavailable")
        self.assertFalse(w.observe()["owned_job_drained_observed"])
        w=job.Witness(self.reader(good,good,replace(good,total=1),replace(good,total=1)))
        self.assertTrue(w.observe()["owned_job_drained_observed"])
        self.assertFalse(w.observe()["owned_job_drained_observed"])

    def test_job_cannot_be_repopulated_after_observed_drain(self):
        good=replace(BASE,root_signaled=True,active=0,root_exit_time=110,member_pids=())
        repopulated=replace(good,total=2,active=1,member_pids=(124,))
        w=job.Witness(self.reader(good,good,repopulated,repopulated))
        self.assertTrue(w.observe()["owned_job_drained_observed"])
        self.assertEqual(w.observe()["status"],"identity_or_accounting_review")

    def test_member_inventory_strict_and_bounded(self):
        self.assertEqual(job.checked_members(2,2,(124,123)),(123,124))
        for args in ((2,1,(123,)),(job.MAX_MEMBERS+1,0,()),(2,2,(123,123)),
                     (1,1,(False,)),(1,1,()),(True,1,(123,))):
            with self.assertRaises(ValueError):
                job.checked_members(*args)

    def test_equal_count_different_member_is_not_stable(self):
        first=replace(BASE,total=2,active=2,member_pids=(123,124))
        second=replace(first,total=3,member_pids=(123,125))
        w=job.Witness(self.reader(first,second,second,second))
        self.assertEqual(w.observe()["status"],"changing_review")
        report=w.observe()
        self.assertTrue(report["member_inventory_correlated"])
        self.assertNotIn("member_pids",report)
        self.assertNotIn("root_exit_time",report)

    def test_same_count_replacement_without_total_increment_not_stable(self):
        first=replace(BASE,total=3,active=2,member_pids=(123,124))
        second=replace(first,member_pids=(123,125))
        w=job.Witness(self.reader(first,second,second,second))
        self.assertEqual(w.observe()["status"],"identity_or_accounting_review")
        self.assertFalse(w.observe()["owned_job_drained_observed"])

    def test_partial_bookend_preserves_validated_exit_before_transient_read(self):
        first=replace(BASE,root_signaled=True,active=0,root_exit_time=110,member_pids=())
        changed=replace(first,root_exit_time=111)
        w=job.Witness(self.reader(first,job.JobChanging("transient"),changed,changed))
        self.assertEqual(w.observe()["status"],"changing_review")
        self.assertEqual(w.observe()["status"],"identity_or_accounting_review")

    def test_partial_bookend_preserves_membership_growth_before_read_failure(self):
        first=replace(BASE,total=2,active=2,member_pids=(123,124))
        w=job.Witness(self.reader(first,job.JobChanging("transient"),BASE,BASE))
        self.assertEqual(w.observe()["status"],"changing_review")
        self.assertEqual(w.observe()["status"],"identity_or_accounting_review")

    def test_root_exit_time_must_be_exact_and_monotonic(self):
        good=replace(BASE,root_signaled=True,active=0,root_exit_time=110,member_pids=())
        for bad in (replace(good,root_exit_time=99),replace(good,root_exit_time=111)):
            w=job.Witness(self.reader(good,good,bad,bad,good,good))
            self.assertTrue(w.observe()["root_exit_chronology_observed"])
            self.assertFalse(w.observe()["owned_job_drained_observed"])
            self.assertFalse(w.observe()["owned_job_drained_observed"])

    def test_native_transition_does_not_latch_false_failure(self):
        good=replace(BASE,root_signaled=True,active=0,root_exit_time=110,member_pids=())
        w=job.Witness(self.reader(job.JobChanging("private"),good,good))
        self.assertEqual(w.observe()["status"],"changing_review")
        self.assertTrue(w.observe()["owned_job_drained_observed"])

    def test_false_empty_and_duplicate_members_hold(self):
        for row in (replace(BASE,member_pids=()),replace(BASE,total=2,active=2,member_pids=(123,123)),
                    replace(BASE,member_pids=(124,)),replace(BASE,root_exit_time=101)):
            w=job.Witness(self.reader(row,row,BASE,BASE))
            self.assertEqual(w.observe()["status"],"identity_or_accounting_review")
            self.assertFalse(w.observe()["member_inventory_correlated"])

    def test_job_completed_count_never_regresses_even_with_new_members(self):
        first=replace(BASE,total=3,active=1,member_pids=(123,))
        impossible=replace(first,total=4,active=3,member_pids=(123,124,125))
        witness=job.Witness(self.reader(first,first,impossible,impossible))
        self.assertEqual(witness.observe()["status"],"root_or_members_active")
        self.assertEqual(witness.observe()["status"],"identity_or_accounting_review")

    def test_signaled_root_and_limit_termination_must_agree_with_active_census(self):
        for row in (replace(BASE,root_signaled=True,root_exit_time=110),
                    replace(BASE,total=2,active=2,member_pids=(123,124),limit_terminated=1),
                    replace(BASE,member=False)):
            self.assertFalse(row.valid())
            witness=job.Witness(self.reader(row,row,BASE,BASE))
            self.assertEqual(witness.observe()["status"],"identity_or_accounting_review")
            self.assertFalse(witness.observe()["owned_job_drained_observed"])

    def test_exact_membership_detects_pid_reuse_without_new_accounting(self):
        base=replace(BASE,member_identities=((123,100),))
        first=replace(base,total=2,active=2,member_pids=(123,124),
                      member_identities=((123,100),(124,101)))
        reused=replace(first,member_identities=((123,100),(124,102)))
        witness=job.Witness(Mock(read=Mock(side_effect=[base,first,first,reused,reused])))
        self.assertTrue(witness.observe()["member_creation_identity_complete"])
        self.assertEqual(witness.observe()["status"],"identity_or_accounting_review")

    def test_exact_member_reappearance_and_identity_downgrade_hold(self):
        base=replace(BASE,member_identities=((123,100),))
        first=replace(base,total=2,active=2,member_pids=(123,124),
                      member_identities=((123,100),(124,101)))
        gone=replace(first,active=1,member_pids=(123,),member_identities=((123,100),))
        returned=replace(first,total=3)
        witness=job.Witness(Mock(read=Mock(side_effect=[base,first,gone,returned,returned])))
        self.assertEqual(witness.observe()["status"],"changing_review")
        self.assertEqual(witness.observe()["status"],"identity_or_accounting_review")
        witness=job.Witness(Mock(read=Mock(side_effect=[base,BASE,BASE])))
        self.assertEqual(witness.observe()["status"],"identity_or_accounting_review")

    def test_exact_member_history_survives_partial_bookend_and_drain(self):
        base=replace(BASE,member_identities=((123,100),))
        first=replace(base,total=2,active=2,member_pids=(123,124),
                      member_identities=((123,100),(124,101)))
        drained=replace(first,root_signaled=True,root_exit_time=110,active=0,
                        member_pids=(),member_identities=())
        witness=job.Witness(Mock(read=Mock(side_effect=[base,first,job.JobChanging("transition"),
                                                      drained,drained])))
        self.assertEqual(witness.observe()["status"],"changing_review")
        _,_,members=witness._review_identity_samples(123,100)
        self.assertEqual(members,frozenset({(123,100),(124,101)}))

    def test_exact_member_sample_rejects_incomplete_wrong_root_and_bool_identity(self):
        for rows in ((),((123,101),),((True,100),),((123,True),),((124,100),)):
            self.assertFalse(replace(BASE,member_identities=rows).valid())

    @unittest.skipIf(os.name=="nt","non-Windows native refusal")
    def test_non_windows_never_emulates_job_handle(self):
        with self.assertRaises(ValueError):
            job.NativeJobReader(1,2)


# This harness is deliberately in tests, not the application. It creates
# exactly one fresh private job and one suspended Python fixture; no provider,
# owner process, external handle, name, shell or breakaway can be supplied.
class DisposableJob:
    def __init__(self,code):
        import ctypes as c
        from ctypes import wintypes as w
        self.c,self.w=c,w
        k=c.WinDLL("kernel32",use_last_error=True)
        def bind(name,args,result):
            f=getattr(k,name)
            f.argtypes,f.restype=args,result
            return f
        class Startup(c.Structure):
            _fields_=[("cb",w.DWORD),("lpReserved",w.LPWSTR),("lpDesktop",w.LPWSTR),("lpTitle",w.LPWSTR),
                      *[(n,w.DWORD) for n in ("dwX","dwY","dwXSize","dwYSize","dwXCountChars",
                         "dwYCountChars","dwFillAttribute","dwFlags")],
                      ("wShowWindow",w.WORD),("cbReserved2",w.WORD),("lpReserved2",c.c_void_p),
                      ("hStdInput",w.HANDLE),("hStdOutput",w.HANDLE),("hStdError",w.HANDLE)]
        class StartupEx(c.Structure):
            _fields_=[("StartupInfo",Startup),("lpAttributeList",c.c_void_p)]
        class Process(c.Structure):
            _fields_=[("hProcess",w.HANDLE),("hThread",w.HANDLE),("dwProcessId",w.DWORD),("dwThreadId",w.DWORD)]
        create_job=bind("CreateJobObjectW",[c.c_void_p,w.LPCWSTR],w.HANDLE)
        self.close_handle=bind("CloseHandle",[w.HANDLE],w.BOOL)
        set_job=bind("SetInformationJobObject",[w.HANDLE,c.c_int,c.c_void_p,w.DWORD],w.BOOL)
        init=bind("InitializeProcThreadAttributeList",[c.c_void_p,w.DWORD,w.DWORD,c.POINTER(c.c_size_t)],w.BOOL)
        update=bind("UpdateProcThreadAttribute",[c.c_void_p,w.DWORD,c.c_size_t,c.c_void_p,c.c_size_t,
                    c.c_void_p,c.c_void_p],w.BOOL)
        delete=bind("DeleteProcThreadAttributeList",[c.c_void_p],None)
        create=bind("CreateProcessW",[w.LPCWSTR,w.LPWSTR,c.c_void_p,c.c_void_p,w.BOOL,w.DWORD,
                    c.c_void_p,w.LPCWSTR,c.POINTER(StartupEx),c.POINTER(Process)],w.BOOL)
        self.resume_thread=bind("ResumeThread",[w.HANDLE],w.DWORD)
        self.wait=bind("WaitForSingleObject",[w.HANDLE,w.DWORD],w.DWORD)
        self.job=create_job(None,None)
        self.process=Process()
        if not self.job:
            raise c.WinError(c.get_last_error())
        try:
            limits=job._types(c,w)[0]()
            limits.BasicLimitInformation.LimitFlags=job.KILL_ON_CLOSE
            if not set_job(self.job,9,c.byref(limits),c.sizeof(limits)):
                raise c.WinError(c.get_last_error())
            size=c.c_size_t()
            init(None,1,0,c.byref(size))
            if not 0<size.value<=65536:
                raise ValueError("invalid attribute list size")
            buffer=c.create_string_buffer(size.value)
            if not init(buffer,1,0,c.byref(size)):
                raise c.WinError(c.get_last_error())
            try:
                handles=(w.HANDLE*1)(self.job)
                # PROC_THREAD_ATTRIBUTE_JOB_LIST, assigned at creation,
                # not a later PID-based assignment window.
                if not update(buffer,0,0x0002000D,handles,c.sizeof(handles),None,None):
                    raise c.WinError(c.get_last_error())
                start=StartupEx()
                start.StartupInfo.cb=c.sizeof(start)
                start.lpAttributeList=c.cast(buffer,c.c_void_p)
                command=c.create_unicode_buffer(subprocess.list2cmdline([sys.executable,"-I","-B","-c",code]))
                flags=0x00080000|subprocess.CREATE_NO_WINDOW|0x4
                if not create(sys.executable,command,None,None,False,flags,None,None,
                              c.byref(start),c.byref(self.process)):
                    raise c.WinError(c.get_last_error())
            finally:
                delete(buffer)
        except BaseException:
            self.close()
            raise

    def resume(self):
        if self.resume_thread(self.process.hThread)!=1:
            raise RuntimeError("fixture did not resume from single suspension")

    def close(self):
        # Closing the fresh private job kills only its own disposable
        # processes. Never open or terminate another process by PID.
        if self.job:
            self.close_handle(self.job)
            self.job=None
        if self.process.hProcess:
            self.wait(self.process.hProcess,15000)
        for name in ("hThread","hProcess"):
            handle=getattr(self.process,name)
            if handle:
                self.close_handle(handle)
                setattr(self.process,name,None)

    def __enter__(self):
        return self
    def __exit__(self,*_):
        self.close()


@unittest.skipUnless(os.name=="nt","native Windows job containment")
class NativeJobTests(unittest.TestCase):
    def test_real_root_exits_before_grandchild_and_job_drains(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            ready,release=root/"ready",root/"release"
            grandchild=("import time; from pathlib import Path; "
                        f"Path({str(ready)!r}).write_text('ready'); "
                        f"p=Path({str(release)!r}); "
                        "deadline=time.monotonic()+30; "
                        "\nwhile not p.exists() and time.monotonic()<deadline: time.sleep(.05)")
            child=("import subprocess,sys,time; from pathlib import Path; "
                   f"subprocess.Popen([sys.executable,'-I','-B','-c',{grandchild!r}],"
                   "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,"
                   "creationflags=subprocess.CREATE_NO_WINDOW); "
                   f"p=Path({str(ready)!r}); deadline=time.monotonic()+15; "
                   "\nwhile not p.exists() and time.monotonic()<deadline: time.sleep(.05)"
                   "\nassert p.exists()")
            with DisposableJob(child) as fixture, job.NativeJobReader(fixture.job,fixture.process.hProcess) as reader:
                witness=job.Witness(reader)
                initial=witness.observe()
                self.assertEqual(initial["active_members"],1)
                self.assertTrue(initial["member_inventory_correlated"])
                fixture.resume()
                self.assertEqual(fixture.wait(fixture.process.hProcess,20000),0)
                self.assertTrue(ready.exists())
                deadline=time.monotonic()+8
                while True:
                    report=witness.observe()
                    if report["status"]=="root_exited_members_remain" or time.monotonic()>=deadline:
                        break
                    time.sleep(.05)
                self.assertEqual(report["status"],"root_exited_members_remain",report)
                self.assertGreaterEqual(report["total_members"],2)
                self.assertGreaterEqual(report["active_members"],1)
                self.assertTrue(report["root_exit_chronology_observed"])
                self.assertTrue(report["member_inventory_correlated"])
                self.assertTrue(report["member_creation_identity_complete"])
                self.assertGreaterEqual(len(witness._seen_members),2)
                release.write_text("release")
                deadline=time.monotonic()+15
                while True:
                    report=witness.observe()
                    if report["owned_job_drained_observed"] or time.monotonic()>=deadline:
                        break
                    time.sleep(.05)
                self.assertTrue(report["owned_job_drained_observed"],report)
                self.assertTrue(report["member_inventory_correlated"])
                self.assertTrue(report["root_exit_chronology_observed"])
                self.assertFalse(report["release_allowed"])

    def test_native_owned_job_historical_review_survives_source_loss(self):
        from granada_engine import process_cohort as cohort, cohort_bundle as bundle
        from granada_engine import cohort_recovery as recovery, owned_job_review as review
        from granada_engine.supervisor import LAB
        from test_granada_process_cohort import Reader, SELECTOR, STAMP
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory).resolve()
            source=base/"source"
            source.mkdir(mode=0o700)
            backup=base/"backup"
            backup.mkdir(mode=0o700)
            journal=source/cohort.NAME
            reference=backup/"cohort-review-native-job.json"
            target=backup/"owned-job-review-native.json"
            with DisposableJob("pass") as fixture, job.NativeJobReader(fixture.job,fixture.process.hProcess) as native:
                witness=job.Witness(native)
                pid,created=witness.initial.pid,witness.initial.created
                selector={**SELECTOR,"root_pid":pid,"root_created":created}
                # Only the cohort census is a controlled fixture; the Job
                # Object, root identity, signal and timing are native Windows.
                cohort.initialize(selector,journal,hostname=LAB,
                                  reader=Reader({pid:1},{pid:created}),now=STAMP)
                fixture.resume()
                self.assertEqual(fixture.wait(fixture.process.hProcess,15000),0)
                deadline=time.monotonic()+8
                while True:
                    report=witness.observe()
                    if report["owned_job_drained_observed"] or time.monotonic()>=deadline:
                        break
                    time.sleep(.05)
                self.assertTrue(report["owned_job_drained_observed"],report)
                cohort.sample(selector,journal,hostname=LAB,reader=Reader({},{}),now=STAMP)
                ref=bundle.export(journal,reference)["bundle_sha256"]
                receipt=review.export(journal,reference,ref,selector,witness,target)
                self.assertTrue(receipt["commit_marker_verified"])
                self.assertFalse(receipt["exit_confirmed"])
            for name in recovery.FILES:
                (source/name).unlink()
            verified=review.verify(target,receipt["review_sha256"],reference,ref)
            self.assertEqual(verified,receipt)
            self.assertFalse(verified["release_allowed"])

    def test_closed_reader_cannot_reopen_or_claim_exit(self):
        with DisposableJob("pass") as fixture:
            reader=job.NativeJobReader(fixture.job,fixture.process.hProcess)
            witness=job.Witness(reader)
            reader.close()
            self.assertEqual(witness.observe()["status"],"observation_unavailable")
            self.assertFalse(witness.observe()["exit_confirmed"])


    def test_abrupt_controller_exit_closes_private_job_and_signals_root_and_descendant(self):
        # Controller owns the only job handle. A separate observer retains
        # query/sync handles for the two exact disposable processes.
        from granada_engine import quiet_process
        import contextlib
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)
            ready,crash,meta=p/"ready",p/"crash",p/"identities.json"
            grandchild=("import os,time; from pathlib import Path; "
                        f"Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(45)")
            child=("import subprocess,sys,time; "
                   f"subprocess.Popen([sys.executable,'-I','-B','-c',{grandchild!r}],"
                   "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,"
                   "creationflags=subprocess.CREATE_NO_WINDOW); time.sleep(45)")
            controller=("import os,time,json; from pathlib import Path; "
                        "from test_granada_windows_job import DisposableJob; "
                        "from granada_engine.windows_processes import WindowsProcesses; "
                        f"fixture=DisposableJob({child!r}); fixture.resume(); "
                        f"ready=Path({str(ready)!r}); deadline=time.monotonic()+15; "
                        "\nwhile not ready.exists() and time.monotonic()<deadline: time.sleep(.05)"
                        "\nassert ready.exists(); reader=WindowsProcesses(); "
                        "pids=[int(fixture.process.dwProcessId),int(ready.read_text())]; "
                        "rows=[[pid,reader.identity(pid)] for pid in pids]; "
                        f"meta=Path({str(meta)!r}); tmp=meta.with_suffix('.tmp'); "
                        "tmp.write_text(json.dumps(rows)); tmp.replace(meta); "
                        f"crash=Path({str(crash)!r}); deadline=time.monotonic()+25; "
                        "\nwhile not crash.exists() and time.monotonic()<deadline: time.sleep(.05)"
                        "\nos._exit(31)")
            env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parent))
            with quiet_process.Popen([sys.executable,"-B","-c",controller],env=env,
                                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE) as owner:
                try:
                    deadline=time.monotonic()+20
                    while not meta.exists() and owner.poll() is None and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue(meta.exists(),"controller failed to establish disposable identity")
                    rows=json.loads(meta.read_text())
                    self.assertEqual(len(rows),2)
                    reader=processes.WindowsProcesses()
                    with contextlib.ExitStack() as stack:
                        retained=[stack.enter_context(reader.retain(pid,creation)) for pid,creation in rows]
                        for handle in retained:
                            self.assertEqual(handle.observe()["status"],"same_handle_live")
                        crash.write_text("exit")
                        self.assertEqual(owner.wait(timeout=15),31)
                        # Use the owned retained handles rather than polling
                        # historical PIDs. A signal alone is not tree proof.
                        for handle in retained:
                            self.assertEqual(reader._wait(handle.handle,15000),0)
                            report=handle.observe()
                            self.assertTrue(report["single_process_exit_observed"],report)
                            self.assertFalse(report["release_allowed"])
                finally:
                    if owner.poll() is None:
                        owner.terminate()
                        owner.wait(timeout=15)


    def test_last_private_job_handle_closes_suspended_process_before_user_code(self):
        # No controller child execution is necessary to test this boundary:
        # close the last private job handle while the root is suspended.
        with tempfile.TemporaryDirectory() as directory:
            marker=Path(directory)/"executed"
            code=f"from pathlib import Path; Path({str(marker)!r}).write_text('unexpected')"
            with DisposableJob(code) as fixture:
                pid=int(fixture.process.dwProcessId)
                reader=processes.WindowsProcesses()
                created=reader.identity(pid)
                self.assertTrue(processes.valid_creation(created))
                with reader.retain(pid,created) as retained:
                    self.assertFalse(marker.exists())
                    self.assertEqual(retained.observe()["status"],"same_handle_live")
                    self.assertTrue(fixture.close_handle(fixture.job))
                    fixture.job=None
                    self.assertEqual(reader._wait(retained.handle,15000),0)
                    report=retained.observe()
                    self.assertTrue(report["single_process_exit_observed"],report)
                    self.assertFalse(report["release_allowed"])
                    self.assertFalse(marker.exists())


if __name__=="__main__":
    unittest.main()
