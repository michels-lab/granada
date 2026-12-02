"""Narrow recovery entrypoint; never resumes old jobs or external providers."""
from contextlib import contextmanager
import os
import socket
from pathlib import Path

from . import config, engine, queue, sessions

# Independent new-file candidates. No merges or generated code execution.
APPROVED_TARGETS = frozenset({
    "tools/granada_dashboard_filters.js",
    "tools/granada_dashboard_session_metrics.js",
    "tools/granada_dashboard_incident_summary.js",
    "tools/granada_dashboard_queue_order.js",
    "tools/granada_dashboard_worker_timeline.js",
    "tools/granada_dashboard_resource_summary.js",
    "tools/granada_dashboard_campaign_status.js",
})


def windows_process_names():
    """Read a process snapshot directly; no tasklist or new console."""
    if os.name != "nt":
        return set()
    import ctypes
    from ctypes import wintypes as w
    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD),
                    ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                    ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", w.LONG),
                    ("dwFlags", w.DWORD), ("szExeFile", w.WCHAR * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = k.CreateToolhelp32Snapshot
    snapshot.argtypes = [w.DWORD, w.DWORD]
    snapshot.restype = w.HANDLE
    first, next_entry = k.Process32FirstW, k.Process32NextW
    for fn in (first, next_entry):
        fn.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
        fn.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    handle = snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value or not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        if not first(handle, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        names = {entry.szExeFile.casefold()}
        while next_entry(handle, ctypes.byref(entry)):
            names.add(entry.szExeFile.casefold())
        if ctypes.get_last_error() != 18:
            raise ctypes.WinError(ctypes.get_last_error())
        return names
    finally:
        k.CloseHandle(handle)


def assert_isolated():
    if "orca.exe" in windows_process_names():
        raise RuntimeError("Orca is open; stop recovery and preserve worktrees")


class IsolatedEngine(engine.Engine):
    def tick(self):
        assert_isolated()
        return super().tick()


@contextmanager
def exclusive(root):
    path = root / ".granada-recovery.lock"
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


LAB_URL = "http://100.69.41.77:11434"
LOCAL_URLS = {"http://127.0.0.1:11434", LAB_URL}
LOCAL_RAM_MB = 6144


def lab_address_is_local():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("100.69.41.77", 0))
        return True
    except OSError:
        return False


def validate_candidate(root, cfg, campaign, args):
    # Normalize existing ancestors first (Windows TEMP may use an 8.3 alias).
    root = Path(root).resolve(strict=True)
    campaign = Path(campaign).resolve(strict=True)
    if args.detach or not args.exit_when_idle or not (1 <= (args.max_ticks or 0) <= 360):
        raise ValueError("foreground, exit-when-idle and at most 360 ticks required")
    if not (root / ".michelslab" / "standalone-granada.json").is_file():
        raise ValueError("standalone checkout required")
    if config.state_dir(root, cfg) != campaign / "state":
        raise ValueError("unexpected state path")
    if config.worktree_root(root, cfg).resolve() != campaign / "jobs":
        raise ValueError("unexpected worktree path")
    if cfg["github"]["publish"] != "off":
        raise ValueError("publication must be off")
    e = cfg["engine"]
    # The longer ceiling applies only to the single approved FoamLens task.
    ceiling = 900 if set(cfg["repositories"]) == {"michels-lab/FoamLens"} else 240
    if e["max_developers"] != 1 or e["attempt_limit"] != 1 or not 3 <= e["tick_seconds"] <= 10 or e["session_timeout_seconds"] > ceiling:
        raise ValueError("invalid recovery limits")
    allowed_models = {"qwen3.5:4b", "deepseek-coder:6.7b"} if ceiling == 900 else {"qwen3.5:4b"}
    providers = cfg["providers"]
    if len(providers) != 1:
        raise ValueError("exactly one provider required")
    p = providers[0]
    if (p["name"] != "ollama-native" or not p["enabled"]
            or p["timeout_seconds"] > ceiling or len(p["models"]) != 1
            or p["models"][0]["id"] not in allowed_models):
        raise ValueError("only approved native lab model is allowed")
    url = p["base_url"].rstrip("/")
    model = p["models"][0]
    if p["local"]:
        if (ceiling != 900 or not lab_address_is_local() or url not in LOCAL_URLS
                or not model["local"] or model.get("ram_mb") != LOCAL_RAM_MB
                or e.get("max_local_models") != 1
                or e.get("ram", {}).get("reserved_mb", 0) < 1536
                or e.get("ram", {}).get("max_committed_mb", 0) < LOCAL_RAM_MB):
            raise ValueError("local lab recovery requires verified lab address and RAM reservation")
    elif url != LAB_URL or model["local"]:
        raise ValueError("remote lab endpoint required")
    repositories = cfg["repositories"]
    if len(repositories) != 1:
        raise ValueError("exactly one isolated source repository required")
    repository = next(iter(repositories))
    if repository not in ("michels-lab/granada", "michels-lab/FoamLens") or Path(repositories[repository]).resolve() != campaign / "source":
        raise ValueError("unexpected repository")
    approved = APPROVED_TARGETS if repository == "michels-lab/granada" else {
        "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"}

    if sessions.load_all(root, cfg):
        raise ValueError("candidate already has session history; do not retry")
    items = queue.load(root, cfg).get("items", [])
    if not 1 <= len(items) <= 3:
        raise ValueError("one to three queued tasks required")
    targets = set()
    for task in items:
        target = task.get("native_target")
        if (task.get("state") != "pending" or task.get("attempts", 0) != 0
                or task.get("max_attempts") != 1 or task.get("tracked_task_id")
                or task.get("repository") != repository or task.get("source")
                or target not in approved or target in targets
                or task.get("native_edit") or task.get("native_extra_targets")
                or task.get("context")
                or task.get("verify_command") != ["node", "--check", target]):
            raise ValueError("candidate differs from the approved syntax-only tasks")
        targets.add(target)
    if (campaign / "jobs").exists() and any((campaign / "jobs").iterdir()):
        raise ValueError("candidate worktrees already exist; manual review required")


def run_once(args):
    if not args.config or os.environ.get("GRANADA_RECOVERY_AUTHORIZED") != "1":
        raise ValueError("use the PowerShell recovery launcher after disabling the scheduled task")
    root = Path(args.root).resolve() if args.root else config.ROOT
    path = Path(args.config).resolve(strict=True)
    campaign = path.parent
    if path.name != "config.json" or campaign.parent.name != "granada-self" or not campaign.name.startswith("self-"):
        raise ValueError("unexpected campaign path")
    orca = campaign.parent.parent
    if root.parent != orca:
        raise ValueError("recovery checkout must be under the same Orca root")
    cfg = config.load(root, path)
    with exclusive(orca):
        assert_isolated()
        validate_candidate(root, cfg, campaign, args)
        # This log contains only process metadata, not command arguments.
        os.environ["GRANADA_RECOVERY_PROCESS_LOG"] = str(campaign / "processes.jsonl")
        for key in ("GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE"):
            os.environ[key] = "0" if key == "GIT_TERMINAL_PROMPT" else "Never"
        coordinator = IsolatedEngine(root, cfg)
        try:
            result = coordinator.run(max_ticks=args.max_ticks, exit_when_idle=True)
            print("Recovery result:", result, flush=True)
        finally:
            os.environ.pop("GRANADA_RECOVERY_PROCESS_LOG", None)
        counts = queue.counts(queue.load(root, cfg))
        print("Queue:", counts, flush=True)
        return 0 if counts.get("done") == counts.get("total") and counts.get("total", 0) > 0 else 1
